import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from dbms.query import Database


class TestQueryLayer(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.db = Database(self.dir)
        self.db.execute("CREATE TABLE users (id INT, age INT, city TEXT)")
        for i in range(300):
            self.db.execute(
                f"INSERT INTO users VALUES ({i}, {20 + i % 30}, 'c{i % 5}')")

    def tearDown(self):
        self.db.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_point_query_scan_and_index_agree(self):
        scan = self.db.execute("SELECT * FROM users WHERE id = 42")
        self.assertEqual(scan["plan"]["access_path"], "full_scan")
        self.db.execute("CREATE INDEX ON users (id) USING btree")
        idx = self.db.execute("SELECT * FROM users WHERE id = 42")
        self.assertEqual(idx["plan"]["access_path"], "index:btree")
        self.assertEqual(scan["rows"], idx["rows"])
        self.assertEqual(idx["rows"][0]["id"], 42)

    def test_range_query_uses_btree(self):
        self.db.execute("CREATE INDEX ON users (age) USING btree")
        r = self.db.execute("SELECT id FROM users WHERE age BETWEEN 25 AND 27")
        self.assertEqual(r["plan"]["access_path"], "index:btree")
        ages = {u["age"] for u in
                (self.db.execute("SELECT * FROM users WHERE id = %d" % row["id"])["rows"][0]
                 for row in r["rows"])}
        self.assertTrue(ages <= {25, 26, 27})

    def test_lsm_point_query(self):
        self.db.execute("CREATE INDEX ON users (id) USING lsm")
        r = self.db.execute("SELECT * FROM users WHERE id = 7")
        self.assertEqual(r["plan"]["access_path"], "index:lsm")
        self.assertEqual(r["rows"][0]["city"], "c2")

    def test_auto_index_after_repeated_queries(self):
        for q in range(6):
            r = self.db.execute(f"SELECT * FROM users WHERE id = {q}")
        self.assertIn("index:", r["plan"]["access_path"])

    def test_index_kept_in_sync_on_insert(self):
        self.db.execute("CREATE INDEX ON users (id) USING btree")
        self.db.execute("INSERT INTO users VALUES (999, 40, 'c9')")
        r = self.db.execute("SELECT * FROM users WHERE id = 999")
        self.assertEqual(len(r["rows"]), 1)
        self.assertEqual(r["rows"][0]["city"], "c9")

    def test_indexes_survive_reopen(self):
        self.db.execute("CREATE INDEX ON users (id) USING btree")
        self.db.close()
        db2 = Database(self.dir)
        r = db2.execute("SELECT * FROM users WHERE id = 42")
        self.assertEqual(r["plan"]["access_path"], "index:btree")
        self.assertEqual(r["rows"][0]["age"], 32)
        db2.close()
        # tearDown closes self.db again; harmless
        self.db = db2.__class__(self.dir)  # fresh handle so tearDown close works


if __name__ == "__main__":
    unittest.main()
