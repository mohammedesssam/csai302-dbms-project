# Milestone 1: Storage Engine Foundation

## What is implemented

* **Custom persistent storage.** Records live in 4 KB pages in table
  files on disk. Close the engine, reopen it, and every record is still
  there. This is verified by the restart tests in `tests/test_storage.py`.
* **Buffer pool with configurable replacement policies.**
  `dbms/storage/buffer_pool.py` implements LRU and FIFO behind one
  interface; the pool capacity and policy are constructor arguments of
  the engine. Dirty pages are written back on eviction and on flush.
* **Row-oriented and columnar layouts.** `dbms/storage/page.py` defines
  both page formats; `CREATE TABLE ... WITH LAYOUT row|columnar` selects
  one per table. Columnar tables store each column in its own paged
  file, so projecting a subset of columns reads only those columns'
  pages.
* **Replacement-policy and layout benchmarks.** See
  docs/benchmark-results.md, sections 1 and 2 (repeated runs, mean and
  standard deviation, three buffer-pool traces).

## How it fits together

```
query layer (dbms/query.py)
        |
storage engine (dbms/storage/engine.py)   <-- encryption hook (optional)
        |                                        object store (large values)
   buffer pool (LRU | FIFO)
        |
row pages / column pages (4 KB, dbms/storage/page.py)
        |
table files on disk
```

Every page read and write goes through the buffer pool, so the pool's
miss counter is the "pages read" figure reported by query plans and
benchmarks.

## Row ids and fetch by rid

`insert` returns a rid. In row layout a rid encodes (page number, slot);
in columnar layout it is the record's ordinal. `fetch_by_rid` returns the
full record either way. Indexes map keys to rids and the query layer
resolves rids through this path.

## Verifying

    python3 -m unittest discover -s tests

The storage tests cover persistence across restart for both layouts,
buffer pool eviction order and write-back for both policies, and the
page-read difference between row and columnar projection.

## Limits

* Values: 64-bit `int`, `float`, `str`. NULL is rejected. Text over 2,000
  UTF-8 bytes, or any record too large for one page, goes to the object
  store.
* Insert and read only (no UPDATE or DELETE in this milestone).
* Columnar inserts are about 20x slower than row inserts because every
  insert rewrites the tail page of each column; columnar scans of a few
  columns are about 2x faster and read far fewer pages.

Benchmarks: docs/benchmark-results.md (sections 1 and 2).
