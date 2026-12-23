"""WAL-authoritative transactional SQL over the existing paged query engine.

The MVCC engine chooses visible versions. Each SQL read builds a private paged
snapshot, then uses the original parser, optimizer, indexes and vectorized
executor. No external DBMS. Snapshot pages are derived, not authoritative:
after restart they are rebuilt from recovered WAL. This deliberately favors
correctness and simplicity over incremental index maintenance.
"""
import re
import json
import os
import shutil
import tempfile
from pathlib import Path
from .tx import Database as TxDatabase, READ_COMMITTED, Transaction
from .query import Database as QueryDatabase

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_TYPES = {"int": "INT", "str": "TEXT", "float": "FLOAT"}


class IntegratedDatabase:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.tx = TxDatabase(str(self.root / "wal"))
        self.config_path = self.root / "physical.json"
        config = json.loads(self.config_path.read_text()) if self.config_path.exists() else {}
        self.indexes = {(t,c): k for t,c,k in config.get("indexes", [])}
        self.layouts = config.get("layouts", {})
        self._dirty = set()
        self._published = None
        # Never trust a page snapshot after a crash. Rebuild from WAL.
        for directory in self.root.glob("committed-*"):
            if directory.is_dir():
                shutil.rmtree(directory)
        self._publish()

    def _save_config(self):
        temporary = self.config_path.with_suffix(".tmp")
        with temporary.open("w") as out:
            json.dump({"layouts": self.layouts,
                       "indexes": [(t,c,k) for (t,c),k in self.indexes.items()]}, out)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, self.config_path)

    @staticmethod
    def identifier(value):
        if not _IDENT.fullmatch(value):
            raise ValueError("invalid identifier")
        return value

    def create_table(self, name, schema, layout="row"):
        self.identifier(name)
        for col, kind in schema:
            self.identifier(col)
            if kind not in _TYPES:
                raise ValueError("unsupported data type")
        if layout not in ("row", "columnar"):
            raise ValueError("invalid layout")
        self.tx.create_table(name, schema)
        self.layouts[name] = layout
        self._save_config()
        self._publish()

    def create_index(self, table, column, kind="btree"):
        if kind not in ("btree", "lsm"):
            raise ValueError("invalid index type")
        if column not in dict(self.tx.tables[table]["schema"]):
            raise ValueError("unknown column")
        self.indexes[table, column] = kind
        self._save_config()
        self._publish()

    def begin(self, isolation=READ_COMMITTED):
        transaction = self.tx.begin(isolation)
        transaction.commit = lambda: self.commit(transaction)
        transaction.abort = lambda: self.abort(transaction)
        return transaction

    def commit(self, transaction):
        with self.tx.mutex:
            self.tx.commit(transaction)
            if transaction.txid in self._dirty:
                self._dirty.discard(transaction.txid)
                self._publish()

    def abort(self, transaction):
        self.tx.abort(transaction)
        self._dirty.discard(transaction.txid)

    def insert(self, transaction, table, row):
        self._dirty.add(transaction.txid)
        return self.tx.insert(transaction, table, row)

    def update(self, transaction, table, rid, row):
        self._dirty.add(transaction.txid)
        return self.tx.update(transaction, table, rid, row)

    def delete(self, transaction, table, rid):
        self._dirty.add(transaction.txid)
        return self.tx.delete(transaction, table, rid)

    def _materialize(self, transaction, path):
        db = QueryDatabase(path, auto_index=False)
        try:
            for name, table in self.tx.tables.items():
                schema = table["schema"]
                fields = ", ".join(f"{col} {_TYPES[kind]}" for col, kind in schema)
                db.execute(f"CREATE TABLE {name} ({fields}) WITH LAYOUT {self.layouts.get(name, 'row')}")
                for _, row in self.tx.scan(transaction, name):
                    db.engine.insert(name, row)
            for (name, col), kind in self.indexes.items():
                db.create_index(name, col, kind)
        finally:
            db.close()

    def _publish(self):
        with self.tx.mutex:
            old = self._published
            self._published = None
            path = tempfile.mkdtemp(prefix="committed-", dir=self.root)
            try:
                view = Transaction(-1, READ_COMMITTED, frozenset(self.tx.committed))
                self._materialize(view, path)
                self._published = path
            except Exception:
                shutil.rmtree(path, ignore_errors=True)
                raise
            finally:
                if old is not None:
                    shutil.rmtree(old, ignore_errors=True)

    @staticmethod
    def _query(path, sql, params):
        db = QueryDatabase(path, auto_index=False)
        try:
            # Same ordinary SQL execution path, including indexes and joins.
            return db.execute(sql, params)
        finally:
            db.close()

    def execute(self, transaction, sql, params=None):
        if not sql.strip().upper().startswith("SELECT "):
            raise ValueError("transactional SQL supports SELECT; use insert/update/delete for writes")
        with self.tx.mutex:
            self.tx._check(transaction)
            if transaction.isolation == READ_COMMITTED and transaction.txid not in self._dirty:
                if self._published is None:
                    self._publish()
                return self._query(self._published, sql, params)
            # Private snapshot for own writes and earlier MVCC snapshots.
            with tempfile.TemporaryDirectory(prefix="snapshot-", dir=self.root) as path:
                self._materialize(transaction, path)
                return self._query(path, sql, params)

    def close(self):
        self.tx.close()
