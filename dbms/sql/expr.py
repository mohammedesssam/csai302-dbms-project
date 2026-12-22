"""Expression and predicate evaluation over column batches.

Every function here works on whole columns, so one call filters or computes
an entire batch. That is the vectorized path the milestone asks for; the
row-at-a-time reference used by the tests lives in tests/reference.py.
"""
from .parser import Between, Binary, Column, Compare, In, Literal

_ARITH = {
    "+": lambda a, b: a + b,
    "-": lambda a, b: a - b,
    "*": lambda a, b: a * b,
    "/": lambda a, b: a / b,
}

_COMPARE = {
    "=": lambda a, b: a == b,
    "<>": lambda a, b: a != b,
    "!=": lambda a, b: a != b,
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
}


def column_key(batch, column):
    """The batch key for a column reference, resolving unqualified names."""
    if column.table:
        key = f"{column.table}.{column.name}"
        if key in batch.columns:
            return key
        raise ValueError(f"no such column: {key}")
    matches = [key for key in batch.columns if key.split(".")[-1] == column.name]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise ValueError(f"no such column: {column.name}")
    raise ValueError(f"ambiguous column: {column.name}")


def evaluate(expr, batch):
    """The value of an expression for every row of the batch."""
    if isinstance(expr, Literal):
        return [expr.value] * batch.rows
    if isinstance(expr, Column):
        return batch.columns[column_key(batch, expr)]
    if isinstance(expr, Binary):
        left = evaluate(expr.left, batch)
        right = evaluate(expr.right, batch)
        op = _ARITH[expr.op]
        return [op(a, b) for a, b in zip(left, right)]
    raise ValueError(f"cannot evaluate expression: {expr!r}")


def test(predicate, batch):
    """A boolean mask for every row of the batch."""
    if isinstance(predicate, Compare):
        left = evaluate(predicate.left, batch)
        right = evaluate(predicate.right, batch)
        op = _COMPARE[predicate.op]
        return [op(a, b) for a, b in zip(left, right)]
    if isinstance(predicate, Between):
        values = evaluate(predicate.expr, batch)
        low = evaluate(predicate.low, batch)
        high = evaluate(predicate.high, batch)
        return [lo <= v <= hi for v, lo, hi in zip(values, low, high)]
    if isinstance(predicate, In):
        values = evaluate(predicate.expr, batch)
        options = [evaluate(value, batch) for value in predicate.values]
        return [v in [option[i] for option in options] for i, v in enumerate(values)]
    raise ValueError(f"cannot evaluate predicate: {predicate!r}")


def mask_all(mask, batch):
    return all(mask)


def conjunct(predicates, batch):
    """The combined mask of a list of predicates (logical AND)."""
    mask = [True] * batch.rows
    for predicate in predicates:
        part = test(predicate, batch)
        mask = [a and b for a, b in zip(mask, part)]
    return mask


def referenced_columns(node, out=None):
    """Every Column referenced by an expression or predicate."""
    out = [] if out is None else out
    if isinstance(node, Column):
        out.append(node)
    for attr in ("left", "right", "expr", "arg", "low", "high"):
        child = getattr(node, attr, None)
        if child is not None and hasattr(child, "__class__") and not isinstance(child, (int, float, str)):
            referenced_columns(child, out)
    if isinstance(node, In):
        for value in node.values:
            referenced_columns(value, out)
    return out
