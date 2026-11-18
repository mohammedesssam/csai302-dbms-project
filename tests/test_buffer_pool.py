import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from dbms.storage.buffer_pool import BufferPool


def make_pool(policy, capacity=3, backing=None):
    backing = backing if backing is not None else {}
    pool = BufferPool(capacity, policy)
    pool.attach_io(lambda k: backing.get(k, bytes(8)),
                   lambda k, data: backing.__setitem__(k, data))
    return pool, backing


class TestBufferPool(unittest.TestCase):
    def test_lru_evicts_least_recently_used(self):
        pool, _ = make_pool("LRU")
        for k in ("a", "b", "c"):
            pool.get(k)
        pool.get("a")          # a becomes most recent
        pool.get("d")          # evicts b
        self.assertIn("a", pool._frames)
        self.assertNotIn("b", pool._frames)
        self.assertEqual(pool.policy, "LRU")

    def test_fifo_evicts_oldest_arrival(self):
        pool, _ = make_pool("FIFO")
        for k in ("a", "b", "c"):
            pool.get(k)
        pool.get("a")          # hit, but FIFO does not reorder
        pool.get("d")          # evicts a (oldest arrival)
        self.assertNotIn("a", pool._frames)
        self.assertIn("b", pool._frames)

    def test_dirty_pages_written_back_on_eviction(self):
        pool, backing = make_pool("LRU")
        f = pool.get("x")
        f[:] = b"12345678"
        pool.mark_dirty("x")
        for k in ("a", "b", "c"):
            pool.get(k)          # forces eviction of x
        self.assertEqual(backing["x"], b"12345678")
        self.assertGreaterEqual(pool.pages_written, 1)

    def test_hit_rate_counting(self):
        pool, _ = make_pool("LRU", capacity=2)
        pool.get("a")
        pool.get("a")
        pool.get("b")
        s = pool.stats()
        self.assertEqual(s["hits"], 1)
        self.assertEqual(s["misses"], 2)
        self.assertAlmostEqual(s["hit_rate"], 1 / 3, places=3)

    def test_flush_writes_all_dirty(self):
        pool, backing = make_pool("FIFO")
        for k in ("a", "b"):
            f = pool.get(k)
            f[:] = k.encode() * 8
            pool.mark_dirty(k)
        pool.flush()
        self.assertEqual(backing["a"], b"a" * 8)
        self.assertEqual(backing["b"], b"b" * 8)


if __name__ == "__main__":
    unittest.main()
