# Third-party material

| What | Where | License |
|---|---|---|
| Word vectors, reduced to 96 dimensions by `scripts/build_vectors.py` from spaCy's `en_core_web_md` vectors (Explosion) | `mnemo/data/vectors.npz` | Vectors: CC0 1.0 per the model card; spaCy: MIT |
| Word frequencies used to pick the vocabulary and SIF weights (build time only, not shipped) | `wordfreq` | Apache 2.0 code, data CC BY-SA 4.0 |
| three.js r165 | `mnemo/web/vendor/three.module.min.js` | MIT, see `mnemo/web/vendor/THREE_LICENSE` |
| Sora variable font, latin subset | `mnemo/web/vendor/fonts/` | SIL Open Font License 1.1, see `SORA_OFL.txt` |

Python dependencies (PyTorch, FastAPI, Uvicorn, Pydantic, NumPy, scikit-learn, the Anthropic SDK) are installed from PyPI under their own licenses and are not vendored.
