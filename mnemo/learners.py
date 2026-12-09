"""The learners MNEMO trains on you, one interaction at a time.

PreferenceLearner  what you like and dislike, generalizing to things you never mentioned (item embedding -> P(like))
TopicFormer        discovers the topics of your life by online clustering of your messages; topics are born and merged
HabitLearner       when and in what order you talk about those topics (time of day, day of week, last topic -> next topic)
RewardLearner      how you like to be answered (reply style and content -> P(you approve)), used to rank candidate replies
"""
from __future__ import annotations

import math
from collections import Counter
from datetime import datetime

import numpy as np
import torch

from .growth import LearnerConfig, OnlineLearner
from .text import SLANG, Encoder, words

GENERIC = {"love", "like", "hate", "really", "today", "going", "got", "get", "just", "went", "time", "day", "week", "good", "great",
           "best", "worst", "much", "still", "again", "think", "thinking", "know", "feel", "want", "need", "actually", "honestly",
           "literally", "anymore", "spent", "morning", "evening", "night", "tonight", "weekend", "stand", "enjoy", "into", "fan", "name"}


class PreferenceLearner(OnlineLearner):
    """Two systems, as in complementary learning systems theory: a fast episodic store (every item you rated, recalled
    by similarity: one mention is enough) and a slow growing network that generalizes across items. How much to trust
    each is learned per person with Hedge (exponential weights): every time you mention something new, both systems
    have already made a prediction about it, and the one that was less wrong gains weight."""

    task = "binary"
    input_noise = 0.1

    def __init__(self, dim: int, cfg: LearnerConfig | None = None, seed: int = 0, k: int = 5):
        super().__init__("preferences", dim, 1, cfg, width=16, seed=seed)
        self.k = k
        self.episodic: dict[str, tuple[np.ndarray, int]] = {}
        self.hedge = {"neural": 0.0, "episodic": 0.0, "n": 0}  # decayed log-loss on first mentions
        self.eta, self.decay = 4.0, 0.97

    def trust(self) -> float:
        """Weight on the episodic system, from the two systems' track record on things you had not mentioned yet."""
        if self.hedge["n"] < 3:
            return 0.5
        a, b = -self.eta * self.hedge["episodic"], -self.eta * self.hedge["neural"]
        m = max(a, b)
        return float(np.exp(a - m) / (np.exp(a - m) + np.exp(b - m)))

    def learn(self, emb: np.ndarray, liked: bool, key: str, weight: float = 1.0) -> dict:
        if key not in self.episodic:
            e = self.recall(np.asarray(emb)[None])
            if e is not None:
                n = float(self.neural(np.asarray(emb)[None])[0])
                y = int(liked)
                h = self.hedge  # Brier loss: bounded, so one confident miss cannot bury a system that ranks well
                h["neural"] = self.decay * h["neural"] + (n - y) ** 2
                h["episodic"] = self.decay * h["episodic"] + (float(e[0]) - y) ** 2
                h["n"] += 1
        r = self.observe(emb, int(liked), key=key, weight=weight, train_steps=3)
        self.episodic[key] = (np.asarray(emb, np.float32), int(liked))
        return r

    def recall(self, embs: np.ndarray) -> np.ndarray | None:
        if len(self.episodic) < 3 or len({v[1] for v in self.episodic.values()}) < 2:
            return None
        X = np.stack([v[0] for v in self.episodic.values()])
        y = np.array([v[1] for v in self.episodic.values()], float)
        S = np.atleast_2d(embs) @ X.T
        out = []
        for row in S:
            idx = np.argsort(-row)[: self.k]
            w = np.maximum(row[idx], 0) + 1e-3
            out.append(float(((w * y[idx]).sum() + 0.25) / (w.sum() + 0.5)))  # shrunk toward 0.5 when neighbours are few or far
        return np.array(out)

    def neural(self, embs: np.ndarray) -> np.ndarray:
        return self.predict(embs).reshape(-1)

    def score(self, embs: np.ndarray) -> np.ndarray:
        n = self.neural(embs)
        e = self.recall(embs)
        if e is None:
            return n
        w = self.trust()
        return (1 - w) * n + w * e

    def relabel(self, key: str, y) -> int:
        if key in self.episodic:
            self.episodic[key] = (self.episodic[key][0], int(y))
        return super().relabel(key, y)

    def forget(self, key: str) -> int:
        self.episodic.pop(key, None)
        return super().forget(key)

    def state(self) -> dict:
        return {**super().state(), "episodic": {k: (v[0].tolist(), v[1]) for k, v in self.episodic.items()}, "hedge": self.hedge}

    def load(self, st: dict) -> None:
        super().load(st)
        self.episodic = {k: (np.array(v[0], np.float32), int(v[1])) for k, v in st.get("episodic", {}).items()}
        self.hedge = st.get("hedge", self.hedge)


class TopicFormer:
    """DP-means style online clustering: a message joins the nearest topic if it is close enough, otherwise it
    founds a new one. Sleep merges topics that drifted together."""

    def __init__(self, enc: Encoder, new_topic_sim: float = 0.35, merge_sim: float = 0.8, max_topics: int = 64):
        self.enc, self.new_sim, self.merge_sim, self.max_topics = enc, new_topic_sim, merge_sim, max_topics
        self.mu, self.n = np.zeros(enc.dim, np.float32), 0  # running mean of all messages, removed before clustering
        self.by_hour: list[list[float]] = []  # per topic, counts by 3-hour block of the day
        self.centroids: list[np.ndarray] = []
        self.counts: list[int] = []
        self.words: list[Counter] = []
        self.alias: dict[int, int] = {}  # merged topic -> surviving topic

    def resolve(self, t: int) -> int:
        while t in self.alias:
            t = self.alias[t]
        return t

    def center(self, emb: np.ndarray) -> np.ndarray:
        """Common-component removal: subtract the running mean so 'a message by this person' stops dominating
        similarity and what is left is what the message is about."""
        c = emb - self.mu if self.n > 5 else emb
        return (c / (np.linalg.norm(c) + 1e-8)).astype(np.float32)

    def assign(self, emb: np.ndarray, text: str, learn: bool = True) -> tuple[int, bool, float]:
        if learn:
            self.n += 1
            self.mu += (emb - self.mu) / self.n
        emb = self.center(emb)
        best, sim = -1, -1.0
        for i, c in enumerate(self.centroids):
            if i in self.alias:
                continue
            s = float(emb @ c / (np.linalg.norm(c) + 1e-8))
            if s > sim:
                best, sim = i, s
        born = False
        if best < 0 or (sim < self.new_sim and len(self.centroids) < self.max_topics):
            self.centroids.append(emb.astype(np.float32).copy())
            self.counts.append(0)
            self.words.append(Counter())
            self.by_hour.append([0.0] * 8)
            best, born, sim = len(self.centroids) - 1, True, 1.0
        if learn:
            self.counts[best] += 1
            lr = max(1.0 / self.counts[best], 0.05)
            self.centroids[best] = (1 - lr) * self.centroids[best] + lr * emb
            self.words[best].update(w for w in words(text) if self.enc.vocab.get(w, 10**9) > 250 and len(w) > 2 and w not in SLANG
                                    and w not in GENERIC and "'" not in w)
        return best, born, sim

    def note_time(self, t: int, ts: float) -> None:
        self.by_hour[self.resolve(t)][datetime.fromtimestamp(ts).hour // 3] += 1

    def forecast(self, ts: float, k: int = 4) -> list[dict]:
        """Topics you usually bring up at this time of day (smoothed counts)."""
        b = datetime.fromtimestamp(ts).hour // 3
        live = [i for i in range(len(self.centroids)) if i not in self.alias]
        scores = {i: self.by_hour[i][b] + 0.1 * self.counts[i] / 8 for i in live}
        tot = sum(scores.values()) or 1.0
        top = sorted(scores, key=lambda i: -scores[i])[:k]
        return [{"topic": i, "label": self.label(i), "p": round(scores[i] / tot, 3)} for i in top]

    def label(self, t: int, k: int = 3) -> str:
        t = self.resolve(t)
        if t < 0 or t >= len(self.words):
            return "?"
        top = [w for w, _ in self.words[t].most_common(k)]
        return " / ".join(top) if top else f"topic {t}"

    def centroid(self, t: int) -> np.ndarray:
        t = self.resolve(t) if t >= 0 else t
        if t < 0 or t >= len(self.centroids):
            return np.zeros(self.enc.dim, np.float32)
        c = self.centroids[t]
        return c / (np.linalg.norm(c) + 1e-8)

    def merge(self) -> list[tuple[int, int]]:
        merged = []
        live = [i for i in range(len(self.centroids)) if i not in self.alias]
        for a in live:
            for b in live:
                if b <= a or a in self.alias or b in self.alias:
                    continue
                ca, cb = self.centroid(a), self.centroid(b)
                if float(ca @ cb) > self.merge_sim:
                    na, nb = self.counts[a], self.counts[b]
                    self.centroids[a] = (na * self.centroids[a] + nb * self.centroids[b]) / max(na + nb, 1)
                    self.counts[a] += nb
                    self.words[a].update(self.words[b])
                    self.by_hour[a] = [x + y for x, y in zip(self.by_hour[a], self.by_hour[b])]
                    self.alias[b] = a
                    merged.append((b, a))
        return merged

    def live(self) -> list[dict]:
        return [{"id": i, "label": self.label(i), "count": self.counts[i]} for i in range(len(self.centroids)) if i not in self.alias]

    def state(self) -> dict:
        return {"centroids": [c.tolist() for c in self.centroids], "counts": self.counts, "mu": self.mu.tolist(), "n": self.n, "by_hour": self.by_hour,
                "words": [dict(w.most_common(200)) for w in self.words], "alias": self.alias}

    def load(self, st: dict) -> None:
        self.centroids = [np.array(c, np.float32) for c in st["centroids"]]
        self.counts, self.words = st["counts"], [Counter(w) for w in st["words"]]
        self.alias = {int(k): v for k, v in st["alias"].items()}
        self.mu, self.n = np.array(st.get("mu", self.mu), np.float32), st.get("n", 0)
        self.by_hour = st.get("by_hour", [[0.0] * 8 for _ in self.centroids])


def time_features(ts: float) -> np.ndarray:
    d = datetime.fromtimestamp(ts)
    h = d.hour + d.minute / 60
    return np.array([math.sin(2 * math.pi * h / 24), math.cos(2 * math.pi * h / 24), math.sin(2 * math.pi * d.weekday() / 7),
                     math.cos(2 * math.pi * d.weekday() / 7), float(d.weekday() >= 5)], np.float32)


INTENTS = ["vent", "joy", "dislike", "share", "ask", "chat"]


def intent_of(obs) -> int:
    """What kind of message this was, read off the perception step (no ground truth involved)."""
    kinds = {f.kind for f in obs.facts}
    if obs.memory_query or (obs.question and not kinds):
        return 4
    if "pain" in kinds:
        return 0
    if "dislike" in kinds:
        return 2
    if kinds & {"like", "hobby", "goal"}:
        return 1
    if kinds & {"person", "attribute"}:
        return 3
    if obs.frustration >= 0.6 or obs.sentiment < -0.4:
        return 0
    if obs.sentiment > 0.4:
        return 1
    return 5


def rhythm_features(ts: float, prev_intent: int) -> np.ndarray:
    d = datetime.fromtimestamp(ts)
    block = np.zeros(8, np.float32)
    block[d.hour // 3] = 1
    onehot = np.zeros(len(INTENTS), np.float32)
    if prev_intent >= 0:
        onehot[prev_intent] = 1
    return np.concatenate([block, time_features(ts), onehot]).astype(np.float32)


N_RHYTHM = 8 + 5 + len(INTENTS)


class HabitLearner(OnlineLearner):
    """Learns your rhythm: from the clock, the day of the week and the conversation so far, what kind of message
    comes next (venting, sharing something you enjoy, complaining, telling a personal detail, asking, chatting).

    Like the preference learner it pairs a fast system with a slow one: smoothed counts by time block, weekday or
    weekend and last intent (right after a handful of days), and a wide & deep growing network over the clock and
    the recent conversation (which can pick up patterns counts cannot express). The forecast is their average."""

    task = "multiclass"

    def __init__(self, dim: int, cfg: LearnerConfig | None = None, seed: int = 0):
        super().__init__("habits", 2 * dim + N_RHYTHM, len(INTENTS), cfg, width=24, seed=seed, wide=N_RHYTHM)
        self.counts = np.ones((8, 2, len(INTENTS)))
        self.trans = np.ones((len(INTENTS) + 1, len(INTENTS)))

    @staticmethod
    def context(ts: float, prev_intent: int, prev_centroid: np.ndarray, recent: np.ndarray) -> np.ndarray:
        return np.concatenate([prev_centroid, recent, rhythm_features(ts, prev_intent)]).astype(np.float32)

    @staticmethod
    def _slot(ctx: np.ndarray) -> tuple[int, int, int]:
        r = ctx[-N_RHYTHM:]
        block = int(r[:8].argmax())
        weekend = int(r[12] > 0.5)
        prev = int(r[13:].argmax()) if r[13:].max() > 0 else len(INTENTS)
        return block, weekend, prev

    def fast(self, ctx: np.ndarray) -> np.ndarray:
        b, w, prev = self._slot(ctx)
        p = self.counts[b, w] / self.counts[b, w].sum()
        q = self.trans[prev] / self.trans[prev].sum()
        z = p * q
        return z / z.sum()

    def learn(self, ctx: np.ndarray, intent: int) -> dict:
        fast = self.fast(ctx)
        r = self.observe(ctx, intent, key=None, train_steps=2)
        r["neural"] = np.asarray(r["pred"]).reshape(-1)
        r["fast"] = fast
        r["pred"] = 0.5 * r["neural"] + 0.5 * fast
        b, w, prev = self._slot(ctx)
        self.counts[b, w, intent] += 1
        self.trans[prev, intent] += 1
        return r

    def forecast(self, ctx: np.ndarray) -> np.ndarray:
        return 0.5 * self.predict(ctx)[0] + 0.5 * self.fast(ctx)

    def state(self) -> dict:
        return {**super().state(), "counts": self.counts.tolist(), "trans": self.trans.tolist()}

    def load(self, st: dict) -> None:
        super().load(st)
        self.counts, self.trans = np.array(st["counts"]), np.array(st["trans"])


REPLY_FEATURES = 11 + 3
REPLY_CONTENT_DIMS = 16  # leading principal components of the reply embedding: enough for gist, too few to memorize wording


def reply_features(reply_emb: np.ndarray, style: np.ndarray, user_emb: np.ndarray, used_memory: bool, asks: bool) -> np.ndarray:
    rel = float(reply_emb @ user_emb) if np.linalg.norm(user_emb) > 0 else 0.0
    return np.concatenate([reply_emb[:REPLY_CONTENT_DIMS], style, [rel, float(used_memory), float(asks)]]).astype(np.float32)


class RewardLearner(OnlineLearner):
    """A personal reward model: learns which replies you approve of and ranks new candidates."""

    task = "binary"

    def __init__(self, dim: int, cfg: LearnerConfig | None = None, seed: int = 0):
        super().__init__("reply_taste", REPLY_CONTENT_DIMS + REPLY_FEATURES, 1, cfg, width=16, seed=seed, wide=REPLY_FEATURES)

    def learn(self, feats: np.ndarray, liked: bool, key: str | None = None) -> dict:
        return self.observe(feats, int(liked), key=key, train_steps=3)

    def rank(self, feats: np.ndarray) -> np.ndarray:
        return self.predict(feats).reshape(-1)


def torch_seed(seed: int) -> None:
    torch.manual_seed(seed)
    np.random.seed(seed)
