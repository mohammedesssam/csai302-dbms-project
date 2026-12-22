"""Raft consensus (CSAI302 Milestone 5), scoped to what the project needs.

Implemented: leader election with terms and randomised timeouts, log
replication with the consistency check, majority commit, applying committed
entries to a key-value state machine, and message loss between partitioned
nodes. Not implemented: snapshots, log compaction, cluster membership changes
and pre-vote.

Time is explicit: tests and the benchmark call tick() on each node, so runs are
reproducible and a partition is a deliberate act rather than a sleep.
"""
import random


class NotLeader(Exception):
    pass


class Entry:
    __slots__ = ("term", "command")

    def __init__(self, term, command):
        self.term = term
        self.command = command

    def __repr__(self):
        return f"Entry(term={self.term}, command={self.command!r})"


class Node:
    def __init__(self, node_id, cluster, peers, election_timeout=6, heartbeat=2, seed=0):
        self.node_id = node_id
        self.cluster = cluster
        self.peers = list(peers)
        self.election_timeout = election_timeout
        self.heartbeat = heartbeat
        self.random = random.Random(seed)
        self.state = "follower"
        self.current_term = 0
        self.voted_for = None
        self.log = []
        self.commit_index = 0
        self.last_applied = 0
        self.store = {}
        self.ticks = 0
        self.next_index = {}
        self.match_index = {}
        self.leader_id = None
        self.messages = 0

    # ---------------- timers ----------------

    def tick(self):
        self.ticks += 1
        if self.state == "leader":
            if self.ticks % self.heartbeat == 0:
                self.broadcast_append()
            return
        if self.ticks >= self.election_timeout:
            self.start_election()

    def start_election(self):
        self.state = "candidate"
        self.current_term += 1
        self.voted_for = self.node_id
        self.ticks = 0
        self.election_timeout = 5 + self.random.randint(0, 4)
        votes = 1
        for peer in self.peers:
            granted, term = self.cluster.send(self, peer, "request_vote",
                                              self.current_term, self.node_id,
                                              len(self.log), self.last_log_term())
            if term > self.current_term:
                self.become_follower(term)
                return
            if granted:
                votes += 1
        if votes >= self.majority():
            self.become_leader()

    def become_leader(self):
        self.state = "leader"
        self.leader_id = self.node_id
        for peer in self.peers:
            self.next_index[peer] = len(self.log)
            self.match_index[peer] = 0
        self.broadcast_append()

    def become_follower(self, term):
        self.state = "follower"
        self.current_term = term
        self.voted_for = None
        self.leader_id = None
        self.ticks = 0

    def last_log_term(self):
        return self.log[-1].term if self.log else 0

    def majority(self):
        return (len(self.peers) + 1) // 2 + 1

    # ---------------- RPCs ----------------

    def request_vote(self, term, candidate_id, last_index, last_term):
        if term < self.current_term:
            return False, self.current_term
        if term > self.current_term:
            self.become_follower(term)
        up_to_date = (last_term > self.last_log_term()
                      or (last_term == self.last_log_term() and last_index >= len(self.log)))
        if (self.voted_for in (None, candidate_id)) and up_to_date:
            self.voted_for = candidate_id
            self.ticks = 0
            return True, self.current_term
        return False, self.current_term

    def append_entries(self, term, leader_id, prev_index, prev_term, entries, leader_commit):
        if term < self.current_term:
            return False, self.current_term
        if term > self.current_term:
            self.become_follower(term)
        self.leader_id = leader_id
        self.ticks = 0
        if prev_index > len(self.log):
            return False, self.current_term
        if prev_index > 0 and self.log[prev_index - 1].term != prev_term:
            return False, self.current_term
        for offset, entry in enumerate(entries):
            index = prev_index + offset
            if index < len(self.log):
                if self.log[index].term != entry.term:
                    self.log = self.log[:index]
                    self.log.append(entry)
            else:
                self.log.append(entry)
        if leader_commit > self.commit_index:
            self.commit_index = min(leader_commit, len(self.log))
            self.apply()
        return True, self.current_term

    # ---------------- replication ----------------

    def broadcast_append(self):
        for peer in self.peers:
            self.replicate_to(peer)

    def replicate_to(self, peer):
        next_index = self.next_index.get(peer, len(self.log))
        prev_index = max(0, next_index - 1)
        prev_term = self.log[prev_index - 1].term if prev_index > 0 else 0
        entries = self.log[prev_index:]
        success, term = self.cluster.send(
            self, peer, "append_entries", self.current_term, self.node_id,
            prev_index, prev_term, entries, self.commit_index)
        if term > self.current_term:
            self.become_follower(term)
            return
        if success:
            self.match_index[peer] = prev_index + len(entries)
            self.advance_commit()
        else:
            self.next_index[peer] = max(0, next_index - 1)

    def advance_commit(self):
        matches = sorted([self.match_index.get(peer, 0) for peer in self.peers] + [len(self.log)],
                         reverse=True)
        candidate = matches[self.majority() - 1]
        if candidate > self.commit_index and candidate <= len(self.log):
            if self.log[candidate - 1].term == self.current_term:
                self.commit_index = candidate
                self.apply()

    def apply(self):
        while self.last_applied < self.commit_index:
            entry = self.log[self.last_applied]
            if isinstance(entry.command, tuple) and len(entry.command) == 2:
                key, value = entry.command
                self.store[key] = value
            self.last_applied += 1

    def append(self, command):
        """Client write; only a leader accepts one."""
        if self.state != "leader":
            raise NotLeader(f"{self.node_id} is {self.state}")
        self.log.append(Entry(self.current_term, command))
        self.broadcast_append()
        self.advance_commit()
        return len(self.log) - 1


class Cluster:
    """Message transport. A partition drops messages between node groups."""

    def __init__(self, nodes):
        self.nodes = {node.node_id: node for node in nodes}
        self.blocked = set()
        self.dropped = 0

    def block(self, left, right):
        self.blocked.add(frozenset((left, right)))

    def unblock(self, left, right):
        self.blocked.discard(frozenset((left, right)))

    def partitioned(self, left, right):
        return frozenset((left, right)) in self.blocked

    def send(self, sender, target, method, *args):
        if target not in self.nodes or self.partitioned(sender.node_id, target):
            self.dropped += 1
            return False, sender.current_term
        self.nodes[sender.node_id].messages += 1
        return getattr(self.nodes[target], method)(*args)

    def tick(self, rounds=1):
        for _ in range(rounds):
            for node in self.nodes.values():
                node.tick()

    def leader(self):
        leaders = [node for node in self.nodes.values() if node.state == "leader"]
        return leaders[0] if len(leaders) == 1 else None
