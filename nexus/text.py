"""Text handling (inherited from MNEMO): tokens, local sentence embeddings and style features.

The encoder is deliberately small and fixed: 96-d word vectors (PCA of spaCy's CC0 vectors, see
scripts/build_vectors.py) for 160k English words, hashed character n-grams for everything else (names, typos,
slang), combined with SIF weights so frequent words count for little. Everything that adapts to the user sits on
top of this frozen layer, in the learners.
"""

from __future__ import annotations

import json
import math
import re
import zlib
from functools import lru_cache
from pathlib import Path

import numpy as np

DATA = Path(__file__).resolve().parent / "data"
TOKEN = re.compile(r"[a-z0-9]+(?:['’][a-z]+)?|[^\sa-z0-9]", re.I)
EMOJI = re.compile("[\U0001f300-\U0001faff\U00002600-\U000027bf\U0001f000-\U0001f2ff]")
SLANG = {
    "lol",
    "lmao",
    "tbh",
    "ngl",
    "idk",
    "omg",
    "btw",
    "imo",
    "rn",
    "ya",
    "gonna",
    "wanna",
    "kinda",
    "sorta",
    "yeah",
    "yep",
    "nah",
    "dude",
    "bro",
    "haha",
    "hahaha",
    "ugh",
    "meh",
    "yo",
    "fr",
    "lowkey",
    "highkey",
    "af",
    "u",
    "ur",
    "thx",
}
FORMAL = {
    "therefore",
    "however",
    "regarding",
    "furthermore",
    "additionally",
    "please",
    "thank",
    "would",
    "could",
    "appreciate",
    "sincerely",
    "indeed",
    "perhaps",
    "nevertheless",
    "accordingly",
}


def tokens(text: str) -> list[str]:
    return [t.lower().replace("’", "'") for t in TOKEN.findall(text)]


def words(text: str) -> list[str]:
    return [t for t in tokens(text) if t[0].isalnum()]


class Encoder:
    """Frozen sentence encoder: unit-length 96-d vectors."""

    def __init__(self, path: Path | None = None, ngram_buckets: int = 1 << 15, seed: int = 7):
        if path is None and not (DATA / "vectors.npz").exists() and (DATA / "vectors.json").exists():
            # the browser editions ship the same arrays as raw files (no archives on the page)
            meta = json.loads((DATA / "vectors.json").read_text())
            self.vectors = np.frombuffer((DATA / "vectors.f16").read_bytes(), np.float16).reshape(meta["shape"]).astype(np.float32)
            self.rows = np.frombuffer((DATA / "vectors.rows").read_bytes(), np.uint16).astype(np.int64)
            words = (DATA / "vectors.words.txt").read_text()
        else:
            z = np.load(path or DATA / "vectors.npz")
            self.vectors = z["vectors"].astype(np.float32)
            self.rows = z["rows"].astype(np.int64)
            words = str(z["words"])
        self.vocab = {w: i for i, w in enumerate(words.split("\n"))}
        self.dim = int(self.vectors.shape[1])
        rng = np.random.default_rng(seed)
        self.ngrams = (rng.standard_normal((ngram_buckets, self.dim)) / math.sqrt(self.dim)).astype(np.float32)
        self.n_vocab = len(self.vocab)

    @lru_cache(maxsize=200_000)
    def word(self, w: str) -> tuple[np.ndarray, float]:
        """Vector for one word and its SIF weight (from its frequency rank)."""
        i = self.vocab.get(w)
        if i is not None:
            p = 1.0 / ((i + 1) * math.log(self.n_vocab))
            return self.vectors[self.rows[i]], 1e-4 / (1e-4 + p)
        g = f"<{w}>"
        grams = [g[k : k + n] for n in (3, 4, 5) for k in range(len(g) - n + 1)] or [g]
        idx = [zlib.crc32(s.encode()) % len(self.ngrams) for s in grams]
        v = self.ngrams[idx].sum(0)
        return v / (np.linalg.norm(v) + 1e-8), 1.0  # unknown words are rare, so they carry full weight

    def encode(self, text: str) -> np.ndarray:
        ws = words(text)
        if not ws:
            return np.zeros(self.dim, np.float32)
        acc = np.zeros(self.dim, np.float32)
        for w in ws:
            v, a = self.word(w)
            acc += a * v
        n = np.linalg.norm(acc)
        return acc / n if n > 0 else acc

    def encode_many(self, texts: list[str]) -> np.ndarray:
        return np.stack([self.encode(t) for t in texts]) if texts else np.zeros((0, self.dim), np.float32)


STYLE_KEYS = ["words", "chars_per_word", "emoji", "exclaim", "question", "caps", "lowercase_start", "slang", "formal", "contractions", "ellipsis"]


def style_features(text: str) -> dict[str, float]:
    ws = words(text)
    n = max(len(ws), 1)
    raw = text.strip()
    return {
        "words": float(len(ws)),
        "chars_per_word": sum(len(w) for w in ws) / n,
        "emoji": float(len(EMOJI.findall(text))),
        "exclaim": float(text.count("!")),
        "question": float(text.count("?")),
        "caps": float(sum(1 for w in re.findall(r"\b[A-Z]{2,}\b", text))),
        "lowercase_start": float(bool(raw) and raw[0].islower()),
        "slang": sum(w in SLANG for w in ws) / n,
        "formal": sum(w in FORMAL for w in ws) / n,
        "contractions": sum("'" in w for w in ws) / n,
        "ellipsis": float("..." in text or "…" in text),
    }


def style_vector(text: str) -> np.ndarray:
    f = style_features(text)
    return np.array(
        [
            math.log1p(f["words"]) / 4,
            f["chars_per_word"] / 8,
            min(f["emoji"], 4) / 4,
            min(f["exclaim"], 4) / 4,
            min(f["question"], 3) / 3,
            min(f["caps"], 3) / 3,
            f["lowercase_start"],
            f["slang"] * 4,
            f["formal"] * 4,
            f["contractions"] * 4,
            f["ellipsis"],
        ],
        np.float32,
    )


def norm_phrase(text: str) -> str:
    """Canonical key for an object phrase: lowercase words without determiners."""
    ws = [w for w in words(text) if w not in {"the", "a", "an", "my", "some", "any", "of", "to"}]
    return " ".join(ws)
