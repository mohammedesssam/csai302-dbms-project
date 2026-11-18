"""Object storage path for the CSAI302 engine.

Large values (documents, blobs) are stored content-addressed outside the
paged table files; pages keep a small reference instead. The storage
engine uses this store transparently for oversized text values.
"""
import hashlib
import json
import os


class ObjectStore:
    def __init__(self, root: str):
        self.root = root
        os.makedirs(root, exist_ok=True)
        self._meta_path = os.path.join(root, "objects.json")
        if os.path.exists(self._meta_path):
            with open(self._meta_path) as f:
                self._meta = json.load(f)
        else:
            self._meta = {}

    def _save_meta(self):
        with open(self._meta_path, "w") as f:
            json.dump(self._meta, f)

    def put(self, data: bytes) -> str:
        """Store bytes, return the object id (content hash)."""
        oid = hashlib.sha256(data).hexdigest()
        path = os.path.join(self.root, oid[:2], oid)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if not os.path.exists(path):
            with open(path, "wb") as f:
                f.write(data)
        self._meta[oid] = {"size": len(data)}
        self._save_meta()
        return oid

    def get(self, oid: str) -> bytes:
        path = os.path.join(self.root, oid[:2], oid)
        with open(path, "rb") as f:
            return f.read()

    def delete(self, oid: str):
        path = os.path.join(self.root, oid[:2], oid)
        if os.path.exists(path):
            os.remove(path)
        self._meta.pop(oid, None)
        self._save_meta()

    def list(self):
        return dict(self._meta)
