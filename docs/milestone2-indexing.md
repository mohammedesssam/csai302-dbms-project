# Milestone 2: Advanced Indexing System

## What is implemented

* **B+ Tree** (`dbms/index/btree.py`). Each node is one 4 KB page in the
  index file, cached by its own buffer pool, so the tree persists across
  restarts. Equality lookup returns all rids for a key (duplicates
  supported); range lookup walks the leaf chain. Entries are stored as
  (key, rid) pairs ordered by key then rid, so a key with thousands of
  duplicates never overflows a page. The tree is connected
  to the storage engine: rids returned by a lookup are resolved to full
  records through `fetch_by_rid`.
* **LSM Tree** (`dbms/index/lsm.py`). Inserts land in a memtable and are
  flushed to sorted runs (SSTables); runs are compacted when too many
  accumulate. Lookups and range lookups merge the memtable and all runs.
  Built for write-heavy workloads; the benchmarks show its read cost
  growing with the number of runs.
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
  cipher is included to exercise the hook (its keystream depends on the
  key and on the page identity); tests verify pages and stored objects
  on disk do not contain plaintext while reads return correct data.
  The demonstration cipher is an integration point for experimentation,
  not production-grade security. Index files are not encrypted.

## Indexed queries

`SELECT ... WHERE col = v` uses the column's index when one exists
(B+ Tree or LSM Tree). `SELECT ... WHERE col BETWEEN a AND b` uses the
B+ Tree leaf chain or the LSM runs, whichever index exists. Every query returns a plan with the access
path, rows returned, pages read and elapsed time.

## Verifying

    python3 -m unittest discover -s tests

Index tests check B+ Tree and LSM Tree results against a Python
reference on thousands of random keys, range correctness, duplicate
keys, persistence across reopen, compaction, the selection rule, object
storage round-trips and the encryption hook. Query tests check that
scan and index plans return identical rows, that indexes stay in sync on
insert, and that auto-indexing kicks in.

## Known limits

* Insert and read only: no UPDATE, DELETE or NULL values.
* Indexes are flushed on close; there is no write-ahead log, so a crash
  can lose unflushed index changes (recovery is Milestone 4).
* Pickle is used for the node and record formats; it is only safe on
  files the database wrote itself.
* The selection rule is justified by range support, memory use and LSM
  read amplification; at 20,000 keys the measured LSM Tree is faster on
  point reads too (see docs/benchmark-results.md, section 3).

Benchmarks: docs/benchmark-results.md (sections 3 to 5).
