"""SQL front end over the storage engine, the indexes and the query engine.

Supported statements (full grammar in dbms/sql/parser.py):

    CREATE TABLE name (col TYPE, ...) [WITH LAYOUT row|columnar]
    INSERT INTO name [(col, ...)] VALUES (literal, ...) [, (...)]
    CREATE INDEX ON name (col) [USING btree|lsm]
    SELECT <items> FROM name [alias] [JOIN ... ON a = b]...
        [WHERE ...] [GROUP BY ...] [ORDER BY ...] [LIMIT n]

Every statement accepts parameters: ? positionally or :name as a mapping.
Values are bound to literals before the statement is planned, so a value can
never change the meaning of the statement.

SELECT goes through the Milestone 3 pipeline: parse, plan (cost-based choice
of scan and join algorithm), execute over column batches. Each call returns
the rows plus the plan that produced them.
"""
import json
import os
import re
import shutil
import time

from .index.btree import BPlusTree
from .index.lsm import LSMTree
from .index.selector import Workload, choose_index
from .sql.batch import Batch
from .sql.expr import evaluate
from .sql.executor import execute as run_plan
from .sql.parser import Between, Column, Compare, Func, parse, parse_insert
from .sql.planner import Planner, Stats, explain

_TYPES = {"INT": "int", "FLOAT": "float", "TEXT": "str"}
AUTO_INDEX_AFTER = 5  # queries on one unindexed column before auto-build


def _lit(tok):
    tok = tok.strip()
    if tok.startswith("'") and tok.endswith("'"):
        return tok[1:-1].replace("''", "'")
    if re.fullmatch(r"-?\d+", tok):
        return int(tok)
    return float(tok)


class Database:
    def __init__(self, root, auto_index=True, **engine_kwargs):
        from .storage.engine import StorageEngine
        self.engine = StorageEngine(root, **engine_kwargs)
        self.auto_index = auto_index
        self._workload = {}  # (table, col) -> Workload
        self._indexes = {}   # (table, col) -> tree object
        self._stats = {}     # table -> Stats

    # ---------------- index registry ----------------

    def _idx_meta_path(self, table):
        return os.path.join(self.engine.root, f"{table}.idx.json")

    def _idx_meta(self, table):
        if os.path.exists(self._idx_meta_path(table)):
            with open(self._idx_meta_path(table)) as f:
                return json.load(f)
        return {}

    def _save_idx_meta(self, table, meta):
        with open(self._idx_meta_path(table), "w") as f:
            json.dump(meta, f)

    def _idx_path(self, table, col, kind):
        ext = "bt" if kind == "btree" else "lsm"
        return os.path.join(self.engine.root, f"{table}.{col}.{ext}")

    def _get_index(self, table, col):
        key = (table, col)
        if key in self._indexes:
            return self._indexes[key]
        meta = self._idx_meta(table)
        if col not in meta:
            return None
        kind = meta[col]
        path = self._idx_path(table, col, kind)
        tree = BPlusTree(path) if kind == "btree" else LSMTree(path)
        self._indexes[key] = tree
        return tree

    def create_index(self, table, col, kind=None):
        """Build an index on a column; kind from the workload rule if unset."""
        if kind is None:
            kind = choose_index(self._workload.get((table, col), Workload()))
        if kind not in ("btree", "lsm"):
            raise ValueError("kind must be btree or lsm")
        if col not in [c for c, _ in self.engine._load_meta(table)["schema"]]:
            raise ValueError(f"no such column: {col}")
        old = self._get_index(table, col)
        if old is not None:
            old.close()
        for ext in ("bt", "lsm"):
            p = self._idx_path(table, col, ext)
            if os.path.isdir(p):
                shutil.rmtree(p)      # an LSM index is a directory of runs
            elif os.path.exists(p):
                os.remove(p)
            if os.path.exists(p + ".json"):
                os.remove(p + ".json")
        path = self._idx_path(table, col, kind)
        tree = BPlusTree(path) if kind == "btree" else LSMTree(path)
        for rid, rec in zip(self.engine.rids(table), self.engine.scan(table)):
            tree.insert(rec[col], rid)
        tree.flush()
        self._indexes[(table, col)] = tree
        m = self._idx_meta(table)
        m[col] = kind
        self._save_idx_meta(table, m)
        return kind

    # ---------------- SQL ----------------

    def execute(self, sql, params=None):
        sql = sql.strip().rstrip(";")
        upper = sql.upper()
        if upper.startswith("CREATE TABLE"):
            return self._create_table(sql)
        if upper.startswith("INSERT"):
            return self._insert(sql, params)
        if upper.startswith("CREATE INDEX"):
            return self._create_index_sql(sql)
        if upper.startswith("SELECT"):
            return self._select(sql, params)
        raise ValueError(f"unsupported statement: {sql[:40]}")

    def _create_table(self, sql):
        m = re.match(r"CREATE TABLE (\w+)\s*\((.+?)\)\s*(?:WITH LAYOUT (\w+))?$",
                     sql, re.I | re.S)
        if m is None:
            raise ValueError("syntax error in CREATE TABLE")
        name, cols, layout = m.group(1), m.group(2), (m.group(3) or "row").lower()
        schema = []
        for part in cols.split(","):
            cname, ctype = part.strip().split()
            schema.append((cname, _TYPES[ctype.upper()]))
        self.engine.create_table(name, schema, layout=layout)
        self._stats.pop(name, None)
        return {"ok": True}

    def _insert(self, sql, params=None):
        statement = parse_insert(sql, params)
        meta = self.engine._load_meta(statement.table)
        schema = meta["schema"]
        names = statement.columns or [c for c, _ in schema]
        types = {c: t for c, t in schema}
        for name in names:
            if name not in types:
                raise ValueError(f"no such column: {name}")
        coerce = {"int": int, "float": float, "str": str}
        rids = []
        for values in statement.rows:
            if len(values) != len(names):
                raise ValueError(f"expected {len(names)} values, got {len(values)}")
            record = {}
            for name, expr in zip(names, values):
                value = evaluate(expr, Batch({}, 1))[0]
                record[name] = coerce[types[name]](value)
            rid = self.engine.insert(statement.table, record)
            for (col, _) in schema:
                tree = self._get_index(statement.table, col)
                if tree is not None:
                    tree.insert(record[col], rid)
            rids.append(rid)
        self._workload.setdefault((statement.table, None), Workload()).writes += len(rids)
        return {"ok": True, "rid": rids[0] if len(rids) == 1 else None, "rids": rids}

    def _create_index_sql(self, sql):
        m = re.match(r"CREATE INDEX ON (\w+)\s*\((\w+)\)(?:\s+USING (\w+))?$", sql, re.I)
        if m is None:
            raise ValueError("syntax error in CREATE INDEX")
        kind = m.group(3).lower() if m.group(3) else None
        used = self.create_index(m.group(1), m.group(2), kind)
        return {"ok": True, "index": used}

    def _select(self, sql, params=None, join_algorithm=None):
        statement = parse(sql, params)
        self._count_workload(statement)
        planner = Planner(self.engine, self._stats, self._index_for, join_algorithm)
        plan = planner.build(statement)
        rows, counters = run_plan(plan, self.engine)
        result = {
            "rows": rows,
            "plan": {
                "table": statement.table,
                "access_path": self._access_path(plan),
                "rows": len(rows),
                "pages_read": counters["pages_read"],
                "elapsed_ms": counters["elapsed_ms"],
                "est_rows": int(plan.est_rows),
                "est_cost": int(plan.est_cost),
                "plan_text": explain(plan),
            },
        }
        auto = getattr(self, "_auto_created", None)
        if auto:
            result["plan"]["auto_created_index"] = auto
            self._auto_created = None
        return result

    def explain(self, sql, params=None):
        """The chosen plan as an ASCII tree."""
        statement = parse(sql, params)
        planner = Planner(self.engine, self._stats, self._index_for)
        return explain(planner.build(statement))

    def plan(self, sql, params=None, join_algorithm=None):
        statement = parse(sql, params)
        planner = Planner(self.engine, self._stats, self._index_for, join_algorithm)
        return planner.build(statement)

    @staticmethod
    def _access_path(plan):
        scans = [node for node in plan.walk() if node.kind in ("seq_scan", "index_scan")]
        joins = [node for node in plan.walk()
                 if node.kind in ("hash_join", "nested_loop_join", "sort_merge_join")]
        if joins:
            return f"join:{joins[-1].kind}"
        for node in scans:
            if node.kind == "index_scan":
                return f"index:{node.info['index']}"
        return "full_scan"

    def _count_workload(self, statement):
        """Track reads per column so the workload rule can pick an index."""
        single_table = statement.table if not statement.joins else None
        for predicate in statement.where:
            column = _single_column(predicate)
            if column is None:
                continue
            table = column[0] or single_table
            work = self._workload.setdefault((table, column[1]), Workload())
            if isinstance(predicate, Between) or (
                    isinstance(predicate, Compare) and predicate.op != "="):
                work.range_reads += 1
            else:
                work.point_reads += 1

    def _index_for(self, table, column):
        """The index on a column, auto-built when the workload rule asks for it."""
        tree = self._get_index(table, column)
        if tree is not None:
            return tree
        if not self.auto_index:
            return None
        work = self._workload.get((table, column), Workload())
        if work.point_reads + work.range_reads >= AUTO_INDEX_AFTER:
            kind = self.create_index(table, column)
            self._auto_created = kind
            return self._get_index(table, column)
        return None

    # ---------------- lifecycle ----------------

    def table(self, name):
        """ORM handle for one table (dbms/orm.py)."""
        from .orm import Table
        return Table(self, name)

    def close(self):
        for tree in self._indexes.values():
            tree.close()
        self.engine.close()

    def workload(self, table, col):
        return self._workload.get((table, col), Workload())


def _single_column(predicate):
    """(table, column) when the predicate touches exactly one column."""
    columns = _columns_of(predicate)
    if len(columns) != 1:
        return None
    column = columns[0]
    return (column.table, column.name)


def _columns_of(node, out=None):
    out = [] if out is None else out
    if isinstance(node, Column):
        out.append(node)
        return out
    for attr in ("left", "right", "expr", "arg", "low", "high"):
        child = getattr(node, attr, None)
        if isinstance(child, (Column, Compare, Between, Func)) or hasattr(child, "op"):
            _columns_of(child, out)
    if isinstance(node, Between):
        for side in (node.low, node.high):
            _columns_of(side, out)
    return out
