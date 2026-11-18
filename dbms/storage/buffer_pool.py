"""Buffer pool with configurable replacement policies (LRU and FIFO).

Pages are keyed by (file_id, page_no). The pool owns a fixed number of
frames; on a miss it loads the page through the provided loader and, when
full, evicts according to the configured policy, writing the page back if
it is dirty.

Each replacement policy is a small object with the same two methods
(the pattern from the course Lab 2 replacers):

record_access(key)   a frame was just used
evict() -> key       choose a victim frame
"""
from collections import OrderedDict


class LRUReplacer:
    """Evict the frame that was used least recently."""

    def __init__(self):
        self.order = OrderedDict()  # key -> None, oldest first

    def record_access(self, key):
        self.order[key] = None
        self.order.move_to_end(key)

    def evict(self):
        return self.order.popitem(last=False)[0]


class FIFOReplacer:
    """Evict the frame that arrived first; using it again changes nothing."""

    def __init__(self):
        self.order = OrderedDict()  # key -> None, arrival order

    def record_access(self, key):
        self.order.setdefault(key, None)

    def evict(self):
        return self.order.popitem(last=False)[0]


REPLACERS = {"LRU": LRUReplacer, "FIFO": FIFOReplacer}


class BufferPool:
    def __init__(self, capacity: int, policy: str = "LRU"):
        policy = policy.upper()
        if policy not in REPLACERS:
            raise ValueError("policy must be LRU or FIFO")
        if capacity < 1:
            raise ValueError("capacity must be >= 1")
        self.capacity = capacity
        self.policy = policy
        self._replacer = REPLACERS[policy]()
        self._frames = {}          # key -> bytearray
        self._dirty = set()        # keys with unwritten changes
        self._loader = None        # fn(key) -> bytes
        self._writer = None        # fn(key, bytes)
        # statistics
        self.hits = 0
        self.misses = 0
        self.evictions = 0
        self.pages_written = 0

    def attach_io(self, loader, writer):
        self._loader = loader
        self._writer = writer

    def get(self, key) -> bytearray:
        if key in self._frames:
            self.hits += 1
        else:
            self.misses += 1
            if len(self._frames) >= self.capacity:
                self._evict()
            data = self._loader(key) if self._loader else bytes(0)
            self._frames[key] = bytearray(data)
        self._replacer.record_access(key)
        return self._frames[key]

    def mark_dirty(self, key):
        if key in self._frames:
            self._dirty.add(key)

    def _evict(self):
        key = self._replacer.evict()
        if key in self._dirty:
            self._writer(key, bytes(self._frames[key]))
            self.pages_written += 1
            self._dirty.discard(key)
        del self._frames[key]
        self.evictions += 1

    def flush(self):
        for key in list(self._dirty):
            self._writer(key, bytes(self._frames[key]))
            self.pages_written += 1
        self._dirty.clear()

    def stats(self):
        total = self.hits + self.misses
        return {
            "policy": self.policy,
            "capacity": self.capacity,
            "hits": self.hits,
            "misses": self.misses,
            "hit_rate": round(self.hits / total, 4) if total else 0.0,
            "evictions": self.evictions,
            "pages_written": self.pages_written,
        }
