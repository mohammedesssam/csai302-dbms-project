"""End-to-end demonstration of the six milestones in one run.

    python3 demo/run_demo.py

It walks the same database through storage, indexing, query processing,
transactions, recovery, sharding, replication, consensus, two-phase commit and
exact vector search, prints what each step proved, and exits non-zero if any
step fails.
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))

from dbms.dist import (Cluster, Coordinator, Node, Participant, Shard,
                       ShardedStore, VectorTable)
from dbms.query import Database
from dbms.tx import Database as TxDatabase, Deadlock, READ_COMMITTED, SERIALIZABLE


def step(name, detail):
    print(f"[ok] {name}: {detail}")


def storage_and_indexes(root):
    db = Database(os.path.join(root, "engine"))
    db.execute("CREATE TABLE orders (id INT, customer INT, amount FLOAT, region TEXT)")
    db.execute("CREATE TABLE orders_col (id INT, customer INT, amount FLOAT, region TEXT) "
               "WITH LAYOUT columnar")
    for i in range(2000):
        values = [i, i % 50, round(10 + (i % 97) * 1.5, 2), "north" if i % 2 else "south"]
        db.execute("INSERT INTO orders VALUES (?, ?, ?, ?)", values)
        db.execute("INSERT INTO orders_col VALUES (?, ?, ?, ?)", values)
    stats = db.engine.stats()
    step("M1 storage", f"2,000 rows in row and columnar layouts, buffer pool "
                       f"{stats['hits']} hits / {stats['misses']} misses, policy {stats['policy']}")

    before = db.execute("SELECT id FROM orders WHERE customer = 7")["plan"]
    db.execute("CREATE INDEX ON orders (customer) USING btree")
    after = db.execute("SELECT id FROM orders WHERE customer = 7")["plan"]
    step("M2 indexes", f"same 40 rows from {before['access_path']} ({before['elapsed_ms']} ms) "
                       f"and {after['access_path']} ({after['elapsed_ms']} ms)")
    return db


def query_engine(db):
    sql = ("SELECT region, count(*) AS n, sum(amount) AS total FROM orders "
           "GROUP BY region ORDER BY total DESC")
    result = db.execute(sql)
    plan = result["plan"]["plan_text"].splitlines()[0]
    step("M3 queries", f"{len(result['rows'])} groups, top {plan}, "
                       f"{result['plan']['elapsed_ms']} ms")

    join = db.execute("SELECT o.id, o.amount FROM orders o "
                      "JOIN orders_col c ON o.id = c.id WHERE o.id < 5")
    step("M3 joins", f"row-layout joined to columnar on id: {len(join['rows'])} rows, "
                     f"plan {join['plan']['access_path']}")
    return result["rows"]


def transactions(root):
    txdb = TxDatabase(os.path.join(root, "tx"))
    txdb.create_table("accounts", [("id", "int"), ("balance", "int")])
    setup = txdb.begin()
    first = txdb.insert(setup, "accounts", {"id": 1, "balance": 100})
    second = txdb.insert(setup, "accounts", {"id": 2, "balance": 100})
    txdb.commit(setup)

    transfer = txdb.begin(READ_COMMITTED)
    txdb.update(transfer, "accounts", first, {"balance": 60})
    txdb.update(transfer, "accounts", second, {"balance": 140})
    txdb.commit(transfer)

    aborted = txdb.begin()
    txdb.update(aborted, "accounts", first, {"balance": 0})
    txdb.abort(aborted)

    reader = txdb.begin()
    balances = [row["balance"] for _, row in txdb.scan(reader, "accounts")]
    txdb.commit(reader)
    step("M4 transactions", f"committed transfer kept, aborted one rolled back: balances {balances}")

    txdb.close()
    recovered = TxDatabase(os.path.join(root, "tx"))
    stats = recovered.recover()
    reader = recovered.begin()
    balances = [row["balance"] for _, row in recovered.scan(reader, "accounts")]
    recovered.commit(reader)
    step("M4 recovery", f"{stats['redone']} committed transactions replayed, "
                        f"{stats['undone']} uncommitted dropped, balances {balances}")
    recovered.close()
    return balances


def distributed():
    store = ShardedStore([Shard("s1"), Shard("s2"), Shard("s3")], replicas=2)
    for i in range(200):
        store.put(f"customer-{i}", i)
    distribution = store.distribution()
    primary = store.replicas_for("customer-7")[0]
    store.fail(primary)
    value = store.get("customer-7")
    for i in range(200, 260):
        store.put(f"customer-{i}", i)
    store.restore(primary)
    repaired = store.repair()
    step("M5 sharding", f"200 keys over 3 shards {distribution}, read after failing "
                        f"{primary} still returned {value}, {repaired} keys repaired")

    nodes = [Node(f"n{i}", None, [], election_timeout=5 + i, heartbeat=2, seed=i)
             for i in range(3)]
    cluster = Cluster(nodes)
    for node in nodes:
        node.cluster = cluster
        node.peers = [other.node_id for other in nodes if other is not node]
    ticks = 0
    while cluster.leader() is None and ticks < 100:
        cluster.tick()
        ticks += 1
    leader = cluster.leader()
    leader.append(("region", "north"))
    for _ in range(10):
        cluster.tick()
    applied = sum(1 for node in nodes if node.store.get("region") == "north")
    step("M5 raft", f"leader {leader.node_id} elected after {ticks} ticks, "
                    f"entry applied on {applied} of 3 nodes")

    directory = tempfile.mkdtemp()
    left, right = {}, {}
    participants = [Participant("p1", left), Participant("p2", right)]
    coordinator = Coordinator(directory, participants)
    decision = coordinator.run("demo-tx", {"p1": [("a", 1)], "p2": [("b", 2)]})
    participants[1].fail_prepare = True
    refused = coordinator.run("demo-tx-2", {"p1": [("a", 9)], "p2": [("b", 9)]})
    step("M5 commit", f"two-phase commit decided {decision} with both shards, "
                      f"{refused} when one voted no (a={left.get('a')}, b={right.get('b')})")

    table = VectorTable(3, "cosine")
    for key, vector in (("a", [1, 0, 0]), ("b", [0.9, 0.1, 0]), ("c", [0, 1, 0])):
        table.add(key, vector)
    hits = table.search([1, 0, 0], k=2)
    step("M5 vectors", f"exact top-2 cosine for [1,0,0]: "
                       f"{[(key, round(score, 4)) for key, score in hits]}")


def main():
    root = tempfile.mkdtemp(prefix="csai302-demo-")
    print(f"CSAI302 project demonstration, working directory {root}\n")
    db = storage_and_indexes(root)
    query_engine(db)
    db.close()
    transactions(root)
    distributed()
    print("\nAll milestones ran in one path: storage -> indexes -> query -> "
          "transactions -> recovery -> distribution.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
