"""Encryption hook for the storage engine.

The engine calls the hook on every page write (encrypt) and every page
read (decrypt). Any cipher can be plugged in by implementing this
interface; the shipped SHA256StreamEncryption is a small demonstration
cipher (SHA-256 keystream XOR, keystream bound to key + page identity), included to exercise the hook,
not for production use.
"""
import hashlib


class EncryptionHook:
    """Extension point. `page_id` identifies what is being encrypted, a
    (file name, page number) tuple for table pages or an object id string,
    so an implementation can derive a distinct keystream/nonce per unit."""

    def encrypt(self, data: bytes, page_id=None) -> bytes:
        return data

    def decrypt(self, data: bytes, page_id=None) -> bytes:
        return data


class NoEncryption(EncryptionHook):
    pass


class SHA256StreamEncryption(EncryptionHook):
    """Demo stream cipher: XOR with a SHA-256(key || counter) keystream."""

    def __init__(self, key: bytes):
        if isinstance(key, str):
            key = key.encode("utf-8")
        self._key = key

    def _keystream(self, n: int, page_id) -> bytes:
        nonce = repr(page_id).encode("utf-8")
        out = bytearray()
        counter = 0
        while len(out) < n:
            out += hashlib.sha256(self._key + b"|" + nonce + b"|"
                                  + counter.to_bytes(8, "little")).digest()
            counter += 1
        return bytes(out[:n])

    def encrypt(self, data: bytes, page_id=None) -> bytes:
        ks = self._keystream(len(data), page_id)
        return bytes(a ^ b for a, b in zip(data, ks))

    def decrypt(self, data: bytes, page_id=None) -> bytes:
        return self.encrypt(data, page_id)  # XOR is symmetric
