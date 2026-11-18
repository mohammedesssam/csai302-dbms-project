"""Buffer pool with configurable replacement policies (LRU and FIFO).

Pages are keyed by (file_id, page_no). The pool owns a fixed number of
frames; on a miss it loads the page through the provided loader and, when
full, evicts according to the configured policy, writing the page back if
it is dirty.
"""
from collections import OrderedDict, deque


class BufferPool:
    def __init__(self, capacity: int, policy: str = "LRU"):
        policy = policy.upper()
        if policy not in ("LRU", "FIFO"):
            raise ValueError("policy must be LRU or FIFO")
        if capacity < 1:
            raise ValueError("capacity must be >= 1")
        self.capacity = capacity
        self.policy = policy
        self._frames = {}          # key -> bytearray
        self._dirty = set()        # keys with unwritten changes
        self._lru = OrderedDict()  # key -> None, most-recent last
        self._fifo = deque()       # keys in arrival order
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
            if self.policy == "LRU":
                self._lru.move_to_end(key)
            return self._frames[key]
        self.misses += 1
        if len(self._frames) >= self.capacity:
            self._evict()
        data = self._loader(key) if self._loader else bytes(0)
        frame = bytearray(data)
        self._frames[key] = frame
        if self.policy == "LRU":
            self._lru[key] = None
        else:
            self._fifo.append(key)
        return frame

    def mark_dirty(self, key):
        if key in self._frames:
            self._dirty.add(key)

    def _evict(self):
        if self.policy == "LRU":
            key, _ = self._lru.popitem(last=False)
        else:
            key = self._fifo.popleft()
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
