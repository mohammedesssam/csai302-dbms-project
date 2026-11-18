"""Page layouts for the CSAI302 storage engine.

Two physical layouts are provided:

* RowPage      - row-oriented: whole records stored one after another.
* ColumnPage   - columnar: an array of values of a single column.

Both are fixed-size pages (PAGE_SIZE bytes) so they can be cached and
written back by the buffer pool.
"""
import struct

PAGE_SIZE = 4096

# Row page header: magic(2) + record_count(u32) + free_offset(u32)
_ROW_MAGIC = b"RP"
_ROW_HDR = 10

# Column page header: magic(2) + type tag(1) + value_count(u32)
_COL_MAGIC = b"CP"
_COL_HDR = 7

TYPE_TAGS = {"int": b"i", "float": b"f", "str": b"s"}
TAG_TYPES = {v: k for k, v in TYPE_TAGS.items()}


class RowPage:
    """A fixed-size page holding variable-length records.

    Layout: [magic][count][free_offset][len(2B)+record bytes ...]
    """

    def __init__(self):
        self.records = []   # list of bytes
        self.used = _ROW_HDR  # bytes occupied so far

    def insert(self, record: bytes):
        """Append a record. Returns slot index, or None when the page is full."""
        needed = 2 + len(record)
        if self.used + needed > PAGE_SIZE:
            return None
        self.records.append(record)
        self.used += needed
        return len(self.records) - 1

    def get(self, slot: int) -> bytes:
        return self.records[slot]

    def to_bytes(self) -> bytes:
        buf = bytearray(PAGE_SIZE)
        buf[0:2] = _ROW_MAGIC
        struct.pack_into("<I", buf, 2, len(self.records))
        off = _ROW_HDR
        for rec in self.records:
            struct.pack_into("<H", buf, off, len(rec))
            off += 2
            buf[off:off + len(rec)] = rec
            off += len(rec)
        struct.pack_into("<I", buf, 6, off)
        return bytes(buf)

    @classmethod
    def from_bytes(cls, data: bytes) -> "RowPage":
        if data[0:2] != _ROW_MAGIC:
            raise ValueError("not a row page")
        page = cls()
        (count,) = struct.unpack_from("<I", data, 2)
        off = _ROW_HDR
        for _ in range(count):
            (ln,) = struct.unpack_from("<H", data, off)
            off += 2
            page.records.append(bytes(data[off:off + ln]))
            off += ln
        page.used = off
        return page


class ColumnPage:
    """A fixed-size page holding values of one column (one type)."""

    def __init__(self, col_type: str):
        if col_type not in TYPE_TAGS:
            raise ValueError(f"unsupported column type: {col_type}")
        self.col_type = col_type
        self.values = []
        self.used = _COL_HDR  # bytes occupied so far

    def _encoded_len(self, value) -> int:
        if self.col_type == "str":
            return 2 + len(str(value).encode("utf-8"))
        return 8

    def insert(self, value):
        """Append a value. Returns its index, or None when the page is full."""
        needed = self._encoded_len(value)
        if self.used + needed > PAGE_SIZE:
            return None
        self.values.append(value)
        self.used += needed
        return len(self.values) - 1

    def to_bytes(self) -> bytes:
        buf = bytearray(PAGE_SIZE)
        buf[0:2] = _COL_MAGIC
        buf[2:3] = TYPE_TAGS[self.col_type]
        struct.pack_into("<I", buf, 3, len(self.values))
        off = _COL_HDR
        for v in self.values:
            if self.col_type == "int":
                struct.pack_into("<q", buf, off, int(v))
                off += 8
            elif self.col_type == "float":
                struct.pack_into("<d", buf, off, float(v))
                off += 8
            else:
                b = str(v).encode("utf-8")
                struct.pack_into("<H", buf, off, len(b))
                off += 2
                buf[off:off + len(b)] = b
                off += len(b)
        return bytes(buf)

    @classmethod
    def from_bytes(cls, data: bytes) -> "ColumnPage":
        if data[0:2] != _COL_MAGIC:
            raise ValueError("not a column page")
        page = cls(TAG_TYPES[data[2:3]])
        (count,) = struct.unpack_from("<I", data, 3)
        off = _COL_HDR
        for _ in range(count):
            if page.col_type == "int":
                (v,) = struct.unpack_from("<q", data, off)
                off += 8
            elif page.col_type == "float":
                (v,) = struct.unpack_from("<d", data, off)
                off += 8
            else:
                (ln,) = struct.unpack_from("<H", data, off)
                off += 2
                v = data[off:off + ln].decode("utf-8")
                off += ln
            page.values.append(v)
        page.used = off
        return page
