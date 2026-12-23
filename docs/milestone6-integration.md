# Milestone 6 — Full System Integration

Status: implemented. One command runs the whole system, the test suite covers
every milestone, and every number in the documentation comes from a benchmark
script whose output is checked in.

## What the milestone asks for, and where it is

| Requirement (course brief, p.4 / rubric p.12) | Where |
| --- | --- |
| All mandatory components work together in one end-to-end scenario | `demo/run_demo.py`, `tests/test_integration.py` |
| Reproducibility: README, automated tests, scripts, tagged submission | `README.md`, `tests/`, `benchmarks/` |
| Formal report | this document plus the per-milestone documents |
| Final demonstration | `python3 demo/run_demo.py` |

## One command, the whole system

    python3 demo/run_demo.py

It creates temporary stores and walks the Retail Orders and Product Search scenario through:

1. **M1 storage** — 2,000 rows written in both row and columnar layouts through
   the paged engine and the buffer pool, with hit/miss counters printed.
2. **M2 indexes** — the same lookup answered by a full scan and then by a
   B+ Tree index, with both times and access paths printed.
3. **M3 query processing** — a grouped, sorted aggregate over the table and a
   join between the row layout and the columnar layout, each with its plan.
4. **M4 transactions** — order placement changes the order and inventory records
   together. A rollback and a reopen show that unsuccessful orders do not change stock.
5. **M5 distributed layer** — 200 keys sharded over three nodes with two
   replicas, a read that survives its primary failing, keys written while a
   node was down, replica repair, a Raft election and replicated entry, a
   two-phase commit that succeeds and one that aborts on a no vote, and an
   exact top-2 cosine search over demo product descriptions.

Sample output from the checked-in run:

    [ok] M1 storage: 2,000 rows in row and columnar layouts, buffer pool 19959 hits / 36 misses, policy LRU
    [ok] M2 indexes: same 40 rows from full_scan (6.396 ms) and index:btree (1.393 ms)
    [ok] M3 queries: 2 groups, top sort(keys=total desc)  est_rows=2 est_cost=4000, 7.815 ms
    [ok] M3 joins: row-layout joined to columnar on id: 5 rows, plan join:hash_join
    [ok] M4 transactions: orders [9001], product 101 stock 8; order 9002 rolled back
    [ok] M4 recovery: orders [9001], product 101 stock 8; 2 aborted or unfinished transactions skipped
    [ok] M5 sharding: 200 keys over 3 shards {'s1': 125, 's2': 153, 's3': 122}, read after failing s2 still returned 7, 46 keys repaired
    [ok] M5 raft: leader n0 elected after 5 ticks, entry applied on 3 of 3 nodes
    [ok] M5 commit: two-phase commit decided commit with both shards, abort when one voted no (a=1, b=2)
    [ok] M5 vectors: exact top-2 cosine for 'wireless headphones with noise cancellation over the ear': 101 Wireless noise cancelling over ear headphones with Bluetooth (1.0000); 102 Bluetooth wireless earbuds with active noise cancellation (0.8660)

The demo exits non-zero if any step fails, so it works as a smoke test as well
as a demonstration. `tests/test_integration.py` runs it twice and checks that
all ten steps report success both times.

## Architecture

    query front end (dbms/query.py, dbms/orm.py)
        parser -> planner -> executor        (dbms/sql/)
        batch operators: scan, index scan, filter, project,
        hash / nested-loop / sort-merge join, hash aggregate, sort, limit
    storage engine (dbms/storage/)           pages, buffer pool, row + columnar
    indexes (dbms/index/)                    B+ Tree, LSM Tree, selection rule
    transactions (dbms/tx/)                  MVCC versions, locks, WAL, recovery
    distributed (dbms/dist/)                 shards, replicas, Raft, 2PC, vectors
    demo/run_demo.py                         one path through all of the above

Component boundaries: the query engine reads tables through the storage
engine's `scan` / `fetch_by_rid` and through the index objects; it never
touches page bytes. The transaction layer owns its own version store and WAL
(see `docs/milestone4-transactions.md` for why it does not reuse M1 row
pages). The distributed layer wraps shard stores and a Raft state machine and
does not reach into the query engine.

## Reproducibility

Every command below was run from a clean copy of the repository (only the
generated TPC-H data directory excluded) before this document was written:

| Command | Result |
| --- | --- |
| `python3 -m unittest discover -s tests` | 102 tests, OK |
| `python3 demo/run_demo.py` | 10 of 10 steps ok, exit 0 |
| `python3 benchmarks/bench_queries.py` | writes `benchmarks/results/queries.json` (builds the scale 0.01 dataset first, about two minutes cold) |
| `python3 benchmarks/bench_transactions.py` | writes `benchmarks/results/transactions.json` |
| `python3 benchmarks/bench_distributed.py` | writes `benchmarks/results/distributed.json` |

The clean-copy run reproduced the checked-in numbers within noise:
recovery of 2,000 rows 12.62 ms against 12.55 ms, two-phase commit 11,820 tx/s
against 11,730 tx/s.

## Results in one table

All figures are means over five measured runs after one warm-up run, on the
machine recorded in each JSON file.

| Milestone | Measurement | Result | Source |
| --- | --- | --- | --- |
| M1 | Buffer pool hit rate, row vs columnar scan, insert throughput | see `docs/benchmark-results.md` | `benchmarks/results/buffer_pool.json`, `layouts.json` |
| M2 | B+ Tree vs LSM build, lookup and range latency, indexed vs full scan | see `docs/benchmark-results.md` | `benchmarks/results/indexes.json` |
| M3 | TPC-H Q1 / Q3 / Q6 at scale 0.01 | 1568.6 / 1640.2 / 1371.8 ms | `benchmarks/results/queries.json` |
| M3 | Hash vs sort-merge vs nested loop join | 16.22 / 17.39 / 64.58 ms | `benchmarks/results/queries.json` |
| M4 | Concurrent updates | 6229 tx/s | `benchmarks/results/transactions.json` |
| M4 | Deadlock detection | 0.47 ms, one abort per round | `benchmarks/results/transactions.json` |
| M4 | Recovery of 2,000 rows | 12.55 ms | `benchmarks/results/transactions.json` |
| M5 | Exact top-10 vector search, 20,000 vectors | 109.16 ms | `benchmarks/results/distributed.json` |
| M5 | Sharded 1,000 writes + 1,000 reads | 14.78 ms healthy, 14.35 ms with a shard down | `benchmarks/results/distributed.json` |
| M5 | Raft writes | 41,062 writes/s | `benchmarks/results/distributed.json` |
| M5 | Two-phase commit | 11,730 commits/s | `benchmarks/results/distributed.json` |

## Known limits across the system

* The transactional tables and the non-transactional tables are two paths with
  the same schema but different stores; there is no single API that runs a
  query through MVCC yet.
* Raft state is in memory and the shard map is replicated primary-copy, not
  through Raft.
* No `UPDATE` or `DELETE` through the SQL front end; the transaction API is
  the Python API in `dbms/tx`.
* No NULLs, no `OR` predicates, equi-joins only.
* Vector search is exact and single-node.

## Team contributions

The repository, the milestone documents and the measurement scripts record the
work as delivered. Individual contribution statements belong to the team and
are completed at submission: Mohammed Essam (storage engine, indexes, query
engine, transactions, distributed layer, benchmarks and documentation as
recorded in the commit history), with the team members named in the README.
