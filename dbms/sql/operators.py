"""Vectorized operators: scans, filters, projections, joins, aggregation.

Every operator consumes and produces column batches (see batch.py), so a
predicate or a projection costs one pass over a column, not one pass per row.
"""
from .batch import Batch
from .expr import column_key, conjunct, evaluate
from .parser import Column, Func, Star

BATCH_SIZE = 1024


def scan(engine, table, alias, columns=None, batch_size=BATCH_SIZE):
    """Sequential scan of a table, one batch at a time."""
    meta = engine._load_meta(table)
    names = columns or [c for c, _ in meta["schema"]]
    keys = [f"{alias}.{name}" for name in names]
    rows = []
    for record in engine.scan(table, names):
        rows.append([record[name] for name in names])
        if len(rows) == batch_size:
            yield _batch(keys, rows)
            rows = []
    if rows:
        yield _batch(keys, rows)


def index_scan(engine, table, alias, index, low, high, columns=None, batch_size=BATCH_SIZE):
    """Scan through an index on the predicate column, fetching matched rows."""
    meta = engine._load_meta(table)
    names = columns or [c for c, _ in meta["schema"]]
    keys = [f"{alias}.{name}" for name in names]
    rids = sorted(index.search(low) if low == high else index.range_search(low, high))
    rows = []
    for rid in rids:
        record = engine.fetch_by_rid(table, rid)
        rows.append([record[name] for name in names])
        if len(rows) == batch_size:
            yield _batch(keys, rows)
            rows = []
    if rows:
        yield _batch(keys, rows)


def _batch(keys, rows):
    cols = {key: [] for key in keys}
    for row in rows:
        for key, value in zip(keys, row):
            cols[key].append(value)
    return Batch(cols, len(rows))


def filter_batches(batches, predicates):
    """Keep the rows that satisfy every predicate."""
    if not predicates:
        return batches

    def run():
        for batch in batches:
            mask = conjunct(predicates, batch)
            if any(mask):
                yield batch.take(mask)

    return run()


def project_batches(batches, items):
    """Evaluate the select list for every batch."""
    names = [item.name for item in items]
    stars = [item for item in items if isinstance(item.expr, Star)]

    def run():
        for batch in batches:
            if stars:
                extra = {key.split(".")[-1]: values for key, values in batch.columns.items()}
                yield Batch(extra, batch.rows)
                continue
            cols = {}
            for item, name in zip(items, names):
                cols[name] = evaluate(item.expr, batch)
            yield Batch(cols, batch.rows)

    return run()


def hash_join(left_batches, right_batch, left_key, right_key, extra_predicates=()):
    """Build a hash table on the right input, then probe it with the left."""
    rkey = column_key(right_batch, right_key)
    table = {}
    for i, value in enumerate(right_batch.columns[rkey]):
        table.setdefault(value, []).append(i)
    return _hash_probe(left_batches, right_batch, table, left_key, extra_predicates)


def _hash_probe(left_batches, right_batch, table, left_key, extra_predicates):
    def run():
        for batch in left_batches:
            lkey = column_key(batch, left_key)
            out = {}
            index = []
            for i, value in enumerate(batch.columns[lkey]):
                for j in table.get(value, ()):
                    index.append((i, j))
            if not index:
                continue
            cols = {}
            for key, values in batch.columns.items():
                cols[key] = [values[i] for i, _ in index]
            for key, values in right_batch.columns.items():
                cols[key] = [values[j] for _, j in index]
            joined = Batch(cols, len(index))
            if extra_predicates:
                mask = conjunct(extra_predicates, joined)
                joined = joined.take(mask)
            if joined.rows:
                yield joined

    return run()


def nested_loop_join(left_batches, right_batch, predicates):
    """Compare every left row with every right row; the general join."""
    def run():
        for batch in left_batches:
            for j in range(right_batch.rows):
                cols = {key: list(values) for key, values in batch.columns.items()}
                for key, values in right_batch.columns.items():
                    cols[key] = [values[j]] * batch.rows
                joined = Batch(cols, batch.rows)
                mask = conjunct(predicates, joined)
                if any(mask):
                    yield joined.take(mask)

    return run()


def sort_merge_join(left_batch, right_batch, left_key, right_key):
    """Sort both inputs on the join key, then merge them once."""
    lkey = column_key(left_batch, left_key)
    rkey = column_key(right_batch, right_key)
    left_order = sorted(range(left_batch.rows), key=lambda i: left_batch.columns[lkey][i])
    right_order = sorted(range(right_batch.rows), key=lambda i: right_batch.columns[rkey][i])

    def run():
        i = j = 0
        while i < len(left_order) and j < len(right_order):
            lv = left_batch.columns[lkey][left_order[i]]
            rv = right_batch.columns[rkey][right_order[j]]
            if lv < rv:
                i += 1
                continue
            if lv > rv:
                j += 1
                continue
            left_run = []
            while i < len(left_order) and left_batch.columns[lkey][left_order[i]] == lv:
                left_run.append(left_order[i])
                i += 1
            right_run = []
            while j < len(right_order) and right_batch.columns[rkey][right_order[j]] == rv:
                right_run.append(right_order[j])
                j += 1
            pairs = [(a, b) for a in left_run for b in right_run]
            cols = {key: [values[a] for a, _ in pairs] for key, values in left_batch.columns.items()}
            for key, values in right_batch.columns.items():
                cols[key] = [values[b] for _, b in pairs]
            yield Batch(cols, len(pairs))

    return run()


def aggregate_batches(batches, group_columns, aggregates):
    """Hash aggregation: one output row per group.

    group_columns: list of Column
    aggregates: list of (Func, output_name)
    """
    groups = {}
    order = []
    for batch in batches:
        keys = [evaluate(column, batch) for column in group_columns]
        values = [(func, evaluate(func.arg, batch) if not isinstance(func.arg, Star) else None)
                  for func, _ in aggregates]
        for i in range(batch.rows):
            key = tuple(column[i] for column in keys)
            state = groups.get(key)
            if state is None:
                state = [_initial(func) for func, _ in aggregates]
                groups[key] = state
                order.append(key)
            for slot, (func, column_values) in enumerate(values):
                _accumulate(state, slot, func, None if column_values is None else column_values[i])
    out = {name: [] for name in [column.name for column in group_columns] + [n for _, n in aggregates]}
    for key in order:
        for column, value in zip(group_columns, key):
            out[column.name].append(value)
        for slot, (func, name) in enumerate(aggregates):
            out[name].append(_finish(func, groups[key][slot]))
    return [Batch(out, len(order))]


def _initial(func):
    if func.name == "count":
        return 0
    if func.name == "sum":
        return 0
    if func.name == "avg":
        return [0, 0]
    return None


def _accumulate(state, slot, func, value):
    if func.name == "count":
        state[slot] = state[slot] + 1
    elif func.name == "sum":
        state[slot] += value
    elif func.name == "avg":
        state[slot][0] += value
        state[slot][1] += 1
    elif func.name == "min":
        state[slot] = value if state[slot] is None or value < state[slot] else state[slot]
    elif func.name == "max":
        state[slot] = value if state[slot] is None or value > state[slot] else state[slot]


def _finish(func, state):
    if func.name == "avg":
        return state[0] / state[1] if state[1] else 0.0
    return state


def sort_batches(batches, order_items):
    """Sort the whole input on the given keys (materialized)."""
    batch = Batch()
    for part in batches:
        batch.extend(part)
    if not order_items:
        return [batch]
    keys = [column_key(batch, item.expr) if isinstance(item.expr, Column) else None
            for item in order_items]
    index = list(range(batch.rows))
    for position in range(len(order_items) - 1, -1, -1):
        key = keys[position]
        if key is None:
            continue
        values = batch.columns[key]
        index.sort(key=lambda i: values[i], reverse=order_items[position].desc)
    cols = {name: [values[i] for i in index] for name, values in batch.columns.items()}
    return [Batch(cols, batch.rows)]


def limit_batches(batches, limit):
    if limit is None:
        return batches

    def run():
        seen = 0
        for batch in batches:
            if seen + batch.rows <= limit:
                seen += batch.rows
                yield batch
                continue
            yield batch.slice(0, limit - seen)
            return

    return run()


def counts_of(func):
    return func.name in ("count", "sum", "avg", "min", "max")


def aggregate_names(aggregates):
    return [name for _, name in aggregates]


def is_aggregate(item):
    return isinstance(item.expr, Func) and counts_of(item.expr)
