"""Build NEXUS's anatomical brain mesh from the ICBM 152 2009 template bundled with nilearn.

The template (Fonov et al. 2009/2011, McConnell Brain Imaging Centre) is a 1 mm average of 152 adult MRI scans and is
distributed under a permissive copyright notice, reproduced in nexus/web/assets/BRAIN_LICENSE.txt. This script:

1. adds the grey and white matter probability maps and separates cerebrum, cerebellum and brainstem with a seeded
   watershed on tissue probability (boundaries settle in the CSF gaps: tentorium, fourth ventricle);
2. splits the cerebrum at the midline into two hemispheres and extracts each part with marching cubes at 1 mm, so the
   real gyri and sulci of the average brain survive;
3. extracts the corpus callosum (midline white matter), thalami, hippocampi and amygdalae as isosurfaces of the template
   inside anatomical bounding boxes (approximate: the boxes, not an atlas, define them);
4. decimates, smooths lightly, computes a fold depth per vertex (how far a vertex sits inside the local surface) for
   shading, assigns each cortical vertex to a lobe by MNI coordinates, and writes one compact binary file.

Usage: pip install nilearn nibabel scikit-image fast-simplification; python scripts/build_brain_mesh.py
"""

from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

import numpy as np

REGIONS = ["prefrontal", "motor", "parietal", "temporal", "occipital", "cerebellum", "brainstem", "corpus_callosum", "thalamus", "hippocampus", "amygdala"]
# --hd keeps about 2.6x the faces for the high-detail view on capable machines (nexus/web/assets/brain-hd.bin)
HD = "--hd" in sys.argv
DETAIL = 2.6 if HD else 1.0
OUT = Path(__file__).resolve().parents[1] / "nexus" / "web" / "assets" / ("brain-hd.bin" if HD else "brain.bin")


def load():
    import nibabel as nib
    import nilearn

    d = Path(nilearn.__file__).parent / "datasets" / "data"
    gm = nib.load(d / "mni_icbm152_gm_tal_nlin_sym_09a_converted.nii.gz")
    wm = nib.load(d / "mni_icbm152_wm_tal_nlin_sym_09a_converted.nii.gz")
    return gm.get_fdata() / 255.0, wm.get_fdata() / 255.0, gm.affine


def segment(gm, wm, origin):
    from scipy import ndimage as ndi
    from skimage.segmentation import watershed

    b = ndi.gaussian_filter(gm + wm, 0.6)
    mask = b > 0.45
    markers = np.zeros(b.shape, np.int32)
    seeds = {
        1: [
            (-40, 20, 20),
            (40, 20, 20),
            (-20, 50, 0),
            (20, 50, 0),
            (-40, -60, 30),
            (40, -60, 30),
            (-50, -20, -20),
            (50, -20, -20),
            (-20, -90, 5),
            (20, -90, 5),
            (-10, -20, 10),
            (10, -20, 10),
        ],
        2: [(-25, -65, -35), (25, -65, -35), (-10, -75, -25), (10, -75, -25), (0, -60, -40), (-35, -60, -40), (35, -60, -40)],
        3: [(0, -28, -30), (0, -38, -50), (0, -22, -15)],
    }
    for k, ps in seeds.items():
        for p in ps:
            v = tuple((np.array(p) - origin).astype(int))
            markers[v[0] - 1 : v[0] + 2, v[1] - 1 : v[1] + 2, v[2] - 1 : v[2] + 2] = k
    lab = watershed(-b, markers, mask=mask)
    # the brainstem is a midline column: hand anything the watershed let it grab laterally back to its neighbours
    xs = np.arange(b.shape[0])[:, None, None] + origin[0]
    ys = np.arange(b.shape[1])[None, :, None] + origin[1]
    wide = (lab == 3) & (np.abs(xs) > 15)
    lab[wide & (ys < -38)] = 2
    lab[wide & (ys >= -38)] = 1
    return b, lab


def surface(vol, level, origin, step=1, keep=None):
    from skimage.measure import marching_cubes

    v, f, _, _ = marching_cubes(vol, level, step_size=step, allow_degenerate=False)
    v = v + origin
    if keep:
        import fast_simplification

        if len(f) > keep:
            v, f = fast_simplification.simplify(v.astype(np.float32), f.astype(np.int32), target_count=keep)
    return np.asarray(v, np.float64), np.asarray(f, np.int64)


def neighbours(n, f):
    import scipy.sparse as sp

    i = np.concatenate([f[:, 0], f[:, 1], f[:, 2], f[:, 1], f[:, 2], f[:, 0]])
    j = np.concatenate([f[:, 1], f[:, 2], f[:, 0], f[:, 0], f[:, 1], f[:, 2]])
    a = sp.coo_matrix((np.ones(len(i)), (i, j)), shape=(n, n)).tocsr()
    a.data[:] = 1
    deg = np.asarray(a.sum(1)).ravel()
    deg[deg == 0] = 1
    return a, deg


def smooth(v, f, iters=2, lam=0.5):
    a, deg = neighbours(len(v), f)
    for _ in range(iters):
        v = v + lam * ((a @ v) / deg[:, None] - v)
    return v


def normals(v, f):
    n = np.zeros_like(v)
    fn = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
    for k in range(3):
        np.add.at(n, f[:, k], fn)
    return n / (np.linalg.norm(n, axis=1, keepdims=True) + 1e-9)


def depth(v, f, n):
    """Fold depth: how far each vertex sits below a heavily smoothed copy of its surface, along its normal. Gyral
    crowns come out near 0, sulcal fundi deep. Used only for shading."""
    a, deg = neighbours(len(v), f)
    s = v.copy()
    for _ in range(40):
        s = s + 0.6 * ((a @ s) / deg[:, None] - s)
    d = np.einsum("ij,ij->i", s - v, n)
    d = (d - np.percentile(d, 2)) / (np.percentile(d, 98) - np.percentile(d, 2) + 1e-9)
    return np.clip(d, 0, 1)


def lobe(p):
    x, y, z = p[:, 0], p[:, 1], p[:, 2]
    r = np.full(len(p), REGIONS.index("parietal"))
    central = -18 + (70 - z) * 0.22  # the central sulcus leans forward as it descends
    r[y > central] = REGIONS.index("motor")
    r[y > central + 18] = REGIONS.index("prefrontal")
    temporal = (z < 8 - 0.12 * (y + 20)) & (y < 25) & (y > -75) & (np.abs(x) > 28)
    r[temporal] = REGIONS.index("temporal")
    r[(y < -72) & ~temporal] = REGIONS.index("occipital")
    return r


def build():
    gm, wm, aff = load()
    origin = aff[:3, 3].astype(int)
    b, lab = segment(gm, wm, origin)
    from scipy import ndimage as ndi

    parts = []
    xs = np.arange(b.shape[0]) + origin[0]
    for name, sel, keep in [
        ("left", (lab == 1) & (xs[:, None, None] < 0), 70000),
        ("right", (lab == 1) & (xs[:, None, None] >= 0), 70000),
        ("cerebellum", lab == 2, 30000),
        ("brainstem", lab == 3, 6000),
    ]:
        vol = np.where(ndi.binary_dilation(sel, iterations=1), b, 0)
        if name in ("left", "right"):  # open the medial wall slightly so the hemispheres read as two
            cut = np.abs(xs) <= 1
            vol[cut] = 0
        v, f = surface(vol, 0.5, origin, keep=int(keep * DETAIL))
        v = smooth(v, f, 2)
        n = normals(v, f)
        d = depth(v, f, n)
        if name in ("left", "right"):
            r = lobe(v)
        else:
            r = np.full(len(v), REGIONS.index(name))
        parts.append((name, v, f, n, d, r))
        print(name, len(v), "vertices", len(f), "faces", file=sys.stderr)

    zs = np.arange(b.shape[2])[None, None, :] + origin[2]
    ys = np.arange(b.shape[1])[None, :, None] + origin[1]
    X = xs[:, None, None]

    def box(x0, x1, y0, y1, z0, z1):
        return (X >= x0) & (X <= x1) & (ys >= y0) & (ys <= y1) & (zs >= z0) & (zs <= z1)

    deep = [
        ("corpus_callosum", np.where(box(-5, 5, -42, 36, 0, 32), ndi.gaussian_filter(wm, 0.8), 0), 0.75, 4000),
    ]
    for s, lo, hi in [(-1, -22, -3), (1, 3, 22)]:
        deep += [
            ("thalamus", np.where(box(lo, hi, -34, -4, -4, 18), ndi.gaussian_filter(gm, 1.0), 0), 0.45, 1500),
            ("hippocampus", np.where(box(*sorted((s * 18, s * 38)), -42, -8, -24, -2), ndi.gaussian_filter(gm, 1.0), 0), 0.55, 1500),
            ("amygdala", np.where(box(*sorted((s * 14, s * 32)), -12, 4, -28, -8), ndi.gaussian_filter(gm, 1.0), 0), 0.55, 1000),
        ]
    for name, vol, level, keep in deep:
        from scipy.ndimage import label

        m = vol > level
        lb, nl = label(m)
        if nl == 0:
            print("no surface for", name, file=sys.stderr)
            continue
        big = np.argmax(ndi.sum(m, lb, range(1, nl + 1))) + 1  # keep the largest blob inside the box
        vol = np.where(lb == big, vol, 0)
        v, f = surface(vol, level, origin, keep=keep)
        v = smooth(v, f, 4)
        n = normals(v, f)
        parts.append((name, v, f, n, np.zeros(len(v)), np.full(len(v), REGIONS.index(name))))
        print(name, len(v), "vertices", file=sys.stderr)
    write(parts)


def write(parts):
    """Layout: 'NXBR' magic, u32 header length, JSON header, then per part: int16 positions (0.01 mm), int8 normals,
    u8 depth, u8 region, u32 indices; every block 4-byte aligned."""
    header = {"format": "nexus-brain", "version": 1, "units": "mm, MNI152 space", "scale": 0.01, "regions": REGIONS, "parts": []}
    blobs = []
    off = 0

    def add(arr):
        nonlocal off
        raw = arr.tobytes()
        pad = (-len(raw)) % 4
        blobs.append(raw + b"\0" * pad)
        start = off
        off += len(raw) + pad
        return start

    for name, v, f, n, d, r in parts:
        p = {"name": name, "count": int(len(v)), "faces": int(len(f))}
        p["position"] = add(np.round(v / 0.01).astype(np.int16))
        p["normal"] = add(np.round(n * 127).astype(np.int8))
        p["depth"] = add(np.round(d * 255).astype(np.uint8))
        p["region"] = add(r.astype(np.uint8))
        p["index"] = add(f.astype(np.uint32))
        header["parts"].append(p)
    hj = json.dumps(header).encode()
    hj += b" " * ((-len(hj)) % 4)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT, "wb") as fh:
        fh.write(b"NXBR" + struct.pack("<I", len(hj)) + hj + b"".join(blobs))
    print("wrote", OUT, OUT.stat().st_size // 1024, "KB", file=sys.stderr)


if __name__ == "__main__":
    build()
