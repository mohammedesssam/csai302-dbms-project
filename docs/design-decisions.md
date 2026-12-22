# Design decisions

Written before implementation, following the "Before Implementation
Begins" table in the course project guide.

| Topic | Decision |
| --- | --- |
| Language and runtime | Python 3.10+, standard library only. No external packages are needed to build, run, test or benchmark the system. |
| Storage format | Custom paged format. Tables are stored in 4 KB pages inside table files (`<table>.rows` for row layout, `<table>.c_<column>` per column for columnar layout). Page layouts are defined in `dbms/storage/page.py`. Table metadata lives in `<table>.meta.json`. CSV may be used to import or generate data, but the engine itself only reads and writes its own pages. |
| Supported query subset | `CREATE TABLE`, `INSERT INTO ... VALUES` (multi-row, optional column list), `CREATE INDEX`, and `SELECT` with joins, `AND`ed predicates (`= <> < <= > >= BETWEEN IN`), `GROUP BY` with `COUNT/SUM/AVG/MIN/MAX`, `ORDER BY` and `LIMIT`. Every statement accepts `?` or `:name` parameters. Grammar in `dbms/sql/parser.py`, docs in `docs/milestone3-query.md`. |
| TPC-H scope | Q1, Q3, Q6 at scale 0.01 (customer 1,500; orders 15,000; lineitem 59,930), generated deterministically by `benchmarks/tpch.py` (seed 2026) because dbgen is not distributed with the course. Correctness is checked against a plain-Python reference for each query. |
| Transaction scope | Out of scope for Milestones 1 and 2 (Milestone 4). |
| Distributed scope | Out of scope for Milestones 1 and 2 (Milestone 5). |
| Measurement plan | Benchmarks live in `benchmarks/` and write raw JSON to `benchmarks/results/`; `benchmarks/make_report.py` turns the JSON into docs/benchmark-results.md. Every experiment uses 1 warm-up run and 5 measured runs, a fixed seed, and reports mean, standard deviation, median and p95, plus machine specs. Buffer pool: three 100k-request traces (hot set, uniform, cyclic scan), 32 frames, LRU vs FIFO. Layouts: 20,000 records x 8 columns, cold-cache scans, 2-column projection, point fetches, insert throughput, disk size. Indexes: B+ Tree vs LSM Tree build, size, point and range latency, read-heavy and write-heavy mixes, LSM read amplification, and indexed vs full-scan queries through the query layer. |
| Value types and limits | Columns are `int` (64-bit), `float` or `str` (text). NULL is not supported and is rejected. Text longer than 2,000 UTF-8 bytes, or any record that would not fit one 4 KB page, is moved to the object store. There is no UPDATE or DELETE in Milestones 1 and 2 (insert, scan and fetch by row id only). |

## Layout choice per table

`CREATE TABLE ... WITH LAYOUT row|columnar` picks the physical layout.
Row layout is the default. The choice is per table, and both layouts are
served by the same buffer pool and the same query layer.

