# Third-party material

| What | Where | License |
|---|---|---|
| Brain mesh, derived by `scripts/build_brain_mesh.py` from the ICBM 152 Nonlinear Symmetric 2009a template (Fonov et al., McConnell Brain Imaging Centre), as bundled with nilearn | `nexus/web/assets/brain.bin` | Copyright (C) 1993-2004 Louis Collins, McConnell Brain Imaging Centre, Montreal Neurological Institute, McGill University. Permission to use, copy, modify and distribute with this notice; full text in `third_party/ICBM152_LICENSE.txt` |
| Face mesh, derived by `scripts/build_face_mesh.py` from MediaPipe's canonical face model and iris landmarks (Google) | `third_party/canonical_face_model.obj`, `third_party/face_model_with_iris.obj`, `nexus/web/assets/face.bin` | Apache License 2.0, see `third_party/MEDIAPIPE_LICENSE.txt` |
| Word vectors for the local embedding, reduced to 96 dimensions by `scripts/build_vectors.py` from spaCy's `en_core_web_md` vectors (Explosion) | `nexus/data/vectors.npz` | Vectors: CC0 1.0 per the model card; spaCy: MIT |
| Word frequencies used to pick that vocabulary (build time only, not shipped) | `wordfreq` | Apache 2.0 code, data CC BY-SA 4.0 |
| three.js r165 and its OrbitControls | `nexus/web/vendor/three.module.min.js`, `nexus/web/vendor/OrbitControls.js` | MIT, see `nexus/web/vendor/THREE_LICENSE` |
| Barlow and Barlow Semi Condensed (latin subsets, via Fontsource) | `nexus/web/vendor/fonts/` | SIL Open Font License 1.1, see `BARLOW_OFL.txt` |

Build-time tools for the meshes (nilearn BSD-3-Clause, nibabel MIT, scikit-image BSD-3-Clause, fast-simplification MIT, trimesh MIT) are optional extras and not vendored. Runtime Python dependencies (FastAPI, Uvicorn, httpx, Pydantic, NumPy, cryptography, pypdf, openpyxl, python-docx, optionally keyring and psutil) are installed from PyPI under their own licenses.

The candidate-fact extractor (`nexus/extract.py`) and the text encoder (`nexus/text.py`) come from this repository's earlier MNEMO version.
