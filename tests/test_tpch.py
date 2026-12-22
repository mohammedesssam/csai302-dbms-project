"""TPC-H subset correctness at a small scale (Q1, Q3, Q6).

The engine result is compared with the plain-Python reference in
benchmarks/tpch.py, which reads the same generated rows without going through
the query engine. The benchmark at scale 0.01 lives in
benchmarks/bench_queries.py.
"""
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(HERE, "..", "benchmarks"))

import tpch
from dbms.query import Database

SCALE = 0.0005


class TestTpchSubset(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        cls.data = tpch.generate(scale=SCALE)
        cls.db = Database(cls.dir)
        tpch.load(cls.db, cls.data)

    @classmethod
    def tearDownClass(cls):
        cls.db.close()
        shutil.rmtree(cls.dir, ignore_errors=True)

    def test_q1_matches_reference(self):
        rows = self.db.execute(tpch.QUERIES["Q1"])["rows"]
        expected = tpch.reference_q1(self.data)
        self.assertEqual(len(rows), len(expected))
        for row, want in zip(rows, expected):
            self.assertEqual(row["l_returnflag"], want[0])
            self.assertEqual(row["l_linestatus"], want[1])
            self.assertAlmostEqual(row["sum_qty"], want[2], places=4)
            self.assertAlmostEqual(row["sum_base_price"], want[3], places=2)
            self.assertAlmostEqual(row["sum_disc_price"], want[4], places=2)
            self.assertAlmostEqual(row["sum_charge"], want[5], places=2)
            self.assertAlmostEqual(row["avg_qty"], want[6], places=5)
            self.assertAlmostEqual(row["avg_price"], want[7], places=5)
            self.assertAlmostEqual(row["avg_disc"], want[8], places=5)
            self.assertEqual(row["count_order"], want[9])

    def test_q3_matches_reference(self):
        rows = self.db.execute(tpch.QUERIES["Q3"])["rows"]
        expected = tpch.reference_q3(self.data)
        self.assertEqual(len(rows), len(expected))
        for row, want in zip(rows, expected):
            self.assertEqual(row["l_orderkey"], want[0])
            self.assertEqual(row["o_orderdate"], want[1])
            self.assertEqual(row["o_shippriority"], want[2])
            self.assertAlmostEqual(row["revenue"], want[3], places=2)

    def test_q6_matches_reference(self):
        rows = self.db.execute(tpch.QUERIES["Q6"])["rows"]
        self.assertAlmostEqual(rows[0]["revenue"], tpch.reference_q6(self.data), places=2)

    def test_every_query_reports_its_plan(self):
        for name in ("Q1", "Q3", "Q6"):
            result = self.db.execute(tpch.QUERIES[name])
            self.assertTrue(result["plan"]["plan_text"])
            self.assertGreater(result["plan"]["est_rows"], 0)
            self.assertGreater(result["plan"]["est_cost"], 0)

    def test_generator_is_deterministic(self):
        again = tpch.generate(scale=SCALE)
        self.assertEqual(again["lineitem"][0], self.data["lineitem"][0])
        self.assertEqual(len(again["orders"]), len(self.data["orders"]))


if __name__ == "__main__":
    unittest.main()
