"""Transaction layer benchmark (CSAI302 Milestone 4).

Three measurements, written to benchmarks/results/transactions.json:

1. concurrent update throughput: several threads increment the same rows,
   measured as committed transactions per second;
2. abort behaviour: a deadlock-prone pattern run repeatedly, reporting how
   many transactions abort and how long the survivors take;
3. recovery: rows written, database reopened, recovery replay timed.

Each measurement runs one warm-up pass and five measured passes (harness.py).
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))

import harness
from dbms.tx import Database, Deadlock, READ_COMMITTED, SERIALIZABLE

SCHEMA = [("id", "int"), ("balance", "int")]


def fresh(rows=4):
    directory = tempfile.mkdtemp()
    db = Database(directory)
    db.create_table("accounts", SCHEMA)
    tx = db.begin()
    rids = [db.insert(tx, "accounts", {"id": i, "balance": 0}) for i in range(rows)]
    db.commit(tx)
    return directory, db, rids


def concurrent_round(db, rids, threads=4, per_thread=50):
    def worker():
        for _ in range(per_thread):
            tx = db.begin(READ_COMMITTED)
            rid = rids[_ % len(rids)]
            row = db.get(tx, "accounts", rid, for_update=True)
            db.update(tx, "accounts", rid, {"balance": row["balance"] + 1})
            db.commit(tx)

    started = time.perf_counter()
    pool = [threading.Thread(target=worker) for _ in range(threads)]
    for thread in pool:
        thread.start()
    for thread in pool:
        thread.join(60)
    elapsed = time.perf_counter() - started
    total = threads * per_thread
    return {"ms": round(elapsed * 1000, 2), "per_second": round(total / elapsed, 1),
            "transactions": total}


def deadlock_round(db, rids):
    outcome = {"aborted": 0, "committed": 0}
    lock = threading.Lock()
    barrier = threading.Barrier(2)

    def worker(first, second):
        tx = db.begin(SERIALIZABLE)
        try:
            db.get(tx, "accounts", first, for_update=True)
            barrier.wait(5)
            db.get(tx, "accounts", second, for_update=True)
            db.commit(tx)
            with lock:
                outcome["committed"] += 1
        except Deadlock:
            with lock:
                outcome["aborted"] += 1

    started = time.perf_counter()
    a = threading.Thread(target=worker, args=(rids[0], rids[1]))
    b = threading.Thread(target=worker, args=(rids[1], rids[0]))
    a.start()
    b.start()
    a.join(20)
    b.join(20)
    elapsed = (time.perf_counter() - started) * 1000
    outcome["ms"] = round(elapsed, 2)
    return outcome


def recovery_round(rows=2000):
    directory, db, _ = fresh(rows=1)
    tx = db.begin()
    for i in range(rows):
        db.insert(tx, "accounts", {"id": i, "balance": i})
    db.commit(tx)
    db.close()
    started = time.perf_counter()
    db = Database(directory)
    stats = db.recover()
    elapsed = (time.perf_counter() - started) * 1000
    db.close()
    shutil.rmtree(directory, ignore_errors=True)
    return {"ms": round(elapsed, 2), "records": stats["records"],
            "redone": stats["redone"], "undone": stats["undone"], "rows": rows}


def main():
    os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
    directory, db, rids = fresh()
    throughput = harness.repeat(lambda: concurrent_round(db, rids))
    deadlocks = harness.repeat(lambda: deadlock_round(db, rids))
    db.close()
    shutil.rmtree(directory, ignore_errors=True)

    recovery = harness.repeat(lambda: recovery_round())
    output = {
        "machine": harness.machine_info(),
        "throughput": throughput,
        "deadlock": deadlocks,
        "recovery": recovery,
    }
    path = os.path.join(HERE, "results", "transactions.json")
    with open(path, "w") as f:
        json.dump(output, f, indent=2)
    print("throughput:", harness.fmt(throughput["per_second"], " tx/s"),
          "|", harness.fmt(throughput["ms"], " ms per round"))
    print("deadlock round:", harness.fmt(deadlocks["ms"], " ms"),
          "aborted mean", deadlocks["aborted"]["mean"],
          "committed mean", deadlocks["committed"]["mean"])
    print("recovery of 2000 rows:", harness.fmt(recovery["ms"], " ms"))
    print("written:", os.path.relpath(path, os.path.join(HERE, "..")))


if __name__ == "__main__":
    main()
