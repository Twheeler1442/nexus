"""Memory: episodic (everything said, embedded), semantic (beliefs about you, with confidence and history), and a
learned retrieval ranker. Stored in SQLite so it survives restarts.

Belief revision lives here because it is a property of the semantic store: a new statement about something already
believed either reinforces it, supersedes it (an explicit change: "I don't like sushi anymore"), or contests it
(two opposite statements, neither marked as a change, which MNEMO then asks about).
"""
from __future__ import annotations

import json
import math
import sqlite3
import time
from collections import Counter
from pathlib import Path

import numpy as np

from .text import norm_phrase, words

SCHEMA = """
CREATE TABLE IF NOT EXISTS episodes(id INTEGER PRIMARY KEY, ts REAL, role TEXT, text TEXT, emb BLOB, topic INT, sentiment REAL,
  frustration REAL, importance REAL, access INT DEFAULT 0, last_access REAL, forgotten INT DEFAULT 0);
CREATE TABLE IF NOT EXISTS facts(id INTEGER PRIMARY KEY, kind TEXT, obj TEXT, norm TEXT, detail TEXT, valence REAL, confidence REAL,
  status TEXT, first_seen REAL, last_seen REAL, mentions INT, episode_id INT, history TEXT);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, ts REAL, type TEXT, payload TEXT);
CREATE TABLE IF NOT EXISTS replies(id TEXT PRIMARY KEY, ts REAL, text TEXT, payload TEXT, feedback INT);
CREATE INDEX IF NOT EXISTS facts_norm ON facts(norm);
CREATE INDEX IF NOT EXISTS episodes_role ON episodes(role);
CREATE INDEX IF NOT EXISTS replies_ts ON replies(ts);
CREATE TABLE IF NOT EXISTS nodes(id TEXT PRIMARY KEY, type TEXT, label TEXT, weight REAL, first REAL, last REAL);
CREATE TABLE IF NOT EXISTS edges(id TEXT PRIMARY KEY, a TEXT, b TEXT, rel TEXT, weight REAL, first REAL, last REAL, live INT);
CREATE INDEX IF NOT EXISTS edges_a ON edges(a);
CREATE INDEX IF NOT EXISTS edges_b ON edges(b);
CREATE TABLE IF NOT EXISTS guesses(id INTEGER PRIMARY KEY, ts REAL, item TEXT, p REAL, y INT, correct INT, source TEXT, stage INT);
CREATE TABLE IF NOT EXISTS bot(key TEXT PRIMARY KEY, value TEXT);
"""
POLAR = {"like": 1, "hobby": 1, "dislike": -1, "pain": -1}
RANK_FEATURES = ["similarity", "keywords", "recency", "importance", "reuse", "has_fact", "same_topic"]


QUESTION_START = {"what", "what's", "whats", "who", "who's", "where", "where's", "which", "whose"}


def is_question(text: str) -> bool:
    ws = words(text)
    return "?" in text or bool(ws and ws[0] in QUESTION_START)


class MemoryRanker:
    """Logistic scorer over retrieval features, learned online from which recalled memories led to replies you
    approved and which led to corrections."""

    def __init__(self, learn: bool = True, lr: float = 0.15):
        self.w = np.array([3.0, 2.0, 0.6, 0.8, 0.2, 0.5, 0.4])
        self.b, self.lr, self.learnable, self.updates = -2.5, lr, learn, 0

    def score(self, F: np.ndarray) -> np.ndarray:
        return 1 / (1 + np.exp(-(F @ self.w + self.b)))

    def update(self, F: np.ndarray, label: float) -> None:
        if not self.learnable:
            return
        F = np.atleast_2d(F)
        p = self.score(F)
        g = (p - label)
        self.w -= self.lr * (g[:, None] * F).mean(0)
        self.b -= self.lr * float(g.mean())
        self.updates += 1

    def state(self) -> dict:
        return {"w": self.w.tolist(), "b": self.b, "updates": self.updates}

    def load(self, st: dict) -> None:
        self.w, self.b, self.updates = np.array(st["w"]), st["b"], st["updates"]


class Memory:
    def __init__(self, path: str | Path = ":memory:", dim: int = 96):
        self.path, self.dim = str(path), dim
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        for table in ("facts", "episodes"):  # older databases: add the column that says where a record came from
            if "source" not in {r[1] for r in self.db.execute(f"PRAGMA table_info({table})")}:
                self.db.execute(f"ALTER TABLE {table} ADD COLUMN source TEXT DEFAULT 'chat'")
        self.db.commit()
        self.source = "chat"  # where facts being written now came from: chat, game, or import:<bot>
        self.ranker = MemoryRanker()
        self._load_index()

    # ------------------------------------------------------------------ episodes
    def _load_index(self) -> None:
        rows = self.db.execute("SELECT id, ts, emb, importance, access, topic, text FROM episodes WHERE forgotten=0 AND role='user' ORDER BY id").fetchall()
        self.ids = [r["id"] for r in rows]
        self.E = np.stack([np.frombuffer(r["emb"], np.float32) for r in rows]) if rows else np.zeros((0, self.dim), np.float32)
        self.ts = np.array([r["ts"] for r in rows], float)
        self.imp = np.array([r["importance"] for r in rows], float)
        self.acc = np.array([r["access"] for r in rows], float)
        self.topic = np.array([r["topic"] for r in rows], int)
        self.toks = [set(words(r["text"])) for r in rows]
        self.isq = np.array([is_question(r["text"]) for r in rows], bool)
        self.df = Counter(w for t in self.toks for w in t)
        fact_eps = {r[0] for r in self.db.execute("SELECT DISTINCT episode_id FROM facts")}
        self.has_fact = np.array([float(i in fact_eps) for i in self.ids])

    def add_episode(self, role: str, text: str, emb: np.ndarray, ts: float, topic: int = -1, sentiment: float = 0.0,
                    frustration: float = 0.0, importance: float = 0.3) -> int:
        cur = self.db.execute("INSERT INTO episodes(ts, role, text, emb, topic, sentiment, frustration, importance, last_access) VALUES (?,?,?,?,?,?,?,?,?)",
                              (ts, role, text, np.asarray(emb, np.float32).tobytes(), topic, sentiment, frustration, importance, ts))
        eid = cur.lastrowid
        if role == "user":
            self.ids.append(eid)
            self.E = np.vstack([self.E, np.asarray(emb, np.float32)[None]])
            self.ts = np.append(self.ts, ts)
            self.imp = np.append(self.imp, importance)
            self.acc = np.append(self.acc, 0.0)
            self.topic = np.append(self.topic, topic)
            self.has_fact = np.append(self.has_fact, 0.0)
            t = set(words(text))
            self.isq = np.append(self.isq, is_question(text))
            self.toks.append(t)
            self.df.update(t)
        self.db.commit()
        return eid

    def mark_fact_episode(self, eid: int) -> None:
        if eid in self.ids:
            self.has_fact[self.ids.index(eid)] = 1.0

    def features(self, q_emb: np.ndarray, q_text: str, now: float, topic: int, idx: np.ndarray) -> np.ndarray:
        qt = set(words(q_text))
        n = len(self.ids) + 1
        idf = {w: math.log(n / (1 + self.df.get(w, 0))) + 0.1 for w in qt}
        qsum = sum(idf.values()) or 1.0
        F = np.zeros((len(idx), len(RANK_FEATURES)))
        F[:, 0] = self.E[idx] @ q_emb
        F[:, 1] = [sum(idf[w] for w in qt & self.toks[i]) / qsum for i in idx]
        F[:, 2] = np.exp(-(now - self.ts[idx]) / 86400 / 30)
        F[:, 3] = self.imp[idx]
        F[:, 4] = np.log1p(self.acc[idx]) / 3
        F[:, 5] = self.has_fact[idx]
        F[:, 6] = (self.topic[idx] == topic).astype(float) if topic >= 0 else 0.0
        return F

    def retrieve(self, q_emb: np.ndarray, q_text: str, now: float, k: int = 5, topic: int = -1, mode: str = "learned",
                 exclude_last: int = 1) -> list[dict]:
        """mode: learned (ranker), cosine, keywords, recency. Excludes the newest `exclude_last` episodes (the message
        being answered)."""
        n = len(self.ids) - exclude_last
        if n <= 0:
            return []
        sims = self.E[:n] @ q_emb
        cand = set(np.argsort(-sims)[:40].tolist())
        qt = set(words(q_text))
        if qt:
            kw = [i for i in range(n) if qt & self.toks[i]]
            kw.sort(key=lambda i: -len(qt & self.toks[i]))
            cand |= set(kw[:20])
        cand |= set(range(max(0, n - 5), n))
        cand = {i for i in cand if not self.isq[i]}  # your questions are not memories of you
        if not cand:
            return []
        idx = np.array(sorted(cand))
        F = self.features(q_emb, q_text, now, topic, idx)
        score = {"learned": lambda: self.ranker.score(F), "cosine": lambda: F[:, 0], "keywords": lambda: F[:, 1] + 1e-3 * F[:, 0],
                 "recency": lambda: F[:, 2]}[mode]()
        order = np.argsort(-score)[:k]
        out = []
        for j in order:
            i = int(idx[j])
            row = self.db.execute("SELECT id, ts, text, topic FROM episodes WHERE id=?", (self.ids[i],)).fetchone()
            out.append({"id": row["id"], "ts": row["ts"], "text": row["text"], "topic": row["topic"], "score": round(float(score[j]), 4),
                        "features": dict(zip(RANK_FEATURES, np.round(F[j], 3).tolist())), "_f": F[j]})
        return out

    def learn_ranking(self, q_emb: np.ndarray, q_text: str, now: float, topic: int, positive: int, negatives: list[int]) -> bool:
        """Self-supervised learning to rank: when a question about you is answered from a belief, the message that
        belief came from is the memory that should have ranked first. Pushes it up and the other recalled ones down."""
        if positive not in self.ids:
            return False
        pos = np.array([self.ids.index(positive)])
        neg = np.array([self.ids.index(e) for e in negatives if e in self.ids and e != positive])
        self.ranker.update(self.features(q_emb, q_text, now, topic, pos), 1.0)
        if len(neg):
            self.ranker.update(self.features(q_emb, q_text, now, topic, neg), 0.0)
        return True

    def touch(self, ids: list[int], now: float) -> None:
        for eid in ids:
            if eid in self.ids:
                self.acc[self.ids.index(eid)] += 1
            self.db.execute("UPDATE episodes SET access=access+1, last_access=? WHERE id=?", (now, eid))
        self.db.commit()

    # ------------------------------------------------------------------ beliefs
    def revise(self, kind: str, obj: str, valence: float, confidence: float, ts: float, episode_id: int, detail: str = "",
               explicit_change: bool = False) -> dict:
        norm = norm_phrase(obj)
        if not norm:
            return {"action": "skip"}
        if kind == "retract":
            rows = self.db.execute("SELECT * FROM facts WHERE norm=? AND status IN ('active','contested') AND kind IN ('like','hobby','dislike','pain')",
                                   (norm,)).fetchall()
            for r in rows:
                self._set_status(r, "retracted", ts, "user said this was never true")
            return {"action": "retract", "obj": norm, "n": len(rows), "ids": [r["id"] for r in rows]}
        if kind in POLAR:
            rows = self.db.execute("SELECT * FROM facts WHERE norm=? AND status IN ('active','contested') AND kind IN ('like','hobby','dislike','pain')",
                                   (norm,)).fetchall()
            same = [r for r in rows if np.sign(r["valence"]) == np.sign(valence)]
            opposite = [r for r in rows if np.sign(r["valence"]) == -np.sign(valence)]
            if opposite:
                if explicit_change or confidence > max(r["confidence"] for r in opposite) + 0.25:
                    for r in opposite:
                        self._set_status(r, "superseded", ts, f"replaced by '{kind}' ({'explicit change' if explicit_change else 'stronger evidence'})")
                    fid = self._insert(kind, obj, norm, detail, valence, confidence, ts, episode_id)
                    return {"action": "supersede", "obj": norm, "kind": kind, "old": [dict(id=r["id"], kind=r["kind"]) for r in opposite], "id": fid}
                for r in opposite:
                    self._set_status(r, "contested", ts, f"contradicted by a '{kind}' statement")
                fid = self._insert(kind, obj, norm, detail, valence, confidence * 0.6, ts, episode_id, status="contested")
                return {"action": "contest", "obj": norm, "kind": kind, "id": fid}
            if same:
                r = same[0]
                return self._reinforce(r, confidence, ts, kind)
            return {"action": "new", "obj": norm, "kind": kind, "id": self._insert(kind, obj, norm, detail, valence, confidence, ts, episode_id)}
        # people, attributes, goals: keyed by (kind, detail)
        key_rows = self.db.execute("SELECT * FROM facts WHERE kind=? AND detail=? AND status='active'", (kind, detail)).fetchall() if detail else \
            self.db.execute("SELECT * FROM facts WHERE kind=? AND norm=? AND status='active'", (kind, norm)).fetchall()
        for r in key_rows:
            if r["norm"] == norm:
                return self._reinforce(r, confidence, ts, kind)
        if key_rows and kind in {"attribute", "person"} and detail in {"lives in", "works", "is a", "birthday", "dog", "cat", "boss", "partner",
                                                                       "wife", "husband", "girlfriend", "boyfriend", "manager"}:
            for r in key_rows:
                self._set_status(r, "superseded", ts, f"updated to '{obj}'")
            return {"action": "update", "obj": norm, "kind": kind, "detail": detail, "id": self._insert(kind, obj, norm, detail, valence, confidence, ts, episode_id)}
        return {"action": "new", "obj": norm, "kind": kind, "detail": detail, "id": self._insert(kind, obj, norm, detail, valence, confidence, ts, episode_id)}

    def _insert(self, kind, obj, norm, detail, valence, confidence, ts, episode_id, status="active") -> int:
        why = "learned" if self.source == "chat" else f"learned from {self.source.replace('import:', '')}"
        cur = self.db.execute("INSERT INTO facts(kind,obj,norm,detail,valence,confidence,status,first_seen,last_seen,mentions,episode_id,history,source) "
                              "VALUES (?,?,?,?,?,?,?,?,?,1,?,?,?)",
                              (kind, obj, norm, detail, valence, confidence, status, ts, ts, episode_id, json.dumps([{"ts": ts, "event": why}]), self.source))
        self.db.commit()
        self.mark_fact_episode(episode_id)
        return cur.lastrowid

    def _reinforce(self, r, confidence, ts, kind) -> dict:
        c = 1 - (1 - r["confidence"]) * (1 - 0.35 * confidence)
        hist = json.loads(r["history"]) + [{"ts": ts, "event": "reinforced", "confidence": round(c, 3)}]
        status = "active" if r["status"] == "contested" and c > 0.5 else r["status"]
        self.db.execute("UPDATE facts SET confidence=?, last_seen=?, mentions=mentions+1, history=?, status=? WHERE id=?",
                        (c, ts, json.dumps(hist[-20:]), status, r["id"]))
        self.db.commit()
        return {"action": "reinforce", "obj": r["norm"], "kind": kind, "id": r["id"], "confidence": round(c, 3)}

    def _set_status(self, r, status: str, ts: float, why: str) -> None:
        hist = json.loads(r["history"]) + [{"ts": ts, "event": status, "why": why}]
        self.db.execute("UPDATE facts SET status=?, history=? WHERE id=?", (status, json.dumps(hist[-20:]), r["id"]))
        self.db.commit()

    def penalize(self, fact_ids: list[int], ts: float, why: str) -> None:
        """A reply built on these beliefs was rejected: lower confidence, and retract weak ones."""
        for fid in fact_ids:
            r = self.db.execute("SELECT * FROM facts WHERE id=?", (fid,)).fetchone()
            if r is None or r["status"] not in ("active", "contested"):
                continue
            c = r["confidence"] * 0.5
            if c < 0.3:
                self._set_status(r, "retracted", ts, why)
            hist = json.loads(r["history"]) + [{"ts": ts, "event": "penalized", "why": why}]
            self.db.execute("UPDATE facts SET confidence=?, history=? WHERE id=?", (c, json.dumps(hist[-20:]), fid))
        self.db.commit()

    def facts(self, status: tuple = ("active", "contested"), kind: str | None = None) -> list[dict]:
        q = f"SELECT * FROM facts WHERE status IN ({','.join('?' * len(status))})"
        args = list(status)
        if kind:
            q += " AND kind=?"
            args.append(kind)
        rows = self.db.execute(q + " ORDER BY confidence DESC, last_seen DESC", args).fetchall()
        return [dict(r) for r in rows]

    def fact_for(self, norm: str) -> dict | None:
        r = self.db.execute("SELECT * FROM facts WHERE norm=? AND status='active' AND kind IN ('like','hobby','dislike','pain') "
                            "ORDER BY last_seen DESC LIMIT 1", (norm,)).fetchone()
        return dict(r) if r else None

    def decay(self, now: float, half_life_days: float = 120.0) -> int:
        n = 0
        for r in self.db.execute("SELECT * FROM facts WHERE status='active'").fetchall():
            age = (now - r["last_seen"]) / 86400
            c = r["confidence"] * 0.5 ** (max(age - 7, 0) / half_life_days / 10)  # gentle per-sleep decay after a week unseen
            if abs(c - r["confidence"]) > 1e-4:
                self.db.execute("UPDATE facts SET confidence=? WHERE id=?", (c, r["id"]))
                n += 1
        self.db.commit()
        return n

    def merge_duplicates(self) -> int:
        n = 0
        rows = self.db.execute("SELECT * FROM facts WHERE status='active' ORDER BY id").fetchall()
        seen: dict[tuple, dict] = {}
        for r in rows:
            key = (r["kind"], r["norm"], r["detail"])
            if key in seen:
                keep = seen[key]
                self.db.execute("UPDATE facts SET mentions=mentions+?, confidence=MAX(confidence, ?) WHERE id=?", (r["mentions"], r["confidence"], keep["id"]))
                self.db.execute("UPDATE facts SET status='merged' WHERE id=?", (r["id"],))
                n += 1
            else:
                seen[key] = r
        self.db.commit()
        return n

    # ------------------------------------------------------------------ forgetting
    def forget(self, phrase: str) -> dict:
        norm = norm_phrase(phrase)
        q = set(norm.split())
        removed_facts, removed_eps = [], []
        for r in self.db.execute("SELECT id, norm, kind FROM facts WHERE status!='erased'").fetchall():
            if r["norm"] and (r["norm"] in norm or (q and set(r["norm"].split()) <= q)):
                self.db.execute("UPDATE facts SET status='erased', obj='[forgotten]', history='[]' WHERE id=?", (r["id"],))
                removed_facts.append(r["norm"])
        key = [w for w in q if len(w) > 2]
        for r in self.db.execute("SELECT id, text FROM episodes WHERE forgotten=0").fetchall():
            ws = set(words(r["text"]))
            if key and all(w in ws for w in key):
                self.db.execute("UPDATE episodes SET forgotten=1, text='[forgotten]', emb=? WHERE id=?", (np.zeros(self.dim, np.float32).tobytes(), r["id"]))
                removed_eps.append(r["id"])
        self.db.commit()
        self._load_index()
        return {"facts": removed_facts, "episodes": removed_eps}

    def episodes(self, role: str | None = "user", include_forgotten: bool = False) -> list[dict]:
        q = "SELECT id, ts, role, text, topic, sentiment, frustration FROM episodes WHERE 1=1"
        if role:
            q += f" AND role='{role}'"
        if not include_forgotten:
            q += " AND forgotten=0"
        return [dict(r) for r in self.db.execute(q + " ORDER BY id")]

    # ------------------------------------------------------------------ events and replies
    def log(self, ts: float, kind: str, payload: dict) -> None:
        self.db.execute("INSERT INTO events(ts, type, payload) VALUES (?,?,?)", (ts, kind, json.dumps(payload, default=str)))
        self.db.commit()

    def recent_events(self, n: int = 60, types: tuple | None = None) -> list[dict]:
        q = "SELECT ts, type, payload FROM events"
        args: list = []
        if types:
            q += f" WHERE type IN ({','.join('?' * len(types))})"
            args = list(types)
        rows = self.db.execute(q + " ORDER BY id DESC LIMIT ?", args + [n]).fetchall()
        return [{"ts": r["ts"], "type": r["type"], **json.loads(r["payload"])} for r in rows]

    def save_reply(self, rid: str, ts: float, text: str, payload: dict) -> None:
        self.db.execute("INSERT OR REPLACE INTO replies(id, ts, text, payload, feedback) VALUES (?,?,?,?,NULL)", (rid, ts, text, json.dumps(payload, default=str)))
        self.db.commit()

    def reply(self, rid: str) -> dict | None:
        r = self.db.execute("SELECT * FROM replies WHERE id=?", (rid,)).fetchone()
        return {**dict(r), "payload": json.loads(r["payload"])} if r else None

    def last_reply(self) -> dict | None:
        r = self.db.execute("SELECT * FROM replies ORDER BY ts DESC, rowid DESC LIMIT 1").fetchone()
        return {**dict(r), "payload": json.loads(r["payload"])} if r else None

    def set_feedback(self, rid: str, value: int) -> None:
        self.db.execute("UPDATE replies SET feedback=? WHERE id=?", (value, rid))
        self.db.commit()

    def counts(self) -> dict:
        one = lambda q: self.db.execute(q).fetchone()[0]  # noqa: E731
        return {"episodes": one("SELECT COUNT(*) FROM episodes WHERE forgotten=0"), "user_messages": len(self.ids),
                "beliefs": one("SELECT COUNT(*) FROM facts WHERE status IN ('active','contested')"),
                "revised": one("SELECT COUNT(*) FROM facts WHERE status IN ('superseded','retracted')"),
                "forgotten": one("SELECT COUNT(*) FROM episodes WHERE forgotten=1") + one("SELECT COUNT(*) FROM facts WHERE status='erased'"),
                "replies": one("SELECT COUNT(*) FROM replies"), "rated": one("SELECT COUNT(*) FROM replies WHERE feedback IS NOT NULL")}


def now() -> float:
    return time.time()
