"""Execution of a chosen plan over column batches."""
import time

from .batch import Batch, concat
from . import operators


def execute(plan, engine, index_provider=None):
    """Run the plan; returns (rows, counters)."""
    started = time.perf_counter()
    misses = engine.pool.misses
    batches = run(plan, engine)
    batch = concat(batches)
    rows = batch.to_rows()
    return rows, {
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
        "pages_read": engine.pool.misses - misses,
    }


def run(plan, engine):
    kind = plan.kind
    if kind == "seq_scan":
        return operators.scan(engine, plan.info["table"], plan.info["alias"])
    if kind == "index_scan":
        return operators.index_scan(engine, plan.info["table"], plan.info["alias"],
                                    plan.info["index_tree"], plan.info["low"], plan.info["high"])
    if kind == "filter":
        predicates = getattr(plan, "residual", None) or getattr(plan, "predicates", [])
        return operators.filter_batches(run(plan.children[0], engine), predicates)
    if kind == "hash_join":
        left = run(plan.children[0], engine)
        right = concat(run(plan.children[1], engine))
        return operators.hash_join(left, right, plan.left_key, plan.right_key)
    if kind == "nested_loop_join":
        left = run(plan.children[0], engine)
        right = concat(run(plan.children[1], engine))
        return operators.nested_loop_join(left, right, [plan.predicate])
    if kind == "sort_merge_join":
        left = concat(run(plan.children[0], engine))
        right = concat(run(plan.children[1], engine))
        return operators.sort_merge_join(left, right, plan.left_key, plan.right_key)
    if kind == "aggregate":
        return operators.aggregate_batches(run(plan.children[0], engine),
                                           plan.group_columns, plan.aggregates)
    if kind == "project":
        return operators.project_batches(run(plan.children[0], engine), plan.items)
    if kind == "sort":
        return operators.sort_batches(run(plan.children[0], engine), plan.order_by)
    if kind == "limit":
        return operators.limit_batches(run(plan.children[0], engine), plan.limit)
    raise ValueError(f"unknown plan node: {kind}")
