"""Bring what an earlier MNEMO bot learned into NEXUS, safely.

MNEMO stored beliefs it extracted itself. NEXUS treats those as candidates, not facts: every live belief becomes a
proposed characteristic (or person, pet or goal) in the review queue, with the original message as its source and
"migration" as the source type. Superseded and retracted beliefs are skipped. MNEMO's growth stages, guess-game ratings
and network weights are not migrated: NEXUS does not train models. The MNEMO file is opened read-only and left as it was.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from .profile import PETS, RELATIONS, Profile


@dataclass
class _Fact:
    kind: str
    obj: str
    detail: str
    confidence: float


def read_mnemo(path: str | Path) -> list[tuple[_Fact, str | None]]:
    p = Path(path)
    if p.suffix == ".json":
        data = json.loads(p.read_text())
        if data.get("format") != "mnemo-brain":
            raise ValueError("not a MNEMO brain export")
        t = data.get("tables", {})
        eps = {e.get("id"): e.get("text") for e in t.get("episodes", [])}
        return [
            (_Fact(b["kind"], b["obj"], b.get("detail") or "", float(b.get("conf", 0.7))), eps.get(b.get("ep")))
            for b in t.get("beliefs", [])
            if b.get("status") in ("active", "contested")
        ]
    if p.is_dir():
        p = p / "mnemo.db"
    conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        eps = {r["id"]: r["text"] for r in conn.execute("SELECT id, text FROM episodes WHERE forgotten = 0")}
        rows = conn.execute("SELECT kind, obj, detail, confidence, status, episode_id FROM facts WHERE status IN ('active','contested')").fetchall()
    finally:
        conn.close()
    return [(_Fact(r["kind"], r["obj"], r["detail"] or "", float(r["confidence"] or 0.7)), eps.get(r["episode_id"])) for r in rows]


def migrate(profile: Profile, path: str | Path) -> dict:
    facts = read_mnemo(path)
    counts = {"attributes": 0, "entities": 0, "goals": 0, "skipped": 0, "duplicates": 0}
    for f, text in facts:
        src = {"source_type": "migration", "locator": f"MNEMO {Path(path).name}", "excerpt": (text or "")[:240] or None}
        try:
            if f.kind == "goal":
                profile.add_goal(f.obj, status="proposed", source=src)
                counts["goals"] += 1
            elif f.kind == "person" or (f.kind == "attribute" and f.detail.lower() in RELATIONS | PETS):
                rel = f.detail or "knows"
                profile.add_entity("pet" if rel in PETS else "person", f.obj.title(), status="proposed", sensitivity="personal", source=src, relationship=rel)
                counts["entities"] += 1
            elif f.kind in ("like", "dislike", "hobby", "pain", "attribute"):
                cat, key = Profile._map(f)
                sens, cat2 = profile.classify_sensitivity(f"{f.detail} {f.obj}", cat)
                a = profile.add_attribute(
                    cat2 if sens == "sensitive" else cat,
                    key,
                    f.obj,
                    status="proposed",
                    origin="imported",
                    sensitivity=sens,
                    confidence=round(min(max(f.confidence, 0), 1), 2),
                    source=src,
                    actor="migration",
                )
                counts["duplicates" if a.get("duplicate") else "attributes"] += 1
            else:
                counts["skipped"] += 1
        except ValueError:
            counts["skipped"] += 1
    profile.db.audit("user", "migrate.mnemo", str(Path(path).name), json.dumps(counts))
    return counts
