"""Tests for the Milestone 4 transaction layer: MVCC, isolation levels,
locking, deadlock detection, WAL recovery and concurrency."""
import os
import shutil
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from dbms.tx import (Database, Deadlock, READ_COMMITTED, READ_UNCOMMITTED,
                     REPEATABLE_READ, SERIALIZABLE)

SCHEMA = [("id", "int"), ("name", "str"), ("balance", "int")]


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.db = Database(self.dir)
        self.db.create_table("accounts", SCHEMA)

    def tearDown(self):
        self.db.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def seed(self, rows=2):
        tx = self.db.begin()
        rids = [self.db.insert(tx, "accounts",
                               {"id": i, "name": f"acct{i}", "balance": 100})
                for i in range(1, rows + 1)]
        self.db.commit(tx)
        return rids


class TestDurability(Base):
    def test_commit_is_durable_after_reopen(self):
        tx = self.db.begin()
        self.db.insert(tx, "accounts", {"id": 1, "name": "a", "balance": 50})
        self.db.commit(tx)
        self.db.close()
        self.db = Database(self.dir)
        tx = self.db.begin()
        self.assertEqual([row["balance"] for _, row in self.db.scan(tx, "accounts")], [50])
        self.db.commit(tx)

    def test_abort_leaves_nothing(self):
        tx = self.db.begin()
        self.db.insert(tx, "accounts", {"id": 2, "name": "b", "balance": 10})
        self.db.abort(tx)
        tx = self.db.begin()
        self.assertEqual(self.db.scan(tx, "accounts"), [])
        self.db.commit(tx)

    def test_crash_before_commit_is_not_applied(self):
        tx = self.db.begin()
        self.db.insert(tx, "accounts", {"id": 3, "name": "c", "balance": 70})
        self.db.close()                      # crash: never committed
        self.db = Database(self.dir)
        tx = self.db.begin()
        self.assertEqual(self.db.scan(tx, "accounts"), [])
        self.db.commit(tx)

    def test_checkpoint_keeps_committed_state(self):
        rids = self.seed()
        self.db.checkpoint()
        self.db.close()
        self.db = Database(self.dir)
        tx = self.db.begin()
        self.assertEqual(len(self.db.scan(tx, "accounts")), 2)
        self.db.commit(tx)
        self.assertTrue(os.path.exists(os.path.join(self.dir, "snapshot.pkl")))

    def test_torn_wal_tail_is_ignored(self):
        rids = self.seed()
        self.db.close()
        path = os.path.join(self.dir, "wal.log")
        with open(path, "ab") as f:
            f.write(b"\x40\x00\x00\x00broken")
        self.db = Database(self.dir)
        tx = self.db.begin()
        self.assertEqual(len(self.db.scan(tx, "accounts")), 2)
        self.db.commit(tx)


class TestIsolation(Base):
    def test_read_committed_hides_uncommitted_writes(self):
        rid = self.seed(1)[0]
        writer = self.db.begin()
        self.db.update(writer, "accounts", rid, {"balance": 500})
        reader = self.db.begin(READ_COMMITTED)
        self.assertEqual(self.db.get(reader, "accounts", rid)["balance"], 100)
        self.db.commit(reader)
        self.db.commit(writer)
        reader = self.db.begin(READ_COMMITTED)
        self.assertEqual(self.db.get(reader, "accounts", rid)["balance"], 500)
        self.db.commit(reader)

    def test_read_uncommitted_sees_dirty_writes(self):
        rid = self.seed(1)[0]
        writer = self.db.begin()
        self.db.update(writer, "accounts", rid, {"balance": 777})
        reader = self.db.begin(READ_UNCOMMITTED)
        self.assertEqual(self.db.get(reader, "accounts", rid)["balance"], 777)
        self.db.commit(reader)
        self.db.abort(writer)

    def test_repeatable_read_keeps_the_snapshot(self):
        rid = self.seed(1)[0]
        reader = self.db.begin(REPEATABLE_READ)
        self.assertEqual(self.db.get(reader, "accounts", rid)["balance"], 100)
        writer = self.db.begin()
        self.db.update(writer, "accounts", rid, {"balance": 900})
        self.db.commit(writer)
        self.assertEqual(self.db.get(reader, "accounts", rid)["balance"], 100)
        self.db.commit(reader)
        fresh = self.db.begin(REPEATABLE_READ)
        self.assertEqual(self.db.get(fresh, "accounts", rid)["balance"], 900)
        self.db.commit(fresh)

    def test_serializable_blocks_a_writer_until_commit(self):
        rid = self.seed(1)[0]
        first = self.db.begin(SERIALIZABLE)
        self.db.get(first, "accounts", rid, for_update=True)
        done = {}

        def writer():
            second = self.db.begin(SERIALIZABLE)
            self.db.update(second, "accounts", rid, {"balance": 300})
            done["value"] = self.db.get(second, "accounts", rid)["balance"]
            self.db.commit(second)

        thread = threading.Thread(target=writer)
        thread.start()
        thread.join(0.2)
        self.assertNotIn("value", done)       # still waiting on the lock
        self.db.commit(first)
        thread.join(5)
        self.assertEqual(done["value"], 300)

    def test_delete_is_invisible_to_other_transactions_until_commit(self):
        rid = self.seed(1)[0]
        deleter = self.db.begin()
        self.db.delete(deleter, "accounts", rid)
        reader = self.db.begin(READ_COMMITTED)
        self.assertIsNotNone(self.db.get(reader, "accounts", rid))
        self.db.commit(reader)
        self.db.commit(deleter)
        reader = self.db.begin(READ_COMMITTED)
        self.assertIsNone(self.db.get(reader, "accounts", rid))
        self.db.commit(reader)


class TestLocking(Base):
    def test_deadlock_is_detected_and_one_transaction_aborts(self):
        rid1, rid2 = self.seed(2)
        barrier = threading.Barrier(2)
        outcome = {}

        def worker(name, first, second):
            tx = self.db.begin(SERIALIZABLE)
            try:
                self.db.get(tx, "accounts", first, for_update=True)
                barrier.wait(5)
                self.db.get(tx, "accounts", second, for_update=True)
                outcome[name] = "committed"
                self.db.commit(tx)
            except Deadlock:
                outcome[name] = "aborted"

        a = threading.Thread(target=worker, args=("a", rid1, rid2))
        b = threading.Thread(target=worker, args=("b", rid2, rid1))
        a.start()
        b.start()
        a.join(10)
        b.join(10)
        self.assertEqual(sorted(outcome.values()), ["aborted", "committed"])

    def test_locks_are_released_after_commit(self):
        rid = self.seed(1)[0]
        tx = self.db.begin()
        self.db.get(tx, "accounts", rid, for_update=True)
        self.assertEqual(self.db.locks.holders("accounts", rid), {tx.txid})
        self.db.commit(tx)
        self.assertEqual(self.db.locks.holders("accounts", rid), set())


class TestConcurrency(Base):
    def test_concurrent_increments_keep_the_total(self):
        rid = self.seed(1)[0]
        threads = 4
        per_thread = 25

        def worker():
            for _ in range(per_thread):
                tx = self.db.begin(READ_COMMITTED)
                row = self.db.get(tx, "accounts", rid, for_update=True)
                self.db.update(tx, "accounts", rid, {"balance": row["balance"] + 1})
                self.db.commit(tx)

        pool = [threading.Thread(target=worker) for _ in range(threads)]
        for thread in pool:
            thread.start()
        for thread in pool:
            thread.join(30)
        tx = self.db.begin()
        self.assertEqual(self.db.get(tx, "accounts", rid)["balance"],
                         100 + threads * per_thread)
        self.db.commit(tx)

    def test_recovery_reports_its_work(self):
        rids = self.seed(1)
        self.db.close()
        self.db = Database(self.dir)
        stats = self.db.recover()
        self.assertGreaterEqual(stats["records"], 3)
        self.assertGreaterEqual(stats["redone"], 1)


if __name__ == "__main__":
    unittest.main()
