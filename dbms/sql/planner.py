"""Cost-based planner and plan visualization (CSAI302 Milestone 3).

The planner turns a parsed SELECT into a tree of physical operators and
chooses:

* the access path for each table: a sequential scan or an index scan on the
  predicate column, whichever the cost model says is cheaper;
* the join algorithm for every join: nested loop, hash join or sort-merge
  join, again by estimated cost.

Costs are expressed in page touches for scans and row touches for joins, and
every node carries an estimated row count so the estimate can be compared
with what actually ran (docs/milestone3-query.md).
"""
import math

from .expr import referenced_columns
from .parser import Between, Column, Compare, Func, Item, Literal, Star, expr_name

DEFAULT_RANGE_SELECTIVITY = 1.0 / 3.0


class Stats:
    """Row count, distinct values and value range per column."""

    def __init__(self, engine, table):
        meta = engine._load_meta(table)
        self.table = table
        self.rows = meta["count"]
        self.distinct = {}
        self.low = {}
        self.high = {}
        for name, _ in meta["schema"]:
            self.distinct[name] = 0
            self.low[name] = None
            self.high[name] = None
        if self.rows:
            seen = {name: set() for name, _ in meta["schema"]}
            for record in engine.scan(table):
                for name in seen:
                    value = record[name]
                    seen[name].add(value)
                    low, high = self.low[name], self.high[name]
                    self.low[name] = value if low is None or value < low else low
                    self.high[name] = value if high is None or value > high else high
            for name, values in seen.items():
                self.distinct[name] = len(values)

    def selectivity(self, predicate):
        if isinstance(predicate, Compare) and isinstance(predicate.left, Column):
            column = predicate.left.name
            if predicate.op == "=" and isinstance(predicate.right, Literal):
                return 1.0 / max(1, self.distinct.get(column, 1))
            if predicate.op in ("<", "<=", ">", ">=") and isinstance(predicate.right, Literal):
                return 0.5
        if isinstance(predicate, Between) and isinstance(predicate.expr, Column):
            column = predicate.expr.name
            low, high = self.low.get(column), self.high.get(column)
            if (isinstance(predicate.low, Literal) and isinstance(predicate.high, Literal)
                    and isinstance(low, (int, float)) and isinstance(high, (int, float))
                    and high > low):
                span = predicate.high.value - predicate.low.value
                return max(0.0, min(1.0, span / (high - low)))
            return DEFAULT_RANGE_SELECTIVITY
        return DEFAULT_RANGE_SELECTIVITY


class Plan:
    def __init__(self, kind, children=(), est_rows=0, est_cost=0.0, **info):
        self.kind = kind
        self.children = list(children)
        self.est_rows = est_rows
        self.est_cost = est_cost
        self.info = info

    def label(self):
        detail = ", ".join(f"{key}={value}" for key, value in self.info.items())
        return f"{self.kind}({detail})" if detail else self.kind

    def walk(self):
        yield self
        for child in self.children:
            yield from child.walk()


def _pages(engine, table):
    meta = engine._load_meta(table)
    if meta["layout"] == "row":
        return max(1, meta.get("row_pages", 1))
    return max(1, sum(len(pages) for pages in meta["col_pages"].values()))


class Planner:
    def __init__(self, engine, stats_cache=None, index_provider=None, join_algorithm=None):
        self.engine = engine
        self.stats_cache = stats_cache if stats_cache is not None else {}
        self.index_provider = index_provider
        self.join_algorithm = join_algorithm
        self.chosen = {}

    def stats(self, table):
        if table not in self.stats_cache:
            self.stats_cache[table] = Stats(self.engine, table)
        return self.stats_cache[table]

    # ---------------- scans ----------------

    def scan_node(self, table, alias, predicates, columns):
        stats = self.stats(table)
        rows = stats.rows
        pages = _pages(self.engine, table)
        node = Plan("seq_scan", est_rows=rows, est_cost=float(rows),
                    table=table, alias=alias, pages=pages)
        if len(predicates) == 1 and self.index_provider is not None:
            index_node = self.try_index(table, alias, predicates[0], stats, pages)
            if index_node is not None:
                node = index_node
        for predicate in predicates:
            rows = rows * stats.selectivity(predicate)
            node.est_rows = max(0, rows)
        if predicates:
            node = Plan("filter", [node], est_rows=max(0, rows),
                        est_cost=node.est_cost + node.est_rows, predicates=len(predicates))
            node.predicates = predicates
        return node

    def try_index(self, table, alias, predicate, stats, pages):
        column = None
        low = high = None
        if isinstance(predicate, Compare) and isinstance(predicate.left, Column) \
                and isinstance(predicate.right, Literal):
            if predicate.op != "=":
                return None
            column = predicate.left.name
            low = high = predicate.right.value
        elif isinstance(predicate, Between) and isinstance(predicate.expr, Column) \
                and isinstance(predicate.low, Literal) and isinstance(predicate.high, Literal):
            column = predicate.expr.name
            low, high = predicate.low.value, predicate.high.value
        if column is None:
            return None
        tree = self.index_provider(table, column)
        if tree is None:
            return None
        matches = max(1.0, stats.rows * stats.selectivity(predicate))
        if low == high:
            index_cost = math.log2(max(2, stats.rows)) + 3.0 * matches
        else:
            leaf_pages = matches / 50.0
            index_cost = math.log2(max(2, stats.rows)) + leaf_pages + 2.0 * matches
        if index_cost >= stats.rows:
            return None
        return Plan("index_scan", est_rows=matches, est_cost=index_cost,
                    table=table, alias=alias, column=column, index=tree.kind,
                    low=low, high=high, index_tree=tree)

    # ---------------- joins ----------------

    def join_node(self, left, right, predicate, left_alias, right_alias):
        left_rows = max(1.0, left.est_rows)
        right_rows = max(1.0, right.est_rows)
        distinct = self.join_distinct(predicate, left_alias, right_alias)
        out_rows = left_rows * right_rows / distinct
        costs = {
            "hash_join": left_rows + right_rows + out_rows,
            "nested_loop_join": left_rows * right_rows + out_rows,
            "sort_merge_join": (left_rows * math.log2(max(2, left_rows))
                                + right_rows * math.log2(max(2, right_rows))
                                + out_rows),
        }
        algorithm = self.join_algorithm or min(costs, key=costs.get)
        self.chosen[predicate] = algorithm
        node = Plan(algorithm, [left, right], est_rows=out_rows,
                    est_cost=costs[algorithm] + left.est_cost + right.est_cost,
                    on=f"{expr_name(predicate.left)}={expr_name(predicate.right)}",
                    est_cost_units=int(costs[algorithm]))
        node.left_key = predicate.left
        node.right_key = predicate.right
        node.predicate = predicate
        return node

    def join_distinct(self, predicate, left_alias, right_alias):
        left = predicate.left
        right = predicate.right
        if not isinstance(left, Column) or not isinstance(right, Column):
            return 10.0
        left_table = self.aliases.get(left.table, left.table or left_alias)
        right_table = self.aliases.get(right.table, right.table or right_alias)
        left_stats = self.stats(left_table)
        right_stats = self.stats(right_table)
        return float(max(1, max(left_stats.distinct.get(left.name, 1),
                                right_stats.distinct.get(right.name, 1))))

    # ---------------- whole query ----------------

    def build(self, select):
        self.validate(select)
        aliases = {select.alias: select.table}
        for join in select.joins:
            aliases[join.alias] = join.table
        self.aliases = aliases
        join_predicates = self.qualify_joins(select)
        base_predicates, residual = self.split_predicates(select, aliases)

        node = self.scan_node(select.table, select.alias, base_predicates.get(select.alias, []), None)
        for join in select.joins:
            right = self.scan_node(join.table, join.alias, base_predicates.get(join.alias, []), None)
            node = self.join_node(node, right, join_predicates[join.alias], join.alias, join.alias)
        if residual:
            node = Plan("filter", [node], est_rows=node.est_rows * 0.5,
                        est_cost=node.est_cost + node.est_rows, predicates=len(residual))
            node.residual = residual

        aggregates = [(item.expr, item.name) for item in select.items
                      if isinstance(item.expr, Func)]
        if select.group_by or aggregates:
            groups = list(select.group_by)
            node = Plan("aggregate", [node],
                        est_rows=min(node.est_rows, max(1, self.group_estimate(select, groups))),
                        est_cost=node.est_cost + node.est_rows,
                        group_by=", ".join(expr_name(g) for g in groups) or "none",
                        aggregates=", ".join(name for _, name in aggregates))
            node.group_columns = groups
            node.aggregates = aggregates
        else:
            node = Plan("project", [node], est_rows=node.est_rows, est_cost=node.est_cost,
                        items=", ".join(item.name for item in select.items))
            node.items = select.items

        if select.order_by:
            node = Plan("sort", [node], est_rows=node.est_rows, est_cost=node.est_cost,
                        keys=", ".join(f"{expr_name(o.expr)}{' desc' if o.desc else ''}"
                                       for o in select.order_by))
            node.order_by = select.order_by
        if select.limit is not None:
            node = Plan("limit", [node], est_rows=min(node.est_rows, select.limit),
                        est_cost=node.est_cost, limit=select.limit)
            node.limit = select.limit
        return node

    def validate(self, select):
        """Reject columns and tables that do not exist before anything runs."""
        aliases = {select.alias: select.table}
        for join in select.joins:
            aliases[join.alias] = join.table
        names = {}
        for alias, table in aliases.items():
            names[alias] = {column for column, _ in self.engine._load_meta(table)["schema"]}
        outputs = {item.name for item in select.items}
        nodes = list(select.where) + [item.expr for item in select.items] + list(select.group_by)
        for node in nodes:
            for column in referenced_columns(node):
                if column.table:
                    if column.table not in names:
                        raise ValueError(f"no such table: {column.table}")
                    if column.name not in names[column.table]:
                        raise ValueError(f"no such column: {column.table}.{column.name}")
                elif not any(column.name in columns for columns in names.values()):
                    raise ValueError(f"no such column: {column.name}")
        for item in select.order_by:
            for column in referenced_columns(item.expr):
                if column.name in outputs:
                    continue
                if column.table and column.table in names and column.name in names[column.table]:
                    continue
                if not column.table and any(column.name in columns for columns in names.values()):
                    continue
                raise ValueError(f"no such column: {column.name}")

    def group_estimate(self, select, groups):
        if not groups:
            return 1
        first = groups[0]
        alias = first.table or self.alias_with(list(self.aliases), first.name)
        stats = self.stats(self.aliases.get(alias, alias))
        return max(1, stats.distinct.get(first.name, 1))

    def qualify_joins(self, select):
        """Attach each ON column to the table it belongs to."""
        known = [select.alias]
        out = {}
        for join in select.joins:
            for column in (join.left, join.right):
                if column.table is None:
                    column.table = self.alias_with(known + [join.alias], column.name)
            out[join.alias] = Compare("=", join.left, join.right)
            known.append(join.alias)
        return out

    def alias_with(self, aliases, name):
        for alias in aliases:
            table = self.aliases.get(alias, alias)
            if name in {column for column, _ in self.engine._load_meta(table)["schema"]}:
                return alias
        raise ValueError(f"no such column: {name}")

    def split_predicates(self, select, aliases):
        """Push single-table predicates to their table; the rest stay above the joins."""
        base = {alias: [] for alias in aliases}
        residual = []
        for predicate in select.where:
            tables = set()
            for column in referenced_columns(predicate):
                tables.add(column.table or self.alias_with(list(aliases), column.name))
            if len(tables) == 1:
                base[tables.pop()].append(predicate)
            else:
                residual.append(predicate)
        return base, residual


def _columns(node, out=None):
    out = [] if out is None else out
    if isinstance(node, Column):
        out.append(node)
        return out
    for attr in ("left", "right", "expr", "arg", "low", "high"):
        child = getattr(node, attr, None)
        if hasattr(child, "op") or isinstance(child, (Column, Compare, Between)):
            _columns(child, out)
    return out


def explain(plan, indent=0):
    """ASCII tree of the chosen plan."""
    line = "  " * indent + plan.label()
    line += f"  est_rows={int(plan.est_rows)} est_cost={int(plan.est_cost)}"
    lines = [line]
    for child in plan.children:
        lines.append(explain(child, indent + 1))
    return "\n".join(lines)


def explain_mermaid(plan, out=None, counter=None):
    """The same plan as a Mermaid flowchart (used in the documentation)."""
    out = [] if out is None else out
    counter = [0] if counter is None else counter
    counter[0] += 1
    node_id = f"n{counter[0]}"
    out.append(f'    {node_id}["{plan.label()}<br/>rows~{int(plan.est_rows)}"]')
    for child in plan.children:
        child_id = explain_mermaid(child, out, counter)
        out.append(f"    {node_id} --> {child_id}")
    return node_id if counter[0] == 1 else node_id
