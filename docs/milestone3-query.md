# Milestone 3 — Query Processing Engine

Status: implemented. Query engine over the M1 storage engine and the M2
indexes: a SQL front end with bound parameters, an ORM layer, a vectorized
executor, three join algorithms, a cost-based optimizer with plan selection,
plan visualization, and the declared TPC-H subset with measured results.

## What the milestone asks for, and where it is

| Requirement (course brief, p.3 / rubric p.11) | Where |
| --- | --- |
| ORM-based API layer | `dbms/orm.py` |
| Secure query interface, no injection | `dbms/sql/parser.py` (placeholders bound to literals), tests in `tests/test_query_engine.py` |
| Vectorized execution engine for SELECT and JOIN | `dbms/sql/batch.py`, `dbms/sql/expr.py`, `dbms/sql/operators.py` |
| Multiple join algorithms | `nested_loop_join`, `hash_join`, `sort_merge_join` in `dbms/sql/operators.py` |
| Basic cost-based optimizer | `dbms/sql/planner.py` (`Stats`, cost model in `Planner.try_index` and `Planner.join_node`) |
| Plan selection | access path per table and join algorithm per join, chosen by cost |
| Query plan visualization | `Planner` + `explain()` (ASCII tree), `explain_mermaid()` |
| TPC-H subset: correctness, plans, runtime | `benchmarks/tpch.py`, `benchmarks/bench_queries.py`, results below |

## Query interface

    SELECT <items> FROM <table> [alias]
        [JOIN <table> [alias] ON <column> = <column>]...
        [WHERE <predicate> {AND <predicate>}...]
        [GROUP BY <column> {, <column>}...]
        [ORDER BY <item> [ASC|DESC] {, ...}]
        [LIMIT <n>]

* items: `*`, columns, arithmetic over columns and literals (`+ - * /`),
  aggregates `COUNT(*)`, `COUNT(x)`, `SUM(x)`, `AVG(x)`, `MIN(x)`, `MAX(x)`,
  each with an optional `AS alias`.
* predicates: `=`, `<>`, `<`, `<=`, `>`, `>=`, `BETWEEN`, `IN (...)`.
* `ORDER BY` resolves against the select list (column names or aliases).

Values are bound, never interpolated:

    db.execute("SELECT * FROM orders WHERE region = ?", ["north"])
    db.execute("SELECT * FROM orders WHERE id = :key", {"key": 12})

The parser turns `?` and `:name` into literals before planning, so a value
containing quotes, `--` or `;` stays a value. `tests/test_query_engine.py`
runs an injection string through both a SELECT and an INSERT and checks the
table is untouched.

The ORM builds the same parameterized statements:

    orders = db.table("orders")
    orders.insert(orderkey=1, custkey=5, total=99.5)
    orders.where(custkey__gte=5).order_by("total", desc=True).limit(10).all()
    (orders.join("customer", on="orders.custkey = customer.custkey")
           .select("orders.orderkey", "customer.name").all())

## Vectorized execution

Rows travel through the engine as column batches (`Batch`, 1,024 rows by
default). A filter computes one boolean mask per batch and slices every
column once; a projection evaluates one expression list per batch; a hash
join builds on the right input and emits one batch per probe batch. The
aggregation is a hash table over group keys with per-aggregate state, so a
60,000-row `GROUP BY` costs one pass over the batch stream.

## Join algorithms

| Algorithm | Shape | Cost model |
| --- | --- | --- |
| `nested_loop_join` | every left row against every right row | `left * right + out` |
| `hash_join` | hash table on the right input, probe with the left | `left + right + out` |
| `sort_merge_join` | sort both inputs on the key, merge once | `left log left + right log right + out` |

All three return the same rows (checked in `tests/test_query_engine.py` and in
the benchmark's `matches_reference` flag).

## Cost-based optimizer

Statistics per table: row count, distinct values and value range per column,
computed once and cached (`Stats`).

* Access path. Sequential scan costs one unit per row. An index point lookup
  costs `log2(rows) + 3 * matches` (tree descent plus random row fetches); an
  index range scan costs `log2(rows) + matches/50 + 2 * matches` (descent,
  leaf pages, row fetches). The index is used only when it is cheaper, so a
  wide range still scans.
* Join. The three formulas above are evaluated with the estimated input and
  output cardinalities, and the cheapest algorithm is chosen.
* Selectivity. Equality uses `1 / distinct`, ranges use the column's value
  range, `BETWEEN` uses the covered fraction.

`EXPLAIN` prints the chosen tree with the estimate on every node:

    limit(limit=10)  est_rows=10 est_cost=160953
      sort(keys=revenue desc, o_orderdate)  est_rows=2996 est_cost=160953
        aggregate(group_by=l_orderkey, o_orderdate, o_shippriority, aggregates=revenue)
          hash_join(on=o_orderkey=l_orderkey, est_cost_units=34461)  est_rows=2996
            hash_join(on=c_custkey=o_custkey, est_cost_units=175)  est_rows=50
              filter(predicates=1)  est_rows=25
                seq_scan(table=customer, alias=customer, pages=1)  est_rows=25
              filter(predicates=1)  est_rows=100
                seq_scan(table=orders, alias=orders, pages=3)  est_rows=100
            seq_scan(table=lineitem, alias=lineitem, pages=1667)  est_rows=59930

`Planner.explain_mermaid()` renders the same tree as a Mermaid flowchart.

## Declared TPC-H subset

| Item | Declaration |
| --- | --- |
| Queries | Q1, Q3, Q6 |
| Scale | 0.01 (customer 1,500; orders 15,000; lineitem 59,930 rows) |
| Source | deterministic generator in `benchmarks/tpch.py`, seed 2026 |
| Dates | stored as ISO text, compared lexicographically (equal to date order) |
| Types | `INT`, `FLOAT`, `TEXT`; no NULLs (storage engine limit) |

dbgen is not distributed with the course, so the generator reproduces the
TPC-H schema, column domains, date ranges and row counts instead of the
official text files. Every row is reproducible from the seed.

Correctness is checked against a plain-Python implementation of each query
(`reference_q1`, `reference_q3`, `reference_q6` in `benchmarks/tpch.py`) that
reads the same generated rows without using the query engine.

## Measured results

From `python3 benchmarks/bench_queries.py` on the machine recorded in
`benchmarks/results/queries.json` (1 warm-up run, 5 measured runs):

| Query | Plan | Rows | Estimated rows | Mean ± stdev | Median | p95 |
| --- | --- | --- | --- | --- | --- | --- |
| Q1 | full scan + hash aggregate + sort | 6 | 3 | 1568.6 ± 47.7 ms | 1551.9 ms | 1646.3 ms |
| Q3 | two hash joins + aggregate + sort + limit | 10 | 10 | 1640.2 ± 28.2 ms | 1651.3 ms | 1668.3 ms |
| Q6 | full scan + filter + aggregate | 1 | 1 | 1371.8 ± 14.4 ms | 1371.5 ms | 1395.3 ms |

Join algorithm comparison, same query forced through each algorithm on
customer 300 × orders 3,000 (`matches_reference` is true for all three):

| Algorithm | Mean ± stdev | Rows |
| --- | --- | --- |
| hash join | 16.22 ± 0.07 ms | 600 |
| sort-merge join | 17.39 ± 0.08 ms | 600 |
| nested loop join | 64.58 ± 0.64 ms | 600 |

Estimated versus measured: Q1 estimates 3 groups against 6 actual (the
optimizer uses the first group column's distinct count as the group
estimate); Q3 estimates 10 rows against 10 actual; Q6 estimates 1 row against
1 actual. Query time is dominated by the scan and the arithmetic per row, not
by planning.

## Known limits

* `OR` is not supported; predicates combine with `AND`.
* Joins are equi-joins on one column pair; no outer joins.
* `ORDER BY` resolves against the select list.
* No `UPDATE` or `DELETE` yet (Milestone 4), so the engine is read/insert only.
* The group-count estimate uses the first `GROUP BY` column.
* Statistics are recomputed when a table changes shape, not incrementally.
