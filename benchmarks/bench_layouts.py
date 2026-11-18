"""Row vs columnar layout benchmark (Milestone 1).

20,000 records x 8 integer columns are stored in each layout. Each
measurement starts from a cold buffer pool (a fresh engine instance over
the same files). Reported over 5 measured runs after 1 warm-up run:

* insert throughput (records/s, 3,000-record runs) and on-disk size per 1,000 records
* full scan of all 8 columns, and a 2-column projection (pages read, ms)
* 300 random point fetches by row id (median and p95 latency per fetch)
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
from dbms.storage.engine import StorageEngine  # noqa: E402

N = 20_000
COLS = 8
FETCHES = 300
N_INSERT = 3_000  # records per insert-throughput run


def disk_bytes(root):
    return sum(os.path.getsize(os.path.join(root, f)) for f in os.listdir(root)
               if os.path.isfile(os.path.join(root, f)) and not f.endswith(".json"))


def insert_run(layout):
    root = tempfile.mkdtemp()
    try:
        e = StorageEngine(root, buffer_capacity=128)
        e.create_table("t", [(f"c{i}", "int") for i in range(COLS)], layout=layout)
        t0 = time.perf_counter()
        for i in range(N_INSERT):
            e.insert("t", {f"c{j}": i * (j + 1) for j in range(COLS)})
        e.close()
        return {"insert_records_per_s": N_INSERT / (time.perf_counter() - t0),
                "disk_kb_per_1000_records": disk_bytes(root) / 1024 / (N_INSERT / 1000)}
    finally:
        shutil.rmtree(root, ignore_errors=True)


def read_run(root, rids, layout):
    out = {}
    for label, cols in (("scan_8_cols", None), ("scan_2_cols", ["c0", "c1"])):
        e = StorageEngine(root, buffer_capacity=128)  # cold pool
        t0 = time.perf_counter()
        rows = sum(1 for _ in e.scan("t", columns=cols))
        assert rows == N
        out[label + "_ms"] = (time.perf_counter() - t0) * 1000
        out[label + "_pages_read"] = e.pool.misses
    e = StorageEngine(root, buffer_capacity=128)
    rnd = random.Random(SEED)
    lat = []
    for rid in rnd.sample(rids, FETCHES):
        t0 = time.perf_counter()
        e.fetch_by_rid("t", rid)
        lat.append((time.perf_counter() - t0) * 1000)
    out["fetch_median_ms"] = sorted(lat)[len(lat) // 2]
    out["fetch_p95_ms"] = percentile(lat, 95)
    return out


def measure_layout(layout):
    res = repeat(lambda: insert_run(layout))
    root = tempfile.mkdtemp()
    try:
        e = StorageEngine(root, buffer_capacity=128)
        e.create_table("t", [(f"c{i}", "int") for i in range(COLS)], layout=layout)
        rids = [e.insert("t", {f"c{j}": i * (j + 1) for j in range(COLS)}) for i in range(N)]
        e.close()
        res.update(repeat(lambda: read_run(root, rids, layout)))
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return res


def main():
    results = {"machine": machine_info(), "records": N, "columns": COLS,
               "point_fetches_per_run": FETCHES,
               "insert_records_per_run": N_INSERT,
               "layouts": {l: measure_layout(l) for l in ("row", "columnar")}}
    out = os.path.join(os.path.dirname(__file__), "results", "layouts.json")
    with open(out, "w") as fh:
        json.dump(results, fh, indent=2)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
