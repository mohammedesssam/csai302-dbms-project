import os
import random
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from dbms.index.btree import BPlusTree
from dbms.index.lsm import LSMTree
from dbms.index.selector import Workload, choose_index


class TestBPlusTree(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        random.seed(42)
        self.keys = random.sample(range(200000), 4000)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_insert_search_matches_reference(self):
        bt = BPlusTree(os.path.join(self.dir, "t.idx"))
        ref = {}
        for i, k in enumerate(self.keys):
            bt.insert(k, i)
            ref.setdefault(k, []).append(i)
        for k in random.sample(self.keys, 800):
            self.assertEqual(bt.search(k), ref[k])
        self.assertEqual(bt.search(200001), [])
        bt.close()

    def test_range_search(self):
        bt = BPlusTree(os.path.join(self.dir, "t.idx"))
        for i, k in enumerate(self.keys):
            bt.insert(k, i)
        got = sorted(bt.range_search(50000, 50500))
        want = sorted(i for i, k in enumerate(self.keys) if 50000 <= k <= 50500)
        self.assertEqual(got, want)
        bt.close()

    def test_persists_across_reopen(self):
        path = os.path.join(self.dir, "t.idx")
        bt = BPlusTree(path)
        for i, k in enumerate(self.keys[:2000]):
            bt.insert(k, i)
        bt.close()
        bt2 = BPlusTree(path)
        for i, k in enumerate(self.keys[:2000]):
            self.assertEqual(bt2.search(k), [i])
        bt2.close()

    def test_duplicate_keys(self):
        bt = BPlusTree(os.path.join(self.dir, "t.idx"))
        for rid in (1, 2, 3):
            bt.insert(7, rid)
        self.assertEqual(bt.search(7), [1, 2, 3])
        bt.close()


class TestLSMTree(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        random.seed(7)
        self.keys = [random.randrange(50000) for _ in range(3000)]

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_flush_and_lookup(self):
        l = LSMTree(self.dir, memtable_limit=400)
        ref = {}
        for i, k in enumerate(self.keys):
            l.insert(k, i)
            ref.setdefault(k, []).append(i)
        for k in random.sample(self.keys, 400):
            self.assertEqual(sorted(l.get(k)), sorted(ref[k]))
        self.assertEqual(l.get(99999), [])
        l.close()

    def test_compaction_and_reopen(self):
        l = LSMTree(self.dir, memtable_limit=200, fanout=3)
        for i, k in enumerate(self.keys):
            l.insert(k, i)
        l.close()
        self.assertLessEqual(len(l.sstables), 4)
        l2 = LSMTree(self.dir, memtable_limit=200)
        ref = {}
        for i, k in enumerate(self.keys):
            ref.setdefault(k, []).append(i)
        for k in random.sample(self.keys, 300):
            self.assertEqual(sorted(l2.get(k)), sorted(ref[k]))
        l2.close()


class TestSelector(unittest.TestCase):
    def test_rule(self):
        self.assertEqual(choose_index(Workload(100, 10, 5)), "btree")   # ranges
        self.assertEqual(choose_index(Workload(100, 0, 50)), "btree")   # read-heavy
        self.assertEqual(choose_index(Workload(10, 0, 500)), "lsm")     # write-heavy
        self.assertEqual(choose_index(Workload(10, 5, 500)), "btree")   # ranges win


if __name__ == "__main__":
    unittest.main()
