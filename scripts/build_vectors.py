"""Build MNEMO's compact word vectors from spaCy's en_core_web_md.

    pip install spacy wordfreq https://github.com/explosion/spacy-models/releases/download/en_core_web_md-3.8.0/en_core_web_md-3.8.0-py3-none-any.whl
    python scripts/build_vectors.py

The source vectors are Explosion's CC0 vectors (OSCAR, Wikipedia, OpenSubtitles, WMT News) shipped in the MIT
licensed en_core_web_md package: 20,000 distinct vectors shared by 684,830 strings. This keeps every lowercase word
that English text actually uses (wordfreq Zipf >= 1.5), projects the 300 dimensions onto their top 96 principal
components and stores everything as float16 in mnemo/data/vectors.npz (about 5 MB).
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import spacy
from wordfreq import zipf_frequency

OUT = Path(__file__).resolve().parent.parent / "mnemo" / "data" / "vectors.npz"
DIM = 96
WORD = re.compile(r"^[a-z][a-z'\-]{0,23}$")


def main() -> None:
    nlp = spacy.load("en_core_web_md")
    vec = nlp.vocab.vectors
    data = np.asarray(vec.data, dtype=np.float32)
    words, rows = [], []
    for key, row in vec.key2row.items():
        s = nlp.vocab.strings[key]
        if WORD.match(s) and zipf_frequency(s, "en") >= 1.5:
            words.append(s)
            rows.append(row)
    order = np.argsort([-zipf_frequency(w, "en") for w in words], kind="stable")
    words = [words[i] for i in order]
    rows = np.array([rows[i] for i in order])
    used, remap = np.unique(rows, return_inverse=True)
    X = data[used]
    mu = X.mean(0)
    _, _, vt = np.linalg.svd(X - mu, full_matrices=False)
    Z = (X - mu) @ vt[:DIM].T
    Z /= np.linalg.norm(Z, axis=1, keepdims=True) + 1e-8
    OUT.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(OUT, vectors=Z.astype(np.float16), rows=remap.astype(np.uint16),
                        words=np.array("\n".join(words)), dim=DIM)
    print(f"{len(words):,} words -> {len(used):,} vectors x {DIM} dims, {OUT.stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
