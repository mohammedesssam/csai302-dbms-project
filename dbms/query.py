"""A small SQL-like front end over the storage engine and the indexes.

Supported subset (documented in docs/design-decisions.md):

    CREATE TABLE name (col TYPE, ...) [WITH LAYOUT row|columnar]
    INSERT INTO name VALUES (literal, ...)
    CREATE INDEX ON name (col) [USING btree|lsm]
    SELECT * | col, ... FROM name
        [WHERE col = literal | col BETWEEN literal AND literal]

SELECT uses an index on the WHERE column when one exists; otherwise it
falls back to a full scan. With auto_index enabled the engine tracks the
per-column workload and, once a column has been queried repeatedly,
builds the index the selection rule recommends. Every query returns the
rows plus a plan describing the access path used.
"""
import json
import os
import re
import shutil
import time

from .index.btree import BPlusTree
from .index.lsm import LSMTree
from .index.selector import Workload, choose_index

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
        meta = self.engine._load_meta(table)
        rid_iter = self._rids_for(table)
        for rid, rec in zip(rid_iter, self.engine.scan(table)):
            tree.insert(rec[col], rid)
        tree.flush()
        self._indexes[(table, col)] = tree
        m = self._idx_meta(table)
        m[col] = kind
        self._save_idx_meta(table, m)
        return kind

    def _rids_for(self, table):
        meta = self.engine._load_meta(table)
        if meta["layout"] == "columnar":
            return list(range(meta["count"]))
        rids = []
        path = self.engine._rows_path(table)
        from .storage.page import RowPage
        for pno in range(meta["row_pages"]):
            page = RowPage.from_bytes(bytes(self.engine.pool.get((path, pno))))
            rids.extend((pno << 20) | s for s in range(len(page.records)))
        return rids

    # ---------------- SQL ----------------

    def execute(self, sql):
        sql = sql.strip().rstrip(";")
        upper = sql.upper()
        if upper.startswith("CREATE TABLE"):
            return self._create_table(sql)
        if upper.startswith("INSERT"):
            return self._insert(sql)
        if upper.startswith("CREATE INDEX"):
            return self._create_index_sql(sql)
        if upper.startswith("SELECT"):
            return self._select(sql)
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
        return {"ok": True}

    def _insert(self, sql):
        m = re.match(r"INSERT INTO (\w+)\s*VALUES\s*\((.+)\)$", sql, re.I | re.S)
        if m is None:
            raise ValueError("syntax error in INSERT")
        table = m.group(1)
        values = [_lit(t) for t in self._split_literals(m.group(2))]
        meta = self.engine._load_meta(table)
        if len(values) != len(meta["schema"]):
            raise ValueError(f"expected {len(meta['schema'])} values, got {len(values)}")
        coerce = {"int": int, "float": float, "str": str}
        record = {}
        for (col, ctype), v in zip(meta["schema"], values):
            record[col] = coerce[ctype](v)
        rid = self.engine.insert(table, record)
        w = self._w(table, None)
        w.writes += 1
        for (col, _) in meta["schema"]:
            tree = self._get_index(table, col)
            if tree is not None:
                tree.insert(record[col], rid)
        return {"ok": True, "rid": rid}

    @staticmethod
    def _split_literals(s):
        out, cur, q = [], [], False
        for ch in s:
            if ch == "'":
                q = not q
                cur.append(ch)
            elif ch == "," and not q:
                out.append("".join(cur))
                cur = []
            else:
                cur.append(ch)
        out.append("".join(cur))
        return out

    def _create_index_sql(self, sql):
        m = re.match(r"CREATE INDEX ON (\w+)\s*\((\w+)\)(?:\s+USING (\w+))?$", sql, re.I)
        if m is None:
            raise ValueError("syntax error in CREATE INDEX")
        kind = m.group(3).lower() if m.group(3) else None
        used = self.create_index(m.group(1), m.group(2), kind)
        return {"ok": True, "index": used}

    def _select(self, sql):
        m = re.match(
            r"SELECT (.+?) FROM (\w+)(?:\s+WHERE (\w+)\s*(=|BETWEEN)\s*(.+?))?$",
            sql, re.I | re.S)
        if m is None:
            raise ValueError("syntax error in SELECT")
        cols_s, table, wcol, op, wval = m.groups()
        t0 = time.perf_counter()
        meta = self.engine._load_meta(table)
        all_cols = [c for c, _ in meta["schema"]]
        columns = all_cols if cols_s.strip() == "*" else [c.strip() for c in cols_s.split(",")]
        for c in columns + ([wcol] if wcol else []):
            if c not in all_cols:
                raise ValueError(f"no such column: {c}")
        plan = {"table": table}
        misses0 = self.engine.pool.misses

        if wcol is None:
            rows = [{c: r[c] for c in columns} for r in self.engine.scan(table)]
            plan["access_path"] = "full_scan"
        elif op.strip() == "=":
            val = _lit(wval)
            w = self._w(table, wcol)
            w.point_reads += 1
            rows, plan = self._point(table, wcol, val, columns, plan)
        else:
            mm = re.match(r"(.+?)\s+AND\s+(.+)$", wval, re.I | re.S)
            lo, hi = _lit(mm.group(1)), _lit(mm.group(2))
            w = self._w(table, wcol)
            w.range_reads += 1
            rows, plan = self._range(table, wcol, lo, hi, columns, plan)

        plan["rows"] = len(rows)
        plan["pages_read"] = self.engine.pool.misses - misses0
        plan["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 3)
        return {"rows": rows, "plan": plan}

    def _w(self, table, col):
        key = (table, col)
        if key not in self._workload:
            self._workload[key] = Workload()
        return self._workload[key]

    def _maybe_auto_index(self, table, col):
        if not self.auto_index or self._get_index(table, col) is not None:
            return None
        w = self._workload.get((table, col), Workload())
        if w.point_reads + w.range_reads >= AUTO_INDEX_AFTER:
            return self.create_index(table, col)
        return None

    def _point(self, table, col, val, columns, plan):
        tree = self._get_index(table, col)
        if tree is None:
            created = self._maybe_auto_index(table, col)
            if created:
                plan["auto_created_index"] = created
                tree = self._get_index(table, col)
        if tree is not None:
            rids = tree.get(val) if isinstance(tree, LSMTree) else tree.search(val)
            kind = "lsm" if isinstance(tree, LSMTree) else "btree"
            plan["access_path"] = f"index:{kind}"
            return [{c: r[c] for c in columns}
                    for r in (self.engine.fetch_by_rid(table, rid) for rid in rids)], plan
        plan["access_path"] = "full_scan"
        return [{c: r[c] for c in columns}
                for r in self.engine.scan(table) if r[col] == val], plan

    def _range(self, table, col, lo, hi, columns, plan):
        tree = self._get_index(table, col)
        if tree is None:
            created = self._maybe_auto_index(table, col)
            if created:
                plan["auto_created_index"] = created
                tree = self._get_index(table, col)
        if tree is not None:
            kind = "lsm" if isinstance(tree, LSMTree) else "btree"
            plan["access_path"] = f"index:{kind}"
            rids = tree.range_search(lo, hi)
            return [{c: r[c] for c in columns}
                    for r in (self.engine.fetch_by_rid(table, rid) for rid in sorted(rids))], plan
        plan["access_path"] = "full_scan"
        return [{c: r[c] for c in columns}
                for r in self.engine.scan(table) if lo <= r[col] <= hi], plan

    # ---------------- lifecycle ----------------

    def close(self):
        for tree in self._indexes.values():
            tree.close()
        self.engine.close()

    def workload(self, table, col):
        return self._workload.get((table, col), Workload())
