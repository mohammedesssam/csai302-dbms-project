"""Tests for the Milestone 3 query engine: parser, vectorized execution,
joins, optimizer, plan visualization and the ORM layer."""
import os
import random
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from dbms.query import Database
from dbms.sql import operators
from dbms.sql.batch import Batch
from dbms.sql.expr import evaluate, test as eval_predicate
from dbms.sql.parser import parse, parse_insert


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def orders_db(self, rows=300):
        db = Database(self.dir)
        db.execute("CREATE TABLE orders (id INT, customer INT, amount FLOAT, region TEXT)")
        rnd = random.Random(7)
        for i in range(rows):
            db.execute("INSERT INTO orders VALUES (?, ?, ?, ?)",
                       [i, rnd.randint(1, 40), round(rnd.uniform(10, 1000), 2),
                        rnd.choice(["north", "south", "east", "west"])])
        return db


class TestParser(Base):
    def test_select_shape(self):
        statement = parse("SELECT id, sum(amount) AS total FROM orders "
                          "WHERE amount > 10 AND region = 'north' "
                          "GROUP BY id ORDER BY total DESC LIMIT 5")
        self.assertEqual(statement.table, "orders")
        self.assertEqual(len(statement.items), 2)
        self.assertEqual(statement.items[1].name, "total")
        self.assertEqual(len(statement.where), 2)
        self.assertEqual(len(statement.group_by), 1)
        self.assertEqual(statement.order_by[0].desc, True)
        self.assertEqual(statement.limit, 5)

    def test_join_shape(self):
        statement = parse("SELECT * FROM orders o JOIN customer c ON o.customer = c.id")
        self.assertEqual(statement.alias, "o")
        self.assertEqual(len(statement.joins), 1)
        self.assertEqual(statement.joins[0].alias, "c")

    def test_placeholders_are_bound_not_interpolated(self):
        statement = parse("SELECT * FROM orders WHERE region = ?", ["north' OR '1'='1"])
        self.assertEqual(statement.where[0].right.value, "north' OR '1'='1")

    def test_named_placeholders(self):
        statement = parse("SELECT * FROM orders WHERE id = :key", {"key": 12})
        self.assertEqual(statement.where[0].right.value, 12)

    def test_missing_parameter_is_an_error(self):
        with self.assertRaises(ValueError):
            parse("SELECT * FROM orders WHERE id = :key", {})

    def test_insert_parses_values(self):
        statement = parse_insert("INSERT INTO t (a, b) VALUES (1, 'x'), (2, 'y')")
        self.assertEqual(statement.columns, ["a", "b"])
        self.assertEqual(len(statement.rows), 2)

    def test_bad_syntax_is_rejected(self):
        for sql in ("SELECT FROM t", "SELECT * t", "SELECT * FROM t WHERE"):
            with self.assertRaises(ValueError, msg=sql):
                parse(sql)


class TestVectorizedExecution(Base):
    def test_batch_filter_matches_row_reference(self):
        db = self.orders_db()
        rows = db.execute("SELECT * FROM orders WHERE amount > 500")["rows"]
        expected = [r for r in db.execute("SELECT * FROM orders")["rows"] if r["amount"] > 500]
        self.assertEqual(sorted(r["id"] for r in rows), sorted(r["id"] for r in expected))

    def test_projection_with_arithmetic(self):
        db = self.orders_db()
        rows = db.execute("SELECT id, amount * 2 AS doubled FROM orders WHERE id < 5")["rows"]
        amounts = {row["id"]: row["amount"] for row in db.execute("SELECT id, amount FROM orders")["rows"]}
        for row in rows:
            self.assertAlmostEqual(row["doubled"], 2 * amounts[row["id"]])

    def test_aggregates_match_reference(self):
        db = self.orders_db()
        rows = db.execute("SELECT region, count(*) AS n, sum(amount) AS total, "
                          "avg(amount) AS mean FROM orders GROUP BY region")["rows"]
        raw = db.execute("SELECT region, amount FROM orders")["rows"]
        for row in rows:
            group = [r["amount"] for r in raw if r["region"] == row["region"]]
            self.assertEqual(row["n"], len(group))
            self.assertAlmostEqual(row["total"], sum(group), places=4)
            self.assertAlmostEqual(row["mean"], sum(group) / len(group), places=4)

    def test_batch_take_and_slice(self):
        batch = Batch({"a": [1, 2, 3, 4]}, 4)
        kept = batch.take([True, False, True, False])
        self.assertEqual(kept.columns["a"], [1, 3])
        self.assertEqual(batch.slice(1, 3).columns["a"], [2, 3])


class TestJoins(Base):
    def setUp(self):
        super().setUp()
        self.db = Database(self.dir)
        self.db.execute("CREATE TABLE customer (c_custkey INT, c_segment TEXT)")
        self.db.execute("CREATE TABLE orders (o_orderkey INT, o_custkey INT, o_total FLOAT)")
        rnd = random.Random(3)
        for key in range(1, 41):
            self.db.execute("INSERT INTO customer VALUES (?, ?)",
                            [key, rnd.choice(["BUILDING", "HOME"])])
        for key in range(1, 121):
            self.db.execute("INSERT INTO orders VALUES (?, ?, ?)",
                            [key, rnd.randint(1, 40), round(rnd.uniform(10, 100), 2)])
        self.sql = ("SELECT o_orderkey, c_segment FROM customer "
                    "JOIN orders ON c_custkey = o_custkey WHERE c_segment = 'BUILDING'")

    def test_every_join_algorithm_returns_the_same_rows(self):
        results = {}
        for algorithm in ("hash_join", "nested_loop_join", "sort_merge_join"):
            rows = self.db._select(self.sql, join_algorithm=algorithm)["rows"]
            results[algorithm] = sorted((r["o_orderkey"], r["c_segment"]) for r in rows)
        self.assertEqual(results["hash_join"], results["nested_loop_join"])
        self.assertEqual(results["hash_join"], results["sort_merge_join"])
        self.assertTrue(results["hash_join"])

    def test_duplicate_join_keys_are_not_lost(self):
        self.db.execute("INSERT INTO customer VALUES (99, 'HOME')")
        self.db.execute("INSERT INTO orders VALUES (900, 99, 5.0)")
        self.db.execute("INSERT INTO orders VALUES (901, 99, 6.0)")
        rows = self.db._select("SELECT o_orderkey FROM customer JOIN orders "
                               "ON c_custkey = o_custkey WHERE c_custkey = 99")["rows"]
        self.assertEqual(sorted(r["o_orderkey"] for r in rows), [900, 901])

    def test_join_of_empty_table_is_empty(self):
        self.db.execute("CREATE TABLE empty (e_key INT)")
        rows = self.db._select("SELECT o_orderkey FROM empty JOIN orders "
                               "ON e_key = o_custkey")["rows"]
        self.assertEqual(rows, [])


class TestOptimizer(Base):
    def test_selective_predicate_uses_the_index(self):
        db = self.orders_db(rows=400)
        db.execute("CREATE INDEX ON orders (id) USING btree")
        plan = db.explain("SELECT * FROM orders WHERE id = 17")
        self.assertIn("index_scan", plan)
        db.close()

    def test_wide_range_prefers_a_scan(self):
        db = self.orders_db(rows=400)
        db.execute("CREATE INDEX ON orders (id) USING btree")
        plan = db.explain("SELECT * FROM orders WHERE id BETWEEN 1 AND 400")
        self.assertIn("seq_scan", plan)
        db.close()

    def test_join_algorithm_choice_follows_the_cost_model(self):
        db = self.orders_db(rows=200)
        db.execute("CREATE TABLE tiny (s_key INT)")
        db.execute("INSERT INTO tiny VALUES (1)")
        plan = db.plan("SELECT * FROM tiny JOIN orders ON s_key = customer")
        self.assertEqual(plan.children[0].kind, "nested_loop_join")
        plan = db.plan("SELECT * FROM orders JOIN orders ON id = customer")
        self.assertIn(plan.children[0].kind, ("hash_join", "sort_merge_join"))
        db.close()

    def test_estimate_is_recorded_and_close_to_reality(self):
        db = self.orders_db(rows=400)
        result = db.execute("SELECT * FROM orders WHERE region = 'north'")
        actual = len(result["rows"])
        estimate = result["plan"]["est_rows"]
        self.assertGreater(estimate, 0)
        self.assertLess(abs(estimate - actual) / actual, 0.5)
        db.close()

    def test_plan_visualization_lists_every_operator(self):
        db = self.orders_db(rows=100)
        plan = db.explain("SELECT region, count(*) AS n FROM orders GROUP BY region "
                          "ORDER BY n DESC")
        for operator in ("aggregate", "seq_scan", "sort"):
            self.assertIn(operator, plan)
        db.close()


class TestOrmAndSecurity(Base):
    def test_orm_insert_and_query(self):
        db = Database(self.dir)
        db.execute("CREATE TABLE item (id INT, name TEXT, price FLOAT)")
        items = db.table("item")
        items.insert(id=1, name="pen", price=2.5)
        items.insert(id=2, name="book", price=9.0)
        self.assertEqual(items.count(), 2)
        self.assertEqual(items.where(price__gte=5).first().name, "book")
        self.assertEqual([row.id for row in items.order_by("price", desc=True).limit(1).all()], [2])
        db.close()

    def test_orm_join(self):
        db = self.orders_db(rows=50)
        db.execute("CREATE TABLE customer (id INT, segment TEXT)")
        db.execute("INSERT INTO customer VALUES (1, 'gold')")
        rows = (db.table("orders").join("customer", on="orders.customer = customer.id")
                .select("orders.id", "customer.segment").where(customer=1).all())
        self.assertTrue(rows)
        self.assertEqual(rows[0].segment, "gold")
        db.close()

    def test_parameterized_query_cannot_inject(self):
        db = self.orders_db(rows=20)
        attack = "north' OR '1'='1"
        rows = db.execute("SELECT * FROM orders WHERE region = ?", [attack])["rows"]
        self.assertEqual(rows, [])
        rows = db.execute("SELECT * FROM orders WHERE region = ?", ["north"])["rows"]
        self.assertTrue(rows)
        db.close()

    def test_insert_parameter_is_bound(self):
        db = self.orders_db(rows=1)
        db.execute("INSERT INTO orders VALUES (?, ?, ?, ?)", [999, 1, 1.0, "x'); DROP TABLE orders; --"])
        rows = db.execute("SELECT region FROM orders WHERE id = 999")["rows"]
        self.assertEqual(rows[0]["region"], "x'); DROP TABLE orders; --")
        self.assertEqual(db.table("orders").count(), 2)
        db.close()


if __name__ == "__main__":
    unittest.main()
