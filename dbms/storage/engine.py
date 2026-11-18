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
from .page import PAGE_SIZE, ColumnPage, RowPage, _ROW_HDR

OBJ_PREFIX = "\x00__obj__:"        # a stored text that starts like this is an object reference
DEFAULT_OBJECT_THRESHOLD = 2000   # UTF-8 bytes; longer strings go to object storage
_MAX_ROW_BLOB = PAGE_SIZE - _ROW_HDR - 2   # largest record one row page can hold
_INT64 = 2 ** 63


class StorageEngine:
    def __init__(self, root, buffer_capacity=64, policy="LRU",
                 encryption_hook=None, object_threshold=DEFAULT_OBJECT_THRESHOLD):
        self.root = root
        os.makedirs(root, exist_ok=True)
        self.object_threshold = min(object_threshold, 2000)  # a text must fit a page cell
        self.hook = encryption_hook or NoEncryption()
        self.pool = BufferPool(buffer_capacity, policy)
        self.pool.attach_io(self._load_page, self._write_page)
        self.objects = ObjectStore(os.path.join(root, "objects"),
                                   encryption_hook=self.hook)
        self._tables = {}  # name -> meta dict (loaded lazily)

    # ---------------- raw page IO (behind the buffer pool) -------------

    def _load_page(self, key):
        path, pno = key
        with open(path, "rb") as f:
            f.seek(pno * PAGE_SIZE)
            data = f.read(PAGE_SIZE)
        if len(data) < PAGE_SIZE:
            data = data + bytes(PAGE_SIZE - len(data))
        return self.hook.decrypt(data, page_id=(os.path.basename(path), pno))

    def _write_page(self, key, data: bytes):
        path, pno = key
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "r+b") as f:
            f.seek(pno * PAGE_SIZE)
            f.write(self.hook.encrypt(data, page_id=(os.path.basename(path), pno)))

    # ---------------- table metadata -----------------------------------

    def _meta_path(self, table):
        return os.path.join(self.root, f"{table}.meta.json")

    def _rows_path(self, table):
        return os.path.join(self.root, f"{table}.rows")

    def _col_path(self, table, col):
        return os.path.join(self.root, f"{table}.c_{col}")

    def _load_meta(self, table):
        if table not in self._tables:
            if not os.path.exists(self._meta_path(table)):
                raise ValueError(f"no such table: {table}")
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

    # ---------------- checking and encoding values ---------------------

    def _validate(self, meta, record):
        """Reject values the page formats cannot store, before any write."""
        for col, ctype in meta["schema"]:
            if col not in record:
                raise ValueError(f"missing column: {col}")
            v = record[col]
            if v is None:
                raise ValueError(f"NULL is not supported (column {col})")
            if ctype == "int":
                if isinstance(v, bool) or not isinstance(v, int) or not -_INT64 <= v < _INT64:
                    raise ValueError(f"column {col} needs a 64-bit integer, got {v!r}")
            elif ctype == "float":
                if isinstance(v, bool) or not isinstance(v, (int, float)):
                    raise ValueError(f"column {col} needs a number, got {v!r}")
            elif not isinstance(v, str):
                raise ValueError(f"column {col} needs text, got {v!r}")

    # A long text is saved in the object store and the page keeps only a short
    # reference string that starts with OBJ_PREFIX. The same two helpers are
    # used by the row layout and by the columnar layout.

    def _to_cell(self, value):
        """What goes into the page for this value."""
        if isinstance(value, str):
            too_long = len(value.encode("utf-8")) > self.object_threshold
            if too_long or value.startswith(OBJ_PREFIX):  # a user text that looks like a reference is stored too
                return OBJ_PREFIX + self.objects.put(value.encode("utf-8"))
        return value

    def _from_cell(self, cell):
        """The real value for what is stored in the page."""
        if isinstance(cell, str) and cell.startswith(OBJ_PREFIX):
            return self.objects.get(cell[len(OBJ_PREFIX):]).decode("utf-8")
        return cell

    def _encode_record(self, meta, record):
        """Row layout: the whole record as one pickled list of cells."""
        cells = [self._to_cell(record[col]) for col, _ in meta["schema"]]
        blob = pickle.dumps(cells, protocol=4)
        # A record must fit in one page. If it does not, move the longest
        # texts to the object store, one by one, until it fits.
        while len(blob) > _MAX_ROW_BLOB:
            texts = [(len(c), i) for i, c in enumerate(cells)
                     if isinstance(c, str) and not c.startswith(OBJ_PREFIX)]
            if not texts:
                raise ValueError("record is too large for one page even with "
                                 "oversized text moved to object storage")
            _, i = max(texts)
            cells[i] = OBJ_PREFIX + self.objects.put(cells[i].encode("utf-8"))
            blob = pickle.dumps(cells, protocol=4)
        return blob

    def _decode_record(self, meta, blob):
        cells = pickle.loads(blob)
        return {col: self._from_cell(c) for (col, _), c in zip(meta["schema"], cells)}

    # ---------------- writes -------------------------------------------

    def _save_page(self, path, pno, page):
        """Put the page into the buffer pool and mark it dirty."""
        self.pool.get((path, pno))[:] = page.to_bytes()
        self.pool.mark_dirty((path, pno))

    def _append_to_last_page(self, path, page_count, page_class, new_page, item):
        """Add item to the last page; start a new page when it is full.
        Returns (page number, slot)."""
        if page_count > 0:
            pno = page_count - 1
            page = page_class.from_bytes(bytes(self.pool.get((path, pno))))
            slot = page.insert(item)
            if slot is not None:
                self._save_page(path, pno, page)
                return pno, slot
        pno = page_count
        page = new_page()
        slot = page.insert(item)
        self._save_page(path, pno, page)
        return pno, slot

    def insert(self, table, record):
        """Append a record. Returns its row id (rid)."""
        meta = self._load_meta(table)
        self._validate(meta, record)
        if meta["layout"] == "row":
            rid = self._insert_row(table, meta, record)
        else:
            rid = self._insert_columnar(table, meta, record)
        meta["count"] += 1
        return rid

    def _insert_row(self, table, meta, record):
        blob = self._encode_record(meta, record)
        pno, slot = self._append_to_last_page(
            self._rows_path(table), meta["row_pages"], RowPage, RowPage, blob)
        meta["row_pages"] = max(meta["row_pages"], pno + 1)
        return (pno << 20) | slot      # rid = page number and slot packed together

    def _insert_columnar(self, table, meta, record):
        rid = meta["count"]            # rid = position of the record
        for col, ctype in meta["schema"]:
            counts = meta["col_pages"][col]   # number of values on each page
            pno, _ = self._append_to_last_page(
                self._col_path(table, col), len(counts), ColumnPage,
                lambda: ColumnPage(ctype), self._to_cell(record[col]))
            if pno == len(counts):
                counts.append(1)
            else:
                counts[pno] += 1
        return rid

    def rids(self, table):
        """All row ids of a table, in insertion order."""
        meta = self._load_meta(table)
        if meta["layout"] == "columnar":
            return list(range(meta["count"]))
        path = self._rows_path(table)
        out = []
        for pno in range(meta["row_pages"]):
            page = RowPage.from_bytes(bytes(self.pool.get((path, pno))))
            out.extend((pno << 20) | slot for slot in range(len(page.records)))
        return out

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
                    vals.extend(self._from_cell(v) for v in page.values)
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
            record[col] = self._from_cell(page.values[idx])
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
