"""Raising a bot: growth stages that unlock skills, the guess game, a knowledge graph built from beliefs, importing what
other chatbots know about you, and the views the interface (mnemo/web) reads. The browser brain (mnemo/web/brain.js)
implements the same things; both read the stages and the game's items from mnemo/web/data so they stay in step.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path

import numpy as np

from .memory import POLAR
from .text import norm_phrase, words

WEB = Path(__file__).resolve().parent / "web"
STAGES = json.loads((WEB / "data" / "stages.json").read_text())
ITEMS = json.loads((WEB / "data" / "items.json").read_text())["items"]
TASTE = ("like", "hobby", "dislike")
STAGE_OF = {
    "perceive": "remember",
    "remember": "remember",
    "revise": "remember",
    "learn": "remember",
    "recall": "recall",
    "anticipate": "anticipate",
    "verify": "selfcheck",
    "choose": "taste",
}
GAPS = [
    ("like", 2, ["What's something you love?", "What's your favorite thing to do on a day off?"]),
    ("dislike", 1, ["What's something you can't stand?", "Anything you really dislike?"]),
    ("pain", 1, ["What's been stressing you out lately?", "What wears on you most days?"]),
    ("person", 1, ["Who's someone important to you?", "Do you have a pet? What's their name?"]),
    ("lives in", 1, ["Where do you live?"]),
    ("works", 1, ["What do you do for work?"]),
    ("hobby", 1, ["What do you do for fun?"]),
]
PETS = {"dog", "cat", "puppy", "kitten", "bird", "horse"}
REL_OF = {"like": "likes", "hobby": "does", "dislike": "dislikes", "pain": "stressed by", "goal": "wants to"}
YES = re.compile(r"^\s*(?:yes|yeah|yep|yup|ya|sure|definitely|totally|of course|absolutely|i do|love (?:it|them|that)|for sure)\b", re.I)
NO = re.compile(r"^\s*(?:no|nope|nah|not really|i don't|i do not|hate (?:it|them|that)|not at all|never|no way|meh)\b", re.I)


def stage_info(metrics: dict, reached: int = 0) -> dict:
    S = STAGES["stages"]
    now = max([i for i, s in enumerate(S) if all(metrics.get(k, 0) >= v for k, v in s["needs"].items())] + [reached])
    nxt = S[now + 1] if now + 1 < len(S) else None
    needs = [
        {"key": k, "label": STAGES["metrics"][k], "have": metrics.get(k, 0), "need": v, "done": metrics.get(k, 0) >= v} for k, v in (nxt["needs"].items() if nxt else [])
    ]
    progress = float(np.mean([min(1.0, n["have"] / n["need"]) for n in needs])) if needs else 1.0
    unlocked = {s["id"] for s in S[: now + 1]}
    return {
        "index": now,
        "stage": S[now],
        "next": nxt,
        "needs": needs,
        "progress": progress,
        "skills": [{**k, "unlocked": k["stage"] in unlocked} for k in STAGES["skills"]],
    }


def node_of(kind: str, detail: str) -> tuple[str, str]:
    if kind == "person":
        return ("pet" if detail in PETS else "person"), detail
    if kind == "attribute":
        return ("place" if detail in ("lives in", "from") else "work" if detail in ("works", "is a") else "detail"), detail
    return ("stressor" if kind == "pain" else "goal" if kind == "goal" else "thing"), REL_OF.get(kind, kind)


# ---------------------------------------------------------------- importing from other bots (port of brain.js)
IMPORT_PROMPT = (
    "List everything you know or remember about me as short bullet points, one fact per line, written about me in the third person, "
    "for example: Likes hiking / Can't stand traffic / Works as a nurse / Lives in Denver / Has a dog named Max / Sister is named Ava / "
    "Stressed about deadlines / Wants to run a marathon. Include likes, dislikes, hobbies, work, where I live, the people and pets in my "
    "life, goals and what stresses me out. No commentary."
)
VERB3 = [
    ("is into", "am into"),
    ("is a fan of", "am a fan of"),
    ("is interested in", "am into"),
    ("is learning", "am learning"),
    ("is training for", "am training for"),
    ("is trying to", "am trying to"),
    ("is planning to", "am planning to"),
    ("is stressed about", "am stressed about"),
    ("is worried about", "am worried about"),
    ("is frustrated with", "am frustrated with"),
    ("is tired of", "am tired of"),
    ("is sick of", "am sick of"),
    ("is not a fan of", "am not a fan of"),
    ("is from", "am from"),
    ("is a", "am a"),
    ("is an", "am an"),
    ("doesn't like", "don't like"),
    ("does not like", "do not like"),
    ("doesn't enjoy", "don't enjoy"),
    ("can't stand", "can't stand"),
    ("cannot stand", "cannot stand"),
    ("struggles with", "am struggling with"),
    ("likes", "like"),
    ("loves", "love"),
    ("enjoys", "enjoy"),
    ("adores", "adore"),
    ("prefers", "like"),
    ("dislikes", "dislike"),
    ("hates", "hate"),
    ("despises", "despise"),
    ("works", "work"),
    ("lives", "live"),
    ("wants to", "want to"),
    ("hopes to", "hope to"),
    ("plans to", "am planning to"),
    ("dreads", "am dreading"),
    ("has", "have"),
    ("is", "am"),
    ("stressed about", "am stressed about"),
    ("stressed by", "am stressed about"),
    ("worried about", "am worried about"),
    ("frustrated with", "am frustrated with"),
    ("tired of", "am tired of"),
    ("sick of", "am sick of"),
    ("interested in", "am into"),
    ("into", "am into"),
    ("a fan of", "am a fan of"),
    ("not a fan of", "am not a fan of"),
    ("learning", "am learning"),
    ("training for", "am training for"),
    ("trying to", "am trying to"),
    ("planning to", "am planning to"),
    ("struggling with", "am struggling with"),
    ("from", "am from"),
]
NOT_NAMES = set("here there this that it what everything nothing something some these those below above sure okay ok also overall life work music food".split())
SUBJECT = re.compile(r"^(?:the user|user|you|he|she|they|the person|this person)\b\s*", re.I)
POSSESSIVE = re.compile(r"^(?:the user's|user's|your|his|her|their)\s+", re.I)
IMPORT_ATTR = re.compile(r"^i am an? (?P<obj>[a-z][a-z \-]{2,40})$", re.I)


def to_first_person(line: str, name: str = "") -> str | None:
    s = re.sub(r"^\s*(?:[-*•·]|\d+[.)])\s*", "", line).strip().strip("\"'“”").rstrip(".")
    if not s or len(s) > 240 or s.endswith(":"):
        return None
    if name:
        s = re.sub(rf"^{re.escape(name)}(?:'s)?\b", lambda m: "your" if m.group(0).endswith("'s") else "user", s, flags=re.I)
    lead = re.match(r"^[A-Z][a-z]+", s)
    if lead and lead.group(0).lower() not in NOT_NAMES:
        s = re.sub(r"^[A-Z][a-z]+'s\s+", "your ", s)
        s = re.sub(r"^[A-Z][a-z]+\s+(?=(?:is|has|likes|loves|enjoys|works|lives|hates|dislikes|prefers|wants|can't|doesn't|does)\b)", "user ", s)
    if POSSESSIVE.match(s):
        s = POSSESSIVE.sub("my ", s)
    else:
        s = SUBJECT.sub("", s)
        low = s.lower()
        for a, b in VERB3:
            if low.startswith(a + " "):
                s = "I " + b + s[len(a) :]
                break
        else:
            if not re.match(r"^(?:i|my|i'm)\b", s, re.I):
                if re.match(r"^(?:favou?rite|hobby|hobbies|dog|cat|sister|brother|mom|dad|wife|husband|partner|boss|birthday)\b", s, re.I):
                    s = "my " + s
                else:
                    return None
    s = re.sub(r"^my hobbies include\b", "my hobbies are", s, flags=re.I)
    s = re.sub(
        r"\bI have an? (sister|brother|dog|cat|puppy|kitten|wife|husband|partner|son|daughter|friend|boss)\s*(?:,|named|called)\s*([A-Z][a-z]+)",
        r"my \1's name is \2",
        s,
        flags=re.I,
    )
    return s


class Raising:
    """Mixed into Mnemo: everything about raising a bot that the networks themselves don't do."""

    # ---- bot record
    def _bot(self, key: str, default=None):
        r = self.memory.db.execute("SELECT value FROM bot WHERE key=?", (key,)).fetchone()
        return json.loads(r[0]) if r else default

    def _set_bot(self, key: str, value) -> None:
        self.memory.db.execute("INSERT OR REPLACE INTO bot(key, value) VALUES (?,?)", (key, json.dumps(value)))
        self.memory.db.commit()

    @property
    def name(self) -> str:
        return self._bot("name", "")

    def hatch(self, name: str, ts: float | None = None) -> None:
        ts = ts or time.time()
        self._set_bot("name", (name or "").strip()[:24] or "Mnemo")
        if not self._bot("born"):
            self._set_bot("born", ts)
        self.memory.log(ts, "hatch", {"name": self.name})

    def rename(self, name: str) -> None:
        self._set_bot("name", (name or "").strip()[:24] or self.name)

    # ---- growth stages
    def metrics(self) -> dict:
        db = self.memory.db
        g = [r[0] for r in db.execute("SELECT correct FROM guesses ORDER BY id DESC LIMIT 30")]
        return {
            "messages": self.n_user,
            "beliefs": db.execute("SELECT COUNT(*) FROM facts WHERE status IN ('active','contested')").fetchone()[0],
            "vocab": self.style.vocab_size if self.style else 0,
            "ratings": db.execute("SELECT COUNT(*) FROM replies WHERE feedback IS NOT NULL").fetchone()[0],
            "guess_acc": float(np.mean(g)) if len(g) >= 10 else 0.0,
        }

    def stage(self) -> dict:
        return stage_info(self.metrics(), self._bot("reached", 0))

    def can(self, skill: str) -> bool:
        if not self.cfg.stages:
            return True
        return any(k["id"] == skill and k["unlocked"] for k in self.stage()["skills"])

    def check_stage(self, ts: float) -> dict | None:
        s = self.stage()
        if s["index"] > self._bot("reached", 0):
            self._set_bot("reached", s["index"])
            e = {"event": "stage", "stage": s["stage"]["id"], "name": s["stage"]["name"]}
            self.memory.log(ts, "stage", e)
            return e
        return None

    # ---- graph
    def _node(self, nid: str, typ: str, label: str, ts: float, bump: bool = True) -> None:
        self.memory.db.execute(
            "INSERT INTO nodes(id,type,label,weight,first,last) VALUES (?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET weight=weight+?, last=?, label=excluded.label",
            (nid, typ, label, 1 if bump else 0, ts, ts, 1 if bump else 0, ts),
        )

    def _link(self, a: str, rel: str, b: str, ts: float, w: float = 1) -> None:
        self.memory.db.execute(
            "INSERT INTO edges(id,a,b,rel,weight,first,last,live) VALUES (?,?,?,?,?,?,?,1) ON CONFLICT(id) DO UPDATE SET weight=weight+?, last=?, live=1",
            (f"{a}|{rel}|{b}", a, b, rel, w, ts, ts, w, ts),
        )

    def _category(self, label: str) -> str | None:
        for it in ITEMS:
            if it["item"] == label:
                return it["category"]
        if not hasattr(self, "_item_vecs"):
            self._item_vecs = (self.enc.encode_many([i["item"] for i in ITEMS]), [i["category"] for i in ITEMS])
        X, cats = self._item_vecs
        s = X @ self.enc.encode(label)
        return cats[int(s.argmax())] if s.max() > 0.55 else None

    def sync_belief(self, fact_id: int, ts: float) -> str | None:
        r = self.memory.db.execute("SELECT * FROM facts WHERE id=?", (fact_id,)).fetchone()
        if not r or not r["norm"]:
            return None
        typ, rel = node_of(r["kind"], r["detail"] or "")
        nid = f"{typ}:{r['norm']}"
        if r["status"] in ("active", "contested"):
            self._node("you", "self", "you", ts, bump=False)
            self._node(nid, typ, r["obj"], ts)
            self._link("you", rel, nid, ts)
            for o in {"likes": ["dislikes"], "does": ["dislikes"], "dislikes": ["likes", "does"]}.get(rel, []):
                self.memory.db.execute("UPDATE edges SET live=0 WHERE id=?", (f"you|{o}|{nid}",))
            if typ == "thing":
                c = self._category(r["norm"])
                if c:
                    self._node(f"category:{c}", "category", c, ts)
                    self._link(nid, "is a kind of", f"category:{c}", ts, 0)
        else:
            self.memory.db.execute("UPDATE edges SET live=0 WHERE id=?", (f"you|{rel}|{nid}",))
        self.memory.db.commit()
        return nid

    def sync_actions(self, actions: list[dict], ts: float) -> list[str]:
        ids = []
        for a in actions:
            for fid in [a.get("id")] + [o["id"] for o in a.get("old", [])] + list(a.get("ids", [])):
                if fid:
                    n = self.sync_belief(fid, ts)
                    if n and fid == a.get("id"):
                        ids.append(n)
        live = [n for n in ids if self.memory.db.execute("SELECT 1 FROM nodes WHERE id=?", (n,)).fetchone()]
        for i in range(len(live)):
            for j in range(i + 1, len(live)):
                self._link(live[i], "mentioned with", live[j], ts)
        self.memory.db.commit()
        return ids

    def drop_nodes(self, norms: list[str]) -> None:
        for n in norms:
            for (nid,) in self.memory.db.execute("SELECT id FROM nodes WHERE id LIKE ? AND type!='category'", (f"%:{n}",)).fetchall():
                self.memory.db.execute("DELETE FROM edges WHERE a=? OR b=?", (nid, nid))
                self.memory.db.execute("DELETE FROM nodes WHERE id=?", (nid,))
        self.memory.db.commit()

    def graph_view(self, limit: int = 140) -> dict:
        db = self.memory.db
        edges = [dict(r) for r in db.execute("SELECT * FROM edges WHERE live=1")]
        deg: dict[str, int] = {}
        for e in edges:
            for n in (e["a"], e["b"]):
                deg[n] = deg.get(n, 0) + 1
        nodes = [dict(r) for r in db.execute("SELECT * FROM nodes")]
        nodes = sorted([n for n in nodes if n["id"] == "you" or deg.get(n["id"])], key=lambda n: (n["id"] != "you", -(n["weight"] + deg.get(n["id"], 0))))[:limit]
        keep = {n["id"] for n in nodes}
        bel = {}
        for f in self.memory.facts():
            typ, _ = node_of(f["kind"], f["detail"] or "")
            bel[f"{typ}:{f['norm']}"] = f["id"]
        total_n = db.execute("SELECT COUNT(*) FROM nodes").fetchone()[0]
        return {
            "nodes": [{**n, "degree": deg.get(n["id"], 0), "belief": bel.get(n["id"])} for n in nodes],
            "edges": [{**e, "live": True} for e in edges if e["a"] in keep and e["b"] in keep],
            "total": {"nodes": total_n, "edges": len(edges)},
        }

    # ---- guessing your taste
    def score_guess(self, item: str, liked: bool, ts: float, source: str) -> tuple[float, bool]:
        p = float(self.prefs.score(self.enc.encode(item)[None])[0])
        correct = (p > 0.5) == bool(liked)
        self.memory.db.execute(
            "INSERT INTO guesses(ts,item,p,y,correct,source,stage) VALUES (?,?,?,?,?,?,?)",
            (ts, item, round(p, 3), int(liked), int(correct), source, self._bot("reached", 0)),
        )
        self.memory.db.commit()
        return p, correct

    def guess(self, item: str) -> dict:
        x = self.enc.encode(item)
        known = next((f["kind"] for f in self.memory.facts() if f["norm"] == norm_phrase(item) and f["kind"] in POLAR), None)
        ep = self.prefs.recall(x[None]) if hasattr(self.prefs, "recall") else None
        near = sorted(((k, v[1], float(v[0] @ x)) for k, v in self.prefs.episodic.items()), key=lambda t: -t[2])[:3]
        cat = next((i["category"] for i in ITEMS if i["item"] == item), "")
        return {
            "item": item,
            "category": cat,
            "p": float(self.prefs.score(x[None])[0]),
            "known": known,
            "canGuess": self.can("guess"),
            "episodic": float(ep[0]) if ep is not None else None,
            "neural": float(self.prefs.neural(x[None])[0]),
            "trust": self.prefs.trust(),
            "because": [{"item": k, "liked": bool(y), "sim": round(s, 2)} for k, y, s in near],
        }

    def next_item(self) -> dict:
        known = {r[0] for r in self.memory.db.execute("SELECT norm FROM facts WHERE status!='erased'")}
        recent = {r[0] for r in self.memory.db.execute("SELECT item FROM guesses ORDER BY id DESC LIMIT 25")}
        pool = [i for i in ITEMS if norm_phrase(i["item"]) not in known and i["item"] not in recent] or ITEMS
        if self.rng.random() < 0.35:
            return self.rng.choice(pool)
        X = self.enc.encode_many([i["item"] for i in pool])
        unsure = np.abs(self.prefs.score(X) - 0.5) + np.array([self.rng.random() * 0.15 for _ in pool])
        return pool[int(unsure.argmin())]

    def learn_taste(self, kind: str, obj: str, conf: float, ts: float, eid: int, change: bool, source: str) -> dict:
        self.memory.source = source
        a = self.memory.revise(kind, obj, POLAR[kind], conf, ts, eid, "", change)
        self.memory.source = "chat"
        key = norm_phrase(obj)
        if a["action"] == "supersede":
            self.prefs.relabel(key, int(POLAR[kind] > 0))
        self.prefs.learn(self.enc.encode(obj), POLAR[kind] > 0, key=key, weight=conf + (1.0 if change else 0.0))
        self.sync_actions([a], ts)
        return a

    def teach(self, item: str, verdict: str, ts: float | None = None) -> dict:
        ts = ts or time.time()
        before = self.guess(item)
        out = {"item": item, "verdict": verdict, "p": before["p"], "correct": None}
        if verdict != "meh":
            liked = verdict == "love"
            _, correct = self.score_guess(item, liked, ts, "game")
            text = f"{'i love' if liked else 'i can' + chr(39) + 't stand'} {item}"
            eid = self.memory.add_episode("game", text, self.enc.encode(item), ts, -1, 0.0, 0.0, 0.5)
            a = self.learn_taste("like" if liked else "dislike", item, 0.7, ts, eid, True, "game")
            out.update(correct=correct, action=a["action"])
        up = self.check_stage(ts)
        if self.dir:
            self.save()
        return {**out, "events": [up] if up else [], "after": float(self.prefs.score(self.enc.encode(item)[None])[0])}

    # ---- importing
    def preview_import(self, text: str, name: str = "") -> list[dict]:
        out = []
        for raw in re.split(r"\n|(?<=[.;])\s+", text):
            line = raw.strip()
            if len(line) < 3:
                continue
            fp = to_first_person(line, name)
            if not fp:
                out.append({"line": line, "sentence": None, "facts": []})
                continue
            facts = [f for f in self.extractor(fp).facts if f.kind != "retract"]
            rows = [{"kind": f.kind, "obj": f.obj, "detail": f.detail} for f in facts]
            m = not rows and IMPORT_ATTR.match(fp)
            if m:
                rows.append({"kind": "attribute", "obj": m.group("obj").lower(), "detail": "is a"})
            out.append({"line": line, "sentence": fp, "facts": rows})
        return out

    def commit_import(self, facts: list[dict], source: str = "another bot", ts: float | None = None) -> dict:
        ts = ts or time.time()
        src = "import:" + str(source)[:40]
        actions = []
        for f in facts:
            if f.get("kind") not in ("like", "hobby", "dislike", "pain", "goal", "person", "attribute") or not f.get("obj"):
                continue
            sentence = f.get("sentence") or f"{f['kind']} {f['obj']}"
            eid = self.memory.add_episode("import", sentence, self.enc.encode(sentence), ts, -1, 0.0, 0.0, 0.4)
            if f["kind"] in TASTE:
                actions.append(self.learn_taste(f["kind"], f["obj"], 0.6, ts, eid, False, src))
            else:
                self.memory.source = src
                a = self.memory.revise(f["kind"], f["obj"], POLAR.get(f["kind"], 0.5 if f["kind"] == "goal" else 0.0), 0.6, ts, eid, f.get("detail", ""), False)
                self.memory.source = "chat"
                self.sync_actions([a], ts)
                actions.append(a)
        self._set_bot("imported", self._bot("imported", 0) + len(actions))
        self.memory.log(ts, "import", {"source": source, "facts": len(actions)})
        up = self.check_stage(ts)
        if self.dir:
            self.save()
        return {"actions": actions, "stageUp": up}

    # ---- beliefs
    def belief_detail(self, fid: int) -> dict | None:
        r = self.memory.db.execute("SELECT * FROM facts WHERE id=?", (fid,)).fetchone()
        if not r:
            return None
        b = dict(r)
        ev = [
            dict(e)
            for e in self.memory.db.execute(
                "SELECT text, ts, role FROM episodes WHERE forgotten=0 AND (id=? OR text LIKE ?) ORDER BY id DESC LIMIT 6", (b["episode_id"], f"%{b['norm']}%")
            )
        ]
        typ, _ = node_of(b["kind"], b["detail"] or "")
        nid = f"{typ}:{b['norm']}"
        links = [
            {"rel": e["rel"], "other": e["label"]}
            for e in self.memory.db.execute(
                "SELECT e.rel, n.label FROM edges e JOIN nodes n ON n.id = CASE WHEN e.a=? THEN e.b ELSE e.a END WHERE e.live=1 AND (e.a=? OR e.b=?) AND e.a!='you'",
                (nid, nid, nid),
            )
        ]
        g = self.guess(b["obj"]) if b["kind"] in TASTE else None
        return {
            "id": b["id"],
            "kind": b["kind"],
            "obj": b["obj"],
            "norm": b["norm"],
            "detail": b["detail"],
            "status": b["status"],
            "conf": b["confidence"],
            "mentions": b["mentions"],
            "first": b["first_seen"],
            "last": b["last_seen"],
            "source": b.get("source") or "chat",
            "history": [{"ts": h["ts"], "status": h.get("event", ""), "why": h.get("why", "")} for h in json.loads(b["history"])],
            "evidence": [{"text": e["text"], "ts": e["ts"], "source": "chat" if e["role"] == "user" else e["role"]} for e in ev],
            "links": links,
            "network": {"neural": g["neural"], "episodic": g["episodic"], "blend": g["p"]} if g else None,
        }

    def correct_belief(self, fid: int, ts: float | None = None) -> dict | None:
        ts = ts or time.time()
        r = self.memory.db.execute("SELECT * FROM facts WHERE id=?", (fid,)).fetchone()
        if not r:
            return None
        if r["kind"] in POLAR:
            kind = "like" if r["kind"] in ("dislike", "pain") else "dislike"
            a = self.learn_taste(kind, r["obj"], 0.8, ts, r["episode_id"], True, "chat")
        else:
            self.memory._set_status(r, "retracted", ts, "you said this was wrong")
            self.sync_belief(fid, ts)
            a = {"action": "retract", "obj": r["norm"]}
        self.memory.log(ts, "corrected", {"obj": r["norm"]})
        if self.dir:
            self.save()
        return a

    def reply_info(self, rid: str) -> dict | None:
        r = self.memory.reply(rid)
        return {"text": r["text"], "trace": r["payload"].get("trace", []), "fb": r["feedback"] or 0} if r else None

    # ---- tables
    def table(self, name: str, q: str = "", page: int = 0, size: int = 50) -> dict:
        db = self.memory.db
        fmt = lambda ts: time.strftime("%b %d, %H:%M", time.localtime(ts)) if ts else ""  # noqa: E731
        labels = {r[0]: r[1] for r in db.execute("SELECT id, label FROM nodes")}
        T = {
            "beliefs": (
                ["What", "Kind", "Detail", "Status", "Confidence", "Mentions", "Learned from", "Last seen"],
                [
                    [
                        r["obj"],
                        r["kind"],
                        r["detail"],
                        r["status"],
                        round(r["confidence"], 3),
                        r["mentions"],
                        (r["source"] or "chat").replace("import:", ""),
                        fmt(r["last_seen"]),
                        r["id"],
                    ]
                    for r in db.execute("SELECT * FROM facts WHERE status!='erased' ORDER BY id")
                ],
            ),
            "people": (
                ["Name", "Who", "Status", "Since"],
                [
                    [r["obj"].title(), r["detail"], r["status"], fmt(r["first_seen"]), r["id"]]
                    for r in db.execute("SELECT * FROM facts WHERE kind='person' AND status!='erased' ORDER BY id")
                ],
            ),
            "messages": (
                ["When", "Message", "Topic", "Source", "Recalled"],
                [
                    [fmt(r["ts"]), r["text"], self.topics.label(r["topic"]) if r["topic"] >= 0 else "", "chat" if r["role"] == "user" else r["role"], r["access"]]
                    for r in db.execute("SELECT * FROM episodes WHERE forgotten=0 AND role!='assistant' ORDER BY id")
                ],
            ),
            "nodes": (
                ["Node", "Type", "Weight", "Links", "First seen"],
                [
                    [
                        r["label"],
                        r["type"],
                        r["weight"],
                        db.execute("SELECT COUNT(*) FROM edges WHERE live=1 AND (a=? OR b=?)", (r["id"], r["id"])).fetchone()[0],
                        fmt(r["first"]),
                    ]
                    for r in db.execute("SELECT * FROM nodes ORDER BY rowid")
                ],
            ),
            "links": (
                ["From", "Link", "To", "Weight", "Live"],
                [
                    [labels.get(r["a"], r["a"]), r["rel"], labels.get(r["b"], r["b"]), round(r["weight"], 1), "yes" if r["live"] else "no"]
                    for r in db.execute("SELECT * FROM edges ORDER BY rowid")
                ],
            ),
            "ratings": (
                ["When", "Reply", "Rating"],
                [
                    [fmt(r["ts"]), r["text"], "liked" if r["feedback"] > 0 else "disliked"]
                    for r in db.execute("SELECT * FROM replies WHERE feedback IS NOT NULL AND feedback != 0 ORDER BY ts")
                ],
            ),
            "guesses": (
                ["When", "Thing", "Its guess", "You said", "Right?", "From"],
                [
                    [fmt(r["ts"]), r["item"], f"{round(r['p'] * 100)}% like", "like" if r["y"] else "dislike", "yes" if r["correct"] else "no", r["source"]]
                    for r in db.execute("SELECT * FROM guesses ORDER BY id")
                ],
            ),
        }
        cols, rows = T.get(name, T["beliefs"])
        ql = (q or "").strip().lower()
        if ql:
            rows = [r for r in rows if any(ql in str(c).lower() for c in r[: len(cols)])]
        rows = rows[::-1]
        return {
            "name": name,
            "columns": cols,
            "total": len(rows),
            "page": page,
            "rows": rows[page * size : page * size + size],
            "counts": {k: len(v[1]) for k, v in T.items()},
        }

    # ---- the interface's view
    def ui_snapshot(self) -> dict:
        db = self.memory.db
        st = self.stage()
        groups: dict[str, list] = {k: [] for k in ("like", "dislike", "pain", "person", "attribute", "goal")}
        for f in self.memory.facts():
            g = "like" if f["kind"] == "hobby" else f["kind"]
            if g in groups:
                groups[g].append(
                    {
                        "id": f["id"],
                        "obj": f["obj"],
                        "detail": f["detail"],
                        "conf": f["confidence"],
                        "status": f["status"],
                        "mentions": f["mentions"],
                        "kind": f["kind"],
                        "source": f.get("source") or "chat",
                    }
                )
        for k in groups:
            groups[k].sort(key=lambda b: -b["conf"] * b["mentions"])
        revisions = []
        for r in db.execute("SELECT obj, kind, history FROM facts WHERE status IN ('superseded','retracted') ORDER BY id DESC LIMIT 6"):
            h = json.loads(r["history"])
            revisions.append({"obj": r["obj"], "kind": r["kind"], "why": (h[-1].get("why") or h[-1].get("event", "")) if h else ""})
        g = [dict(r) for r in db.execute("SELECT * FROM guesses ORDER BY id")]
        curve = [{"n": i, "acc": float(np.mean([x["correct"] for x in g[max(0, i - 20) : i]]))} for i in range(10, len(g) + 1, max(5, len(g) // 40))]
        log = [
            {"role": "you", "text": r["text"], "ts": r["ts"], "o": 0}
            for r in db.execute("SELECT text, ts FROM episodes WHERE role='user' AND forgotten=0 ORDER BY id DESC LIMIT 40")
        ]
        log += [
            {"role": "bot", "text": r["text"], "ts": r["ts"], "rid": r["id"], "o": 1} for r in db.execute("SELECT id, text, ts FROM replies ORDER BY ts DESC LIMIT 40")
        ]
        log = sorted(log, key=lambda x: (x["ts"], x["o"]))[-60:]
        learners = []
        for L in (self.prefs, self.habits, self.taste):
            c = L.curve
            step = max(1, len(c) // 100)
            curve_l = [
                {"step": c[i]["step"], "loss": float(np.mean([x["loss"] for x in c[max(0, i - 10) : i + 1]])), "params": c[i]["params"]} for i in range(0, len(c), step)
            ]
            d = L.net.describe()
            learners.append(
                {
                    "name": L.name,
                    "steps": L.steps,
                    "params": L.n_params(),
                    "experts": L.net.n_experts,
                    "widths": [e["width"] for e in d["experts"]],
                    "net": d,
                    "curve": curve_l,
                    "growth": [e for e in L.events if e["event"] in ("spawn", "widen", "drift")][-12:],
                }
            )
        fp = self.style.fingerprint() if self.style else {}
        events = []
        for e in self.memory.recent_events(60):
            t = e.get("event") if e["type"] == "growth" else e["type"]
            events.append({**e, "type": t})
        hours = np.zeros((7, 24))
        for ep in self.memory.episodes("user"):
            t = time.localtime(ep["ts"])
            hours[t.tm_wday, t.tm_hour] += 1
        hc = self.habits.curve
        growth = [{"msg": hc[i]["step"], "params": hc[i]["params"] + self.prefs.n_params() + self.taste.n_params()} for i in range(0, len(hc), max(1, len(hc) // 60))]
        one = lambda q: db.execute(q).fetchone()[0]  # noqa: E731
        return {
            "name": self.name,
            "born": self._bot("born", 0),
            "stage": st,
            "metrics": self.metrics(),
            "params": self.total_params(),
            "log": log,
            "pending": self._bot("pending"),
            "profile": groups,
            "revisions": revisions,
            "topics": [{"label": t["label"], "count": t["count"]} for t in sorted(self.topics.live(), key=lambda t: -t["count"])[:10]],
            "learners": learners,
            "voice": {
                "params": self.style.n_params() if self.style else 0,
                "vocab": self.style.vocab_size if self.style else 0,
                "signature": fp.get("signature_words", fp.get("signature", []))[:8] if isinstance(fp, dict) else [],
                "slang": 0,
                "ppl": [c["ppl"] for c in (self.style.curve if self.style else []) if c.get("ppl")][-200:],
            },
            "ranker": {"w": [float(w) for w in self.memory.ranker.w], "b": float(self.memory.ranker.b), "updates": self.memory.ranker.updates},
            "trust": float(self.prefs.trust()),
            "guesses": {"total": len(g), "recent": float(np.mean([x["correct"] for x in g[-30:]])) if g else None, "curve": curve, "last": g[-8:][::-1]},
            "events": events,
            "activity": hours.tolist(),
            "growth": growth,
            "imported": self._bot("imported", 0),
            "store": {
                "episodes": one("SELECT COUNT(*) FROM episodes WHERE role!='assistant'"),
                "beliefs": one("SELECT COUNT(*) FROM facts"),
                "nodes": one("SELECT COUNT(*) FROM nodes"),
                "edges": one("SELECT COUNT(*) FROM edges"),
                "replies": one("SELECT COUNT(*) FROM replies"),
                "guesses": len(g),
            },
        }

    def export_all(self) -> dict:
        db = self.memory.db
        tables = {}
        for t in ("facts", "nodes", "edges", "guesses", "replies", "events", "bot"):
            tables[t] = [dict(r) for r in db.execute(f"SELECT * FROM {t}")]
        tables["episodes"] = [dict(r) for r in db.execute("SELECT id, ts, role, text, topic, source, forgotten FROM episodes")]
        return {"format": "mnemo-python-export", "saved": time.time(), "name": self.name, "tables": tables}

    # ---- stage-aware replies
    def stage_question(self, obs, revised: list[dict]) -> tuple[str | None, str | None]:
        """What a young bot asks next: a guess about something new once it can guess, otherwise a gap in what it knows."""
        facts = self.memory.facts()
        if self.can("guess") and any(a.get("action") == "new" and a.get("kind") in ("like", "hobby") for a in revised) and self.rng.random() < 0.6:
            known = {f["norm"] for f in self.memory.facts(status=("active", "contested", "superseded", "retracted"))}
            pool = [i["item"] for i in ITEMS if norm_phrase(i["item"]) not in known]
            if pool:
                p = self.prefs.score(self.enc.encode_many(pool))
                k = int(np.argmax(p))
                if p[k] > 0.62:
                    return f"I bet you'd like {pool[k]} too. Am I right?", pool[k]
        if self.stage()["index"] <= 1:
            have = lambda k, n: (len([f for f in facts if f["detail"] == k]) if k in ("lives in", "works") else len([f for f in facts if f["kind"] == k])) >= n  # noqa: E731
            gap = next((g for g in GAPS if not have(g[0], g[1])), None)
            if gap:
                return self.rng.choice(gap[2]), None
        return None, None


def new_reply_id() -> str:
    return uuid.uuid4().hex[:12]


def answers_guess(text: str) -> str | None:
    low = text.lower()
    return "yes" if YES.search(low) else "no" if NO.search(low) else None


__all__ = ["Raising", "stage_info", "to_first_person", "IMPORT_PROMPT", "answers_guess", "STAGE_OF", "words"]
