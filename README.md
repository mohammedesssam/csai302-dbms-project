# CSAI302 - Advanced Database Systems Course Project

Custom database management system built incrementally across six milestones.
Zewail City of Science and Technology, Fall 2026.

## Team

- Mohammed Essam Megahed (202301712)
- Ibrahim Atef (202301058)
- Hany Mohammed (202302380)

## Repository layout

    dbms/
      storage/    paged storage engine, buffer pool (LRU/FIFO), row and columnar page layouts
      index/      B+ Tree, LSM Tree, workload-based index selector
      query.py    small SQL-like front end over the engine and indexes
      object_storage.py  content-addressed store for oversized values
      encryption.py      page-level encryption hook
    tests/        correctness tests (unittest, standard library only)
    benchmarks/   reproducible benchmarks writing JSON to benchmarks/results/
    docs/         design decisions, milestone documentation, measured results

## Quickstart

Requires Python 3.10 or newer. No external packages.

Run the tests:

    python3 -m unittest discover -s tests

Run the benchmarks:

    python3 benchmarks/bench_buffer_pool.py
    python3 benchmarks/bench_layouts.py
    python3 benchmarks/bench_indexes.py

Try the engine:

    from dbms.query import Database
    db = Database("mydata")
    db.execute("CREATE TABLE users (id INT, age INT, city TEXT)")
    db.execute("INSERT INTO users VALUES (1, 21, 'Cairo')")
    db.execute("CREATE INDEX ON users (id) USING btree")
    print(db.execute("SELECT * FROM users WHERE id = 1"))
    db.close()

## Milestones (per the official course project guide)

| Milestone | Component | Status |
| --- | --- | --- |
| M1 | Storage Engine Foundation: custom persistent storage, buffer pool with configurable replacement policies (LRU, FIFO), row and columnar layouts, replacement-policy benchmarks | Implemented - docs/milestone1-storage.md |
| M2 | Advanced Indexing: object storage, encryption hooks, B+ Tree and LSM Tree indexes, workload-based index auto-selection, correctness tests and read/write performance comparisons | Implemented - docs/milestone2-indexing.md |
| M3 | Query Processing Engine | Pending |
| M4 | Transaction and Recovery System | Pending |
| M5 | Distributed Layer | Pending |
| M6 | Full System Integration | Pending |

Measured results for M1 and M2: docs/benchmark-results.md.

## Submission rules (per course announcements)

- Deadline for Milestones 1 and 2: Friday, November 20, 2026, 11:59 PM (Cairo).
- One team member submits the repository link through the official form.
- The repository stays private, with the course staff added as collaborators.
