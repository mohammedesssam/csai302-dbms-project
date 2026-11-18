"""B+ Tree index stored in fixed-size pages on top of the paged file layer.

Each node occupies one page of the index file, so the tree persists across
restarts and its pages are cached by a buffer pool like table pages.
Entries are stored as (key, rid) pairs ordered by key then rid, so any
number of duplicate keys is supported (a low-cardinality column never
overflows a page). Equality and range lookups are provided; range scans
follow the leaf chain.
"""
import bisect
import json
import os
import pickle

from ..storage.buffer_pool import BufferPool
from ..storage.page import PAGE_SIZE

_SIZE_LIMIT = PAGE_SIZE - 64


class Node:
    """One tree node = one page.
    leaf: keys are (key, rid) entries and next_page is the right sibling.
    internal: children[i] holds entries smaller than keys[i]; len(children) == len(keys) + 1."""

    def __init__(self, leaf, keys=None, children=None, next_page=None):
        self.leaf = leaf
        self.keys = keys or []
        self.children = children or []
        self.next_page = next_page

    def to_tuple(self):
        if self.leaf:
            return (True, self.keys, [], self.next_page)
        return (False, self.keys, self.children)

    @classmethod
    def from_tuple(cls, t):
        if t[0]:
            return cls(True, t[1], next_page=t[3])
        return cls(False, t[1], t[2])


class BPlusTree:
    kind = "btree"

    def __init__(self, path, buffer_capacity=32):
        self.path = path
        self.meta_path = path + ".json"
        if os.path.exists(path):
            with open(self.meta_path) as f:
                m = json.load(f)
            self.root = m["root"]
            self.next_page = m["next_page"]
        else:
            open(path, "wb").close()
            self.root = None
            self.next_page = 0
        self.pool = BufferPool(buffer_capacity, "LRU")
        self.pool.attach_io(self._load_page, self._write_page)

    # ---------- page IO ----------

    def _load_page(self, key):
        pno = key
        with open(self.path, "rb") as f:
            f.seek(pno * PAGE_SIZE)
            data = f.read(PAGE_SIZE)
        if len(data) < PAGE_SIZE:
            data = data + bytes(PAGE_SIZE - len(data))
        return data

    def _write_page(self, key, data: bytes):
        pno = key
        with open(self.path, "r+b") as f:
            f.seek(pno * PAGE_SIZE)
            f.write(data)

    def _read_node(self, pno):
        raw = bytes(self.pool.get(pno))
        ln = int.from_bytes(raw[0:4], "little")
        return Node.from_tuple(pickle.loads(raw[4:4 + ln]))

    def _write_node(self, pno, node):
        blob = pickle.dumps(node.to_tuple(), protocol=4)
        if len(blob) > _SIZE_LIMIT:
            raise OverflowError("node does not fit a page")
        buf = bytearray(PAGE_SIZE)
        buf[0:4] = len(blob).to_bytes(4, "little")
        buf[4:4 + len(blob)] = blob
        self.pool.get(pno)[:] = buf
        self.pool.mark_dirty(pno)

    def _node_size(self, node):
        return len(pickle.dumps(node.to_tuple(), protocol=4))

    def _new_page(self):
        pno = self.next_page
        self.next_page += 1
        return pno

    # ---------- insert ----------

    def insert(self, key, rid):
        """Add one (key, rid) entry. A root split makes the tree one level taller."""
        entry = (key, rid)
        if self.root is None:
            self.root = self._new_page()
            self._write_node(self.root, Node(True, [entry]))
            return
        split = self._insert(self.root, entry)
        if split:
            separator, right_page = split
            old_root = self.root
            self.root = self._new_page()
            self._write_node(self.root, Node(False, [separator], [old_root, right_page]))

    def _insert(self, pno, entry):
        """Insert below page pno. Returns (separator, new right page) if pno split, else None."""
        node = self._read_node(pno)
        if node.leaf:
            i = bisect.bisect_left(node.keys, entry)
            if i < len(node.keys) and node.keys[i] == entry:
                return None  # this exact (key, rid) is already indexed
            node.keys.insert(i, entry)
        else:
            i = bisect.bisect_right(node.keys, entry)
            split = self._insert(node.children[i], entry)
            if not split:
                return None
            separator, right_page = split
            node.keys.insert(i, separator)
            node.children.insert(i + 1, right_page)
        if self._node_size(node) <= _SIZE_LIMIT:
            self._write_node(pno, node)   # still fits in the page
            return None
        return self._split(pno, node)

    def _split(self, pno, node):
        """The node is too big for its page: move its upper half to a new page.
        Like the lab: a leaf COPIES its separator up, an internal node PUSHES it up."""
        mid = len(node.keys) // 2
        right_page = self._new_page()
        if node.leaf:
            right = Node(True, node.keys[mid:], next_page=node.next_page)
            left = Node(True, node.keys[:mid], next_page=right_page)
            separator = right.keys[0]
        else:
            right = Node(False, node.keys[mid + 1:], node.children[mid + 1:])
            left = Node(False, node.keys[:mid], node.children[:mid + 1])
            separator = node.keys[mid]
        self._write_node(pno, left)
        self._write_node(right_page, right)
        return separator, right_page

    # ---------- search ----------

    def _leaf_for(self, entry):
        """Walk from the root down to the leaf where entry belongs."""
        pno = self.root
        if pno is None:
            return None
        node = self._read_node(pno)
        while not node.leaf:
            node = self._read_node(node.children[bisect.bisect_right(node.keys, entry)])
        return node

    def search(self, key):
        """Equality lookup: list of rids (empty when absent)."""
        return self.range_search(key, key)

    def range_search(self, lo, hi):
        """All rids whose key is in [lo, hi]: find the first leaf, then walk right."""
        out = []
        leaf = self._leaf_for((lo, -1))  # rids are >= 0
        while leaf is not None:
            for key, rid in leaf.keys:
                if key > hi:
                    return out
                if key >= lo:
                    out.append(rid)
            leaf = None if leaf.next_page is None else self._read_node(leaf.next_page)
        return out

    # ---------- lifecycle ----------

    def size_bytes(self):
        return self.next_page * PAGE_SIZE

    def flush(self):
        self.pool.flush()
        with open(self.meta_path, "w") as f:
            json.dump({"root": self.root, "next_page": self.next_page}, f)

    def close(self):
        self.flush()
