# Milestone 5 — Distributed Layer

Status: implemented. Consistent-hash sharding with replication and failover,
Raft leader election and log replication, two-phase commit across shards, and
the exact top-k vector-search baseline. Code in `dbms/dist/`.

## What the milestone asks for, and where it is

| Requirement (course brief, p.4 / rubric p.12) | Where |
| --- | --- |
| Sharding and replication | `dbms/dist/shard.py` (`ShardedStore`, `Shard`) |
| Raft consensus | `dbms/dist/raft.py` (`Node`, `Cluster`) |
| Two-phase / consensus-based commit | `dbms/dist/twopc.py` (`Coordinator`, `Participant`) |
| Exact top-k vector baseline | `dbms/dist/vector.py` (`VectorTable`) |
| Node-failure, replication and timing tests | `tests/test_distributed.py`, `benchmarks/bench_distributed.py` |

## Sharding and replication

Keys are placed on a consistent-hash ring of 32 virtual nodes per shard
(SHA-256 of `shard#vnode`), so a key's home shard changes for only a fraction
of keys when the ring changes. Each key is written to its primary and to the
next shard on the ring, which gives two replicas with three shards.

* `put` writes to every live replica and reports which ones took the write; if
  every replica for a key is down it raises instead of pretending to succeed.
* `get` reads the primary, or the first live replica when the primary is down.
* `fail(name)` / `restore(name)` simulate a node going away and coming back.
* `repair()` copies every key the live replicas hold onto replicas that missed
  it while they were down, and returns how many keys it fixed.

## Raft

Implemented: terms, randomised election timeouts, `RequestVote` and
`AppendEntries` with the log-consistency check, leader heartbeats, per-follower
`next_index` / `match_index`, majority commit, and applying committed entries to
a key-value state machine. Time is explicit — tests and the benchmark call
`tick()` — so a partition is a deliberate act and runs are reproducible.
`Cluster.block(a, b)` drops every message between two nodes.

Not implemented, and stated as such: snapshots and log compaction, membership
changes, pre-vote, and persistence of term/vote to disk.

## Two-phase commit

The coordinator writes its decision to `decisions.pkl` before acting on it,
asks every participant to prepare (staging the writes), and then commits all of
them or aborts all of them. One no vote, or one participant that never answers,
aborts the whole transaction. `Coordinator.recover()` re-sends every recorded
decision with its writes, so a coordinator that restarts finishes what it
promised instead of leaving participants in doubt.

## Exact top-k vector search

`VectorTable` stores fixed-dimension vectors and answers a query by comparing
the query against every stored vector: cosine similarity (highest first) or
Euclidean distance (lowest first). It is the required exact baseline; the
benchmark measures its latency against the row count so an approximate index
has an honest reference to be compared with.

## Measured results

`python3 benchmarks/bench_distributed.py`, one warm-up and five measured runs
on the machine recorded in `benchmarks/results/distributed.json`:

| Measurement | Result |
| --- | --- |
| Exact top-10 over 1,000 vectors (32 dimensions) | 5.20 ± 0.08 ms |
| Exact top-10 over 5,000 vectors | 27.34 ± 0.24 ms |
| Exact top-10 over 20,000 vectors | 109.16 ± 0.73 ms |
| 1,000 sharded writes + 1,000 reads, all shards up | 14.78 ± 0.21 ms |
| Same workload with one of four shards down | 14.35 ± 0.12 ms |
| Replica repair after a shard returns | 20.14 ± 0.20 ms, 201 keys copied |
| Raft: leader election | 5 ticks |
| Raft: client writes replicated and applied | 41,062 ± 837 writes/s |
| Two-phase commit, two participants | 11,730 ± 138 commits/s |
| Two-phase commit with one no vote | 200 of 200 transactions abort |

The exact search scales linearly with the number of stored vectors, which is
the expected result for a full scan and the baseline an ANN index must beat.

## Tests

`tests/test_distributed.py` (18 tests):

* vector: cosine and Euclidean ordering, `k` larger than the row count,
  dimension mismatch, removal.
* sharding: keys spread over shards, reads and writes survive a failed shard,
  repair fills a replica that missed writes, every replica down raises.
* Raft: exactly one leader is elected, a write replicates and applies on a
  majority, a partitioned leader cannot commit, followers reject client writes,
  and the cluster returns to one leader after a partition heals.
* two-phase commit: all commit together, one no vote aborts everywhere, a
  recorded decision is replayed after a coordinator restart.

## Known limits

* Replication is primary-copy, not Raft-replicated: Raft runs as its own state
  machine next to the shard map rather than replicating the shard stores.
* No automatic failover promotion: `repair()` and `restore()` are explicit.
* Raft state (term, vote, log) is in memory; a restart starts a fresh term.
* Vector search is exact and single-node; there is no distributed top-k merge
  and no approximate index (that is the optional bonus milestone).
