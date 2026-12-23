# Integrated DBMS extension — Retail Orders and Product Search

## Data flow

```text
Transactional write API -> MVCC visibility / row locks -> checksummed WAL
                                         |
                             committed page projection
                                         |
                       StorageEngine -> B+ Tree / LSM Tree
                                         |
             bound SELECT -> planner -> vectorized executor -> result

Distributed API -> consistent hash -> coordinator (durable 2PC decision)
                                        |             |
                                   shard A Raft   shard B Raft
                                   3 replicas     3 replicas

Product write -> embed text -> MVCC row (id, description, category, price,
                                vector, encoder ID, dimension) -> WAL
Search -> query embedding + SQL filter over transaction-visible pages
       -> IVF inverted lists -> cosine ranking -> top-k filtered IDs
```

## Design rationale and guarantees

The original smoke demo exercised modules independently. The new local
wrapper connects MVCC version visibility directly to the M1 paged storage
and M3 SQL engine. The WAL remains authoritative; committed row pages and
their indexes are a durable **derived** representation, reconstructed on
open or after a write transaction. READ COMMITTED read-only queries access
those pages directly; snapshots with uncommitted writes or older visibility
materialize private pages. This avoids mixing dirty pages with another
transaction's reads. Layout/index definitions are recorded in physical.json.
The SQL planner may select a scan for tiny tables even when an index exists.
SQL writes are intentionally exposed as transactional Python methods; DDL
and index creation occur outside transactions. Rebuilding pages costs O(n)
per commit, appropriate for a teaching implementation, not production.

The distributed wrapper uses the existing consistent-hash ring to choose the
logical shard. Each shard runs a separate simulated Raft consensus group.
A prepare records an intent in a quorum-replicated log, 2PC records the
decision with fsync and atomic replacement, and each participant commits
the batch through its group. A read checks all recorded decisions and refuses
to expose a partially completed transaction while a participant is unavailable.
On process restart the durable coordinator decisions recreate committed writes
in new Raft groups. This is a synchronous, single-process teaching simulator,
not a deployment of networked replicas or fully persistent Raft: Raft logs,
votes and terms themselves are not persisted across process restart. The
distributed key/value interface remains distinct from the local SQL engine;
the retail demo transfers the same committed order/inventory values, but
it is not a transparent distributed SQL transaction or a global atomic
transaction spanning local WAL and remote consensus.

The vector bonus uses a pretrained **sentence-transformers/all-MiniLM-L6-v2**
adapter (384 dimensions) when explicitly selected. A deterministic 64-dimensional
hash fixture is shipped for network-free testing, not as a learned semantic
model. Vectors and model metadata are stored with their source product in
the same atomic MVCC row. Updating a description regenerates the vector;
deleting a product removes it from visible snapshots. IVF uses spherical
k-means and inverted lists, and exact cosine reranking of candidate IDs.
Structured filters run through the same SQL interface with bound parameters.
An index is rebuilt from the transaction's visible embeddings every search;
no independently persisted stale index is possible. This is intentionally
simple and potentially expensive for large catalogs. An incremental on-disk
index and query cache are future improvements. The search function expects
trusted SQL predicate syntax and parameterized values; arbitrary SQL generation
from uncontrolled user strings is not supported.

## Validation

Run `python3 -m unittest discover -s tests -v` and
`python3 demo/full_system.py`. New tests cover a committed retail order with
inventory update, historical snapshot visibility, repeated updates in a single
transaction, SQL JOIN after WAL restart with an interrupted transaction,
index metadata recovery, cross-shard commit and rejection, isolated leader
replacement, restart replay, hybrid SQL filters, updated/deleted product
vectors and an interrupted vector insertion. The original milestone tests
are retained. See integration-results.md and benchmarks/results/full_integration.json
for repeatable measurements and raw timings.

## Known limitations

- Original MVCC scope remains row-level locking (no predicate/range locks);
  do not claim full ANSI serializable behavior for phantom predicates.
- Page rebuild is expensive; no transactional SQL UPDATE/DELETE grammar.
- Single-process consensus and transactions, not real network deployment.
- 2PC blocks when a committed participant loses quorum; no automatic
  timeout-based reversal of an already durable decision.
- Vector ranking with fixture embeddings tests machinery, not semantic accuracy.
  Actual MiniLM inference has not been run in the supplied offline environment.
- ANN measures synthetic vectors separately from model inference; build cost
  is not included in retrieval-only latency. SQL snapshot and IVF rebuilding
  must be added for production end-to-end latency.
- Existing component baseline results are preserved from the original
  repository; integrated experiment results are newly measured.
- Contribution details should be confirmed by each team member; no new
  individual attribution is inferred.
