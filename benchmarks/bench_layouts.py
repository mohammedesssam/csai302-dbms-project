"""Row vs columnar layout benchmark (Milestone 1 rubric evidence).

20,000 records with 8 columns are stored in each layout. Each layout is
then scanned with a cold cache twice: selecting all 8 columns, and
selecting a 2-column projection. Pages read and wall time are reported.
"""
import json
import os
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from dbms.storage.engine import StorageEngine

N = 20_000
COLS = 8


def build(root, layout):
    e = StorageEngine(root, buffer_capacity=128)
    e.create_table("t", [(f"c{i}", "int") for i in range(COLS)], layout=layout)
    for i in range(N):
        e.insert("t", {f"c{j}": i * (j + 1) for j in range(COLS)})
    e.close()


def measure(root, columns):
    e = StorageEngine(root, buffer_capacity=128)  # cold cache
    t0 = time.perf_counter()
    rows = sum(1 for _ in e.scan("t", columns=columns))
    elapsed = (time.perf_counter() - t0) * 1000
    s = {"rows": rows, "pages_read": e.pool.misses, "elapsed_ms": round(elapsed, 1)}
    e.close()
    return s


def main():
    results = {"records": N, "columns": COLS, "layouts": {}}
    for layout in ("row", "columnar"):
        root = tempfile.mkdtemp()
        try:
            build(root, layout)
            results["layouts"][layout] = {
                "full_scan_8_cols": measure(root, None),
                "projection_2_cols": measure(root, ["c0", "c1"]),
            }
        finally:
            shutil.rmtree(root, ignore_errors=True)
    out = os.path.join(os.path.dirname(__file__), "results", "layouts.json")
    with open(out, "w") as fh:
        json.dump(results, fh, indent=2)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
