"""Buffer pool replacement-policy benchmark (Milestone 1 rubric evidence).

Workload: 100,000 page requests over 1,000 pages where 80% of requests
go to a 25-page hot set that fits in the 32-frame pool, and 20% are
uniform over all pages. Each policy runs against a real 4 MB page file
with a cold cache. LRU can keep the hot set resident; FIFO cannot.
"""
import json
import os
import random
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from dbms.storage.buffer_pool import BufferPool
from dbms.storage.page import PAGE_SIZE

PAGES = 1000
REQUESTS = 100_000
CAPACITY = 32
HOT_PAGES = 25  # fits in the pool: LRU can keep the working set resident


def run(policy, path, requests):
    pool = BufferPool(CAPACITY, policy)
    f = open(path, "rb")

    def load(pno):
        f.seek(pno * PAGE_SIZE)
        return f.read(PAGE_SIZE)

    pool.attach_io(load, lambda k, d: None)
    t0 = time.perf_counter()
    for pno in requests:
        pool.get(pno)
    elapsed = (time.perf_counter() - t0) * 1000
    f.close()
    s = pool.stats()
    s["elapsed_ms"] = round(elapsed, 1)
    return s


def main():
    random.seed(2026)
    hot = random.sample(range(PAGES), HOT_PAGES)
    requests = [random.choice(hot) if random.random() < 0.8 else random.randrange(PAGES)
                for _ in range(REQUESTS)]
    with tempfile.NamedTemporaryFile(delete=False) as tmp:
        tmp.write(bytes(PAGE_SIZE) * PAGES)
        path = tmp.name
    try:
        results = {
            "workload": {
                "pages": PAGES,
                "requests": REQUESTS,
                "distribution": "80% to a 25-page hot set, 20% uniform",
                "pool_capacity_frames": CAPACITY,
                "page_size_bytes": PAGE_SIZE,
            },
            "policies": {p: run(p, path, requests) for p in ("LRU", "FIFO")},
        }
    finally:
        os.remove(path)
    out = os.path.join(os.path.dirname(__file__), "results", "buffer_pool.json")
    with open(out, "w") as fh:
        json.dump(results, fh, indent=2)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
