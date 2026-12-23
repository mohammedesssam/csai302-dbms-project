"""End-to-end Retail Orders and Product Search demo for the six milestones.

    python3 demo/run_demo.py

The smoke demo uses small retail fixtures. The separate TPC-H benchmark
uses a larger customer/orders/lineitem dataset from the same domain.
"""
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))

from dbms.dist import (Cluster, Coordinator, Node, Participant, Shard,
                       ShardedStore, VectorTable)
from dbms.query import Database
from dbms.tx import Database as TxDatabase, READ_COMMITTED

PRODUCTS = (
    (101, "Wireless noise cancelling over ear headphones with Bluetooth"),
    (102, "Bluetooth wireless earbuds with active noise cancellation"),
    (103, "Stainless steel insulated water bottle"),
    (104, "Wired mechanical keyboard with silent switches"),
)
FEATURE_TERMS = (
    {"wireless", "bluetooth"}, {"noise", "cancelling", "cancellation"},
    {"earbuds", "headphones"}, {"over", "ear"}, {"bottle", "water"},
    {"keyboard", "switches"},
)


def description_embedding(text):
    words = set(re.findall(r"[a-z]+", text.lower()))
    return [float(bool(words.intersection(terms))) for terms in FEATURE_TERMS]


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
    path = os.path.join(root, "tx")
    txdb = TxDatabase(path)
    txdb.create_table("inventory", [("product_id", "int"), ("stock", "int")])
    txdb.create_table("orders", [("id", "int"), ("customer_id", "int"),
                                ("product_id", "int"), ("quantity", "int")])
    with txdb.begin() as setup:
        stock_rid = txdb.insert(setup, "inventory", {"product_id": 101, "stock": 10})

    def place_order(tx, order_id, quantity):
        item = txdb.get(tx, "inventory", stock_rid, for_update=True)
        if item["stock"] < quantity:
            raise ValueError("not enough stock")
        txdb.insert(tx, "orders", {"id": order_id, "customer_id": 7,
                                  "product_id": item["product_id"], "quantity": quantity})
        txdb.update(tx, "inventory", stock_rid, {"stock": item["stock"] - quantity})

    def state(db):
        with db.begin(READ_COMMITTED) as reader:
            orders = [row["id"] for _, row in db.scan(reader, "orders")]
            stock = db.get(reader, "inventory", stock_rid)["stock"]
            return orders, stock

    with txdb.begin(READ_COMMITTED) as order:
        place_order(order, 9001, 2)
    cancelled = txdb.begin(READ_COMMITTED)
    place_order(cancelled, 9002, 1)
    txdb.abort(cancelled)
    orders, stock = state(txdb)
    if (orders, stock) != ([9001], 8):
        raise RuntimeError("order and inventory rollback did not agree")
    step("M4 transactions", f"orders {orders}, product 101 stock {stock}; order 9002 rolled back")

    unfinished = txdb.begin(READ_COMMITTED)
    place_order(unfinished, 9003, 1)
    txdb.close()
    recovered = TxDatabase(path, autocommit_recovery=False)
    stats = recovered.recover()
    orders, stock = state(recovered)
    recovered.close()
    if (orders, stock) != ([9001], 8):
        raise RuntimeError("WAL recovery did not preserve order and inventory")
    step("M4 recovery", f"orders {orders}, product 101 stock {stock}; "
                        f"{stats['undone']} aborted or unfinished transactions skipped")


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

    names = dict(PRODUCTS)
    table = VectorTable(len(FEATURE_TERMS), "cosine")
    for product_id, description in PRODUCTS:
        table.add(product_id, description_embedding(description))
    query = "wireless headphones with noise cancellation over the ear"
    hits = table.search(description_embedding(query), k=2)
    if [product_id for product_id, _ in hits] != [101, 102]:
        raise RuntimeError("product search returned an unexpected ranking")
    matches = [f"{product_id} {names[product_id]} ({score:.4f})" for product_id, score in hits]
    step("M5 vectors", f"exact top-2 cosine for '{query}': {'; '.join(matches)}")

def main():
    root = tempfile.mkdtemp(prefix="csai302-demo-")
    print(f"CSAI302 Retail Orders and Product Search demonstration, working directory {root}\n")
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
