# Milestone 2: Advanced Indexing System

## What is implemented

* **B+ Tree** (`dbms/index/btree.py`). Each node is one 4 KB page in the
  index file, cached by its own buffer pool, so the tree persists across
  restarts. Equality lookup returns all rids for a key (duplicates
  supported); range lookup walks the leaf chain. The tree is connected
  to the storage engine: rids returned by a lookup are resolved to full
  records through `fetch_by_rid`.
* **LSM Tree** (`dbms/index/lsm.py`). Inserts land in a memtable and are
  flushed to sorted runs (SSTables); runs are compacted when too many
  accumulate. Lookups merge the memtable and all runs. Built for
  write-heavy workloads.
* **Workload-based index selection** (`dbms/index/selector.py`).
  Documented rule: any meaningful share of range reads forces the B+
  Tree; otherwise read-heavy workloads get the B+ Tree and write-heavy
  workloads get the LSM Tree. The query layer tracks per-column workload
  counters and, after a column has been queried repeatedly without an
  index, automatically builds the index the rule recommends (the plan
  shows `auto_created_index`). `CREATE INDEX ... USING btree|lsm`
  overrides the choice.
* **Object storage path** (`dbms/object_storage.py`). Oversized values
  are stored content-addressed outside the paged table files; pages keep
  a small reference and the engine resolves it transparently on read.
* **Encryption hook** (`dbms/encryption.py`). The engine calls the hook
  on every page write (encrypt) and read (decrypt). A demonstration
  cipher is included to exercise the hook; tests verify pages on disk do
  not contain plaintext while reads return correct data.

## Indexed queries

`SELECT ... WHERE col = v` uses the column's index when one exists
(B+ Tree or LSM Tree). `SELECT ... WHERE col BETWEEN a AND b` uses the
B+ Tree leaf chain; with only an LSM index present it falls back to a
scan and the plan says so. Every query returns a plan with the access
path, rows returned, pages read and elapsed time.

## Verifying

    python3 -m unittest discover -s tests

Index tests check B+ Tree and LSM Tree results against a Python
reference on thousands of random keys, range correctness, duplicate
keys, persistence across reopen, compaction, the selection rule, object
storage round-trips and the encryption hook. Query tests check that
scan and index plans return identical rows, that indexes stay in sync on
insert, and that auto-indexing kicks in.

Benchmarks: docs/benchmark-results.md (sections 3 and 4).
