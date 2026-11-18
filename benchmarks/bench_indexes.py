"""Index benchmark (Milestone 2).

Everything is measured over 5 runs after 1 warm-up run, fixed seed.

1. Structures (B+ Tree vs LSM Tree, 20,000 unique keys):
   build time, index size on disk, point-lookup latency (median and p95 per
   probe, 5,000 probes on a freshly reopened index) and, for the B+ Tree
   and LSM Tree, 500 range lookups of width 500.
2. LSM read amplification: point-lookup latency vs number of runs
   (compaction disabled for this experiment: 1, 10, 40 and 200 runs).
3. Read-heavy vs write-heavy mixes on each structure (10,000 operations on
   a pre-loaded index of 20,000 keys): 95% reads / 5% writes and
   5% reads / 95% writes. Throughput in operations per second.
4. Query layer on a 3,000-row table, small 8-frame buffer pool, 100 point
   queries per run: full scan vs B+ Tree vs LSM Tree (pages read per query,
   ms per query median and p95). Every indexed answer is checked against
   the full-scan answer (correctness assertion).
5. Query layer under mixed workloads on the same table (200 operations):
   read-heavy and write-heavy mixes with no index, B+ Tree and LSM Tree.
"""
import json
import os
import random
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from benchmarks.harness import SEED, machine_info, percentile, repeat  # noqa: E402
from dbms.index.btree import BPlusTree  # noqa: E402
from dbms.index.lsm import LSMTree  # noqa: E402
from dbms.query import Database  # noqa: E402

N_INDEX = 20_000
POINT_PROBES = 5_000
RANGE_PROBES = 500
MIX_OPS = 10_000
TABLE_ROWS = 3_000
QUERY_PROBES = 100
QUERY_MIX_OPS = 200
LSM_MEMTABLE = 4096


def ms(t0):
    return (time.perf_counter() - t0) * 1000


def make(kind, path):
    return BPlusTree(path) if kind == "btree" else LSMTree(path, memtable_limit=LSM_MEMTABLE)


def lookup(kind, tree, k):
    return tree.search(k) if kind == "btree" else tree.get(k)


def structure_run(kind):
    root = tempfile.mkdtemp()
    try:
        rnd = random.Random(SEED)
        keys = rnd.sample(range(1_000_000), N_INDEX)
        probes = rnd.sample(keys, POINT_PROBES)
        path = os.path.join(root, "idx")
        t = make(kind, path)
        t0 = time.perf_counter()
        for i, k in enumerate(keys):
            t.insert(k, i)
        t.close()
        out = {"build_ms": ms(t0)}
        out["index_size_kb"] = (t.size_bytes() if hasattr(t, "size_bytes") else 0) / 1024
        t = make(kind, path)  # reopened: cold pool / cold run cache
        lat = []
        for k in probes:
            t0 = time.perf_counter()
            r = lookup(kind, t, k)
            lat.append(ms(t0) * 1000)
            assert r, "probe key missing"
        out["point_median_us"] = sorted(lat)[len(lat) // 2]
        out["point_p95_us"] = percentile(lat, 95)
        out["point_total_ms"] = sum(lat) / 1000
        t0 = time.perf_counter()
        for _ in range(RANGE_PROBES):
            lo = rnd.randrange(1_000_000)
            t.range_search(lo, lo + 500)
        out["range_total_ms"] = ms(t0)
        t.close()
        return out
    finally:
        shutil.rmtree(root, ignore_errors=True)


def mix_run(kind, read_pct):
    root = tempfile.mkdtemp()
    try:
        rnd = random.Random(SEED)
        keys = rnd.sample(range(1_000_000), N_INDEX)
        t = make(kind, os.path.join(root, "idx"))
        for i, k in enumerate(keys):
            t.insert(k, i)
        rid = N_INDEX
        ops = []
        for _ in range(MIX_OPS):
            ops.append(("r", rnd.choice(keys)) if rnd.random() < read_pct
                       else ("w", rnd.randrange(1_000_000, 2_000_000)))
        t0 = time.perf_counter()
        for op, k in ops:
            if op == "r":
                lookup(kind, t, k)
            else:
                t.insert(k, rid)
                rid += 1
        elapsed = ms(t0)
        t.close()
        return {"ops_per_s": MIX_OPS / (elapsed / 1000), "elapsed_ms": elapsed}
    finally:
        shutil.rmtree(root, ignore_errors=True)


def lsm_runs_run(memtable_limit):
    """Point-lookup cost as the number of SSTable runs grows (compaction off)."""
    root = tempfile.mkdtemp()
    try:
        rnd = random.Random(SEED)
        keys = rnd.sample(range(1_000_000), N_INDEX)
        t = LSMTree(os.path.join(root, "l"), memtable_limit=memtable_limit, fanout=10_000)
        for i, k in enumerate(keys):
            t.insert(k, i)
        t.close()
        t = LSMTree(os.path.join(root, "l"), memtable_limit=memtable_limit, fanout=10_000)
        probes = rnd.sample(keys, 2_000)
        for k in probes[:100]:
            t.get(k)  # load runs into the run cache
        lat = []
        for k in probes:
            t0 = time.perf_counter()
            assert t.get(k)
            lat.append(ms(t0) * 1000)
        return {"runs": len(t.sstables), "point_median_us": sorted(lat)[len(lat) // 2],
                "point_p95_us": percentile(lat, 95)}
    finally:
        shutil.rmtree(root, ignore_errors=True)


def build_table(root):
    db = Database(root, auto_index=False, buffer_capacity=8)
    db.execute("CREATE TABLE m (k INT, v INT)")
    for i in range(TABLE_ROWS):
        db.execute(f"INSERT INTO m VALUES ({i * 7}, {i})")
    db.close()


def query_run(root, mode):
    db = Database(root, auto_index=False, buffer_capacity=8)
    if mode != "full_scan":
        db.execute(f"CREATE INDEX ON m (k) USING {mode}")
    rnd = random.Random(SEED)
    pages, lat = [], []
    for i in rnd.sample(range(TABLE_ROWS), QUERY_PROBES):
        t0 = time.perf_counter()
        r = db.execute(f"SELECT * FROM m WHERE k = {i * 7}")
        lat.append(ms(t0))
        pages.append(r["plan"]["pages_read"])
        assert r["rows"] == [{"k": i * 7, "v": i}], "wrong answer"
        assert r["plan"]["access_path"] == ("full_scan" if mode == "full_scan" else "index:" + mode)
    db.close()
    return {"avg_pages_read": sum(pages) / len(pages),
            "median_ms_per_query": sorted(lat)[len(lat) // 2],
            "p95_ms_per_query": percentile(lat, 95),
            "queries_per_s": len(lat) / (sum(lat) / 1000)}


def query_mix_run(mode, read_pct):
    root = tempfile.mkdtemp()
    try:
        build_table(root)
        db = Database(root, auto_index=False, buffer_capacity=8)
        if mode != "full_scan":
            db.execute(f"CREATE INDEX ON m (k) USING {mode}")
        rnd = random.Random(SEED)
        nxt = TABLE_ROWS
        t0 = time.perf_counter()
        for _ in range(QUERY_MIX_OPS):
            if rnd.random() < read_pct:
                i = rnd.randrange(TABLE_ROWS)
                r = db.execute(f"SELECT * FROM m WHERE k = {i * 7}")
                assert len(r["rows"]) == 1
            else:
                db.execute(f"INSERT INTO m VALUES ({nxt * 7}, {nxt})")
                nxt += 1
        elapsed = ms(t0)
        db.close()
        return {"ops_per_s": QUERY_MIX_OPS / (elapsed / 1000), "elapsed_ms": elapsed}
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main():
    results = {"machine": machine_info(),
               "parameters": {"index_entries": N_INDEX, "point_probes": POINT_PROBES,
                              "range_probes": RANGE_PROBES, "mix_ops": MIX_OPS,
                              "table_rows": TABLE_ROWS, "query_probes": QUERY_PROBES,
                              "query_mix_ops": QUERY_MIX_OPS, "lsm_memtable_limit": LSM_MEMTABLE}}
    results["structures"] = {k: repeat(lambda k=k: structure_run(k)) for k in ("btree", "lsm")}
    results["lsm_read_amplification"] = {
        f"memtable_{m}": repeat(lambda m=m: lsm_runs_run(m)) for m in (20_000, 2_000, 500, 100)}
    results["structure_mixes"] = {
        name: {k: repeat(lambda k=k, p=p: mix_run(k, p)) for k in ("btree", "lsm")}
        for name, p in (("read_heavy_95_5", 0.95), ("write_heavy_5_95", 0.05))}
    root = tempfile.mkdtemp()
    try:
        build_table(root)
        results["query_layer_point"] = {m: repeat(lambda m=m: query_run(root, m))
                                        for m in ("full_scan", "btree", "lsm")}
    finally:
        shutil.rmtree(root, ignore_errors=True)
    results["query_layer_mixes"] = {
        name: {m: repeat(lambda m=m, p=p: query_mix_run(m, p), runs=3)  # 3 runs: scans make this the slowest part
               for m in ("full_scan", "btree", "lsm")}
        for name, p in (("read_heavy_95_5", 0.95), ("write_heavy_5_95", 0.05))}
    out = os.path.join(os.path.dirname(__file__), "results", "indexes.json")
    with open(out, "w") as fh:
        json.dump(results, fh, indent=2)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
