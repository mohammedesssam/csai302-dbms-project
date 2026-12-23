"""Persistent product embeddings and hybrid SQL + IVF search."""
import hashlib
import json
import re
from .dist.ivf import IVF, unit
from .dist.vector import VectorTable
from .integrated import IntegratedDatabase

MODEL = "sentence-transformers/all-MiniLM-L6-v2"


class PretrainedEmbedder:
    model = MODEL
    dimension = 384

    def __init__(self):
        from sentence_transformers import SentenceTransformer
        self.encoder = SentenceTransformer(self.model, device="cpu")

    def encode(self, text):
        return self.encoder.encode(text, normalize_embeddings=True).tolist()


class FixtureEmbedder:
    """Deterministic offline test fixture, NOT a pretrained semantic model."""
    model = "fixture-hashed-words-v1"
    dimension = 64

    def encode(self, text):
        v = [0.] * self.dimension
        for token in re.findall(r"\w+", text.lower()):
            h = int.from_bytes(hashlib.sha256(token.encode()).digest()[:8], "big")
            v[h % self.dimension] += 1
        return unit(v)


class ProductSearch:
    def __init__(self, db: IntegratedDatabase, embedder):
        self.db = db
        self.embedder = embedder
        if "products" not in db.tx.tables:
            db.create_table("products", [("id","int"), ("description","str"),
                            ("category","str"), ("price","float"), ("embedding","str"),
                            ("model","str"), ("dimension","int")])

    def _fields(self, description):
        vector = list(unit(self.embedder.encode(description)))
        if len(vector) != self.embedder.dimension:
            raise ValueError("embedding dimension mismatch")
        return dict(description=description, embedding=json.dumps(vector),
                    model=self.embedder.model, dimension=len(vector))

    def add(self, tx, product_id, description, category, price):
        if any(r["id"] == product_id for _,r in self.db.tx.scan(tx,"products")):
            raise ValueError("duplicate product ID")
        return self.db.insert(tx,"products",dict(id=product_id, category=category,
                                      price=price, **self._fields(description)))

    def update(self, tx, rid, description, **fields):
        if set(fields) - {"category", "price"}:
            raise ValueError("only category and price may change with description")
        return self.db.update(tx, "products", rid, dict(**fields, **self._fields(description)))

    def delete(self, tx, rid):
        return self.db.delete(tx, "products", rid)

    def search(self, tx, text, *, where=None, params=None, k=5, nprobe=2, nlist=8, approximate=True):
        # The same snapshot must supply the filter and all vectors.
        with self.db.tx.mutex:
            records = self.db.execute(tx, "SELECT id, embedding, model, dimension FROM products")["rows"]
            filtered = self.db.execute(tx, "SELECT id FROM products" +
                                       (" WHERE " + where if where else ""), params)["rows"]
        allowed = {r["id"] for r in filtered}
        rows = {}
        for r in records:
            if r["model"] != self.embedder.model or r["dimension"] != self.embedder.dimension:
                raise ValueError("embedding model mismatch; rebuild product embeddings")
            rows[r["id"]] = json.loads(r["embedding"])
        query = self.embedder.encode(text)
        if approximate:
            return IVF(rows, nlist=nlist).search(query, k, nprobe, allowed)
        vectors = VectorTable(self.embedder.dimension)
        for key in rows:
            if key in allowed:
                vectors.add(key, rows[key])
        return sorted(vectors.search(query, k=len(vectors) or 1),
                      key=lambda hit: (-hit[1], str(hit[0])))[:k]
