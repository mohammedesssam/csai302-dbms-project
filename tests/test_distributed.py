"""Tests for the Milestone 5 distributed layer: sharding, replication, Raft,
two-phase commit and exact top-k vector search."""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from dbms.dist import (Cluster, Coordinator, Node, NotLeader, Participant,
                       Shard, ShardedStore, VectorTable)


class TestVectorSearch(unittest.TestCase):
    def test_cosine_ranks_the_closest_first(self):
        table = VectorTable(3, "cosine")
        table.add("a", [1, 0, 0])
        table.add("b", [0.9, 0.1, 0])
        table.add("c", [0, 1, 0])
        results = table.search([1, 0, 0], k=2)
        self.assertEqual([key for key, _ in results], ["a", "b"])
        self.assertAlmostEqual(results[0][1], 1.0, places=6)

    def test_euclidean_ranks_the_nearest_first(self):
        table = VectorTable(2, "euclidean")
        table.add("near", [0, 0])
        table.add("far", [10, 10])
        results = table.search([1, 1], k=2)
        self.assertEqual([key for key, _ in results], ["near", "far"])
        self.assertAlmostEqual(results[0][1], 2 ** 0.5, places=6)

    def test_more_results_than_rows_is_allowed(self):
        table = VectorTable(2)
        table.add("only", [1, 1])
        self.assertEqual(len(table.search([1, 1], k=5)), 1)

    def test_dimension_mismatch_is_rejected(self):
        table = VectorTable(3)
        with self.assertRaises(ValueError):
            table.add("bad", [1, 2])
        with self.assertRaises(ValueError):
            table.search([1, 2], k=1)

    def test_remove(self):
        table = VectorTable(2)
        table.add("a", [1, 1])
        table.remove("a")
        self.assertEqual(len(table), 0)


class TestSharding(unittest.TestCase):
    def setUp(self):
        self.store = ShardedStore([Shard("s1"), Shard("s2"), Shard("s3")], replicas=2)

    def test_keys_spread_over_the_shards(self):
        for i in range(300):
            self.store.put(f"key-{i}", i)
        distribution = self.store.distribution()
        self.assertEqual(sum(distribution.values()), 600)   # 300 keys, 2 replicas
        self.assertTrue(all(count > 0 for count in distribution.values()))

    def test_read_survives_a_failed_primary(self):
        for i in range(50):
            self.store.put(f"key-{i}", i)
        key = "key-7"
        primary = self.store.replicas_for(key)[0]
        self.store.fail(primary)
        self.assertEqual(self.store.get(key), 7)

    def test_write_survives_a_failed_shard(self):
        self.store.fail("s2")
        written = self.store.put("key-1", "value")
        self.assertTrue(written)
        self.assertEqual(self.store.get("key-1"), "value")

    def test_repair_fills_the_missed_replica(self):
        for i in range(20):
            self.store.put(f"key-{i}", i)
        key = next(f"key-{i}" for i in range(200) if "s3" in self.store.replicas_for(f"key-{i}"))
        self.store.fail("s3")
        self.store.put(key, "written-while-down")
        self.store.restore("s3")
        self.assertGreaterEqual(self.store.repair(), 1)
        self.assertEqual(self.store.shards["s3"].get(key), "written-while-down")

    def test_every_replica_down_raises(self):
        for name in ("s1", "s2", "s3"):
            self.store.fail(name)
        with self.assertRaises(RuntimeError):
            self.store.put("key", 1)


class TestRaft(unittest.TestCase):
    def cluster(self, size=3):
        nodes = [Node(f"n{i}", None, [], election_timeout=5 + i, heartbeat=2, seed=i)
                 for i in range(size)]
        cluster = Cluster(nodes)
        for node in nodes:
            node.cluster = cluster
            node.peers = [other.node_id for other in nodes if other is not node]
        return cluster, nodes

    def test_a_single_leader_is_elected(self):
        cluster, nodes = self.cluster()
        for _ in range(40):
            cluster.tick()
            if cluster.leader() is not None:
                break
        leader = cluster.leader()
        self.assertIsNotNone(leader)
        self.assertEqual([n.state for n in nodes].count("leader"), 1)

    def test_a_write_replicates_and_applies(self):
        cluster, nodes = self.cluster()
        for _ in range(40):
            cluster.tick()
            if cluster.leader() is not None:
                break
        leader = cluster.leader()
        leader.append(("x", 42))
        for _ in range(10):
            cluster.tick()
        applied = [node.store.get("x") for node in nodes]
        self.assertGreaterEqual(applied.count(42), 2)

    def test_a_partitioned_leader_cannot_commit(self):
        cluster, nodes = self.cluster()
        for _ in range(40):
            cluster.tick()
            if cluster.leader() is not None:
                break
        leader = cluster.leader()
        for peer in leader.peers:
            cluster.block(leader.node_id, peer)
        leader.append(("y", 1))
        for _ in range(20):
            cluster.tick()
        self.assertEqual(leader.store.get("y"), None)

    def test_followers_reject_client_writes(self):
        cluster, nodes = self.cluster()
        follower = nodes[0]
        with self.assertRaises(NotLeader):
            follower.append(("z", 1))

    def test_the_cluster_recovers_after_a_partition_heals(self):
        cluster, nodes = self.cluster()
        for _ in range(40):
            cluster.tick()
            if cluster.leader() is not None:
                break
        old = cluster.leader()
        for peer in old.peers:
            cluster.block(old.node_id, peer)
        for _ in range(30):
            cluster.tick()
        survivors = [n for n in nodes if n.node_id != old.node_id]
        self.assertTrue(any(n.state == "leader" for n in survivors))
        self.assertGreater(max(n.current_term for n in survivors), old.current_term)
        for peer in old.peers:
            cluster.unblock(old.node_id, peer)
        for _ in range(30):
            cluster.tick()
        self.assertEqual(len([n for n in nodes if n.state == "leader"]), 1)


class TestTwoPhaseCommit(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.stores = [{"a": 1}, {"b": 2}]
        self.participants = [Participant("p1", self.stores[0]),
                             Participant("p2", self.stores[1])]
        self.coordinator = Coordinator(self.dir, self.participants)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_all_participants_commit_together(self):
        decision = self.coordinator.run("tx1", {"p1": [("x", 10)], "p2": [("y", 20)]})
        self.assertEqual(decision, "commit")
        self.assertEqual(self.stores[0]["x"], 10)
        self.assertEqual(self.stores[1]["y"], 20)

    def test_one_no_vote_aborts_everywhere(self):
        self.participants[1].fail_prepare = True
        decision = self.coordinator.run("tx2", {"p1": [("x", 99)], "p2": [("y", 99)]})
        self.assertEqual(decision, "abort")
        self.assertNotIn("x", self.stores[0])
        self.assertNotIn("y", self.stores[1])

    def test_a_recorded_decision_is_replayed_after_a_restart(self):
        self.coordinator.run("tx3", {"p1": [("x", 5)], "p2": [("y", 6)]})
        fresh_store = {"a": 1}
        fresh = Participant("p1", fresh_store)
        restarted = Coordinator(self.dir, [fresh])
        self.assertGreaterEqual(restarted.recover(), 1)
        self.assertEqual(fresh_store["x"], 5)


if __name__ == "__main__":
    unittest.main()
