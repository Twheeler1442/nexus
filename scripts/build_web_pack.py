"""Build the browser brain's word-vector pack from mnemo/data/vectors.npz.

The browser keeps the first 64 principal components of every word vector, quantized to int8 with one scale per
dimension (about 1 MB instead of 3 MB as float16), plus the words in frequency order so SIF weights match.

    python scripts/build_web_pack.py
"""

import base64
import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
DIM = 64
KEEP = 16000  # most frequent words; rarer ones fall back to character n-grams, as unknown words do

z = np.load(ROOT / "mnemo" / "data" / "vectors.npz")
all_words = str(z["words"]).split("\n")
# the tokenizer never yields hyphenated forms, so keep plain words and remember each one's true frequency rank
keep = [i for i, w in enumerate(all_words) if "-" not in w][:KEEP]
vectors = z["vectors"].astype(np.float32)[z["rows"].astype(np.int64)[keep]][:, :DIM]
words = [all_words[i] for i in keep]
scale = np.abs(vectors).max(0) / 127.0
q = np.clip(np.round(vectors / scale), -127, 127).astype(np.int8)
err = np.abs(q * scale - vectors).mean() / np.abs(vectors).mean()
pack = {
    "dim": DIM,
    "rank_total": len(all_words),
    "words": "\n".join(words),
    "scale": [round(float(s), 8) for s in scale],
    "vecs": base64.b64encode(q.tobytes()).decode(),
    "ranks": base64.b64encode(np.array(keep, np.uint32).tobytes()).decode(),
    "source": "PCA of spaCy en_core_web_md vectors (CC0), see THIRD_PARTY_NOTICES.md",
}
out = ROOT / "mnemo" / "web" / "data" / "words.json"
out.write_text(json.dumps(pack))
print(f"{len(words)} of {len(all_words)} words x {DIM} dims, mean relative quantization error {err:.3%}, {out.stat().st_size / 1e6:.2f} MB")
