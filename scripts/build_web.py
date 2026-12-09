"""Build a browser edition of NEXUS: a static folder that runs the whole backend in the visitor's tab.

    python scripts/build_web.py                       # web edition in dist/web, Pyodide from its CDN
    python scripts/build_web.py --edition claude      # the claude.ai artifact edition in dist/claude
    python scripts/build_web.py --pyodide-dir DIR     # self-host Pyodide: DIR holds pyodide.mjs, the wasm, stdlib and wheels

The interface files are copied unchanged; the Python package (minus the interface) and its pure-Python dependencies
become one JSON bundle the worker unpacks into the in-browser filesystem, and the word vectors become raw arrays, so the
folder holds no archives a host might refuse. Pure-Python wheels are read from --wheels (default: downloaded with pip).
"""

from __future__ import annotations

import argparse
import base64
import json
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "nexus"
PURE = ["pypdf", "openpyxl", "et_xmlfile", "python-docx", "python-multipart"]
PURE_MODULES = ("pypdf/", "openpyxl/", "et_xmlfile/", "docx/", "python_multipart/", "multipart/")
PYODIDE_VERSION = "314.0.8"
WHEELS = [
    "numpy",
    "pydantic",
    "pydantic_core",
    "typing_extensions",
    "annotated_types",
    "typing_inspection",
    "cryptography",
    "cffi",
    "pycparser",
    "six",
    "lxml",
    "httpx",
    "httpcore",
    "h11",
    "anyio",
    "sniffio",
    "idna",
    "certifi",
    "fastapi",
    "starlette",
    "jinja2",
    "markupsafe",
    "annotated_doc",
]

CSP = {
    "web": "default-src 'self'; script-src 'self' 'wasm-unsafe-eval' {cdn}; worker-src 'self' blob:; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; media-src 'self' data: blob:; font-src 'self'; connect-src 'self' {cdn} https: http://localhost:* http://127.0.0.1:*; "
    "base-uri 'none'; form-action 'none'",
}


def pure_wheels(dest: Path, given: Path | None) -> list[Path]:
    if given:
        return sorted(given.glob("*.whl"))
    subprocess.run([sys.executable, "-m", "pip", "download", "-q", "--no-deps", "--only-binary=:all:", "-d", str(dest), *PURE], check=True)
    return sorted(dest.glob("*.whl"))


def bundle(out: Path, wheels: list[Path]) -> dict:
    files: dict[str, str] = {}
    for p in sorted(PKG.rglob("*.py")):
        if "web" in p.relative_to(PKG).parts or "__pycache__" in p.parts:
            continue
        files[str(p.relative_to(ROOT))] = p.read_text()
    for w in wheels:
        with zipfile.ZipFile(w) as z:
            for n in z.namelist():
                if n.endswith(".py") and n.startswith(PURE_MODULES):
                    files[n] = z.read(n).decode("utf-8")
    z = np.load(PKG / "data" / "vectors.npz")
    data = {
        "vectors.f16": z["vectors"].astype(np.float16).tobytes(),
        "vectors.rows": z["rows"].astype(np.uint16).tobytes(),
        "vectors.words.txt": str(z["words"]).encode(),
    }
    data["vectors.json"] = json.dumps({"shape": list(z["vectors"].shape), "source": "nexus/data/vectors.npz"}).encode()
    (out / "py").mkdir(parents=True, exist_ok=True)
    for name, b in data.items():
        (out / "py" / name).write_bytes(b)
    (out / "py" / "nexus-py.json").write_text(json.dumps({"files": files, "data": sorted(data)}, separators=(",", ":")))
    return {"modules": len(files), "bytes": sum(len(v) for v in files.values())}


def fetch_pyodide(dest: Path) -> Path:
    """Download the Pyodide core from its GitHub release and the needed packages from its CDN (for CI)."""
    import io
    import tarfile
    import urllib.request

    rel = f"https://github.com/pyodide/pyodide/releases/download/{PYODIDE_VERSION}/pyodide-core-{PYODIDE_VERSION}.tar.bz2"
    with urllib.request.urlopen(rel) as r, tarfile.open(fileobj=io.BytesIO(r.read()), mode="r:bz2") as t:
        t.extractall(dest, filter="data")
    core = dest / "pyodide"
    lock = json.loads((core / "pyodide-lock.json").read_text())["packages"]
    want = {w.lower().replace("_", "-") for w in WHEELS}
    for name, pkg in lock.items():
        if name in want:
            url = f"https://cdn.jsdelivr.net/pyodide/v{PYODIDE_VERSION}/full/{pkg['file_name']}"
            with urllib.request.urlopen(url) as r:
                (core / pkg["file_name"]).write_bytes(r.read())
    return core


def copy_pyodide(src: Path, out: Path) -> int:
    dst = out / "pyodide"
    dst.mkdir(parents=True, exist_ok=True)
    n = 0
    for name in ("pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json"):
        shutil.copy2(src / name, dst / name)
        n += 1
    want = {w.lower() for w in WHEELS}
    for whl in [*src.glob("*.whl"), *src.parent.glob("**/*.whl")]:
        if whl.name.split("-")[0].lower() in want and not (dst / whl.name).exists():
            shutil.copy2(whl, dst / whl.name)
            n += 1
    return n


SERVED = {".html", ".css", ".js", ".mjs", ".wasm", ".json", ".txt", ".webmanifest", ".png", ".ico", ".svg", ".woff2", ".woff"}


def pack_binaries(out: Path) -> list[str]:
    """claude.ai serves only listed file types: other binaries become base64 inside JSON, other text becomes .txt."""
    packed = []
    for f in sorted(p for p in out.rglob("*") if p.is_file()):
        if f.suffix in SERVED or f.name == ".nojekyll" or f.relative_to(out).parts[0] == "pyodide":
            continue
        raw = f.read_bytes()
        try:
            if b"\x00" in raw:
                raise UnicodeDecodeError("utf-8", raw, 0, 1, "binary")
            raw.decode("utf-8")
            f.rename(f.with_name(f.name + ".txt"))  # licence texts and the like
        except UnicodeDecodeError:
            f.with_name(f.name + ".b64.json").write_text(json.dumps(base64.b64encode(f.read_bytes()).decode()))
            f.unlink()
            packed.append(str(f.relative_to(out)))
    bundle_path = out / "py" / "nexus-py.json"
    b = json.loads(bundle_path.read_text())
    b["packed"] = [x.split("/", 1)[1] for x in packed if x.startswith("py/")]
    bundle_path.write_text(json.dumps(b, separators=(",", ":")))
    return packed


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--edition", choices=["web", "claude"], default="web")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--pyodide-dir", type=Path, help="self-host Pyodide from this folder instead of loading it from the CDN")
    ap.add_argument("--fetch-pyodide", action="store_true", help="download Pyodide and self-host it (what the GitHub Pages build does)")
    ap.add_argument("--wheels", type=Path, help="folder with the pure-Python wheels (default: pip download)")
    ap.add_argument("--thumb", type=Path, help="PNG to use as the claude.ai gallery and link-preview image")
    a = ap.parse_args()
    out = a.out or ROOT / "dist" / a.edition
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(PKG / "web", out)
    if a.thumb:
        shutil.copy2(a.thumb, out / "thumb.png")

    with tempfile.TemporaryDirectory() as tmp:
        stats = bundle(out, pure_wheels(Path(tmp), a.wheels))
        if a.fetch_pyodide:
            a.pyodide_dir = fetch_pyodide(Path(tmp) / "pyodide-dl")
        hosted = "self" if a.pyodide_dir else "cdn"
        if a.pyodide_dir:
            stats["pyodide_files"] = copy_pyodide(a.pyodide_dir, out)

    html = (out / "index.html").read_text()
    html = html.replace("<html", f'<html data-edition="{a.edition}" data-pyodide="{hosted}"', 1)
    if a.edition == "web":
        cdn = "" if a.pyodide_dir else "https://cdn.jsdelivr.net"
        html = html.replace("<head>", f'<head>\n<meta http-equiv="Content-Security-Policy" content="{CSP["web"].format(cdn=cdn)}">', 1)
    else:
        search = (
            "NEXUS is a personal intelligence console with a holographic head, an anatomical brain and a neural observatory that "
            "light up as requests are routed, remembered and answered. It runs a full Python backend in the browser and asks Claude "
            "through this page. Also called a personal AI operating system or AI command center."
        )
        html = re.sub(r"(<title>[^<]*</title>)", rf'\1\n<meta name="claude:search" content="{search}">', html, count=1)
        # inside claude.ai: no safe-area padding is used, and the page is not installed from the browser
        html = html.replace(", viewport-fit=cover", "").replace('<link rel="manifest" href="manifest.webmanifest">\n', "")
        for f in ("manifest.webmanifest", "icons/nexus.ico", "icons/icon-512.png", "icons/icon-192.png"):
            (out / f).unlink(missing_ok=True)
        stats["packed"] = len(pack_binaries(out))
        html = html.replace("<html", '<html data-packed="b64"', 1)
        html = html.replace("<head>", '<head>\n<link rel="artifact-thumbnail" href="thumb.png">', 1) if (out / "thumb.png").exists() else html
    (out / "index.html").write_text(html)
    (out / ".nojekyll").write_text("")
    total = sum(p.stat().st_size for p in out.rglob("*") if p.is_file())
    print(
        json.dumps(
            {
                "edition": a.edition,
                "out": str(out),
                "pyodide": hosted,
                **stats,
                "files": sum(1 for p in out.rglob("*") if p.is_file()),
                "total_mb": round(total / 2**20, 1),
            }
        )
    )


if __name__ == "__main__":
    main()
