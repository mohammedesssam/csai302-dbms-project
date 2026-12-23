"""One deterministic distributed path: consistent hash -> 2PC -> Raft replicas.

Each logical shard has its own three-node consensus group. A 2PC participant
prepares only if its group has a reachable majority. Decision records are
durable via Coordinator; replay completes interrupted commits. The groups
are simulated in process (not network servers); rebuilding after process
restart replays the recorded transactions into fresh consensus groups.
"""
from .raft import Cluster, Node
from .shard import Shard, ShardedStore
from .twopc import Coordinator, Participant


class Unavailable(RuntimeError):
    pass


class RaftParticipant(Participant):
    def __init__(self, name, replicas):
        super().__init__(name, {})
        nodes = [Node(f"{name}-{i}", None, [], election_timeout=5+i, seed=i)
                 for i in range(replicas)]
        self.cluster = Cluster(nodes)
        for n in nodes:
            n.cluster = self.cluster
            n.peers = [p.node_id for p in nodes if p is not n]
        self.cluster.tick(12)

    def leader(self):
        # An isolated old leader may still believe it is leader. Require quorum.
        for _ in range(30):
            leaders = [n for n in self.cluster.nodes.values()
                       if n.state == "leader" and
                       sum(not self.cluster.partitioned(n.node_id, p)
                           for p in n.peers)+1 >= n.majority()]
            if leaders:
                return max(leaders, key=lambda n: n.current_term)
            self.cluster.tick()
        raise Unavailable(f"no quorum for {self.name}")

    def prepare(self, txid, writes):
        try:
            leader = self.leader()
        except Unavailable:
            return False
        if self.fail_prepare:
            return False
        # Stage intent in the replicated log, not the visible data map.
        index = leader.append((("prepare", txid), tuple(writes)))
        self.cluster.tick(8)
        if leader.commit_index <= index:
            return False
        return super().prepare(txid, writes)

    def commit(self, txid, writes=None):
        if txid in self.committed:
            return True
        batch = tuple(writes if writes is not None else self.prepared.get(txid, ()))
        leader = self.leader()
        index = leader.append((("commit", txid), batch))
        self.cluster.tick(8)
        if leader.commit_index <= index:
            raise Unavailable("commit not replicated; retry recovery")
        return super().commit(txid, batch)


class DistributedDatabase:
    def __init__(self, directory, shards=3, replicas=3):
        if shards < 1 or replicas < 1:
            raise ValueError("positive shard/replica counts required")
        self.router = ShardedStore([Shard(f"s{i}") for i in range(shards)], replicas=1)
        self.groups = {name: RaftParticipant(name, replicas) for name in self.router.shards}
        self.coordinator = Coordinator(directory, list(self.groups.values()))
        self.coordinator.recover()

    def shard_for(self, key):
        return self.router.replicas_for(str(key))[0]

    def transaction(self, txid, writes):
        if not writes:
            raise ValueError("empty transaction")
        if txid in self.coordinator.decisions:
            self.coordinator.recover()
            return self.coordinator.decisions[txid]["decision"]
        batches = {}
        for key, value in writes.items():
            batches.setdefault(self.shard_for(key), []).append((key, value))
        return self.coordinator.run(txid, batches)

    def get(self, key):
        # Until a recorded commit finishes on all groups, do not expose partial
        # values. Recovery is attempted first; an unavailable group raises.
        self.coordinator.recover()
        group = self.groups[self.shard_for(key)]
        leader = group.leader()
        result = None
        for entry in leader.log[:leader.commit_index]:
            marker, batch = entry.command
            if isinstance(marker, tuple) and marker[0] == "commit":
                for k, value in batch:
                    if k == key:
                        result = value
        return result

    def isolate(self, shard, node_id):
        group = self.groups[shard]
        for peer in group.cluster.nodes:
            if peer != node_id:
                group.cluster.block(node_id, peer)
        group.cluster.tick(20)

    def heal(self, shard):
        group = self.groups[shard]
        group.cluster.blocked.clear()
        group.cluster.tick(30)
        self.coordinator.recover()
