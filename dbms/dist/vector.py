"""Exact top-k vector search (CSAI302 Milestone 5 baseline).

Fixed-dimension vectors are stored with their key and searched by a full
scan: cosine similarity or Euclidean distance, every row compared, the best k
returned in order. This is the required exact baseline, not an approximate
index; the benchmark reports its latency against the row count so an ANN
index has something honest to be measured against.
"""
import math

METRICS = ("cosine", "euclidean")


class VectorTable:
    def __init__(self, dimension, metric="cosine"):
        if metric not in METRICS:
            raise ValueError(f"metric must be one of {METRICS}")
        self.dimension = dimension
        self.metric = metric
        self.rows = {}          # key -> tuple of floats

    def add(self, key, vector):
        if len(vector) != self.dimension:
            raise ValueError(f"expected {self.dimension} dimensions, got {len(vector)}")
        self.rows[key] = tuple(float(value) for value in vector)

    def remove(self, key):
        self.rows.pop(key, None)

    def __len__(self):
        return len(self.rows)

    def score(self, left, right):
        if self.metric == "cosine":
            return _cosine(left, right)
        return _euclidean(left, right)

    def search(self, query, k=5):
        """The k closest rows: cosine returns the highest scores, euclidean the lowest."""
        if len(query) != self.dimension:
            raise ValueError(f"expected {self.dimension} dimensions, got {len(query)}")
        if k <= 0:
            raise ValueError("k must be positive")
        scored = [(key, self.score(query, vector)) for key, vector in self.rows.items()]
        reverse = self.metric == "cosine"
        scored.sort(key=lambda item: item[1], reverse=reverse)
        return scored[:k]


def _cosine(left, right):
    dot = sum(a * b for a, b in zip(left, right))
    norm = math.sqrt(sum(a * a for a in left)) * math.sqrt(sum(b * b for b in right))
    if norm == 0:
        return 0.0
    return max(-1.0, min(1.0, dot / norm))


def _euclidean(left, right):
    return math.sqrt(sum((a - b) ** 2 for a, b in zip(left, right)))
