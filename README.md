# CSAI302 - Advanced Database Systems Course Project

Custom database management system built incrementally across six milestones.
Zewail City of Science and Technology, Fall 2026.

**Final report:** [docs/final-report.md](docs/final-report.md) ·
**Architecture:** [docs/architecture.svg](docs/architecture.svg) ·
**Release:** tag `v1.0-final`

## Team

- Mohammed Essam Megahed (202301712)
- Ibrahim Atef (202301058)
- Hany Mohammed (202302380)

## Application domain: Retail Orders and Product Search

The core model is `customer`, `product`, `orders`, `lineitem` (order lines),
and `inventory`. The small demo uses `orders` and `orders_col` in the SQL
engine, writes order and `inventory` records together through the transaction
API, and searches a small product catalog by description using exact top-k
cosine similarity. The TPC-H benchmark uses `customer`, `orders` and `lineitem`
as a larger workload in the same retail domain. It does not model inventory or
run the product search. See the [retail scenario](docs/final-report.md#retail-scenario)
for the schema, sample records, SQL, and object-store example.

## Repository layout

    dbms/
      storage/    paged storage engine, buffer pool (LRU/FIFO), row and columnar page layouts
      index/      B+ Tree, LSM Tree, workload-based index selector
      query.py    SQL front end: parse, plan, execute over column batches
      sql/        parser, vectorized operators, cost-based planner, executor
      orm.py      ORM layer over the same parameterized statements
      tx/         transactions: MVCC version store, lock manager, WAL, recovery
      dist/       sharding, replication, Raft, two-phase commit, vector search
    demo/         run_demo.py: one command through all six milestones
    tools/        make_architecture.py: regenerates docs/architecture.svg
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
    python3 benchmarks/bench_queries.py   # TPC-H Q1, Q3, Q6 at scale 0.01
    python3 benchmarks/bench_transactions.py
    python3 benchmarks/bench_distributed.py

Run the whole system end to end:

    python3 demo/run_demo.py
    python3 benchmarks/make_report.py   # rebuilds docs/benchmark-results.md
    python3 benchmarks/make_charts.py   # rebuilds the labeled charts in docs/charts/

(or `sh run_benchmarks.sh` for all of the above; allow a few minutes).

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
| M3 | Query Processing Engine: SQL front end with bound parameters, ORM layer, vectorized executor, three join algorithms, cost-based optimizer with plan selection and EXPLAIN, declared TPC-H subset (Q1, Q3, Q6) | Implemented - docs/milestone3-query.md |
| M4 | Transaction and Recovery System: MVCC with four isolation levels, strict 2PL with deadlock detection, CRC32 write-ahead log, analysis/redo/undo recovery, checkpoints | Implemented - docs/milestone4-transactions.md |
| M5 | Distributed Layer: consistent-hash sharding with replication and repair, Raft leader election and log replication, two-phase commit, exact top-k vector search | Implemented - docs/milestone5-distributed.md |
| M6 | Full System Integration: one demo command walks storage, indexes, queries, transactions, recovery and the distributed layer; integration test; reproducibility pass | Implemented - docs/milestone6-integration.md |

Measured results for M1 and M2: docs/benchmark-results.md.

