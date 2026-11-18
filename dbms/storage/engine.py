"""Custom persistent storage engine (CSAI302 Milestone 1).

* Data lives in fixed-size pages inside table files on disk and survives
  restarts (close and reopen the engine and the records are still there).
* All page I/O goes through a buffer pool with a configurable replacement
  policy (LRU or FIFO).
* Two physical layouts per table: row-oriented and columnar.
* An encryption hook can wrap every page read/write.
* Oversized values are offloaded to the object store (Milestone 2 path).
"""
import json
import os
import pickle

from ..encryption import NoEncryption
from ..object_storage import ObjectStore
from .buffer_pool import BufferPool
from .page import PAGE_SIZE, ColumnPage, RowPage

OBJ_MARKER = "__obj__"
DEFAULT_OBJECT_THRESHOLD = 2000  # chars; longer strings go to object storage


class StorageEngine:
    def __init__(self, root, buffer_capacity=64, policy="LRU",
                 encryption_hook=None, object_threshold=DEFAULT_OBJECT_THRESHOLD):
        self.root = root
        os.makedirs(root, exist_ok=True)
        self.object_threshold = object_threshold
        self.hook = encryption_hook or NoEncryption()
        self.pool = BufferPool(buffer_capacity, policy)
        self.pool.attach_io(self._load_page, self._write_page)
        self.objects = ObjectStore(os.path.join(root, "objects"))
        self._tables = {}  # name -> meta dict (loaded lazily)

    # ---------------- raw page IO (behind the buffer pool) -------------

    def _load_page(self, key):
        path, pno = key
        with open(path, "rb") as f:
            f.seek(pno * PAGE_SIZE)
            data = f.read(PAGE_SIZE)
        if len(data) < PAGE_SIZE:
            data = data + bytes(PAGE_SIZE - len(data))
        return self.hook.decrypt(data)

    def _write_page(self, key, data: bytes):
        path, pno = key
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "r+b") as f:
            f.seek(pno * PAGE_SIZE)
            f.write(self.hook.encrypt(data))

    # ---------------- table metadata -----------------------------------

    def _meta_path(self, table):
        return os.path.join(self.root, f"{table}.meta.json")

    def _rows_path(self, table):
        return os.path.join(self.root, f"{table}.rows")

    def _col_path(self, table, col):
        return os.path.join(self.root, f"{table}.c_{col}")

    def _load_meta(self, table):
        if table not in self._tables:
            with open(self._meta_path(table)) as f:
                self._tables[table] = json.load(f)
        return self._tables[table]

    def _save_meta(self, table):
        with open(self._meta_path(table), "w") as f:
            json.dump(self._tables[table], f)

    # ---------------- DDL ----------------------------------------------

    def create_table(self, name, schema, layout="row"):
        """schema: list of (column, type) where type is int, float or str."""
        if layout not in ("row", "columnar"):
            raise ValueError("layout must be 'row' or 'columnar'")
        if os.path.exists(self._meta_path(name)):
            raise ValueError(f"table exists: {name}")
        types = {c: t for c, t in schema}
        meta = {"name": name, "schema": schema, "layout": layout, "count": 0}
        if layout == "row":
            open(self._rows_path(name), "wb").close()
            meta["row_pages"] = 0
        else:
            for col, _ in schema:
                open(self._col_path(name, col), "wb").close()
            meta["col_pages"] = {c: [] for c in types}  # values per page
        self._tables[name] = meta
        self._save_meta(name)

    def tables(self):
        return [fn[:-10] for fn in os.listdir(self.root) if fn.endswith(".meta.json")]

    # ---------------- record encoding ----------------------------------

    def _encode_record(self, meta, record):
        values = []
        for col, _ in meta["schema"]:
            v = record[col]
            if isinstance(v, str) and len(v) > self.object_threshold:
                oid = self.objects.put(v.encode("utf-8"))
                v = {OBJ_MARKER: oid}
            values.append(v)
        return pickle.dumps(values, protocol=4)

    def _decode_record(self, meta, blob):
        values = pickle.loads(blob)
        record = {}
        for (col, _), v in zip(meta["schema"], values):
            if isinstance(v, dict) and OBJ_MARKER in v:
                v = self.objects.get(v[OBJ_MARKER]).decode("utf-8")
            record[col] = v
        return record

    def _encode_value(self, v):
        if isinstance(v, str) and len(v) > self.object_threshold:
            oid = self.objects.put(v.encode("utf-8"))
            return {OBJ_MARKER: oid}
        return v

    def _decode_value(self, v):
        if isinstance(v, dict) and OBJ_MARKER in v:
            return self.objects.get(v[OBJ_MARKER]).decode("utf-8")
        return v

    # ---------------- writes -------------------------------------------

    def insert(self, table, record):
        """Append a record. Returns its row id (rid)."""
        meta = self._load_meta(table)
        if meta["layout"] == "row":
            rid = self._insert_row(table, meta, record)
        else:
            rid = self._insert_columnar(table, meta, record)
        meta["count"] += 1
        return rid

    def _insert_row(self, table, meta, record):
        blob = self._encode_record(meta, record)
        path = self._rows_path(table)
        pno = meta["row_pages"] - 1
        page = None
        if pno >= 0:
            page = RowPage.from_bytes(bytes(self.pool.get((path, pno))))
            slot = page.insert(blob)
            if slot is not None:
                self.pool.get((path, pno))[:] = page.to_bytes()
                self.pool.mark_dirty((path, pno))
                return (pno << 20) | slot
        # need a fresh page
        pno = meta["row_pages"]
        meta["row_pages"] += 1
        page = RowPage()
        slot = page.insert(blob)
        self.pool.get((path, pno))[:] = page.to_bytes()
        self.pool.mark_dirty((path, pno))
        return (pno << 20) | slot

    def _insert_columnar(self, table, meta, record):
        ordinal = meta["count"]
        for col, _ in meta["schema"]:
            path = self._col_path(table, col)
            counts = meta["col_pages"][col]
            value = self._encode_value(record[col])
            col_type = dict(meta["schema"])[col]
            placed = False
            if counts:
                pno = len(counts) - 1
                page = ColumnPage.from_bytes(bytes(self.pool.get((path, pno))))
                if page.insert(value) is not None:
                    counts[pno] += 1
                    self.pool.get((path, pno))[:] = page.to_bytes()
                    self.pool.mark_dirty((path, pno))
                    placed = True
            if not placed:
                pno = len(counts)
                page = ColumnPage(col_type)
                page.insert(value)
                counts.append(1)
                self.pool.get((path, pno))[:] = page.to_bytes()
                self.pool.mark_dirty((path, pno))
        return ordinal

    # ---------------- reads --------------------------------------------

    def scan(self, table, columns=None):
        """Yield records as dicts, optionally projecting a subset of columns."""
        meta = self._load_meta(table)
        if columns is None:
            columns = [c for c, _ in meta["schema"]]
        if meta["layout"] == "row":
            path = self._rows_path(table)
            for pno in range(meta["row_pages"]):
                page = RowPage.from_bytes(bytes(self.pool.get((path, pno))))
                for slot in range(len(page.records)):
                    rec = self._decode_record(meta, page.get(slot))
                    yield {c: rec[c] for c in columns}
        else:
            cols_values = []
            for col in columns:
                path = self._col_path(table, col)
                vals = []
                for pno in range(len(meta["col_pages"][col])):
                    page = ColumnPage.from_bytes(bytes(self.pool.get((path, pno))))
                    vals.extend(self._decode_value(v) for v in page.values)
                cols_values.append(vals)
            for i in range(meta["count"]):
                yield {c: vals[i] for c, vals in zip(columns, cols_values)}

    def fetch_by_rid(self, table, rid):
        meta = self._load_meta(table)
        if meta["layout"] == "row":
            pno, slot = rid >> 20, rid & 0xFFFFF
            path = self._rows_path(table)
            page = RowPage.from_bytes(bytes(self.pool.get((path, pno))))
            return self._decode_record(meta, page.get(slot))
        # columnar: rid is the record ordinal
        record = {}
        for col, _ in meta["schema"]:
            counts = meta["col_pages"][col]
            idx = rid
            pno = 0
            while idx >= counts[pno]:
                idx -= counts[pno]
                pno += 1
            page = ColumnPage.from_bytes(bytes(self.pool.get((self._col_path(table, col), pno))))
            record[col] = self._decode_value(page.values[idx])
        return record

    def count(self, table):
        return self._load_meta(table)["count"]

    # ---------------- lifecycle ----------------------------------------

    def flush(self):
        self.pool.flush()
        for name in self._tables:
            self._save_meta(name)

    def close(self):
        self.flush()

    def stats(self):
        s = self.pool.stats()
        s["objects"] = len(self.objects.list())
        return s
