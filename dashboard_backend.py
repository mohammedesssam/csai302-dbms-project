"""Live, isolated demonstrations of the existing custom database engine.

Place this file next to dbms/. Every experiment uses its own temporary DB,
so clicking buttons cannot alter the student's project or saved benchmarks.
"""
import json
import tempfile
import time
from pathlib import Path

from dbms.query import Database
from dbms.integrated import IntegratedDatabase
from dbms.dist.integrated import DistributedDatabase
from dbms.semantic import ProductSearch, FixtureEmbedder, PretrainedEmbedder

CATALOG = [
    (101, "Wireless noise cancelling headphones", "Audio", 100.0),
    (102, "Bluetooth wireless earbuds", "Audio", 40.0),
    (103, "Insulated stainless steel water bottle", "Kitchen", 12.0),
    (104, "Mechanical keyboard with silent switches", "Computers", 60.0),
    (105, "USB-C fast charging cable", "Computers", 15.0),
    (106, "Portable Bluetooth speaker", "Audio", 55.0),
    (107, "Ceramic coffee mug", "Kitchen", 8.0),
    (108, "Wireless ergonomic mouse", "Computers", 35.0),
]
JOIN_SQL = "SELECT o.id, o.quantity, i.stock FROM orders o JOIN inventory i ON o.product = i.product"

def ms(start):
    return (time.perf_counter() - start) * 1000

def _seed_orders(db, n, layout):
    db.execute("CREATE TABLE orders (id INT, customer INT, amount FLOAT, region TEXT) WITH LAYOUT " + layout)
    for i in range(n):
        db.execute("INSERT INTO orders VALUES (?, ?, ?, ?)",
                   [i, i % 50, float(10 + i % 97), "north" if i % 2 else "south"])

def storage_demo(n=1000, policy="LRU", capacity=8):
    result = []
    with tempfile.TemporaryDirectory(prefix="retail-storage-") as root:
        for layout in ("row", "columnar"):
            db = Database(str(Path(root)/layout), auto_index=False, buffer_capacity=capacity, policy=policy)
            try:
                start = time.perf_counter()
                _seed_orders(db, n, layout)
                insert_ms = ms(start)
                db.engine.flush()
                start = time.perf_counter()
                for _ in range(3):
                    rows = db.execute("SELECT amount FROM orders")["rows"]
                scan_ms = ms(start)/3
                assert len(rows) == n
                stats = db.engine.stats()
                result.append({"Layout":layout, "Rows":len(rows), "Insert ms":round(insert_ms,3),
                    "Projection ms":round(scan_ms,3), "Hits":stats["hits"], "Misses":stats["misses"],
                    "Hit rate (%)":round(stats["hit_rate"]*100,2), "Evictions":stats["evictions"],
                    "Pages written":stats["pages_written"]})
            finally:
                db.close()
    return result

def index_demo(n=1500, customer=7):
    sql = "SELECT id FROM orders WHERE customer = ?"
    result = []
    with tempfile.TemporaryDirectory(prefix="retail-index-") as root:
        db = Database(root, auto_index=False)
        try:
            _seed_orders(db,n,"row")
            baseline = db.execute(sql,[customer])
            reference = sorted(r["id"] for r in baseline["rows"])
            def entry(name, res, build=0):
                return {"Strategy":name, "Chosen plan":res["plan"]["access_path"],
                        "Build ms":round(build,3), "Query ms":res["plan"]["elapsed_ms"],
                        "Matches":len(res["rows"]), "Correct":sorted(r["id"] for r in res["rows"])==reference}
            result.append(entry("Full scan", baseline))
            for kind in ("btree","lsm"):
                start = time.perf_counter()
                db.create_index("orders","customer",kind)
                build = ms(start)
                result.append(entry(kind.upper(),db.execute(sql,[customer]),build))
            assert all(r["Correct"] for r in result)
            return result, reference[:25]
        finally:
            db.close()

def _seed_local(path):
    db = IntegratedDatabase(path)
    db.create_table("inventory",[("product","int"),("stock","int")])
    db.create_table("orders",[("id","int"),("product","int"),("quantity","int")],"columnar")
    db.create_index("inventory","product")
    with db.begin() as tx:
        rid = db.insert(tx,"inventory",{"product":101,"stock":10})
        db.insert(tx,"inventory",{"product":102,"stock":17})
        db.insert(tx,"inventory",{"product":103,"stock":25})
    with db.begin() as tx:
        db.insert(tx,"orders",{"id":9001,"product":101,"quantity":2})
        db.update(tx,"inventory",rid,{"stock":8})
    return db, rid

def query_demo(sql):
    if not sql.strip():
        raise ValueError("Enter a SELECT statement.")
    with tempfile.TemporaryDirectory(prefix="retail-sql-") as root:
        db,_ = _seed_local(root)
        try:
            with db.begin() as tx:
                return db.execute(tx, sql)
        finally:
            db.close()

def _state(db):
    with db.begin() as tx:
        return {"orders":db.execute(tx,"SELECT * FROM orders ORDER BY id")["rows"],
                "inventory":db.execute(tx,"SELECT * FROM inventory ORDER BY product")["rows"]}

def transaction_demo(quantity, action):
    if not 1 <= quantity <= 8:
        raise ValueError("Quantity must be between 1 and 8.")
    if action not in ("Commit","Rollback","Crash before commit"):
        raise ValueError("Unknown action")
    with tempfile.TemporaryDirectory(prefix="retail-tx-") as root:
        db,rid = _seed_local(root)
        try:
            before = _state(db)
            tx = db.begin()
            db.insert(tx,"orders",{"id":9002,"product":101,"quantity":quantity})
            db.update(tx,"inventory",rid,{"stock":8-quantity})
            staged = {"orders":db.execute(tx,"SELECT * FROM orders ORDER BY id")["rows"],
                      "inventory":db.execute(tx,"SELECT * FROM inventory ORDER BY product")["rows"]}
            if action == "Commit":
                tx.commit()
            elif action == "Rollback":
                tx.abort()
            else:
                db.close()
                db = IntegratedDatabase(root)
            after = _state(db)
            assert after == (staged if action=="Commit" else before)
            return before,staged,after
        finally:
            db.close()

def _nodes(db):
    result=[]
    for name, group in db.groups.items():
        for nid,node in group.cluster.nodes.items():
            reachable = 1 + sum(not group.cluster.partitioned(nid,p) for p in node.peers)
            result.append({"Shard":name,"Node":nid,"Raft role":node.state,
                           "Term":node.current_term, "Reachable replicas":reachable,
                           "Commit index":node.commit_index,
                           "Quorum":reachable>=node.majority()})
    return result

def distributed_demo(scenario):
    if scenario not in ("Healthy commit","Isolate leader","Reject prepare","Lose quorum"):
        raise ValueError("Unknown scenario")
    with tempfile.TemporaryDirectory(prefix="retail-dist-") as root:
        db=DistributedDatabase(root,shards=3,replicas=3)
        inventory="inventory-101"
        order=next(f"order-{i}" for i in range(9001,9100) if db.shard_for(f"order-{i}")!=db.shard_for(inventory))
        assert db.transaction("purchase",{order:9001,inventory:8})=="commit"
        shard=db.shard_for(inventory)
        group=db.groups[shard]
        before=_nodes(db)
        old=group.leader().node_id
        new=old
        if scenario=="Isolate leader":
            db.isolate(shard,old)
            new=group.leader().node_id
            assert old!=new
        elif scenario=="Reject prepare":
            group.fail_prepare=True
        elif scenario=="Lose quorum":
            names=list(group.cluster.nodes)
            for i,a in enumerate(names):
                for b in names[i+1:]:
                    group.cluster.block(a,b)
            new="Unavailable"
        start=time.perf_counter()
        decision=db.transaction("next-purchase",{order:9002,inventory:7})
        elapsed=ms(start)
        after=_nodes(db)
        if scenario=="Lose quorum":
            db.heal(shard)
        values={order:db.get(order),inventory:db.get(inventory)}
        expected="abort" if scenario in ("Reject prepare","Lose quorum") else "commit"
        assert decision==expected
        assert values==({order:9002,inventory:7} if expected=="commit" else {order:9001,inventory:8})
        return {"decision":decision, "old_leader":old,"new_leader":new, "elapsed":elapsed,
                "routes":[{"Key":k,"Shard":db.shard_for(k),"Value after transaction":v} for k,v in values.items()],
                "before":before,"after":after,"read_recovered":scenario=="Lose quorum"}

def semantic_demo(embedder, query, category, max_price,k,nlist,nprobe):
    if not query.strip():
        raise ValueError("Enter search text.")
    with tempfile.TemporaryDirectory(prefix="retail-vector-") as root:
        db=IntegratedDatabase(root)
        try:
            search=ProductSearch(db,embedder)
            start=time.perf_counter()
            with db.begin() as tx:
                for pid,desc,cat,price in CATALOG:
                    search.add(tx,pid,desc,cat,price)
            ingestion=ms(start)
            where="price <= ?"
            params=[float(max_price)]
            if category!="All":
                where+=" AND category = ?"
                params.append(category)
            with db.begin() as tx:
                eligible=db.execute(tx,"SELECT id FROM products WHERE "+where,params)["rows"]
                start=time.perf_counter()
                exact=search.search(tx,query,where=where,params=params,k=k,approximate=False)
                exact_ms=ms(start)
                start=time.perf_counter()
                approx=search.search(tx,query,where=where,params=params,k=k,nlist=nlist,nprobe=nprobe)
                ann_ms=ms(start)
            catalog={row[0]:row for row in CATALOG}
            def enrich(hits):
                return [{"ID":pid,"Description":catalog[pid][1],"Category":catalog[pid][2],
                         "Price":catalog[pid][3],"Cosine similarity":round(score,5)} for pid,score in hits]
            recall=len({p for p,_ in exact}&{p for p,_ in approx})/len(exact) if exact else None
            return {"model":embedder.model,"dimension":embedder.dimension,"ingestion":ingestion,
                    "eligible":len(eligible),"exact":enrich(exact),"ivf":enrich(approx),
                    "recall":recall,"exact_ms":exact_ms,"ivf_ms":ann_ms}
        finally:
            db.close()

def read_benchmarks(project_root):
    path=Path(project_root)/"benchmarks"/"results"/"full_integration.json"
    with path.open(encoding="utf8") as f:
        return json.load(f)
