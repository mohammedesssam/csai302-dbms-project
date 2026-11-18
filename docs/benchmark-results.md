# Benchmark results

All numbers on this page are produced by the scripts in `benchmarks/` on
the day they were generated (2026-11-18). Rerun them any time:

    python3 benchmarks/bench_buffer_pool.py
    python3 benchmarks/bench_layouts.py
    python3 benchmarks/bench_indexes.py

Raw output is written to `benchmarks/results/*.json`.

## 1. Buffer pool replacement policies (Milestone 1)

Workload: 100,000 page requests over 1,000 pages;
80% to a 25-page hot set, 20% uniform; pool of 32 frames,
cold cache, real 4 MB page file.

| Policy | Hit rate | Hits | Misses | Evictions | Time |
| --- | --- | --- | --- | --- | --- |
| LRU | 68.3% | 68,306 | 31,694 | 31,662 | 91.7 ms |
| FIFO | 57.9% | 57,932 | 42,068 | 42,036 | 98.5 ms |

LRU keeps the hot set resident and beats FIFO by about
10 percentage
points on this workload.

## 2. Row vs columnar layouts (Milestone 1)

20,000 records x 8 columns, cold cache for every scan.

| Layout | Scan | Pages read | Time |
| --- | --- | --- | --- |
| Row | all 8 columns | 228 | 49.2 ms |
| Row | 2-column projection | 228 | 44.3 ms |
| Columnar | all 8 columns | 320 | 68.5 ms |
| Columnar | 2-column projection | 80 | 20.5 ms |

The row layout reads every table page no matter how few columns are
selected. The columnar layout reads only the pages of the selected
columns: 80 pages
instead of 228 for the
same query.

## 3. Index structures (Milestone 2)

Build: 20,000 inserts each.

| Structure | Build time | 5,000 point lookups | 500 range lookups |
| --- | --- | --- | --- |
| B+ Tree | 1331.3 ms | 179.1 ms | 21.3 ms |
| LSM Tree | 39.9 ms | 2175.2 ms | n/a (no ordered scans) |

The LSM Tree absorbs writes about
33x faster
than the B+ Tree, while the B+ Tree answers point lookups about
12x
faster and is the only one that supports ordered range scans. This is
exactly the trade-off the selection rule in `dbms/index/selector.py`
encodes.

## 4. Indexed query vs full scan (Milestone 2)

Point queries through the query layer on a
5,000-row table, small 8-frame pool, average of
50 probes.

| Access path | Avg pages read per query | Total time |
| --- | --- | --- |
| Full scan | 30.0 | 364.7 ms |
| B+ Tree index | 0.58 | 4.7 ms |
| LSM Tree index | 0.58 | 10.0 ms |

An indexed point query reads about 52x
fewer pages than a full scan.
