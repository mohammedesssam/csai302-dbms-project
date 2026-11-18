import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from dbms.encryption import SHA256StreamEncryption
from dbms.object_storage import ObjectStore
from dbms.storage.engine import StorageEngine


class TestObjectStore(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_roundtrip_and_dedup(self):
        s = ObjectStore(os.path.join(self.dir, "obj"))
        oid1 = s.put(b"hello world")
        oid2 = s.put(b"hello world")
        self.assertEqual(oid1, oid2)
        self.assertEqual(s.get(oid1), b"hello world")

    def test_engine_offloads_large_values(self):
        e = StorageEngine(self.dir, object_threshold=50)
        e.create_table("docs", [("id", "int"), ("body", "str")])
        big = "x" * 500
        e.insert("docs", {"id": 1, "body": big})
        e.insert("docs", {"id": 2, "body": "small"})
        self.assertGreater(e.stats()["objects"], 0)
        e.close()
        e2 = StorageEngine(self.dir, object_threshold=50)
        rows = {r["id"]: r["body"] for r in e2.scan("docs")}
        self.assertEqual(rows[1], big)
        self.assertEqual(rows[2], "small")
        e2.close()


class TestEncryptionHook(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_pages_encrypted_at_rest_and_readable(self):
        hook = SHA256StreamEncryption(b"course-project-demo-key")
        e = StorageEngine(self.dir, encryption_hook=hook)
        e.create_table("t", [("id", "int"), ("v", "str")])
        e.insert("t", {"id": 1, "v": "plaintext-marker"})
        e.close()
        with open(os.path.join(self.dir, "t.rows"), "rb") as f:
            raw = f.read()
        self.assertNotIn(b"plaintext-marker", raw)
        e2 = StorageEngine(self.dir, encryption_hook=SHA256StreamEncryption(b"course-project-demo-key"))
        rows = list(e2.scan("t"))
        self.assertEqual(rows[0]["v"], "plaintext-marker")
        e2.close()


if __name__ == "__main__":
    unittest.main()
