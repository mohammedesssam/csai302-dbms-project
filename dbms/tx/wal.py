"""Write-ahead log (CSAI302 Milestone 4).

Every change is appended here and flushed before the change is applied in
memory, so a committed transaction survives a crash and an uncommitted one
leaves nothing behind. Records carry a CRC32 so a torn tail is detected and
cut instead of trusted.

Record types: begin, insert, update, delete, commit, abort.
"""
import os
import pickle
import zlib

LOG_NAME = "wal.log"


class WriteAheadLog:
    def __init__(self, directory):
        os.makedirs(directory, exist_ok=True)
        self.path = os.path.join(directory, LOG_NAME)
        self.records = self._read()
        if os.path.exists(self.path):
            with open(self.path, "r+b") as valid:
                valid.truncate(self.valid_bytes)
        self.handle = open(self.path, "ab")

    def _read(self):
        self.valid_bytes = 0
        if not os.path.exists(self.path):
            return []
        out = []
        with open(self.path, "rb") as f:
            while True:
                header = f.read(8)
                if len(header) < 8:
                    break
                length = int.from_bytes(header[0:4], "little")
                crc = int.from_bytes(header[4:8], "little")
                body = f.read(length)
                if len(body) < length:
                    break                      # torn tail: drop the rest
                if zlib.crc32(body) != crc:
                    break
                out.append(pickle.loads(body))
                self.valid_bytes = f.tell()
        return out

    def append(self, record, sync=True):
        body = pickle.dumps(record, protocol=4)
        self.handle.write(len(body).to_bytes(4, "little")
                          + zlib.crc32(body).to_bytes(4, "little")
                          + body)
        if sync:
            self.flush()
        self.records.append(record)
        return len(self.records) - 1

    def flush(self):
        self.handle.flush()
        os.fsync(self.handle.fileno())

    def truncate(self, keep=None):
        """Drop the log after a checkpoint has made it unnecessary."""
        self.handle.close()
        self.records = list(keep or [])
        with open(self.path, "wb") as f:
            for record in self.records:
                body = pickle.dumps(record, protocol=4)
                f.write(len(body).to_bytes(4, "little")
                        + zlib.crc32(body).to_bytes(4, "little") + body)
        self.handle = open(self.path, "ab")

    def close(self):
        self.handle.close()
