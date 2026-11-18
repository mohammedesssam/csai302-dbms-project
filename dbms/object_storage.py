"""Object storage path for the CSAI302 engine.

Large values (documents, blobs) are stored content-addressed (encrypted with the
engine's hook when one is set) outside the
paged table files; pages keep a small reference instead. The storage
engine uses this store transparently for oversized text values.
"""
import hashlib
import json
import os


class ObjectStore:
    def __init__(self, root: str, encryption_hook=None):
        self.root = root
        self.hook = encryption_hook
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

    def _enc(self, oid, data):
        return self.hook.encrypt(data, page_id=oid) if self.hook else data

    def _dec(self, oid, data):
        return self.hook.decrypt(data, page_id=oid) if self.hook else data

    def put(self, data: bytes) -> str:
        """Store bytes, return the object id (content hash)."""
        oid = hashlib.sha256(data).hexdigest()
        path = os.path.join(self.root, oid[:2], oid)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if not os.path.exists(path):
            with open(path, "wb") as f:
                f.write(self._enc(oid, data))
        self._meta[oid] = {"size": len(data)}
        self._save_meta()
        return oid

    def get(self, oid: str) -> bytes:
        path = os.path.join(self.root, oid[:2], oid)
        with open(path, "rb") as f:
            return self._dec(oid, f.read())

    def delete(self, oid: str):
        path = os.path.join(self.root, oid[:2], oid)
        if os.path.exists(path):
            os.remove(path)
        self._meta.pop(oid, None)
        self._save_meta()

    def list(self):
        return dict(self._meta)
