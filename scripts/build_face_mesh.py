"""Build NEXUS's holographic face from Google's MediaPipe canonical face model (Apache License 2.0).

The canonical model is a 468-vertex average human face (centimetres, y up, z toward the viewer). This script:

1. opens the eyes and the mouth (the canonical mesh is closed across both) by removing the triangles that span the
   eyelid and inner-lip loops;
2. subdivides twice (Loop) for a smooth surface of about 7,000 vertices;
3. computes morph targets as smooth deformation fields anchored on MediaPipe landmarks: jaw open (a rotation about a
   hinge below the ears), lip spread, lip round, smile, blink left and right, and brow raise. Visemes for lip sync are
   mixed from these in the browser;
4. records the eye centres and iris size from the iris-landmark model, and the original 468-vertex edge list for the
   wireframe overlay;
5. writes one compact binary file, nexus/web/assets/face.bin.

Usage: pip install trimesh networkx; python scripts/build_face_mesh.py
"""

from __future__ import annotations

import json
import struct
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "third_party"
OUT = ROOT / "nexus" / "web" / "assets" / "face.bin"

# MediaPipe face-mesh loops (mediapipe/python/solutions/face_mesh_connections.py). "Right" is the subject's right, -x.
RIGHT_EYE_UPPER = [33, 246, 161, 160, 159, 158, 157, 173, 133]
RIGHT_EYE_LOWER = [33, 7, 163, 144, 145, 153, 154, 155, 133]
LEFT_EYE_UPPER = [263, 466, 388, 387, 386, 385, 384, 398, 362]
LEFT_EYE_LOWER = [263, 249, 390, 373, 374, 380, 381, 382, 362]
LIPS_INNER_UPPER = [78, 191, 80, 81, 82, 13, 312, 311, 310, 415, 308]
LIPS_INNER_LOWER = [78, 95, 88, 178, 87, 14, 317, 402, 318, 324, 308]
RIGHT_BROW = [70, 63, 105, 66, 107, 46, 53, 52, 65, 55]
LEFT_BROW = [300, 293, 334, 296, 336, 276, 283, 282, 295, 285]
MORPHS = ["jawOpen", "spread", "round", "smile", "blinkL", "blinkR", "browUp"]


def read_obj(path):
    v, f = [], []
    for line in open(path):
        t = line.split()
        if not t:
            continue
        if t[0] == "v":
            v.append([float(x) for x in t[1:4]])
        elif t[0] == "f":
            f.append([int(x.split("/")[0]) - 1 for x in t[1:4]])
    return np.array(v), np.array(f)


def smoothstep(a, b, x):
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def gauss(p, c, s):
    return np.exp(-np.sum((p - c) ** 2, axis=-1) / (2 * s * s))


def open_holes(f):
    loops = [set(RIGHT_EYE_UPPER + RIGHT_EYE_LOWER), set(LEFT_EYE_UPPER + LEFT_EYE_LOWER), set(LIPS_INNER_UPPER + LIPS_INNER_LOWER)]
    keep = [tri for tri in f if not any(set(tri) <= lp for lp in loops)]
    return np.array(keep)


def arc_y(base, upper, lower, x):
    """Interpolated y of an eyelid arc at horizontal position x."""
    u = base[upper]
    o = np.argsort(u[:, 0])
    return np.interp(x, u[o, 0], u[o, 1])


def morphs(p, base, iris):
    x, y, z = p[:, 0], p[:, 1], p[:, 2]
    out = {}

    # Jaw: rotate everything below a cut line that follows the gap between the lips, then rises from the mouth corners
    # toward the jaw hinge below the ears.
    up = base[LIPS_INNER_UPPER]
    lo = base[LIPS_INNER_LOWER]
    ou, ol = np.argsort(up[:, 0]), np.argsort(lo[:, 0])
    half = base[291, 0]
    xc = np.clip(x, -half, half)
    mid = (np.interp(xc, up[ou, 0], up[ou, 1]) + np.interp(xc, lo[ol, 0], lo[ol, 1])) / 2
    beyond = np.maximum(0, np.abs(x) - half)
    cut = mid + 0.42 * beyond
    band = 0.08 + 0.16 * beyond
    w = smoothstep(cut + band, cut - band, y) * smoothstep(-3.0, 1.0, z)  # the back of the mask barely moves
    hinge = np.array([0.0, -0.6, -2.2])
    a = -0.30  # negative about +x: the chin swings down and back
    r = p - hinge
    rot = np.stack([r[:, 0], r[:, 1] * np.cos(a) + r[:, 2] * np.sin(a), -r[:, 1] * np.sin(a) + r[:, 2] * np.cos(a)], 1) + hinge
    out["jawOpen"] = (rot - p) * w[:, None]

    mouth = (base[61] + base[291]) / 2
    near_mouth = gauss(p, mouth, 1.6)
    side = np.sign(x)
    corner = np.where(x[:, None] < 0, base[61], base[291])
    cw = gauss(p, corner, 1.05)

    d = np.zeros_like(p)
    d[:, 0] = side * 0.38 * cw
    d[:, 2] = -0.12 * cw
    d[:, 1] = 0.05 * cw
    out["spread"] = d

    d = np.zeros_like(p)
    d[:, 0] = -side * 0.5 * cw
    d[:, 2] = 0.38 * near_mouth * (np.abs(y - mouth[1]) < 1.6)
    out["round"] = d

    cheek = np.where(x[:, None] < 0, np.array([-3.6, -1.6, 4.4]), np.array([3.6, -1.6, 4.4]))
    d = np.zeros_like(p)
    d[:, 0] = side * 0.3 * cw
    d[:, 1] = 0.42 * cw + 0.22 * gauss(p, cheek, 1.4)
    d[:, 2] = -0.15 * cw + 0.08 * gauss(p, cheek, 1.4)
    out["smile"] = d

    for name, upper, lower, ic in [("blinkR", RIGHT_EYE_UPPER, RIGHT_EYE_LOWER, iris[0]), ("blinkL", LEFT_EYE_UPPER, LEFT_EYE_LOWER, iris[1])]:
        up = arc_y(base, upper, lower, x)
        lo = arc_y(base, lower, upper, x)
        inside = smoothstep(1.85, 1.25, np.abs(x - ic[0]))
        above = smoothstep(up + 0.9, up - 0.05, y) * (y > lo - 0.05)
        target = lo + 0.06
        dy = np.where(y >= up - 0.02, (target - up) * smoothstep(up + 0.9, up, y), (target - y) * 0.9)
        wgt = inside * above * (z > ic[2] - 1.5)
        d = np.zeros_like(p)
        d[:, 1] = dy * wgt
        d[:, 2] = 0.12 * wgt * smoothstep(up + 0.6, up, y)  # the lid slides over the eyeball
        out[name] = d

    d = np.zeros_like(p)
    for brow in (RIGHT_BROW, LEFT_BROW):
        c = base[brow].mean(0)
        d[:, 1] += 0.45 * gauss(p, c, 1.5) + 0.12 * gauss(p, c + [0, 2.2, 0], 2.5)
    out["browUp"] = d
    return out


def build():
    import trimesh
    from trimesh.remesh import subdivide_loop

    base, f = read_obj(SRC / "canonical_face_model.obj")
    iris_v, _ = read_obj(SRC / "face_model_with_iris.obj")
    iris = np.array([iris_v[468], iris_v[473]])  # right, left iris centres
    iris_r = float(np.linalg.norm(iris_v[469] - iris_v[468]))
    wire = sorted({tuple(sorted((int(a), int(b)))) for tri in f for a, b in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0]))})
    f_open = open_holes(f)
    v, fs = subdivide_loop(base, f_open, iterations=2)
    m = trimesh.Trimesh(v, fs, process=False)
    n = np.asarray(m.vertex_normals)
    mt = morphs(v, base, iris)
    landmarks = {
        "irisR": iris[0].tolist(),
        "irisL": iris[1].tolist(),
        "irisRadius": iris_r,
        "mouth": ((base[13] + base[14]) / 2).tolist(),
        "mouthWidth": float(base[291, 0] - base[61, 0]),
        "noseTip": base[4].tolist(),
        "chin": base[152].tolist(),
        "forehead": base[10].tolist(),
        "jawHinge": [0.0, -0.6, -2.2],
    }
    header = {
        "format": "nexus-face",
        "version": 1,
        "units": "cm",
        "source": "MediaPipe canonical face model, Apache-2.0",
        "count": len(v),
        "faces": len(fs),
        "morphs": MORPHS,
        "landmarks": landmarks,
        "wireVertices": len(base),
        "wireEdges": len(wire),
        "blocks": {},
    }
    blobs = []
    off = 0

    def add(key, arr):
        nonlocal off
        raw = arr.tobytes()
        pad = (-len(raw)) % 4
        blobs.append(raw + b"\0" * pad)
        header["blocks"][key] = off
        off += len(raw) + pad

    add("position", v.astype(np.float32))
    add("normal", n.astype(np.float32))
    add("index", fs.astype(np.uint32))
    for k in MORPHS:
        add("morph:" + k, mt[k].astype(np.float32))
    add("wirePosition", base.astype(np.float32))
    add("wireIndex", np.array(wire, np.uint16))
    hj = json.dumps(header).encode()
    hj += b" " * ((-len(hj)) % 4)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_bytes(b"NXFC" + struct.pack("<I", len(hj)) + hj + b"".join(blobs))
    print(f"wrote {OUT} ({OUT.stat().st_size // 1024} KB): {len(v)} vertices, {len(fs)} faces")


if __name__ == "__main__":
    build()
