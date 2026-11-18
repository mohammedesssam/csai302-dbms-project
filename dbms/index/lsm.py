"""LSM Tree index: in-memory memtable flushed to sorted runs (SSTables).

Writes are absorbed by the memtable and flushed sequentially, which makes
the LSM Tree favourable for write-heavy workloads. Reads check the
memtable first, then the SSTables newest to oldest. When too many runs
accumulate they are compacted into a single sorted run.
"""
import bisect
import json
import os
import pickle


class LSMTree:
    kind = "lsm"

    def __init__(self, directory, memtable_limit=10000, fanout=4):
        self.dir = directory
        os.makedirs(directory, exist_ok=True)
        self.memtable_limit = memtable_limit
        self.fanout = fanout
        self.memtable = {}   # key -> [rids]
        self._cache = {}     # sstable name -> (sorted [(key, [rids])], [keys])
        mpath = os.path.join(directory, "manifest.json")
        if os.path.exists(mpath):
            with open(mpath) as f:
                m = json.load(f)
            self.sstables = m["sstables"]
            self.seq = m["seq"]
        else:
            self.sstables = []  # newest first
            self.seq = 0
        self._mpath = mpath

    def _save_manifest(self):
        with open(self._mpath, "w") as f:
            json.dump({"sstables": self.sstables, "seq": self.seq}, f)

    def _load_sst(self, name):
        if name not in self._cache:
            with open(os.path.join(self.dir, name), "rb") as f:
                data = pickle.load(f)
            self._cache[name] = (data, [k for k, _ in data])
        return self._cache[name]

    def insert(self, key, rid):
        self.memtable.setdefault(key, []).append(rid)
        if len(self.memtable) >= self.memtable_limit:
            self._flush_memtable()

    def _flush_memtable(self):
        if not self.memtable:
            return
        name = f"sst_{self.seq:06d}.dat"
        self.seq += 1
        data = sorted(self.memtable.items())
        with open(os.path.join(self.dir, name), "wb") as f:
            pickle.dump(data, f, protocol=4)
        self.memtable = {}
        self.sstables.insert(0, name)
        self._save_manifest()
        if len(self.sstables) > self.fanout:
            self._compact()

    def _compact(self):
        merged = {}
        for name in reversed(self.sstables):  # union of rids across runs
            for key, rids in self._load_sst(name)[0]:
                existing = merged.setdefault(key, [])
                for r in rids:
                    if r not in existing:
                        existing.append(r)
        name = f"sst_{self.seq:06d}.dat"
        self.seq += 1
        with open(os.path.join(self.dir, name), "wb") as f:
            pickle.dump(sorted(merged.items()), f, protocol=4)
        for old in self.sstables:
            self._cache.pop(old, None)
            os.remove(os.path.join(self.dir, old))
        self.sstables = [name]
        self._save_manifest()

    def get(self, key):
        """Equality lookup: list of rids (empty when absent).

        Index entries are additive: the same key may live in the memtable
        and in several runs with different rids, so all levels are merged."""
        out = []
        if key in self.memtable:
            out.extend(self.memtable[key])
        for name in self.sstables:
            data, keys = self._load_sst(name)
            i = bisect.bisect_left(keys, key)
            if i < len(keys) and keys[i] == key:
                out.extend(data[i][1])
        return out

    search = get   # same name as the B+ Tree, so the query layer treats both alike

    def range_search(self, lo, hi):
        """All rids whose key is in [lo, hi]: memtable plus every run."""
        out = []
        for key, rids in self.memtable.items():
            if lo <= key <= hi:
                out.extend(rids)
        for name in self.sstables:
            data, keys = self._load_sst(name)
            i = bisect.bisect_left(keys, lo)
            while i < len(keys) and keys[i] <= hi:
                out.extend(data[i][1])
                i += 1
        return out

    def size_bytes(self):
        return sum(os.path.getsize(os.path.join(self.dir, n)) for n in self.sstables)

    def flush(self):
        self._flush_memtable()
        self._save_manifest()

    def close(self):
        self.flush()
