import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from dbms.storage.engine import StorageEngine


class TestStorageEngine(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_row_layout_persists_across_restart(self):
        e = StorageEngine(self.dir, buffer_capacity=4)
        e.create_table("t", [("id", "int"), ("name", "str")])
        rids = [e.insert("t", {"id": i, "name": f"n{i}"}) for i in range(500)]
        e.close()
        e2 = StorageEngine(self.dir, buffer_capacity=4)
        self.assertEqual(e2.count("t"), 500)
        for i in (0, 1, 250, 499):
            self.assertEqual(e2.fetch_by_rid("t", rids[i]), {"id": i, "name": f"n{i}"})
        e2.close()

    def test_columnar_layout_persists_and_projects(self):
        e = StorageEngine(self.dir)
        e.create_table("c", [("id", "int"), ("a", "float"), ("s", "str")],
                       layout="columnar")
        for i in range(400):
            e.insert("c", {"id": i, "a": i * 0.5, "s": f"x{i}"})
        e.close()
        e2 = StorageEngine(self.dir)
        self.assertEqual(e2.count("c"), 400)
        ids = [r["id"] for r in e2.scan("c", columns=["id"])]
        self.assertEqual(ids, list(range(400)))
        self.assertEqual(e2.fetch_by_rid("c", 123)["s"], "x123")
        e2.close()

    def test_columnar_projection_reads_fewer_pages(self):
        misses = {}
        for layout in ("row", "columnar"):
            d = tempfile.mkdtemp()
            try:
                e = StorageEngine(d, buffer_capacity=64)
                e.create_table("t", [(f"c{i}", "int") for i in range(8)], layout=layout)
                for i in range(1000):
                    e.insert("t", {f"c{j}": i * j for j in range(8)})
                e.close()
                # fresh engine: cold cache, so scan cost shows in page reads
                e2 = StorageEngine(d, buffer_capacity=64)
                list(e2.scan("t", columns=["c0", "c1"]))
                misses[layout] = e2.pool.misses
                e2.close()
            finally:
                shutil.rmtree(d, ignore_errors=True)
        self.assertLess(misses["columnar"], misses["row"])

    def test_data_survives_restart_row_and_columnar(self):
        e = StorageEngine(self.dir)
        e.create_table("r", [("k", "int")], layout="row")
        e.create_table("c", [("k", "int")], layout="columnar")
        for i in range(100):
            e.insert("r", {"k": i})
            e.insert("c", {"k": i * 2})
        e.close()
        e2 = StorageEngine(self.dir)
        self.assertEqual(sum(r["k"] for r in e2.scan("r")), 4950)
        self.assertEqual(sum(r["k"] for r in e2.scan("c")), 9900)
        e2.close()


if __name__ == "__main__":
    unittest.main()
