"""Encryption hook for the storage engine.

The engine calls the hook on every page write (encrypt) and every page
read (decrypt). Any cipher can be plugged in by implementing this
interface; the shipped SHA256StreamEncryption is a small demonstration
cipher (SHA-256 counter keystream XOR), included to exercise the hook,
not for production use.
"""
import hashlib


class EncryptionHook:
    def encrypt(self, data: bytes) -> bytes:
        return data

    def decrypt(self, data: bytes) -> bytes:
        return data


class NoEncryption(EncryptionHook):
    pass


class SHA256StreamEncryption(EncryptionHook):
    """Demo stream cipher: XOR with a SHA-256(key || counter) keystream."""

    def __init__(self, key: bytes):
        if isinstance(key, str):
            key = key.encode("utf-8")
        self._key = key

    def _keystream(self, n: int) -> bytes:
        out = bytearray()
        counter = 0
        while len(out) < n:
            out += hashlib.sha256(self._key + counter.to_bytes(8, "little")).digest()
            counter += 1
        return bytes(out[:n])

    def encrypt(self, data: bytes) -> bytes:
        ks = self._keystream(len(data))
        return bytes(a ^ b for a, b in zip(data, ks))

    def decrypt(self, data: bytes) -> bytes:
        return self.encrypt(data)  # XOR is symmetric
