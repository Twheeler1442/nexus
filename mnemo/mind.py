"""The mind: one conversation turn runs perceive -> remember -> revise -> learn -> recall -> anticipate -> respond ->
verify -> choose, and every stage writes what it did to a trace the interface animates.

State lives in a data directory (SQLite memory plus learner weights), so MNEMO keeps growing across restarts.
"""
from __future__ import annotations

import json
import random
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import torch

from .extract import Fact, RuleExtractor
from .growth import LearnerConfig
from .learners import INTENTS, HabitLearner, PreferenceLearner, RewardLearner, TopicFormer, intent_of, reply_features
from .llm import Claude, llm_candidates, llm_observation, merge
from .memory import POLAR, Memory
from .raising import STAGE_OF, Raising, answers_guess
from .responder import OfflineResponder, llm_context, self_check
from .stylelm import StyleLM
from .text import Encoder, norm_phrase, style_vector

TASTE = ("like", "hobby", "dislike")


@dataclass
class MindConfig:
    use_llm: bool | None = None          # None = use Claude if ANTHROPIC_API_KEY is set
    sleep_every: int = 40                # consolidate automatically every N user messages
    explore: float = 0.15                # chance of showing a non-top candidate, so the taste model keeps learning
    relabel_on_correction: bool = True   # self-correction reaches the networks' replay memory
    ranker_learns: bool = True
    learner: LearnerConfig = field(default_factory=LearnerConfig)
    style_model: bool = True
    stages: bool = True                  # growth stages gate skills (a hatchling asks, a teen recalls...); the evaluation turns them off


class Trace:
    def __init__(self):
        self.steps: list[dict] = []
        self.t0 = time.perf_counter()

    def add(self, stage: str, summary: str, **data) -> None:
        self.steps.append({"stage": stage, "summary": summary, "ms": round((time.perf_counter() - self.t0) * 1000, 1), **data})


class Mnemo(Raising):
    def __init__(self, data_dir: str | Path | None = None, cfg: MindConfig | None = None, seed: int = 0, encoder: Encoder | None = None):
        self.cfg = cfg or MindConfig()
        self.seed = seed
        self.rng = random.Random(seed)
        torch.manual_seed(seed)
        self.dir = Path(data_dir) if data_dir else None
        if self.dir:
            self.dir.mkdir(parents=True, exist_ok=True)
        self.enc = encoder or Encoder()
        self.memory = Memory(self.dir / "mnemo.db" if self.dir else ":memory:", self.enc.dim)
        self.memory.ranker.learnable = self.cfg.ranker_learns
        self.extractor = RuleExtractor()
        self.claude = Claude() if self.cfg.use_llm in (None, True) else None
        self.responder = OfflineResponder(seed)
        self._fresh_learners()
        self.prev_topic, self.prev_intent, self.recent = -1, -1, np.zeros(self.enc.dim, np.float32)
        self.n_user, self.last_sleep = 0, 0
        if self.dir and (self.dir / "learners.pt").exists():
            self.load()

    def _fresh_learners(self) -> None:
        d, lc, s = self.enc.dim, self.cfg.learner, self.seed
        self.prefs = PreferenceLearner(d, lc, s)
        self.topics = TopicFormer(self.enc)
        self.habits = HabitLearner(d, lc, s + 1)
        self.taste = RewardLearner(d, lc, s + 2)
        self.style = StyleLM(self.enc, seed=s) if self.cfg.style_model else None

    @property
    def llm_on(self) -> bool:
        return bool(self.claude and self.claude.enabled)

    # ------------------------------------------------------------------ one turn
    def chat(self, text: str, ts: float | None = None, respond: bool = True) -> dict:
        ts = ts or time.time()
        tr = Trace()
        emb = self.enc.encode(text)
        obs = self.extractor(text)
        if self.llm_on:
            obs = merge(obs, llm_observation(self.claude, text))
        pending, answered = self._bot("pending") if self.cfg.stages else None, None
        if pending and not obs.facts and answers_guess(text):  # a yes or no right after a guess answers that guess
            yes = answers_guess(text) == "yes"
            obs.facts.append(Fact("like" if yes else "dislike", pending["item"], 1.0 if yes else -1.0, 0.7))
            obs.correction, answered = False, pending
        if pending:
            self._set_bot("pending", None)
        tr.add("perceive", f"{len(obs.facts)} observation(s), sentiment {obs.sentiment:+.2f}, frustration {obs.frustration:.2f}",
               facts=[{"kind": f.kind, "obj": f.obj, "detail": f.detail, "change": f.explicit_change} for f in obs.facts],
               sentiment=round(obs.sentiment, 3), frustration=round(obs.frustration, 3), correction=obs.correction, source=obs.source)

        # remember
        topic, born, sim = self.topics.assign(emb, text)
        self.topics.note_time(topic, ts)
        intent = intent_of(obs)
        importance = min(1.0, 0.3 + 0.4 * bool(obs.facts) + 0.3 * abs(obs.sentiment) + 0.2 * obs.frustration)
        eid = self.memory.add_episode("user", text, emb, ts, topic, obs.sentiment, obs.frustration, importance)
        tr.add("remember", f"episode #{eid} stored under topic '{self.topics.label(topic)}'" + (" (new topic)" if born else ""),
               episode=eid, topic=topic, topic_label=self.topics.label(topic), new_topic=born, importance=round(importance, 2))

        # forget requests come before learning anything else from this message
        actions: list[dict] = []
        if obs.forget:
            actions.append(self.forget(obs.forget, ts, trace=tr))
            topic = self.prev_topic  # topics were rebuilt from what remains, this message included

        # revise beliefs, and let corrections reach the networks
        surprises, learn_events = [], []
        for f in obs.facts:  # a first mention is a test: score what it would have guessed before learning it
            if f.kind in TASTE and norm_phrase(f.obj) not in self.prefs.episodic:
                self.score_guess(f.obj, POLAR[f.kind] > 0, ts, "asked" if answered else "chat")
        for f in obs.facts:
            a = self.memory.revise(f.kind, f.obj, f.valence, f.confidence, ts, eid, f.detail, f.explicit_change)
            if a["action"] == "skip":
                continue
            actions.append(a)
            key = norm_phrase(f.obj)
            if a["action"] in ("supersede", "retract") and self.cfg.relabel_on_correction:
                if a["action"] == "supersede":
                    n = self.prefs.relabel(key, int(POLAR[f.kind] > 0))
                else:
                    n = self.prefs.forget(key)
                a["replay_fixed"] = n
                self.memory.log(ts, "correction", {"obj": key, "action": a["action"], "replay_fixed": n})
        if obs.correction:
            last = self.memory.last_reply()
            if last and last["feedback"] is None:
                self.feedback(last["id"], -1, ts=ts, reason="user corrected this reply")
                tr.add("revise", "you corrected my last reply: lowered confidence in the beliefs and memories it used", corrected_reply=last["id"])
        revised = [a for a in actions if a["action"] != "skip"]
        self.sync_actions(revised, ts)
        tr.add("revise", ", ".join(f"{a['action']} {a.get('obj', '')}" for a in revised) or "no belief changes", actions=revised)

        # learn: every learner predicts first, then trains on what actually happened
        for f in obs.facts:
            if f.kind in TASTE:  # tastes only: a stressor is a belief, not a data point about what you enjoy
                fe = self.enc.encode(f.obj)
                r = self.prefs.learn(fe, POLAR[f.kind] > 0, key=norm_phrase(f.obj), weight=f.confidence + (1.0 if f.explicit_change else 0.0))
                p = float(np.asarray(r["pred"]).reshape(-1)[0])
                truth = 1.0 if POLAR[f.kind] > 0 else 0.0
                if abs(p - truth) > 0.5 and self.prefs.steps > 10:
                    surprises.append({"obj": f.obj, "predicted": p, "actual": f.kind})
                learn_events += r["events"]
        ctx = HabitLearner.context(ts, self.prev_intent, self.topics.centroid(self.prev_topic), self.recent)
        hr = self.habits.learn(ctx, intent)
        hp = np.asarray(hr["pred"]).reshape(-1)
        habit_hit = int(int(hp.argmax()) == intent)
        learn_events += hr["events"]
        style_r = self.style.observe(text) if self.style else {"ppl": None, "new_words": []}
        self.recent = (0.7 * self.recent + 0.3 * emb).astype(np.float32)
        self.prev_topic, self.prev_intent = topic, intent
        self.n_user += 1
        for ev in learn_events:
            self.memory.log(ts, "growth" if ev["event"] in ("spawn", "widen", "new_class") else ev["event"], ev)
        tr.add("learn", f"trained 4 networks; habit guess {'right' if habit_hit else 'wrong'}; style perplexity "
               f"{style_r['ppl']:.1f}" if style_r["ppl"] else "trained", surprises=surprises,
               habit={"predicted": INTENTS[int(hp.argmax())], "actual": INTENTS[intent], "hit": habit_hit, "loss": round(hr["loss"], 3),
                      "probs": {k: round(float(v), 3) for k, v in zip(INTENTS, hp)}},
               style={"perplexity": round(style_r["ppl"], 2) if style_r["ppl"] else None, "new_words": style_r["new_words"][:8]},
               growth=[e for e in learn_events if e["event"] in ("spawn", "widen", "new_class", "drift")],
               params=self.total_params())

        if not respond:
            if self.n_user - self.last_sleep >= self.cfg.sleep_every:
                self.sleep(ts)
            return {"trace": tr.steps, "episode": eid}

        stage_up = self.check_stage(ts) if self.cfg.stages else None
        # recall
        memories = self.memory.retrieve(emb, text, ts, k=5, topic=topic) if self.can("recall") or obs.memory_query else []
        facts = self.memory.facts()
        tr.add("recall", f"{len(memories)} memories recalled, {len(facts)} active beliefs",
               memories=[{k: v for k, v in m.items() if k != "_f"} for m in memories])

        # anticipate
        forecast = self.topics.forecast(ts)
        mood = self.habits.forecast(HabitLearner.context(ts, intent, self.topics.centroid(topic), self.recent))
        mood_d = {k: round(float(v), 3) for k, v in zip(INTENTS, mood)}
        top_intent = max(mood_d, key=mood_d.get)
        tr.add("anticipate", f"likely next: {top_intent} ({mood_d[top_intent]:.0%}); usual topics now: " + ", ".join(f["label"] for f in forecast[:2]),
               forecast=forecast, next_intent=mood_d)

        # respond: candidates, self-check, personal reward model
        fp = self.style.fingerprint() if self.style else {}
        cands = None
        if self.llm_on:
            ctxt = llm_context(facts, memories, fp, forecast, ts, revised, self.taste_hint())
            texts = llm_candidates(self.claude, ctxt, text)
            if texts:
                cands = [{"text": t, "style": "claude"} for t in texts]
            else:
                self.memory.log(ts, "llm_fallback", {"why": "no candidates from Claude"})
        if cands is None:
            cands = self.responder.candidates(text, obs, revised, facts, memories, forecast, fp, ts, surprises)
            if self.cfg.stages:
                q, guess_item = self.stage_question(obs, revised)
                ask = next((c for c in cands if c["style"] == "question"), None)
                if q and ask:
                    ask["text"], ask["guess"] = f"{cands[0]['text']} {q}", guess_item
        blocked = []
        for c in cands:
            why = self_check(c["text"], facts) if self.can("selfcheck") else None
            if why:
                c["blocked"] = why
                blocked.append(c)
        ok = [c for c in cands if "blocked" not in c] or cands[:1]
        for c in ok:
            c["_f"] = reply_features(self.enc.encode(c["text"]), style_vector(c["text"]), emb, "said" in c["text"] or "told me" in c["text"],
                                     c["text"].rstrip().endswith("?"))
        scores = self.taste.rank(np.stack([c["_f"] for c in ok]))
        for c, s in zip(ok, scores):
            c["score"] = round(float(s), 4)
        order = sorted(range(len(ok)), key=lambda i: -ok[i]["score"])
        pick = order[0]
        explored = False
        if not self.can("taste"):  # too young to know how you like replies: a hatchling asks, later it acknowledges
            want = "question" if self.stage()["index"] == 0 else "medium"
            pick = next((i for i, c in enumerate(ok) if c["style"] == want), 0)
        elif len(ok) > 1 and self.rng.random() < self.cfg.explore:
            pick, explored = self.rng.choice(order[1:]), True
        chosen = ok[pick]
        tr.add("verify", f"self-check blocked {len(blocked)} of {len(cands)} candidates" if blocked else f"all {len(cands)} candidates consistent with beliefs",
               blocked=[{"text": c["text"], "why": c["blocked"]} for c in blocked])
        tr.add("choose", f"reply taste model picked the {chosen['style']} reply ({chosen['score']:.0%} predicted approval)" + (" (exploring)" if explored else ""),
               candidates=[{"text": c["text"], "style": c["style"], "score": c.get("score")} for c in ok], explored=explored)

        rid = uuid.uuid4().hex[:12]
        used_facts = [a["id"] for a in revised if "id" in a] + [f["id"] for f in facts if f["norm"] and f["norm"] in chosen["text"].lower()][:5]
        # credit for recall goes to the memory the reply actually quoted, never just to whatever ranked first
        quoted = next((m for m in memories if len(m["text"]) > 8 and m["text"][:40] in chosen["text"]), None)
        for step in tr.steps:
            step["active"] = STAGE_OF.get(step["stage"]) in (None, "remember") or self.can(STAGE_OF[step["stage"]])
        self.memory.save_reply(rid, ts, chosen["text"], {"features": chosen["_f"].tolist(), "memories": [m["id"] for m in memories],
                                                          "memory_used": quoted is not None,
                                                          "memory_features": [quoted["_f"].tolist()] if quoted else [], "facts": used_facts,
                                                          "trace": [{"stage": t["stage"], "summary": t["summary"], "active": t["active"]} for t in tr.steps]})
        if self.cfg.stages and chosen.get("guess"):
            self._set_bot("pending", {"item": chosen["guess"], "ts": ts})
        if obs.memory_query and self.cfg.ranker_learns:
            src = [f for f in facts if f["kind"] in ("person", "attribute") and f["episode_id"] and f["norm"] and f["norm"] in chosen["text"].lower()]
            if len(src) == 1 and self.memory.learn_ranking(emb, text, ts, topic, src[0]["episode_id"], [m["id"] for m in memories]):
                self.memory.log(ts, "ranker", {"positive": src[0]["episode_id"], "query": text[:80]})
        self.memory.add_episode("assistant", chosen["text"], self.enc.encode(chosen["text"]), ts, topic)
        self.memory.touch([m["id"] for m in memories[:3]], ts)
        if self.n_user - self.last_sleep >= self.cfg.sleep_every:
            tr.add("sleep", "consolidating", **self.sleep(ts))
        if self.dir:
            self.save()
        return {"reply": chosen["text"], "reply_id": rid, "id": rid, "trace": tr.steps, "llm": self.llm_on, "stageUp": stage_up}

    def taste_hint(self) -> str:
        """What the reward model currently prefers, probed with three canned reply shapes."""
        probes = {"short": "Got it.", "detailed": "Got it. That connects to what you told me last week, and I think it matters because it keeps coming up.",
                  "asks a question": "Got it. How did that go?"}
        z = np.zeros(self.enc.dim, np.float32)
        p = {k: float(self.taste.rank(reply_features(self.enc.encode(v), style_vector(v), z, False, v.endswith("?"))[None])[0]) for k, v in probes.items()}
        if self.taste.steps < 5:
            return "not enough ratings yet"
        best = max(p, key=p.get)
        return f"prefers {best} replies ({p[best]:.0%})"

    # ------------------------------------------------------------------ feedback, sleep, forgetting
    def feedback(self, reply_id: str, value: int, ts: float | None = None, reason: str = "") -> dict:
        ts = ts or time.time()
        r = self.memory.reply(reply_id)
        if r is None:
            return {"ok": False}
        self.memory.set_feedback(reply_id, value)
        p = r["payload"]
        res = self.taste.learn(np.array(p["features"], np.float32), value > 0, key=reply_id)
        if p.get("memory_used"):  # only replies that leaned on recall say anything about recall quality
            for f in p.get("memory_features", [])[:1]:
                self.memory.ranker.update(np.array(f), 1.0 if value > 0 else 0.0)
        if value < 0 and reason and p.get("facts"):
            self.memory.penalize(p["facts"], ts, reason)
        self.memory.log(ts, "feedback", {"reply": reply_id, "value": value, "predicted": round(float(np.asarray(res["pred"]).reshape(-1)[0]), 3)})
        if self.dir:
            self.save()
        return {"ok": True, "predicted": float(np.asarray(res["pred"]).reshape(-1)[0]), "events": res["events"]}

    def sleep(self, ts: float | None = None) -> dict:
        """Consolidation: rehearse and anchor every network (EWC), recalibrate confidence, merge topics and
        duplicate beliefs, let unreinforced beliefs fade."""
        ts = ts or time.time()
        out = {"consolidated": [], "topics_merged": self.topics.merge(), "beliefs_merged": self.memory.merge_duplicates(),
               "beliefs_faded": self.memory.decay(ts)}
        for L in (self.prefs, self.habits, self.taste):
            if L.steps:
                out["consolidated"].append(L.consolidate())
        self.last_sleep = self.n_user
        self.memory.log(ts, "sleep", out)
        return out

    def forget(self, phrase: str, ts: float | None = None, trace: Trace | None = None) -> dict:
        """Erase memories and beliefs about `phrase`, then rebuild every network from what remains (exact unlearning:
        nothing learned from the erased data survives in the weights)."""
        ts = ts or time.time()
        removed = self.memory.forget(phrase)
        self.drop_nodes(removed["facts"])
        self._retrain_from_memory()
        a = {"action": "forget", "obj": norm_phrase(phrase), "facts": removed["facts"], "episodes": len(removed["episodes"])}
        self.memory.log(ts, "forget", a)
        if trace:
            trace.add("forget", f"erased {len(removed['facts'])} belief(s) and {len(removed['episodes'])} episode(s); retrained all networks without them", **a)
        return a

    def _retrain_from_memory(self) -> None:
        self._fresh_learners()
        self.prev_topic, self.prev_intent, self.recent = -1, -1, np.zeros(self.enc.dim, np.float32)
        active = {(f["kind"], f["norm"]) for f in self.memory.facts(status=("active", "contested", "superseded"))}
        for ep in self.memory.episodes("user"):
            emb = self.enc.encode(ep["text"])
            topic, _, _ = self.topics.assign(emb, ep["text"])
            self.topics.note_time(topic, ep["ts"])
            obs = self.extractor(ep["text"])
            intent = intent_of(obs)
            for f in obs.facts:
                if f.kind in TASTE and (f.kind, norm_phrase(f.obj)) in active:
                    self.prefs.learn(self.enc.encode(f.obj), POLAR[f.kind] > 0, key=norm_phrase(f.obj), weight=f.confidence)
            self.habits.learn(HabitLearner.context(ep["ts"], self.prev_intent, self.topics.centroid(self.prev_topic), self.recent), intent)
            if self.style:
                self.style.observe(ep["text"], steps=1)
            self.recent = (0.7 * self.recent + 0.3 * emb).astype(np.float32)
            self.prev_topic, self.prev_intent = topic, intent
        for ep in self.memory.episodes(None):  # the guess game and imported facts teach tastes only
            if ep["role"] in ("game", "import"):
                for f in self.extractor(ep["text"]).facts:
                    if f.kind in TASTE and (f.kind, norm_phrase(f.obj)) in active:
                        self.prefs.learn(self.enc.encode(f.obj), POLAR[f.kind] > 0, key=norm_phrase(f.obj), weight=0.7)
        for r in self.memory.db.execute("SELECT id, payload, feedback FROM replies WHERE feedback IS NOT NULL").fetchall():
            self.taste.learn(np.array(json.loads(r["payload"])["features"], np.float32), r["feedback"] > 0, key=r["id"])

    # ------------------------------------------------------------------ introspection
    def total_params(self) -> int:
        return self.prefs.n_params() + self.habits.n_params() + self.taste.n_params() + (self.style.n_params() if self.style else 0)

    def predict_likes(self, items: list[str]) -> list[dict]:
        p = self.prefs.score(self.enc.encode_many(items))
        return [{"item": i, "p_like": round(float(s), 3)} for i, s in zip(items, p)]

    def snapshot(self, curve_points: int = 120) -> dict:
        def thin(c):
            if len(c) <= curve_points:
                return c
            step = len(c) / curve_points
            return [c[int(i * step)] for i in range(curve_points)]

        def smooth(curve, key, w=15):
            vals = [c[key] for c in curve if c.get(key) is not None]
            out, acc = [], []
            for c in curve:
                if c.get(key) is None:
                    continue
                acc.append(c[key])
                acc = acc[-w:]
                out.append({**c, key: round(sum(acc) / len(acc), 4)})
            return thin(out) if vals else []

        facts = self.memory.facts()
        groups: dict[str, list] = {}
        for f in facts:
            groups.setdefault(f["kind"], []).append({"id": f["id"], "obj": f["obj"], "detail": f["detail"], "confidence": round(f["confidence"], 3),
                                                     "mentions": f["mentions"], "status": f["status"]})
        revised = [dict(r) for r in self.memory.db.execute(
            "SELECT obj, kind, status, history FROM facts WHERE status IN ('superseded','retracted') ORDER BY id DESC LIMIT 12")]
        for r in revised:
            r["history"] = json.loads(r["history"])[-2:]
        learners = []
        for L in (self.prefs, self.habits, self.taste):
            learners.append({**L.stats(), "net": L.net.describe(), "curve": smooth(L.curve, "loss"),
                             "growth": [e for e in L.events if e["event"] in ("spawn", "widen", "new_class", "drift")][-12:]})
        style = None
        if self.style:
            style = {"vocab": self.style.vocab_size, "params": self.style.n_params(), "fingerprint": self.style.fingerprint(),
                     "curve": smooth(self.style.curve, "ppl")}
        hours = np.zeros((7, 24))
        for ep in self.memory.episodes("user"):
            t = time.localtime(ep["ts"])
            hours[t.tm_wday, t.tm_hour] += 1
        return {"counts": self.memory.counts(), "params": self.total_params(), "profile": groups, "revisions": revised,
                "learners": learners, "style": style, "topics": sorted(self.topics.live(), key=lambda t: -t["count"])[:16],
                "ranker": {"weights": dict(zip(["similarity", "keywords", "recency", "importance", "reuse", "has_fact", "same_topic"],
                                               [round(float(w), 3) for w in self.memory.ranker.w])), "updates": self.memory.ranker.updates},
                "activity": hours.tolist(), "events": self.memory.recent_events(40), "llm": {"on": self.llm_on, **(self.claude.usage if self.claude else {})},
                "taste": self.taste_hint(), "messages": self.n_user}

    # ------------------------------------------------------------------ persistence
    def save(self) -> None:
        if not self.dir:
            return
        st = {"prefs": self.prefs.state(), "habits": self.habits.state(), "taste": self.taste.state(), "topics": self.topics.state(),
              "style": self.style.state() if self.style else None, "ranker": self.memory.ranker.state(), "prev_topic": self.prev_topic,
              "prev_intent": self.prev_intent,
              "recent": self.recent, "n_user": self.n_user, "last_sleep": self.last_sleep}
        tmp = self.dir / "learners.pt.tmp"
        torch.save(st, tmp)
        tmp.replace(self.dir / "learners.pt")

    def load(self) -> None:
        st = torch.load(self.dir / "learners.pt", map_location="cpu", weights_only=False)
        self.prefs.load(st["prefs"])
        self.habits.load(st["habits"])
        self.taste.load(st["taste"])
        self.topics.load(st["topics"])
        if self.style and st.get("style"):
            self.style.load(st["style"])
        self.memory.ranker.load(st["ranker"])
        self.prev_topic, self.recent = st["prev_topic"], np.asarray(st["recent"], np.float32)
        self.prev_intent = st.get("prev_intent", -1)
        self.n_user, self.last_sleep = st["n_user"], st["last_sleep"]

    def reset(self) -> None:
        if self.dir:
            self.memory.db.close()
            for p in self.dir.iterdir():
                p.unlink()
        self.__init__(self.dir, self.cfg, self.seed, self.enc)


def _demo() -> None:  # python -m mnemo.mind
    m = Mnemo()
    for t in ["I love trail running and camping", "ugh my boss scheduled more meetings again", "my dog's name is Biscuit",
              "actually I don't like camping anymore", "what's my dog's name?"]:
        r = m.chat(t)
        print(">", t, "\n ", r["reply"])
        for s in r["trace"]:
            print("   ", s["stage"], "|", s["summary"])
    print(json.dumps({k: v for k, v in m.snapshot().items() if k in ("counts", "params", "taste")}, indent=1))


if __name__ == "__main__":
    _demo()
