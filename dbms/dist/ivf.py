"""Custom cosine IVF: spherical k-means, inverted lists and exact reranking."""
import math
import random
from .vector import _cosine


def unit(values):
    result = tuple(float(v) for v in values)
    if not all(math.isfinite(v) for v in result):
        raise ValueError("non-finite vector")
    norm = math.sqrt(sum(v*v for v in result))
    return tuple(v/norm for v in result) if norm else result


class IVF:
    def __init__(self, rows, nlist=8, seed=2026, iterations=5):
        if nlist < 1:
            raise ValueError("nlist must be positive")
        self.rows = {key: unit(v) for key, v in rows.items()}
        self.dim = len(next(iter(self.rows.values()), ()))
        if any(len(v) != self.dim for v in self.rows.values()):
            raise ValueError("dimension mismatch")
        vectors = list(self.rows.values())
        self.centroids = random.Random(seed).sample(vectors, min(nlist, len(vectors)))
        self.buckets = [[] for _ in self.centroids]
        for _ in range(iterations):
            self._assign()
            for i, keys in enumerate(self.buckets):
                if keys:
                    self.centroids[i] = unit([sum(self.rows[k][j] for k in keys)
                                              for j in range(self.dim)])
        self._assign()

    def _assign(self):
        self.buckets = [[] for _ in self.centroids]
        for key, v in self.rows.items():
            i = max(range(len(self.centroids)), key=lambda j: _cosine(v, self.centroids[j]))
            self.buckets[i].append(key)

    def search(self, query, k=5, nprobe=2, allowed=None):
        if k < 1 or nprobe < 1:
            raise ValueError("k and nprobe must be positive")
        if not self.rows:
            return []
        q = unit(query)
        if len(q) != self.dim:
            raise ValueError("dimension mismatch")
        clusters = sorted(range(len(self.centroids)), key=lambda i: _cosine(q, self.centroids[i]), reverse=True)
        candidates = []
        for i, cluster in enumerate(clusters):
            candidates.extend(key for key in self.buckets[cluster] if allowed is None or key in allowed)
            if i+1 >= nprobe and len(candidates) >= k:
                break
        scored = [(key, _cosine(q, self.rows[key])) for key in candidates]
        return sorted(scored, key=lambda hit: (-hit[1], str(hit[0])))[:k]
