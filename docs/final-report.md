# CSAI302 course project — final technical report

Custom database management system built across six milestones.
Zewail City of Science and Technology, Fall 2026.
Team: Mohammed Essam Megahed (202301712), Ibrahim Atef (202301058), Hany Mohammed (202302380).

This document is the single technical report the brief asks for. The four
milestone documents it draws on (`docs/milestone3-query.md`,
`docs/milestone4-transactions.md`, `docs/milestone5-distributed.md`,
`docs/milestone6-integration.md`) hold the finer detail; every number below
comes from a benchmark script whose output is checked into
`benchmarks/results/`.

## 1. Abstract and objectives

The project is a database engine written from scratch in Python: paged
storage with a buffer pool, row and columnar layouts, B+ Tree and LSM Tree
indexes, a cost-based query engine over column batches, MVCC transactions with
write-ahead logging and recovery, and a distributed layer with sharding,
replication, Raft consensus, two-phase commit and exact vector search. Nothing
is built on an existing database: the pages, the indexes, the query plans, the
log and the consensus code are ours.

The objective was one system that grows through the milestones rather than six
disconnected demos, and evidence that each part works and how fast it is.
The application domain is **Retail Orders and Product Search**.

## 2. Scope, requirements and assumptions

* **Language and runtime.** Python 3.10+, standard library only. No package is
  needed to build, test or benchmark the system.
* **Storage format.** Fixed 4 KB pages in table files; metadata in JSON;
  page layout in `dbms/storage/page.py`.
* **Query subset.** `CREATE TABLE`, `INSERT`, `CREATE INDEX`, and `SELECT`
  with joins, `AND`ed predicates (`= <> < <= > >= BETWEEN IN`), `GROUP BY`
  with `COUNT/SUM/AVG/MIN/MAX`, `ORDER BY`, `LIMIT`, and bound parameters
  (`?` or `:name`).
* **TPC-H scope.** Q1, Q3, Q6 at scale 0.01, from the deterministic generator
  in `benchmarks/tpch.py` (seed 2026), because dbgen is not distributed with
  the course.
* **Transaction scope.** Four isolation levels, strict two-phase row locking,
  a checksummed WAL and analysis/redo/undo recovery.
* **Distributed scope.** Three to four nodes, consistent-hash sharding with two
  replicas, Raft for leader election and log replication, two-phase commit
  across shards, exact top-k vector search.
* **Assumptions.** Single machine, single process, one writer path per table,
  no NULLs, equi-joins only, dates stored as ISO text so lexicographic order
  equals date order.

### Retail scenario

| Core table | Fields and sample record |
| --- | --- |
| `customer` | `customer_id`, `name`, `region`: `(7, 'Demo Customer', 'north')` |
| `product` | `product_id`, `description`, `image_oid`: `(101, 'Wireless noise cancelling over ear headphones with Bluetooth', oid)` |
| `orders` | `order_id`, `customer_id`, `order_date`, `amount`: `(9001, 7, '2026-12-23', 1598.00)` |
| `lineitem` | `order_id`, `product_id`, `quantity`, `unit_price`: `(9001, 101, 2, 799.00)` |
| `inventory` | `product_id`, `stock`: `(101, 10)` before order 9001, `(101, 8)` after commit |

The table describes the proposed application model and synthetic sample records,
not a deployed schema. In the smoke demo, the paged SQL engine runs `orders(id,
customer, amount, region)` and its columnar mirror `orders_col`. A separate
MVCC store uses `orders(id, customer_id, product_id, quantity)` and
`inventory(product_id, stock)` for the order transaction. The product fixtures
are Python records, indexed in M5's `VectorTable`, not rows in the SQL demo.
The TPC-H benchmark is a larger workload in the same retail domain: `customer`,
`orders`, and `lineitem` are real tables in that benchmark, while `l_partkey`
identifies the product without a separate product catalog in the tested subset.
It is not the dataset the smoke demo loads.

**Three representative SQL queries.** These use the actual paged SQL demo schema:

```sql
-- Customer order history: compare this before and after the B+ Tree index.
SELECT id FROM orders WHERE customer = 7;

-- Order count and total sales by region.
SELECT region, count(*) AS n, sum(amount) AS total
FROM orders GROUP BY region ORDER BY total DESC;

-- Verify equivalent keys across the two physical layouts for sample orders.
SELECT o.id, o.amount FROM orders o
JOIN orders_col c ON o.id = c.id WHERE o.id < 5;
```

TPC-H Q1, Q3, and Q6 exercise related retail analytics at scale: line-item
rollups, order revenue by customer segment and dates, and the revenue effect
of a discount range. The app's product-description query uses M5's same exact
cosine search. It embeds both the query and the catalog descriptions using six
binary word-group features, not a trained embedding model. The demo query
`wireless headphones with noise cancellation over the ear` ranks products
101 and 102 first, at cosine scores 1.0000 and 0.8660.

**Multi-record transaction.** The demo acquires the row lock on product 101's
inventory, checks that stock is sufficient, inserts order 9001 for two units,
and updates stock from 10 to 8 within the same transaction. It rolls back a
second order and leaves a third unfinished before reopening the database.
WAL recovery keeps order 9001 and stock 8 and excludes both unsuccessful orders.
This uses the Python MVCC API, not SQL `UPDATE`.

**Object storage example.** Keep product image bytes in the existing local
`ObjectStore` and only their object ID in `product.image_oid`. The engine
returns a content-addressed ID; reading it back returns the original bytes.
For example, with `db` bound to the paged SQL demo's `Database`:

```python
image = b'<svg xmlns="http://www.w3.org/2000/svg"><circle r="8"/></svg>'
objects = db.engine.objects
image_oid = objects.put(image)
assert objects.get(image_oid) == image
```

Here the catalog would store `image_oid`; the example does not add a product
images table or call an external object-storage service.

## 3. Architecture

![Architecture](architecture.svg)

The same picture as text, for readers of the plain repository:

    SQL front end / ORM          dbms/query.py, dbms/orm.py
      parser -> planner -> executor          dbms/sql/
      batch operators: scan, index scan, filter, project,
      hash / nested-loop / sort-merge join, hash aggregate, sort, limit
    indexes                      dbms/index/    B+ Tree, LSM Tree, selector
    storage                      dbms/storage/  pages, buffer pool, layouts
    transactions                 dbms/tx/       MVCC, locks, WAL, recovery
    distributed                  dbms/dist/     shards, Raft, 2PC, vectors
    demonstration                demo/run_demo.py

Component boundaries: the query engine reads tables through the storage
engine's `scan` and `fetch_by_rid` and through the index objects, never
through page bytes. The transaction layer owns its own MVCC version store with
the WAL as the durable record (see section 4.4 for why). The distributed layer
wraps shard stores and a Raft state machine and does not reach into the query
engine.

## 4. Implementation

### 4.1 M1 — storage engine

Records live in fixed 4 KB pages inside table files; a row page stores
length-prefixed records back to back, a column page stores one column's values.
Every page read and write goes through a buffer pool with a configurable
replacement policy (LRU or FIFO), and an encryption hook wraps each page write
and read. Long values move to a content-addressed object store and the page
keeps a short reference.

Measured (`benchmarks/results/buffer_pool.json`, `layouts.json`): the 80/20
hot-set trace at 32 frames gives LRU a 68.31 % hit rate and 31,694 page reads
over 100,000 requests; row layout inserts 22,286 records/s and uses 41.33 KB of
disk per 1,000 records. Full tables and charts: `docs/benchmark-results.md`.

### 4.2 M2 — indexing

A B+ Tree with page-per-node nodes, duplicate keys and a leaf chain for range
scans; an LSM Tree with a memtable, sorted runs and compaction; and a
documented selection rule: any meaningful share of range reads forces the
B+ Tree, otherwise reads-favouring workloads take the B+ Tree and write-heavy
workloads take the LSM Tree. Indexes persist, survive reopen and stay in sync
on insert.

Measured (`benchmarks/results/indexes.json`): building a B+ Tree over 20,000
entries takes 1,143 ms and the index occupies 260 KB; indexed lookups are
compared with full scans under read-heavy and write-heavy mixes in the same
file.

### 4.3 M3 — query processing engine

A real SQL front end with a hand-written parser, a cost-based planner and a
vectorized executor.

* **Interface.** Grammar in `dbms/sql/parser.py`. Values are bound: `?` and
  `:name` become literals before planning, so no value can change a statement's
  meaning. `dbms/orm.py` exposes the same statements as a small ORM
  (`insert`, `where(price__gte=...)`, `order_by`, `limit`, `join`, `select`).
* **Vectorized execution.** Rows travel as column batches of 1,024; a filter
  computes one mask per batch and slices each column once.
* **Joins.** Nested loop, hash and sort-merge, all returning identical rows.
* **Optimizer.** Table statistics (rows, distinct values, ranges), a cost model
  for scans (sequential vs index, with random-fetch weighting) and for joins,
  and plan selection that is visible through `EXPLAIN` (ASCII tree, plus a
  Mermaid renderer).
* **TPC-H.** Q1, Q3 and Q6 at scale 0.01, each checked against an independent
  plain-Python implementation of the same query.

Measured (`benchmarks/results/queries.json`, 1 warm-up + 5 runs):

| Query | Plan | Mean ± stdev | Rows | Est. rows |
| --- | --- | --- | --- | --- |
| Q1 | full scan + hash aggregate + sort | 1568.6 ± 47.7 ms | 6 | 3 |
| Q3 | two hash joins + aggregate + sort + limit | 1640.2 ± 28.2 ms | 10 | 10 |
| Q6 | full scan + filter + aggregate | 1371.8 ± 14.4 ms | 1 | 1 |

Join algorithms on the same query, customer 300 × orders 3,000: hash
16.22 ± 0.07 ms, sort-merge 17.39 ± 0.08 ms, nested loop 64.58 ± 0.64 ms, all
producing the same 600 rows.

### 4.4 M4 — transactions and recovery

MVCC with version chains: an update closes the visible version and appends a
new one, so readers never block writers. Four isolation levels, from READ
UNCOMMITTED through SERIALIZABLE, with visibility decided by the commit set or
by the snapshot taken at `BEGIN`. Strict two-phase locking for writes, shared
locks for reads only at SERIALIZABLE, and a wait-for graph that picks the
youngest transaction in a cycle as the deadlock victim. A CRC32 write-ahead log
is flushed before each change and forced at commit; recovery runs analysis,
redo of committed records, and undo by omission of losers; checkpoints write
`snapshot.pkl` and cut the log.

Why a separate version store: an M1 page holds exactly one version of a row,
and MVCC needs a chain per row. The transaction layer therefore owns its own
store and log, with the same schema and types, and the M1 pages remain the
path for the non-transactional tables that M2 and M3 query. This is stated in
`dbms/tx/engine.py` and `docs/milestone4-transactions.md` as a deliberate
boundary, not an oversight.

Measured (`benchmarks/results/transactions.json`): 6,229 committed
transactions/s with four threads incrementing four rows; deadlock detected and
resolved in 0.47 ms with exactly one abort per round; recovery of 2,000 logged
rows in 12.55 ms.

### 4.5 M5 — distributed layer

Consistent-hash sharding with 32 virtual nodes per shard, two replicas per key,
reads that fail over to a live replica, and an explicit `repair()` that copies
keys a returning shard missed. Raft with terms, randomised timeouts, the log
consistency check, majority commit and a state machine, plus a transport that
drops messages to simulate partitions. Two-phase commit with a decision
written to disk before any participant acts, and recovery that re-sends
recorded decisions. Exact top-k vector search by cosine or Euclidean distance.

Measured (`benchmarks/results/distributed.json`): exact top-10 over 20,000
32-dimensional vectors in 109.16 ± 0.73 ms (linear in rows, as a full scan
should be); 1,000 sharded writes plus 1,000 reads in 14.78 ms healthy and
14.35 ms with one shard down; replica repair 20.14 ms for 201 keys; Raft
41,062 writes/s with a leader elected in 5 ticks; two-phase commit
11,730 commits/s, aborting all 200 transactions when one participant votes no.

### 4.6 M6 — integration

`python3 demo/run_demo.py` demonstrates storage, indexing, query processing,
transactions, recovery, sharding, replication, consensus, two-phase commit and
vector search using small fixtures from the retail domain. The paged SQL, MVCC
and distributed components keep separate stores. The integration tests check
that the demo exits successfully and prints ten step markers. The clean-copy reproducibility pass is in
`docs/milestone6-integration.md`.

### Integration extension (latest implementation)

The earlier paragraphs describe the original component smoke demo and its
separate data stores. The added `demo/full_system.py` now exercises the same
transactional records through the original paged storage and SQL optimizer,
including an order/inventory JOIN and WAL restart after an interrupted write.
The integrated distributed API combines consistent-hash sharding, per-shard
Raft groups, and a durable two-phase decision log. The new optional vector
extension stores model-tagged embeddings in MVCC product rows, builds a custom
IVF index, and applies SQL filters before final cosine ranking.

See [extension design and limitations](integrated-extension.md) for the
architecture, physical snapshot strategy, model setup, recovery semantics,
failure boundaries and commands. See [new measured results](integration-results.md)
for actual integrated scaling, failure recovery and ANN recall/latency/throughput,
index build/size/memory, and separate fixture encoding time. The default fixture
is not a pretrained embedding model; the MiniLM path is implemented but
requires optional dependencies and model weights to run. No full networked
distributed SQL or strict serializability beyond the original row-lock scope
is claimed. Original component results below remain historical measurements.

## 5. Experimental method

Every benchmark follows the same protocol (`benchmarks/harness.py`): one
warm-up run, five measured runs, mean with standard deviation, median and 95th
percentile, a fixed seed (2026), and the machine recorded with the results
(OS, Python version, CPU, logical CPUs, concurrency). Workloads are generated
deterministically, correctness is asserted before timing, and each script
writes raw JSON to `benchmarks/results/` so the documentation quotes files
rather than memory.

## 6. Results in one table

| Milestone | Measurement | Result | Source |
| --- | --- | --- | --- |
| M1 | Buffer pool hit rate, 80/20 trace, 32 frames | LRU 68.31 % | `buffer_pool.json` |
| M1 | Row layout insert throughput | 22,286 records/s | `layouts.json` |
| M2 | B+ Tree build over 20,000 entries | 1,143 ms, 260 KB | `indexes.json` |
| M3 | TPC-H Q1 / Q3 / Q6, scale 0.01 | 1568.6 / 1640.2 / 1371.8 ms | `queries.json` |
| M3 | Hash / sort-merge / nested-loop join | 16.22 / 17.39 / 64.58 ms | `queries.json` |
| M4 | Concurrent updates, 4 threads | 6,229 tx/s | `transactions.json` |
| M4 | Deadlock resolution | 0.47 ms, one abort | `transactions.json` |
| M4 | Recovery of 2,000 rows | 12.55 ms | `transactions.json` |
| M5 | Exact top-10, 20,000 vectors | 109.16 ms | `distributed.json` |
| M5 | Sharded 1,000 writes + 1,000 reads | 14.78 ms healthy, 14.35 ms degraded | `distributed.json` |
| M5 | Raft writes | 41,062 writes/s | `distributed.json` |
| M5 | Two-phase commit | 11,730 commits/s | `distributed.json` |

## 7. Discussion

* **The optimizer earns its place on scans, not on tiny tables.** On a 300-row
  table a full scan is often the right answer; the cost model only prefers an
  index once the predicate is selective enough to pay for the descent and the
  random fetches. That is why the same query changes plan between the small
  unit-test tables and the TPC-H tables.
* **Vectorized execution is mostly about Python overhead.** Computing a mask
  once per batch and slicing columns beats a row loop, but the arithmetic in
  TPC-H Q1 (nine aggregates over three group keys) still dominates its 1.6 s,
  not the scan.
* **Hash join wins the comparison, but not by much over sort-merge** at these
  sizes; nested loop is an order of magnitude worse as expected, which is the
  evidence the rubric asks for.
* **Commit cost is the transaction bottleneck.** Forcing the log on every
  commit is what makes 6,229 tx/s the ceiling; group commit is the obvious next
  step.
* **Deadlock detection by wait-for graph is cheap** (0.47 ms per round) but it
  runs per waiter, so a pathological workload with many waiters would pay for
  the graph walk each time.
* **Exact vector search scales linearly**, which is the honest baseline: any
  approximate index has to beat 109 ms at 20,000 vectors to be worth its
  complexity.

## 8. Limitations and future work

* Transactional tables and non-transactional tables are two stores with one
  schema; a single API that runs a SQL query through MVCC does not exist yet.
* No `UPDATE` or `DELETE` through the SQL front end; the transactional API is
  the Python API in `dbms/tx`.
* No NULLs, no `OR` predicates, equi-joins only, `ORDER BY` resolves against
  the select list.
* Raft state is in memory, and the shard map is primary-copy replicated rather
  than Raft-replicated.
* Vector search is exact and single-node; there is no distributed top-k merge
  and no ANN index.
* Checkpoints are full snapshots, not fuzzy checkpoints.

## 9. Individual contributions

_To be completed by the team before submission._ The commit history on the
repository records the work as it was done; the statement below should be
written in the team's own words, member by member.

## 10. Reproducibility appendix

    git clone <repository>
    python3 -m unittest discover -s tests      # 102 tests
    python3 demo/run_demo.py                   # the whole system, one path
    python3 benchmarks/bench_queries.py        # TPC-H Q1/Q3/Q6, rebuilds the dataset
    python3 benchmarks/bench_transactions.py   # throughput, deadlock, recovery
    python3 benchmarks/bench_distributed.py    # vectors, sharding, Raft, 2PC

Each benchmark prints its summary and writes `benchmarks/results/<name>.json`;
the numbers in this report are the means from those files. The TPC-H dataset
is regenerated from seed 2026 on every run of `bench_queries.py`, so no binary
data is needed to reproduce the results.

## 11. References

* TPC-H specification, Transaction Processing Performance Council.
* M. Kleppmann, *Designing Data-Intensive Applications*, O'Reilly, 2017
  (write-ahead logging, MVCC, Raft).
* C. Mohan et al., "ARIES: A Transaction Recovery Method Using Write-Ahead
  Logging", ACM TODS, 1992.
* D. Ongaro and J. Ousterhout, "In Search of an Understandable Consensus
  Algorithm (Raft)", USENIX ATC, 2014.
* Course materials: CSAI302 lab repository, the project brief
  (`CSAI302_Project_Requirements_Rubric_Deadlines.pdf`) and lecture notes.
