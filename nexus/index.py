"""Hybrid search over everything NEXUS may use as context: profile attributes, entities, goals, projects, memories,
document chunks and research findings.

Two retrievers, fused by reciprocal rank: SQLite FTS5 (BM25 keyword match) and a local embedding (the 96-dimension
SIF sentence encoder inherited from MNEMO, which runs on the CPU in microseconds and never calls a network). Deleting a
record deletes its index rows in the same call, so forgotten content cannot resurface through search.
"""

from __future__ import annotations

import threading

import numpy as np

from .db import Database
from .text import Encoder, words

STOP = {
    "the",
    "a",
    "an",
    "and",
    "or",
    "of",
    "to",
    "in",
    "on",
    "for",
    "is",
    "are",
    "was",
    "it",
    "this",
    "that",
    "with",
    "my",
    "me",
    "i",
    "you",
    "what",
    "how",
    "do",
    "does",
    "can",
    "be",
    "about",
    "at",
    "as",
    "by",
    "from",
    "your",
    "we",
    "our",
    "they",
    "them",
    "please",
    "tell",
}


class SearchIndex:
    def __init__(self, db: Database, encoder: Encoder | None = None):
        self.db = db
        self.enc = encoder or Encoder()
        self.lock = threading.RLock()
        self._cache: dict[str, tuple[list[str], np.ndarray]] = {}

    def put(self, item_type: str, item_id: str, text: str) -> None:
        text = (text or "").strip()
        vec = self.enc.encode(text).astype(np.float16).tobytes()
        with self.db.tx() as c:
            c.execute("DELETE FROM search_fts WHERE item_type = ? AND item_id = ?", (item_type, item_id))
            c.execute("INSERT INTO search_fts(item_type, item_id, text) VALUES (?,?,?)", (item_type, item_id, text))
            c.execute("INSERT INTO embeddings VALUES (?,?,?) ON CONFLICT(item_type, item_id) DO UPDATE SET vec = excluded.vec", (item_type, item_id, vec))
        with self.lock:
            self._cache.pop(item_type, None)

    def drop(self, item_type: str, item_id: str) -> None:
        with self.db.tx() as c:
            c.execute("DELETE FROM search_fts WHERE item_type = ? AND item_id = ?", (item_type, item_id))
            c.execute("DELETE FROM embeddings WHERE item_type = ? AND item_id = ?", (item_type, item_id))
        with self.lock:
            self._cache.pop(item_type, None)

    def drop_many(self, item_type: str, ids: list[str]) -> None:
        if not ids:
            return
        with self.db.tx() as c:
            for i in range(0, len(ids), 400):
                part = ids[i : i + 400]
                ph = ",".join("?" * len(part))
                c.execute(f"DELETE FROM search_fts WHERE item_type = ? AND item_id IN ({ph})", (item_type, *part))
                c.execute(f"DELETE FROM embeddings WHERE item_type = ? AND item_id IN ({ph})", (item_type, *part))
        with self.lock:
            self._cache.pop(item_type, None)

    def _matrix(self, item_type: str) -> tuple[list[str], np.ndarray]:
        with self.lock:
            if item_type not in self._cache:
                rows = self.db.q("SELECT item_id, vec FROM embeddings WHERE item_type = ?", (item_type,))
                ids = [r["item_id"] for r in rows]
                mat = np.stack([np.frombuffer(r["vec"], np.float16).astype(np.float32) for r in rows]) if rows else np.zeros((0, self.enc.dim), np.float32)
                self._cache[item_type] = (ids, mat)
            return self._cache[item_type]

    def keyword(self, query: str, types: list[str], k: int) -> list[tuple[str, str, float]]:
        terms = [w for w in words(query) if len(w) > 1 and w not in STOP]
        if not terms:
            return []
        match = " OR ".join('"' + t.replace('"', "") + '"' for t in terms[:16])
        ph = ",".join("?" * len(types))
        try:
            rows = self.db.q(
                f"SELECT item_type, item_id, bm25(search_fts) AS s FROM search_fts WHERE search_fts MATCH ? AND item_type IN ({ph}) ORDER BY s LIMIT ?",
                (match, *types, k),
            )
        except Exception:
            return []
        return [(r["item_type"], r["item_id"], -float(r["s"])) for r in rows]

    def semantic(self, query: str, types: list[str], k: int) -> list[tuple[str, str, float]]:
        q = self.enc.encode(query)
        if not np.any(q):
            return []
        out = []
        for t in types:
            ids, mat = self._matrix(t)
            if not ids:
                continue
            sims = mat @ q
            top = np.argsort(-sims)[:k]
            out += [(t, ids[i], float(sims[i])) for i in top if sims[i] > 0.2]
        out.sort(key=lambda x: -x[2])
        return out[:k]

    def search(self, query: str, types: list[str], k: int = 8) -> list[dict]:
        """Reciprocal-rank fusion of keyword and embedding results; each hit says which retriever found it."""
        kw = self.keyword(query, types, k * 3)
        sem = self.semantic(query, types, k * 3)
        fused: dict[tuple[str, str], dict] = {}
        for name, res in (("keyword", kw), ("semantic", sem)):
            for rank, (t, i, s) in enumerate(res):
                h = fused.setdefault((t, i), {"item_type": t, "item_id": i, "score": 0.0, "via": []})
                h["score"] += 1.0 / (60 + rank)
                h["via"].append(name)
                h[name] = round(s, 4)
        return sorted(fused.values(), key=lambda h: -h["score"])[:k]
