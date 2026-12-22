"""Distributed layer benchmark (CSAI302 Milestone 5).

Writes benchmarks/results/distributed.json with four measurements:

1. exact top-k vector search latency against the number of stored vectors;
2. sharded write/read latency with and without a failed shard, and the cost of
   repairing the missed replica;
3. Raft: ticks until a leader is elected, and how many client writes replicate
   and apply per second;
4. two-phase commit: commits per second across two participants, and how many
   abort when one participant votes no.

One warm-up pass and five measured passes per measurement (harness.py).
"""
import json
import os
import random
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))

import harness
from dbms.dist import (Cluster, Coordinator, Node, Participant, Shard,
                       ShardedStore, VectorTable)

VECTOR_SIZES = (1000, 5000, 20000)
DIMENSION = 32


def vector_case(size):
    rnd = random.Random(11)
    table = VectorTable(DIMENSION, "cosine")
    for i in range(size):
        table.add(f"row-{i}", [rnd.random() for _ in range(DIMENSION)])
    query = [rnd.random() for _ in range(DIMENSION)]
    result = table.search(query, k=10)
    return {"ms": None, "rows": size, "top": result[0][0]}


def vector_round(size):
    rnd = random.Random(11)
    table = VectorTable(DIMENSION, "cosine")
    for i in range(size):
        table.add(f"row-{i}", [rnd.random() for _ in range(DIMENSION)])
    query = [rnd.random() for _ in range(DIMENSION)]
    import time
    started = time.perf_counter()
    hits = table.search(query, k=10)
    return {"ms": round((time.perf_counter() - started) * 1000, 3), "hits": len(hits)}


def shard_round(failed=False):
    import time
    store = ShardedStore([Shard(f"s{i}") for i in range(4)], replicas=2)
    if failed:
        store.fail("s2")
    started = time.perf_counter()
    for i in range(1000):
        store.put(f"key-{i}", i)
    for i in range(1000):
        store.get(f"key-{i}")
    elapsed = (time.perf_counter() - started) * 1000
    return {"ms": round(elapsed, 2)}


def shard_repair_round():
    import time
    store = ShardedStore([Shard(f"s{i}") for i in range(4)], replicas=2)
    for i in range(1000):
        store.put(f"key-{i}", i)
    store.fail("s1")
    for i in range(1000, 1500):
        store.put(f"key-{i}", i)
    store.restore("s1")
    started = time.perf_counter()
    repaired = store.repair()
    return {"ms": round((time.perf_counter() - started) * 1000, 2), "repaired": repaired}


def raft_cluster(size=3):
    nodes = [Node(f"n{i}", None, [], election_timeout=5 + i, heartbeat=2, seed=i)
             for i in range(size)]
    cluster = Cluster(nodes)
    for node in nodes:
        node.cluster = cluster
        node.peers = [other.node_id for other in nodes if other is not node]
    return cluster, nodes


def raft_round(writes=50):
    import time
    cluster, nodes = raft_cluster()
    ticks = 0
    while cluster.leader() is None and ticks < 100:
        cluster.tick()
        ticks += 1
    leader = cluster.leader()
    started = time.perf_counter()
    for i in range(writes):
        leader.append((f"k{i}", i))
        cluster.tick()
    elapsed = time.perf_counter() - started
    applied = sum(1 for node in nodes if len(node.store) >= writes - 1)
    return {"ms": round(elapsed * 1000, 2), "ticks_to_leader": ticks,
            "per_second": round(writes / elapsed, 1), "nodes_caught_up": applied}


def twopc_round(transactions=200, fail=False):
    import time
    directory = tempfile.mkdtemp()
    stores = [{}, {}]
    participants = [Participant("p1", stores[0]), Participant("p2", stores[1])]
    if fail:
        participants[1].fail_prepare = True
    coordinator = Coordinator(directory, participants)
    started = time.perf_counter()
    decisions = [coordinator.run(f"tx{i}", {"p1": [(f"a{i}", i)], "p2": [(f"b{i}", i)]})
                 for i in range(transactions)]
    elapsed = time.perf_counter() - started
    shutil.rmtree(directory, ignore_errors=True)
    return {"ms": round(elapsed * 1000, 2), "per_second": round(transactions / elapsed, 1),
            "commits": decisions.count("commit"), "aborts": decisions.count("abort")}


def main():
    os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
    vectors = {}
    for size in VECTOR_SIZES:
        vectors[str(size)] = harness.repeat(lambda size=size: vector_round(size))

    shards = {
        "healthy": harness.repeat(lambda: shard_round(False)),
        "one_shard_down": harness.repeat(lambda: shard_round(True)),
        "repair": harness.repeat(shard_repair_round),
    }
    raft = harness.repeat(raft_round)
    twopc = {
        "commit": harness.repeat(lambda: twopc_round(200, False)),
        "one_voter_no": harness.repeat(lambda: twopc_round(200, True)),
    }

    output = {"machine": harness.machine_info(), "vectors": vectors, "shards": shards,
              "raft": raft, "twopc": twopc}
    path = os.path.join(HERE, "results", "distributed.json")
    with open(path, "w") as f:
        json.dump(output, f, indent=2)

    for size, metrics in vectors.items():
        print(f"exact top-10 over {size} vectors: {harness.fmt(metrics['ms'], ' ms')}")
    print("sharded 1000 writes + 1000 reads, healthy:",
          harness.fmt(shards["healthy"]["ms"], " ms"))
    print("sharded, one shard down:", harness.fmt(shards["one_shard_down"]["ms"], " ms"))
    print("replica repair:", harness.fmt(shards["repair"]["ms"], " ms"),
          "keys", shards["repair"]["repaired"]["mean"])
    print("raft:", harness.fmt(raft["per_second"], " writes/s"),
          "leader after", raft["ticks_to_leader"]["mean"], "ticks")
    print("2pc commit:", harness.fmt(twopc["commit"]["per_second"], " tx/s"),
          "| one voter no:", twopc["one_voter_no"]["aborts"]["mean"], "aborts")
    print("written:", os.path.relpath(path, os.path.join(HERE, "..")))


if __name__ == "__main__":
    main()
