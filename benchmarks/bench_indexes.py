"""Index benchmark (Milestone 2 rubric evidence).

1. Build time: 20,000 inserts into a B+ Tree and an LSM Tree.
2. Point lookups: 5,000 equality probes against each structure.
3. Range lookups: 500 range probes against the B+ Tree.
4. End to end through the query layer on a 5,000-row table: a point
   query via full scan, B+ Tree index and LSM Tree index (pages read and
   wall time per query, averaged over 50 probes).
"""
import json
import os
import random
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from dbms.index.btree import BPlusTree
from dbms.index.lsm import LSMTree
from dbms.query import Database

N_INDEX = 20_000
POINT_PROBES = 5_000
RANGE_PROBES = 500
TABLE_ROWS = 5_000
QUERY_PROBES = 50


def bench_structures(root):
    random.seed(99)
    keys = random.sample(range(1_000_000), N_INDEX)
    probes = random.sample(keys, POINT_PROBES)

    bt = BPlusTree(os.path.join(root, "b.bt"))
    t0 = time.perf_counter()
    for i, k in enumerate(keys):
        bt.insert(k, i)
    bt.flush()
    bt_build = (time.perf_counter() - t0) * 1000
    t0 = time.perf_counter()
    for k in probes:
        bt.search(k)
    bt_point = (time.perf_counter() - t0) * 1000
    t0 = time.perf_counter()
    for _ in range(RANGE_PROBES):
        lo = random.randrange(1_000_000)
        bt.range_search(lo, lo + 500)
    bt_range = (time.perf_counter() - t0) * 1000
    bt.close()

    ls = LSMTree(os.path.join(root, "b.lsm"), memtable_limit=4096)
    t0 = time.perf_counter()
    for i, k in enumerate(keys):
        ls.insert(k, i)
    ls.close()
    lsm_build = (time.perf_counter() - t0) * 1000
    ls = LSMTree(os.path.join(root, "b.lsm"), memtable_limit=4096)
    t0 = time.perf_counter()
    for k in probes:
        ls.get(k)
    lsm_point = (time.perf_counter() - t0) * 1000
    ls.close()

    return {
        "entries": N_INDEX,
        "build_ms": {"btree": round(bt_build, 1), "lsm": round(lsm_build, 1)},
        "point_lookups": {
            "probes": POINT_PROBES,
            "btree_ms": round(bt_point, 1),
            "lsm_ms": round(lsm_point, 1),
        },
        "range_lookups": {"probes": RANGE_PROBES, "btree_ms": round(bt_range, 1)},
    }


def bench_query_layer(root):
    db = Database(os.path.join(root, "q"), auto_index=False, buffer_capacity=8)
    db.execute("CREATE TABLE m (k INT, v INT)")
    for i in range(TABLE_ROWS):
        db.execute(f"INSERT INTO m VALUES ({i * 7}, {i})")
    db.close()

    def probe(mode):
        # small pool: full scans must re-read table pages from disk
        db = Database(os.path.join(root, "q"), auto_index=False, buffer_capacity=8)
        if mode != "full_scan":
            db.execute(f"CREATE INDEX ON m (k) USING {mode}")
        pages, t0 = [], time.perf_counter()
        for i in range(0, TABLE_ROWS, TABLE_ROWS // QUERY_PROBES):
            r = db.execute(f"SELECT * FROM m WHERE k = {i * 7}")
            pages.append(r["plan"]["pages_read"])
        elapsed = (time.perf_counter() - t0) * 1000
        db.close()
        return {"probes": len(pages),
                "avg_pages_read": round(sum(pages) / len(pages), 2),
                "total_ms": round(elapsed, 1)}

    return {
        "table_rows": TABLE_ROWS,
        "per_mode": {m: probe(m) for m in ("full_scan", "btree", "lsm")},
    }


def main():
    root = tempfile.mkdtemp()
    try:
        results = {"structures": bench_structures(root),
                   "query_layer": bench_query_layer(root)}
    finally:
        shutil.rmtree(root, ignore_errors=True)
    out = os.path.join(os.path.dirname(__file__), "results", "indexes.json")
    with open(out, "w") as fh:
        json.dump(results, fh, indent=2)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
