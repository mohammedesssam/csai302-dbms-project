"""B+ Tree index stored in fixed-size pages on top of the paged file layer.

Each node occupies one page of the index file, so the tree persists across
restarts and its pages are cached by a buffer pool like table pages.
Keys map to lists of row ids (duplicate keys are supported). Equality and
range lookups are provided; range scans follow the leaf chain.
"""
import bisect
import json
import os
import pickle

from ..storage.buffer_pool import BufferPool
from ..storage.page import PAGE_SIZE

_SIZE_LIMIT = PAGE_SIZE - 64


class BPlusTree:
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
        (ln,) = int.from_bytes(raw[0:4], "little"),
        ln = int.from_bytes(raw[0:4], "little")
        return pickle.loads(raw[4:4 + ln])

    def _write_node(self, pno, node):
        blob = pickle.dumps(node, protocol=4)
        if len(blob) > _SIZE_LIMIT:
            raise OverflowError("node does not fit a page")
        buf = bytearray(PAGE_SIZE)
        buf[0:4] = len(blob).to_bytes(4, "little")
        buf[4:4 + len(blob)] = blob
        self.pool.get(pno)[:] = buf
        self.pool.mark_dirty(pno)

    def _node_size(self, node):
        return len(pickle.dumps(node, protocol=4))

    def _new_page(self):
        pno = self.next_page
        self.next_page += 1
        return pno

    @staticmethod
    def _leaf(keys=None, values=None, nxt=None):
        return (True, keys or [], values or [], nxt)

    @staticmethod
    def _internal(keys=None, children=None):
        return (False, keys or [], children or [])

    # ---------- insert ----------

    def insert(self, key, rid):
        if self.root is None:
            pno = self._new_page()
            self._write_node(pno, self._leaf([key], [[rid]]))
            self.root = pno
            return
        split = self._insert(self.root, key, rid)
        if split:
            promoted, right = split
            new_root = self._new_page()
            self._write_node(new_root, self._internal([promoted], [self.root, right]))
            self.root = new_root

    def _insert(self, pno, key, rid):
        node = self._read_node(pno)
        if node[0]:  # leaf
            _, keys, values, nxt = node
            i = bisect.bisect_left(keys, key)
            if i < len(keys) and keys[i] == key:
                values[i].append(rid)
            else:
                keys.insert(i, key)
                values.insert(i, [rid])
            node = (True, keys, values, nxt)
            if self._node_size(node) <= _SIZE_LIMIT:
                self._write_node(pno, node)
                return None
            mid = len(keys) // 2
            right_pno = self._new_page()
            right = (True, keys[mid:], values[mid:], nxt)
            left = (True, keys[:mid], values[:mid], right_pno)
            self._write_node(pno, left)
            self._write_node(right_pno, right)
            return (right[1][0], right_pno)
        # internal
        _, keys, children = node
        i = bisect.bisect_right(keys, key)
        split = self._insert(children[i], key, rid)
        if not split:
            return None
        promoted, right = split
        keys = keys[:i] + [promoted] + keys[i:]
        children = children[:i + 1] + [right] + children[i + 1:]
        node = (False, keys, children)
        if self._node_size(node) <= _SIZE_LIMIT:
            self._write_node(pno, node)
            return None
        mid = len(keys) // 2
        up = keys[mid]
        right_pno = self._new_page()
        left = (False, keys[:mid], children[:mid + 1])
        right_node = (False, keys[mid + 1:], children[mid + 1:])
        self._write_node(pno, left)
        self._write_node(right_pno, right_node)
        return (up, right_pno)

    # ---------- search ----------

    def _leaf_for(self, key):
        pno = self.root
        if pno is None:
            return None, None
        while True:
            node = self._read_node(pno)
            if node[0]:
                return pno, node
            i = bisect.bisect_right(node[1], key)
            pno = node[2][i]

    def search(self, key):
        """Equality lookup: list of rids (empty when absent)."""
        _, leaf = self._leaf_for(key)
        if leaf is None:
            return []
        i = bisect.bisect_left(leaf[1], key)
        if i < len(leaf[1]) and leaf[1][i] == key:
            return list(leaf[2][i])
        return []

    def range_search(self, lo, hi):
        """All rids whose key is in [lo, hi], following the leaf chain."""
        out = []
        pno, leaf = self._leaf_for(lo)
        if leaf is None:
            return out
        while leaf is not None:
            for k, rids in zip(leaf[1], leaf[2]):
                if k < lo:
                    continue
                if k > hi:
                    return out
                out.extend(rids)
            nxt = leaf[3]
            if nxt is None:
                break
            leaf = self._read_node(nxt)
        return out

    # ---------- lifecycle ----------

    def flush(self):
        self.pool.flush()
        with open(self.meta_path, "w") as f:
            json.dump({"root": self.root, "next_page": self.next_page}, f)

    def close(self):
        self.flush()
