"""Edge-case and regression tests added during the rubric audit."""
import os
import random
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from dbms.encryption import SHA256StreamEncryption
from dbms.index.btree import BPlusTree
from dbms.index.lsm import LSMTree
from dbms.query import Database
from dbms.storage.engine import StorageEngine


def _read(path):
    with open(path, "rb") as f:
        return f.read()


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)


class TestBPlusTreeDuplicates(Base):
    def test_many_duplicates_of_one_key(self):
        t = BPlusTree(os.path.join(self.dir, "d.bt"))
        for i in range(3000):
            t.insert(7, i)
        self.assertEqual(sorted(t.search(7)), list(range(3000)))

    def test_low_cardinality_and_restart(self):
        path = os.path.join(self.dir, "lc.bt")
        t = BPlusTree(path)
        for i in range(6000):
            t.insert(i % 3, i)
        t.close()
        t = BPlusTree(path)
        for k in range(3):
            self.assertEqual(sorted(t.search(k)), list(range(k, 6000, 3)))
        self.assertEqual(len(t.range_search(0, 1)), 4000)
        self.assertEqual(t.search(99), [])

    def test_random_against_reference_model(self):
        rnd = random.Random(5)
        t = BPlusTree(os.path.join(self.dir, "r.bt"), buffer_capacity=4)
        ref = {}
        for rid in range(4000):
            k = rnd.randint(-500, 500)
            t.insert(k, rid)
            ref.setdefault(k, []).append(rid)
        for _ in range(200):
            lo = rnd.randint(-600, 600)
            hi = lo + rnd.randint(0, 200)
            exp = sorted(r for k, v in ref.items() if lo <= k <= hi for r in v)
            self.assertEqual(sorted(t.range_search(lo, hi)), exp)
        self.assertEqual(t.range_search(10, 5), [])  # empty interval


class TestLSM(Base):
    def test_range_search_matches_reference_across_runs(self):
        rnd = random.Random(8)
        lsm = LSMTree(os.path.join(self.dir, "l"), memtable_limit=25, fanout=3)
        ref = {}
        for rid in range(1500):
            k = rnd.randint(0, 300)
            lsm.insert(k, rid)
            ref.setdefault(k, []).append(rid)
        lsm.close()
        lsm = LSMTree(os.path.join(self.dir, "l"))
        for lo, hi in [(0, 300), (10, 20), (299, 400), (500, 600)]:
            exp = sorted(r for k, v in ref.items() if lo <= k <= hi for r in v)
            self.assertEqual(sorted(lsm.range_search(lo, hi)), exp)
        self.assertEqual(sorted(lsm.get(42)), sorted(ref.get(42, [])))


class TestStorageLimits(Base):
    def test_record_larger_than_a_page_uses_object_storage(self):
        e = StorageEngine(self.dir)
        e.create_table("t", [("a", "str"), ("b", "str"), ("c", "str")])
        rec = {"a": "x" * 1900, "b": "y" * 1900, "c": "z" * 1900}
        e.insert("t", rec)
        e.close()
        e = StorageEngine(self.dir)
        self.assertEqual(list(e.scan("t")), [rec])

    def test_columnar_oversized_text_round_trips(self):
        e = StorageEngine(self.dir)
        e.create_table("t", [("id", "int"), ("doc", "str")], layout="columnar")
        big = "é" * 5000
        e.insert("t", {"id": 1, "doc": big})
        e.insert("t", {"id": 2, "doc": "small"})
        e.close()
        e = StorageEngine(self.dir)
        self.assertEqual([r["doc"] for r in e.scan("t")], [big, "small"])
        self.assertEqual(e.fetch_by_rid("t", 0)["doc"], big)

    def test_text_that_looks_like_an_object_reference(self):
        e = StorageEngine(self.dir)
        e.create_table("t", [("s", "str")], layout="columnar")
        tricky = "\x00__obj__:deadbeef"
        e.insert("t", {"s": tricky})
        self.assertEqual(list(e.scan("t"))[0]["s"], tricky)

    def test_invalid_values_rejected_without_partial_write(self):
        e = StorageEngine(self.dir)
        e.create_table("t", [("a", "int"), ("b", "str")], layout="columnar")
        for bad in ({"a": None, "b": "x"}, {"a": 2 ** 70, "b": "x"},
                    {"a": "no", "b": "x"}, {"a": 1}):
            with self.assertRaises(ValueError):
                e.insert("t", bad)
        self.assertEqual(e.count("t"), 0)
        e.insert("t", {"a": 1, "b": "ok"})
        self.assertEqual(list(e.scan("t")), [{"a": 1, "b": "ok"}])

    def test_unknown_table_is_a_clean_error(self):
        e = StorageEngine(self.dir)
        with self.assertRaises(ValueError):
            list(e.scan("missing"))

    def test_buffer_pool_smaller_than_working_set_still_correct(self):
        e = StorageEngine(self.dir, buffer_capacity=1, policy="FIFO")
        e.create_table("t", [("k", "int"), ("v", "str")])
        for i in range(2000):
            e.insert("t", {"k": i, "v": "v%d" % i})
        e.close()
        e = StorageEngine(self.dir, buffer_capacity=1, policy="LRU")
        self.assertEqual([r["k"] for r in e.scan("t")], list(range(2000)))


class TestEncryption(Base):
    def test_object_store_and_pages_encrypted_with_distinct_keystreams(self):
        hook = SHA256StreamEncryption(b"k")
        self.assertNotEqual(hook.encrypt(bytes(64), page_id=("t", 0)),
                            hook.encrypt(bytes(64), page_id=("t", 1)))
        e = StorageEngine(self.dir, encryption_hook=hook)
        e.create_table("t", [("s", "str")])
        e.insert("t", {"s": "SECRETDOC" * 600})
        e.insert("t", {"s": "PAGESECRET"})
        e.close()
        raw = b"".join(_read(os.path.join(dp, f))
                       for dp, _, fs in os.walk(self.dir) for f in fs)
        self.assertNotIn(b"SECRETDOC", raw)
        self.assertNotIn(b"PAGESECRET", raw)
        e = StorageEngine(self.dir, encryption_hook=SHA256StreamEncryption(b"k"))
        self.assertEqual([r["s"] for r in e.scan("t")], ["SECRETDOC" * 600, "PAGESECRET"])


class TestQueryLayer(Base):
    def test_index_range_and_point_match_scan_with_duplicates(self):
        rnd = random.Random(2)
        db = Database(self.dir, auto_index=False)
        db.execute("CREATE TABLE p (id INT, cat INT, name TEXT)")
        for i in range(1500):
            db.execute("INSERT INTO p VALUES (%d, %d, 'n,(%d)')" % (i, rnd.randint(0, 9), i))
        scan_pt = sorted(r["id"] for r in db.execute("SELECT id FROM p WHERE cat = 4")["rows"])
        scan_rg = sorted(r["id"] for r in db.execute("SELECT id FROM p WHERE cat BETWEEN 2 AND 5")["rows"])
        for kind in ("btree", "lsm"):
            db.execute("CREATE INDEX ON p (cat) USING %s" % kind)
            r = db.execute("SELECT id FROM p WHERE cat = 4")
            self.assertEqual(r["plan"]["access_path"], "index:" + kind)
            self.assertEqual(sorted(x["id"] for x in r["rows"]), scan_pt)
            r = db.execute("SELECT id FROM p WHERE cat BETWEEN 2 AND 5")
            self.assertEqual(r["plan"]["access_path"], "index:" + kind)
            self.assertEqual(sorted(x["id"] for x in r["rows"]), scan_rg)
        db.close()

    def test_rebuilding_and_switching_index_kind(self):
        db = Database(self.dir, auto_index=False)
        db.execute("CREATE TABLE p (id INT)")
        for i in range(200):
            db.execute("INSERT INTO p VALUES (%d)" % (i % 20))
        for kind in ("lsm", "lsm", "btree", "lsm"):  # rebuild lsm over lsm too
            db.execute("CREATE INDEX ON p (id) USING " + kind)
            r = db.execute("SELECT id FROM p WHERE id = 3")
            self.assertEqual(len(r["rows"]), 10)
            self.assertEqual(r["plan"]["access_path"], "index:" + kind)
        db.close()

    def test_index_stays_correct_after_restart_and_new_inserts(self):
        db = Database(self.dir, auto_index=False)
        db.execute("CREATE TABLE p (id INT, v TEXT)")
        for i in range(300):
            db.execute("INSERT INTO p VALUES (%d, 'a')" % i)
        db.execute("CREATE INDEX ON p (id) USING btree")
        db.close()
        db = Database(self.dir, auto_index=False)
        db.execute("INSERT INTO p VALUES (9999, 'late')")
        r = db.execute("SELECT v FROM p WHERE id = 9999")
        self.assertEqual(r["rows"], [{"v": "late"}])
        self.assertEqual(r["plan"]["access_path"], "index:btree")
        db.close()

    def test_bad_sql_gives_value_error(self):
        db = Database(self.dir)
        db.execute("CREATE TABLE p (id INT)")
        for sql in ("SELECT * FROM nope", "SELECT zz FROM p", "SELECT * FROM p WHERE zz = 1",
                    "INSERT INTO p VALUES (1, 2)", "SELEC garbage", "CREATE INDEX ON p (zz)"):
            with self.assertRaises(ValueError, msg=sql):
                db.execute(sql)


if __name__ == "__main__":
    unittest.main()
