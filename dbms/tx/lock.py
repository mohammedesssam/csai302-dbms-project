"""Lock manager with deadlock detection (CSAI302 Milestone 4).

Shared locks for reads, exclusive locks for writes, strict two-phase locking:
a transaction keeps every lock until it commits or aborts. A request that
cannot be granted waits on a condition; every time it wakes, the wait-for
graph is checked and a cycle means deadlock, in which case the youngest
transaction in the cycle is chosen as the victim.
"""
import threading
import time


class Deadlock(Exception):
    def __init__(self, victim):
        super().__init__(f"deadlock: transaction {victim} aborted")
        self.victim = victim


class Blocked(Exception):
    pass


class LockManager:
    def __init__(self, timeout=10.0):
        self.cond = threading.Condition()
        self.held = {}      # (table, rid) -> {"S": set(txid), "X": txid or None}
        self.waiting = {}   # txid -> (table, rid, mode)
        self.granted = []   # every granted request, for the tests
        self.victims = set()  # transactions chosen as deadlock victims
        self.timeout = timeout

    def _entry(self, key):
        return self.held.setdefault(key, {"S": set(), "X": None})

    def _can_grant(self, entry, txid, mode):
        if mode == "S":
            return entry["X"] is None or entry["X"] == txid
        return (entry["X"] is None or entry["X"] == txid) and not (entry["S"] - {txid})

    def acquire(self, txid, table, rid, mode):
        key = (table, rid)
        deadline = time.time() + self.timeout
        with self.cond:
            while True:
                if txid in self.victims:
                    self.victims.discard(txid)
                    self.waiting.pop(txid, None)
                    raise Deadlock(txid)
                entry = self._entry(key)
                if self._can_grant(entry, txid, mode):
                    entry["S"].add(txid)
                    if mode == "X":
                        entry["X"] = txid
                    self.waiting.pop(txid, None)
                    self.granted.append((txid, key, mode))
                    return
                self.waiting[txid] = (table, rid, mode)
                victim = self.detect(txid)
                if victim is not None:
                    if victim == txid:
                        self.waiting.pop(txid, None)
                        raise Deadlock(txid)
                    self.victims.add(victim)
                    self.cond.notify_all()
                if time.time() > deadline:
                    self.waiting.pop(txid, None)
                    raise Blocked(f"transaction {txid} timed out waiting for {key}")
                self.cond.wait(0.002)

    def release_all(self, txid):
        with self.cond:
            for entry in self.held.values():
                entry["S"].discard(txid)
                if entry["X"] == txid:
                    entry["X"] = None
            self.waiting.pop(txid, None)
            self.cond.notify_all()

    def holders(self, table, rid):
        entry = self.held.get((table, rid))
        if entry is None:
            return set()
        out = set(entry["S"])
        if entry["X"] is not None:
            out.add(entry["X"])
        return out

    def waits_for(self, txid):
        request = self.waiting.get(txid)
        if request is None:
            return set()
        table, rid, mode = request
        entry = self.held.get((table, rid))
        if entry is None:
            return set()
        blockers = set(entry["S"])
        if entry["X"] is not None:
            blockers.add(entry["X"])
        blockers.discard(txid)
        return blockers

    def detect(self, start):
        """Depth-first search for a cycle; returns the youngest victim."""
        seen = set()
        stack = [(start, [start])]
        while stack:
            node, path = stack.pop()
            for other in self.waits_for(node):
                if other == start:
                    return max(path)
                if other not in seen:
                    seen.add(other)
                    stack.append((other, path + [other]))
        return None
