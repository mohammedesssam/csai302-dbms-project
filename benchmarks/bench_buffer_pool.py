"""Buffer pool replacement-policy benchmark (Milestone 1).

Three page-request traces over a real 4 MB page file (1,000 pages) and a
32-frame pool, cold cache at the start of every run:

* hot-set:   80% of requests to a 25-page hot set, 20% uniform
* uniform:   every page equally likely (no locality; policies should tie)
* cyclic scan: sequential scan over 40 pages with 32 frames (a known worst
  case for both LRU and FIFO)

The trace is generated once from a fixed seed so both policies see exactly
the same requests. Hit rate, misses (= page reads from disk) and wall time
are reported over 5 measured runs after 1 warm-up run.
"""
import json
import os
import random
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from benchmarks.harness import SEED, machine_info, repeat  # noqa: E402
from dbms.storage.buffer_pool import BufferPool  # noqa: E402
from dbms.storage.page import PAGE_SIZE  # noqa: E402

PAGES = 1000
REQUESTS = 100_000
CAPACITY = 32
HOT_PAGES = 25


def traces():
    rnd = random.Random(SEED)
    hot = rnd.sample(range(PAGES), HOT_PAGES)
    return {
        "hot_set_80_20": [rnd.choice(hot) if rnd.random() < 0.8 else rnd.randrange(PAGES)
                          for _ in range(REQUESTS)],
        "uniform": [rnd.randrange(PAGES) for _ in range(REQUESTS)],
        "cyclic_scan_40_pages": [i % 40 for i in range(REQUESTS)],
    }


def run(policy, path, requests):
    pool = BufferPool(CAPACITY, policy)
    with open(path, "rb") as f:
        def load(pno):
            f.seek(pno * PAGE_SIZE)
            return f.read(PAGE_SIZE)
        pool.attach_io(load, lambda k, d: None)
        t0 = time.perf_counter()
        for pno in requests:
            pool.get(pno)
        elapsed = (time.perf_counter() - t0) * 1000
    s = pool.stats()
    return {"hit_rate_pct": s["hit_rate"] * 100, "page_reads": s["misses"],
            "evictions": s["evictions"], "elapsed_ms": elapsed,
            "requests_per_s": len(requests) / (elapsed / 1000)}


def main():
    with tempfile.NamedTemporaryFile(delete=False) as tmp:
        tmp.write(bytes(PAGE_SIZE) * PAGES)
        path = tmp.name
    try:
        results = {
            "machine": machine_info(),
            "workload": {"pages": PAGES, "requests_per_run": REQUESTS,
                         "pool_capacity_frames": CAPACITY, "page_size_bytes": PAGE_SIZE},
            "traces": {},
        }
        for name, reqs in traces().items():
            results["traces"][name] = {
                p: repeat(lambda p=p, reqs=reqs: run(p, path, reqs)) for p in ("LRU", "FIFO")}
    finally:
        os.remove(path)
    out = os.path.join(os.path.dirname(__file__), "results", "buffer_pool.json")
    with open(out, "w") as fh:
        json.dump(results, fh, indent=2)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
