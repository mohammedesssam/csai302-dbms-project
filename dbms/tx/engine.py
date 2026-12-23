"""Transaction and recovery system (CSAI302 Milestone 4).

What is implemented here:

* multi-version concurrency control: an update writes a new version of the row
  and closes the old one, so readers never block writers;
* four isolation levels: READ UNCOMMITTED, READ COMMITTED, REPEATABLE READ and
  SERIALIZABLE (the last two read from the snapshot taken at BEGIN);
* strict two-phase locking with shared and exclusive row locks, released only
  at commit or abort, and deadlock detection through the wait-for graph;
* a checksummed write-ahead log: every change is logged and flushed before it
  is applied, commit is forced, and recovery replays only committed work, so
  an interrupted transaction leaves nothing behind;
* checkpoints: a snapshot of committed state, after which the log is cut.

Durability model: the log is the durable record and the snapshot is the
checkpoint. The M1 page engine stays the storage path for the non-transactional
tables used by M2 and M3; this layer owns its own version store because MVCC
needs several versions per row, which the M1 row pages do not keep.
"""
import os
import pickle
import threading
import time

from .lock import Blocked, Deadlock, LockManager
from .wal import WriteAheadLog

READ_UNCOMMITTED = "READ UNCOMMITTED"
READ_COMMITTED = "READ COMMITTED"
REPEATABLE_READ = "REPEATABLE READ"
SERIALIZABLE = "SERIALIZABLE"

SNAPSHOT_NAME = "snapshot.pkl"


class Version:
    __slots__ = ("rid", "xmin", "xmax", "data")

    def __init__(self, rid, xmin, xmax, data):
        self.rid = rid
        self.xmin = xmin
        self.xmax = xmax
        self.data = data

    def to_tuple(self):
        return (self.rid, self.xmin, self.xmax, self.data)


class Transaction:
    def __init__(self, txid, isolation, snapshot):
        self.txid = txid
        self.isolation = isolation
        self.snapshot = snapshot
        self.status = "active"

    def __enter__(self):
        return self

    def __exit__(self, kind, value, traceback):
        if self.status == "active":
            if kind is None:
                self.commit()
            else:
                self.abort()
        return False


class Database:
    def __init__(self, path, autocommit_recovery=True):
        self.path = path
        os.makedirs(path, exist_ok=True)
        self.tables = {}       # name -> {"schema": [...], "versions": {rid: [Version]}, "next_rid": int}
        self.committed = set()
        self.next_txid = 1
        self.locks = LockManager()
        self.mutex = threading.RLock()
        self.snapshot_path = os.path.join(path, SNAPSHOT_NAME)
        self._load_snapshot()
        self.wal = WriteAheadLog(path)
        if autocommit_recovery:
            self.recover()

    # ---------------- snapshot and recovery ----------------

    def _load_snapshot(self):
        if not os.path.exists(self.snapshot_path):
            return
        with open(self.snapshot_path, "rb") as f:
            state = pickle.load(f)
        for name, table in state["tables"].items():
            versions = {}
            for rid, chain in table["versions"].items():
                versions[rid] = [Version(*entry) for entry in chain]
            self.tables[name] = {"schema": table["schema"], "versions": versions,
                                 "next_rid": table["next_rid"]}
        self.committed = set(state["committed"])
        self.next_txid = state["next_txid"]

    def recover(self):
        """Analysis, redo and undo: apply committed records, skip losers."""
        records = self.wal.records
        started = set()
        self.next_txid = max([self.next_txid] + [r["txid"] + 1 for r in records])
        finished = set()
        for record in records:
            if record["type"] == "begin":
                started.add(record["txid"])
            elif record["type"] in ("commit", "abort"):
                finished.add(record["txid"])
        committed = (finished & started) - {r["txid"] for r in records if r["type"] == "abort"}
        for record in records:
            if record["type"] == "create":
                self._apply(record)
                continue
            if record["txid"] not in committed:
                continue
            self._apply(record)
            self.committed.add(record["txid"])
            self.next_txid = max(self.next_txid, record["txid"] + 1)
        return {"records": len(records), "redone": len(committed), "undone": len(started - committed)}

    def _apply(self, record):
        kind = record["type"]
        if kind == "create":
            if record["table"] not in self.tables:
                self.tables[record["table"]] = {"schema": record["schema"], "versions": {},
                                                "next_rid": 1}
        elif kind == "insert":
            table = self.tables.setdefault(record["table"],
                                           {"schema": record["schema"], "versions": {},
                                            "next_rid": 1})
            chain = table["versions"].setdefault(record["rid"], [])
            if not any(version.xmin == record["txid"] for version in chain):
                chain.append(Version(record["rid"], record["txid"], 0, record["after"]))
            table["next_rid"] = max(table["next_rid"], record["rid"] + 1)
        elif kind == "update":
            table = self.tables[record["table"]]
            chain = table["versions"].setdefault(record["rid"], [])
            for version in chain:
                if version.xmax == 0 and version.xmin != record["txid"]:
                    version.xmax = record["txid"]
            existing = next((v for v in chain if v.xmin == record["txid"]), None)
            if existing is None:
                chain.append(Version(record["rid"], record["txid"], 0, record["after"]))
            else:
                existing.data = record["after"]
        elif kind == "delete":
            for version in self.tables[record["table"]]["versions"].get(record["rid"], []):
                if version.xmax == 0:
                    version.xmax = record["txid"]

    def checkpoint(self):
        with self.mutex:
            state = {"tables": {}, "committed": sorted(self.committed),
                     "next_txid": self.next_txid}
            for name, table in self.tables.items():
                state["tables"][name] = {
                    "schema": table["schema"],
                    "next_rid": table["next_rid"],
                    "versions": {rid: [version.to_tuple() for version in chain]
                                 for rid, chain in table["versions"].items()},
                }
            with open(self.snapshot_path, "wb") as f:
                pickle.dump(state, f, protocol=4)
            self.wal.truncate(keep=[])

    # ---------------- schema ----------------

    def create_table(self, name, schema):
        with self.mutex:
            if name in self.tables:
                raise ValueError(f"table exists: {name}")
            self.wal.append({"type": "create", "txid": 0, "table": name,
                             "schema": list(schema)}, sync=True)
            self.tables[name] = {"schema": list(schema), "versions": {}, "next_rid": 1}

    def tables_of(self):
        return sorted(self.tables)

    # ---------------- transactions ----------------

    def begin(self, isolation=SERIALIZABLE):
        with self.mutex:
            txid = self.next_txid
            self.next_txid += 1
            transaction = Transaction(txid, isolation, frozenset(self.committed))
            transaction.commit = lambda: self.commit(transaction)
            transaction.abort = lambda: self.abort(transaction)
            self.wal.append({"type": "begin", "txid": txid}, sync=False)
            return transaction

    def commit(self, tx):
        with self.mutex:
            if tx.status != "active":
                raise ValueError(f"transaction {tx.txid} is {tx.status}")
            self.wal.append({"type": "commit", "txid": tx.txid})
            self.committed.add(tx.txid)
            tx.status = "committed"
            self.locks.release_all(tx.txid)

    def abort(self, tx):
        with self.mutex:
            if tx.status != "active":
                return
            for name, table in self.tables.items():
                for rid, chain in list(table["versions"].items()):
                    for version in list(chain):
                        if version.xmin == tx.txid:
                            chain.remove(version)
                        elif version.xmax == tx.txid:
                            version.xmax = 0
                    if not chain:
                        del table["versions"][rid]
            self.wal.append({"type": "abort", "txid": tx.txid})
            tx.status = "aborted"
            self.locks.release_all(tx.txid)

    # ---------------- visibility ----------------

    def _is_committed(self, txid, tx):
        if tx.isolation == READ_UNCOMMITTED:
            return True
        if tx.isolation == READ_COMMITTED:
            return txid in self.committed
        return txid in tx.snapshot

    def _visible(self, version, tx):
        if version.xmin == tx.txid:
            return version.xmax != tx.txid
        if not self._is_committed(version.xmin, tx):
            return False
        if version.xmax == 0:
            return True
        if version.xmax == tx.txid:
            return False
        return not self._is_committed(version.xmax, tx)

    def _current(self, tx, table, rid):
        for version in reversed(self.tables[table]["versions"].get(rid, [])):
            if self._visible(version, tx):
                return version
        return None

    # ---------------- row operations ----------------

    def _lock(self, tx, table, rid, mode):
        """Take a row lock; a deadlock victim aborts its own transaction."""
        try:
            self.locks.acquire(tx.txid, table, rid, mode)
        except Deadlock:
            if tx.status == "active":
                self.abort(tx)
            raise

    def insert(self, tx, table, row):
        with self.mutex:
            self._check(tx)
            state = self.tables.get(table)
            if state is None:
                raise ValueError(f"no such table: {table}")
            self._validate(state["schema"], row)
            rid = state["next_rid"]
            state["next_rid"] += 1
            self.wal.append({"type": "insert", "txid": tx.txid, "table": table,
                             "rid": rid, "schema": state["schema"], "after": dict(row)})
            state["versions"].setdefault(rid, []).append(Version(rid, tx.txid, 0, dict(row)))
            return rid

    def update(self, tx, table, rid, values):
        self._check(tx)
        self._lock(tx, table, rid, "X")
        with self.mutex:
            version = self._current(tx, table, rid)
            if version is None:
                raise ValueError(f"no visible row {rid} in {table}")
            merged = dict(version.data)
            merged.update(values)
            self._validate(self.tables[table]["schema"], merged)
            self.wal.append({"type": "update", "txid": tx.txid, "table": table, "rid": rid,
                             "before": dict(version.data), "after": merged})
            version.xmax = tx.txid
            self.tables[table]["versions"][rid].append(Version(rid, tx.txid, 0, merged))
            return merged

    def delete(self, tx, table, rid):
        self._check(tx)
        self._lock(tx, table, rid, "X")
        with self.mutex:
            version = self._current(tx, table, rid)
            if version is None:
                raise ValueError(f"no visible row {rid} in {table}")
            self.wal.append({"type": "delete", "txid": tx.txid, "table": table, "rid": rid,
                             "before": dict(version.data)})
            version.xmax = tx.txid

    def get(self, tx, table, rid, for_update=False):
        self._check(tx)
        if for_update or tx.isolation == SERIALIZABLE:
            self._lock(tx, table, rid, "X" if for_update else "S")
        with self.mutex:
            version = self._current(tx, table, rid)
            return None if version is None else dict(version.data)

    def scan(self, tx, table):
        with self.mutex:
            self._check(tx)
            out = []
            for rid in sorted(self.tables[table]["versions"]):
                version = self._current(tx, table, rid)
                if version is not None:
                    out.append((rid, dict(version.data)))
            return out

    def count(self, tx, table):
        return len(self.scan(tx, table))

    # ---------------- helpers ----------------

    @staticmethod
    def _check(tx):
        if tx.status != "active":
            raise ValueError(f"transaction {tx.txid} is {tx.status}")

    @staticmethod
    def _validate(schema, row):
        for column, kind in schema:
            if column not in row:
                raise ValueError(f"missing column: {column}")
            value = row[column]
            if kind == "int" and not isinstance(value, int):
                raise ValueError(f"column {column} needs an integer")
            if kind == "float" and not isinstance(value, (int, float)):
                raise ValueError(f"column {column} needs a number")
            if kind == "str" and not isinstance(value, str):
                raise ValueError(f"column {column} needs text")

    def close(self):
        self.wal.close()
