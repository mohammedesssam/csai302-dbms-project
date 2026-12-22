"""Sharding, replication and routing (CSAI302 Milestone 5).

Keys are placed on a consistent-hash ring of virtual nodes, so adding or
removing a shard moves a fraction of the keys instead of all of them. Every
key is written to its primary and to `replicas - 1` successors; a read goes to
the primary, or to the first live replica when the primary is down, and a
failed shard is skipped on write and caught up by the next write when it
returns.
"""
import hashlib

VNODES = 32


def _hash(text):
    return int(hashlib.sha256(text.encode("utf-8")).hexdigest()[:12], 16)


class Shard:
    def __init__(self, name):
        self.name = name
        self.store = {}
        self.down = False
        self.writes = 0

    def put(self, key, value):
        self.store[key] = value
        self.writes += 1

    def get(self, key):
        return self.store.get(key)


class ShardedStore:
    def __init__(self, shards, replicas=2):
        self.shards = {shard.name: shard for shard in shards}
        self.replicas = max(1, min(replicas, len(shards)))
        self.ring = []
        for shard in shards:
            for index in range(VNODES):
                self.ring.append((_hash(f"{shard.name}#{index}"), shard.name))
        self.ring.sort()

    def _ring_index(self, key):
        point = _hash(key)
        position = 0
        while position < len(self.ring) and self.ring[position][0] < point:
            position += 1
        return position % len(self.ring)

    def replicas_for(self, key):
        start = self._ring_index(key)
        out = []
        for offset in range(len(self.ring)):
            name = self.ring[(start + offset) % len(self.ring)][1]
            if name not in out:
                out.append(name)
            if len(out) == self.replicas:
                break
        return out

    def put(self, key, value):
        written = []
        for name in self.replicas_for(key):
            shard = self.shards[name]
            if shard.down:
                continue
            shard.put(key, value)
            written.append(name)
        if not written:
            raise RuntimeError(f"every replica for {key!r} is down")
        return written

    def get(self, key):
        for name in self.replicas_for(key):
            shard = self.shards[name]
            if shard.down:
                continue
            value = shard.get(key)
            if value is not None:
                return value
        return None

    def fail(self, name):
        self.shards[name].down = True

    def restore(self, name):
        self.shards[name].down = False

    def repair(self):
        """Copy every key the live replicas hold onto replicas that missed it."""
        repaired = 0
        for shard in self.shards.values():
            for key, value in list(shard.store.items()):
                for name in self.replicas_for(key):
                    target = self.shards[name]
                    if target.down or name == shard.name:
                        continue
                    if target.get(key) != value:
                        target.put(key, value)
                        repaired += 1
        return repaired

    def distribution(self):
        return {name: len(shard.store) for name, shard in self.shards.items()}
