# Milestone 4 — Transaction and Recovery System

Status: implemented. MVCC with four isolation levels, strict two-phase row
locking with deadlock detection, a checksummed write-ahead log, and recovery
with analysis, redo and undo phases. Code in `dbms/tx/`.

## What the milestone asks for, and where it is

| Requirement (course brief, p.4 / rubric pp.11-12) | Where |
| --- | --- |
| MVCC with various isolation levels | `dbms/tx/engine.py` (`Version`, `_visible`, `_is_committed`) |
| WAL and ARIES-based recovery | `dbms/tx/wal.py`, `Database.recover()` |
| Lock manager with deadlock detection | `dbms/tx/lock.py` |
| Concurrency tests and documented isolation behaviour | `tests/test_transactions.py`, `benchmarks/bench_transactions.py` |

## Storage choice, stated plainly

The transaction layer keeps its own MVCC version store, and the write-ahead
log is its durable record; a checkpoint writes committed state to
`snapshot.pkl` and cuts the log. It does **not** reuse the M1 row pages,
because an M1 page holds exactly one version of a row and MVCC needs a version
chain per row. The M1 page engine stays the storage path for the
non-transactional tables that M2 and M3 query. Tables, column types and value
validation are the same in both paths, so a transactional table can be exported
to the M1 engine without conversion.

## Multi-version concurrency control

An update does not overwrite: it closes the visible version (`xmax = txid`)
and appends a new version (`xmin = txid`). A delete only sets `xmax`. A
version is visible to a transaction when its creator is visible and its
deleter is not:

    if version.xmin == tx.txid:        visible unless the transaction deleted it
    if not committed(version.xmin):    invisible
    if version.xmax == 0:              visible
    if version.xmax == tx.txid:        invisible (deleted by this transaction)
    if committed(version.xmax):        invisible
    otherwise:                         visible

`committed(txid)` depends on the isolation level: READ UNCOMMITTED accepts any
writer, READ COMMITTED checks the live commit set, REPEATABLE READ and
SERIALIZABLE check the snapshot taken at `begin()`.

| Isolation level | Reads | Writes | Effect |
| --- | --- | --- | --- |
| READ UNCOMMITTED | see uncommitted versions | row locks | dirty reads allowed, documented as such |
| READ COMMITTED | see only committed versions as of each statement | row locks | no dirty reads, non-repeatable reads possible |
| REPEATABLE READ | snapshot at `begin()` | row locks | repeatable reads |
| SERIALIZABLE | snapshot plus shared row locks held to commit | row locks | readers block writers, conflicts serialise |

## Locking and deadlocks

Shared locks for reads under SERIALIZABLE, exclusive locks for every write,
and both held until commit or abort (strict two-phase locking). Under READ
COMMITTED and REPEATABLE READ, reads do not take locks at all: MVCC gives them
a consistent version, so readers never block writers.

A request that cannot be granted waits on a condition variable. Every time a
waiter wakes, `LockManager.detect()` walks the wait-for graph from that
transaction; a cycle means deadlock, and the youngest transaction in the cycle
is marked as the victim. The victim's own waiter sees the mark, aborts itself
(releasing its locks) and raises `Deadlock` to the caller, so the rest of the
cycle proceeds.

## Write-ahead log and recovery

`wal.log` holds length-prefixed, CRC32-checked pickle records: `create`,
`begin`, `insert`, `update`, `delete`, `commit`, `abort`. Every change is
appended and flushed before it is applied in memory, and `commit` is forced
with `fsync`. A torn tail (a crash in the middle of a write) fails its CRC and
is cut on the next open instead of being trusted.

Recovery is the classic three phases:

1. **Analysis** — scan the log, collect started and finished transactions.
2. **Redo** — replay every record of a committed transaction in log order;
   `create` records are always replayed.
3. **Undo** — losers are undone by omission: nothing they wrote is applied, so
   their work never reaches the recovered state. `recover()` returns how many
   records it read, redid and undid.

A checkpoint writes the committed state to `snapshot.pkl` and truncates the
log, so recovery after a checkpoint only replays what happened since.

## Measured results

`python3 benchmarks/bench_transactions.py`, one warm-up and five measured runs
on the machine recorded in `benchmarks/results/transactions.json`:

| Measurement | Result |
| --- | --- |
| Concurrent updates, 4 threads × 50 transactions over 4 rows | 6229.3 ± 214.3 committed transactions/s (32.1 ± 1.1 ms per round) |
| Deadlock round (two transactions locking two rows in opposite order) | 0.47 ± 0.01 ms, exactly 1 abort and 1 commit per round |
| Recovery of 2,000 logged rows | 12.55 ± 2.22 ms |

## Tests

`tests/test_transactions.py` (14 tests):

* durability: commit survives reopen; abort leaves nothing; a transaction
  that never commits is not applied after a crash; checkpoint keeps committed
  state; a torn WAL tail is ignored.
* isolation: READ COMMITTED hides uncommitted writes, READ UNCOMMITTED sees
  them, REPEATABLE READ keeps its snapshot, SERIALIZABLE blocks a competing
  writer until commit, deletes stay invisible until commit.
* locking: a deadlock produces exactly one victim and one survivor; locks are
  released at commit.
* concurrency: 4 threads × 25 increments keep the total exact.
* recovery: `recover()` reports the records it replayed.

## Known limits

* No group commit: every commit forces the log, which is why throughput is
  thousands, not tens of thousands, of transactions per second.
* No `UPDATE`/`DELETE` through the M3 SQL front end yet; the transactional API
  is the Python API in `dbms/tx`.
* Checkpoints are full snapshots, not fuzzy checkpoints.
* Deadlock detection runs per waiter, not on a background timeout thread.
* Serializable isolation uses reader locks; there is no predicate locking, so
  phantom protection is limited to row locks.
