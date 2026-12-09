"""Does MNEMO actually learn a person? Scored against simulated users whose truth is known.

    python -m eval.run_eval                 # 12 personas x 60 days, full system + ablations, ~20 min on 2 CPU cores
    python -m eval.run_eval --personas 3 --days 30 --configs full   # quick look

Metrics (each against a baseline, each over personas with a 95% bootstrap interval):
  preference generalization  AUC on items the persona never mentioned, vs kNN and logistic regression on the same
                             embeddings, measured every 30 messages; and AUC of the prediction made at the moment each
                             item is first mentioned, split into the opening areas of life and the areas opened later
  belief accuracy            share of mentioned items whose active belief matches the truth (after opinion flips)
  pain points                recall of the persona's three stressors among active pain beliefs
  habits                     next-intent accuracy (vent, joy, dislike, share, ask, chat) vs majority, hour-of-day
                             and last-intent (Markov) predictors
  reply taste                pairwise accuracy of the personal reward model on a fixed pool of replies vs chance
  writing style              top-5 next-word accuracy on fresh messages: personal StyleLM vs a population model
                             trained on other personas vs personal unigram frequencies
  self-correction            P(like) for flipped items 10 messages after the flip, with and without replay relabelling
  memory recall              whether the episode holding a fact is in the top 3 retrieved, by ranking mode
  growth                     parameters over time, and what removing growth, replay+EWC or relabelling costs
Seeds: 0-15 were used while building and tuning. 1000-1011 were the first held-out run; it exposed two recall bugs
(docs/DECISIONS.md, entries 13-14) and is kept as reports_v1/. The reported results use fresh seeds 2000-2011, run once.
Writes reports/eval.json and reports/runs.json.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
import multiprocessing
import os
import random
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import torch
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mnemo.growth import GrowthConfig, LearnerConfig  # noqa: E402
from mnemo.learners import reply_features  # noqa: E402
from mnemo.mind import MindConfig, Mnemo  # noqa: E402
from mnemo.sim import Persona, conversation, rate, reply_pool  # noqa: E402
from mnemo.stylelm import BOS, UNK, StyleLM  # noqa: E402
from mnemo.text import Encoder, style_vector, tokens  # noqa: E402

ENC = Encoder()
# stages=False: every skill is on from the first message, so the learners themselves are what gets measured
CONFIGS = {
    "full": MindConfig(use_llm=False, stages=False),
    "no_growth": MindConfig(use_llm=False, stages=False, learner=LearnerConfig(growth=GrowthConfig(enabled=False))),
    "no_replay_no_ewc": MindConfig(use_llm=False, stages=False, learner=LearnerConfig(replay=False, ewc=False)),
    "no_relabel": MindConfig(use_llm=False, stages=False, relabel_on_correction=False),
    "fixed_ranker": MindConfig(use_llm=False, stages=False, ranker_learns=False),
}


def auc(y, p) -> float | None:
    y = np.asarray(y)
    return float(roc_auc_score(y, p)) if len(set(y.tolist())) == 2 else None


def knn_scores(train_X, train_y, X, k=5) -> np.ndarray:
    S = X @ train_X.T
    out = []
    for row in S:
        idx = np.argsort(-row)[:k]
        w = np.maximum(row[idx], 0) + 1e-3
        out.append(float((w * train_y[idx]).sum() / w.sum()))
    return np.array(out)


def taste_pairwise(m: Mnemo, p: Persona) -> float:
    pool = reply_pool()
    z = np.zeros(ENC.dim, np.float32)
    feats = np.stack([reply_features(ENC.encode(t), style_vector(t), z, False, t.rstrip().endswith("?")) for t in pool])
    s = m.taste.rank(feats)
    util = []
    for t in pool:
        words = len(t.split())
        u = p.taste["short"] * (1 if words <= 12 else -1) + 0.7 * p.taste["question"] * (1 if t.rstrip().endswith("?") else -1)
        u += 0.5 * p.taste["emoji"] * (1 if any(e in t for e in "🙂🔥👍😅") else -1)
        util.append(u)
    good = tot = 0
    for i in range(len(pool)):
        for j in range(i + 1, len(pool)):
            if abs(util[i] - util[j]) > 0.25:
                tot += 1
                good += (s[i] > s[j]) == (util[i] > util[j])
    return good / tot if tot else float("nan")


def next_word_top5(lm, texts: list[str], k: int = 5) -> float:
    hit = n = 0
    for t in texts:
        ids = [BOS] + [lm.stoi.get(w, UNK) for w in tokens(t)]
        for i in range(1, len(ids)):
            target = tokens(t)[i - 1]
            if target not in lm.stoi:
                n += 1  # unknown target counts as a miss for every model
                continue
            n += 1
            hit += lm.stoi[target] in lm.next_word_topk(ids[:i], k)
    return hit / max(n, 1)


def unigram_top5(counts: Counter, texts: list[str]) -> float:
    top = [w for w, _ in counts.most_common(5)]
    hit = n = 0
    for t in texts:
        for w in tokens(t):
            n += 1
            hit += w in top
    return hit / max(n, 1)


def fresh_messages(p: Persona, n: int = 40) -> list[str]:
    q = copy.deepcopy(p)
    q.rng = random.Random(p.seed + 999)
    return [t for _, t, meta in conversation(q, days=12) if meta["kind"] in ("item", "pain", "filler")][:n]


def run(seed: int, cfg_name: str, days: int, population_lm: StyleLM | None = None) -> dict:
    p = Persona(seed)
    m = Mnemo(cfg=CONFIGS[cfg_name], seed=seed, encoder=ENC)
    rng = random.Random(seed + 7)
    held = [i for i in p.held_out]
    held_X = ENC.encode_many(held)
    seen_items: dict[str, int] = {}
    flips_at, flip_track = None, defaultdict(list)
    habit_hits, base = [], {"majority": [], "hour": [], "markov": []}
    topic_counts, hour_counts, trans = Counter(), defaultdict(Counter), defaultdict(Counter)
    prev_topic = -1
    checkpoints, probes, ppl = [], [], []
    fact_eps = {}
    flip_before = {}
    first_mentions = []  # how it predicts a thing you have never mentioned, at the moment you first mention it
    opening = set(p.chapters[0]) | {"food"}
    n = 0
    for ts, text, meta in conversation(p, days=days):
        if meta["kind"] == "item" and meta["item"] not in seen_items and n > 0:
            sc = float(m.prefs.score(ENC.encode(meta["item"])[None])[0])
            first_mentions.append({"later": meta["category"] not in opening, "truth": int(meta["liked"]), "score": sc, "message": n})
        probe_row = None
        if meta["kind"] == "probe":  # score retrieval before the message is seen, so it cannot learn from this very probe
            q = ENC.encode(text)
            probe_row = {"slot": meta["slot"]}
            target = fact_eps.get(meta["slot"])
            for mode in ("learned", "cosine", "keywords", "recency"):
                probe_row[mode] = target in [r["id"] for r in m.memory.retrieve(q, text, ts, k=3, mode=mode, exclude_last=0)]
        if flips_at is None and meta["kind"] == "flip":
            flip_before = {x: float(m.prefs.score(ENC.encode(x)[None])[0]) for x in p.flips}
        out = m.chat(text, ts=ts)
        steps = {s["stage"]: s for s in out["trace"]}
        topic = steps["learn"]["habit"]["actual"]  # the intent class the habit model had to predict
        hour = int((ts % 86400) / 3600)
        # habit: model vs baselines, all predicting this message's topic before seeing it
        habit_hits.append(steps["learn"]["habit"]["hit"])
        base["majority"].append(int(bool(topic_counts) and topic_counts.most_common(1)[0][0] == topic))
        base["hour"].append(int(bool(hour_counts[hour]) and hour_counts[hour].most_common(1)[0][0] == topic))
        base["markov"].append(int(bool(trans[prev_topic]) and trans[prev_topic].most_common(1)[0][0] == topic))
        topic_counts[topic] += 1
        hour_counts[hour][topic] += 1
        trans[prev_topic][topic] += 1
        prev_topic = topic
        if steps["learn"]["style"]["perplexity"]:
            ppl.append(steps["learn"]["style"]["perplexity"])
        if meta["kind"] == "fact":
            fact_eps[meta["slot"]] = steps["remember"]["episode"]
        if meta["kind"] in ("item", "flip"):
            seen_items[meta["item"]] = meta["liked"]
        if meta["kind"] == "flip":
            flips_at = n
        if meta["kind"] == "probe":
            value = {"dog": p.dog, "sister": p.sister, "lives in": p.home}[meta["slot"]].lower()
            probe_row["answered"] = value in out["reply"].lower()
            probes.append(probe_row)
            m.feedback(out["reply_id"], 1 if probe_row["answered"] else -1, ts=ts)
        elif rng.random() < 0.4:
            m.feedback(out["reply_id"], rate(p, out["reply"], rng), ts=ts)
        if flips_at is not None and n - flips_at <= 25:
            for x in p.flips:
                flip_track[x].append(float(m.prefs.score(ENC.encode(x)[None])[0]))
        n += 1
        if n % 30 == 0:
            X = ENC.encode_many(list(seen_items))
            y = np.array(list(seen_items.values()))
            truth = [p.truth(i, False) for i in held]
            cp = {"messages": n, "params": m.total_params(), "experts": sum(L.net.n_experts for L in (m.prefs, m.habits, m.taste)),
                  "mnemo_auc": auc(truth, m.prefs.score(held_X)), "neural_only_auc": auc(truth, m.prefs.neural(held_X)),
                  "taste_pairwise": taste_pairwise(m, p)}
            if len(set(y.tolist())) == 2:
                cp["knn_auc"] = auc(truth, knn_scores(X, y, held_X))
                cp["logreg_auc"] = auc(truth, LogisticRegression(C=1.0, max_iter=500).fit(X, y).predict_proba(held_X)[:, 1])
            checkpoints.append(cp)
    # beliefs vs truth (after flips)
    flipped = flips_at is not None
    facts = m.memory.facts(status=("active",))
    belief = {}
    for f in facts:
        if f["kind"] in ("like", "hobby", "dislike"):
            belief[f["norm"]] = int(f["kind"] in ("like", "hobby"))
    mentioned = [i for i in seen_items]
    correct = [belief.get(i) == p.truth(i, flipped) for i in mentioned]
    pains = {f["norm"] for f in facts if f["kind"] == "pain"}
    pain_recall = np.mean([any(x.replace("my ", "") in q for q in pains) for x in p.pains])
    fresh = fresh_messages(p)
    style = {"personal_top5": next_word_top5(m.style, fresh), "unigram_top5": unigram_top5(m.style.counts, fresh)}
    if population_lm is not None:
        style["population_top5"] = next_word_top5(population_lm, fresh)
    after = {x: v[min(10, len(v) - 1)] for x, v in flip_track.items() if v}
    return {"seed": seed, "config": cfg_name, "messages": n, "checkpoints": checkpoints, "belief_accuracy": float(np.mean(correct)) if correct else None,
            "beliefs_total": len(belief), "pain_recall": float(pain_recall), "habit_acc": float(np.mean(habit_hits)),
            "habit_acc_second_half": float(np.mean(habit_hits[len(habit_hits) // 2:])),
            "habit_baselines": {k: float(np.mean(v)) for k, v in base.items()},
            "habit_baselines_second_half": {k: float(np.mean(v[len(v) // 2:])) for k, v in base.items()},
            "topics": len(m.topics.live()), "style": style, "style_ppl_first_last": [float(np.median(ppl[5:35])), float(np.median(ppl[-30:]))],
            "flip_p_like_after_10": after, "flip_p_like_before": flip_before, "flip_curves": dict(flip_track), "probes": probes, "final_params": m.total_params(),
            "final_experts": {L.name: L.net.n_experts for L in (m.prefs, m.habits, m.taste)},
            "growth_events": sum(1 for L in (m.prefs, m.habits, m.taste) for e in L.events if e["event"] in ("spawn", "widen")),
            "taste_final": checkpoints[-1]["taste_pairwise"] if checkpoints else None, "first_mentions": first_mentions}


def population_model(seeds: list[int], days: int) -> StyleLM:
    lm = StyleLM(ENC, seed=99)
    for s in seeds:
        for _, text, _meta in conversation(Persona(s), days=days):
            lm.observe(text, steps=1)
    return lm


def ci(vals) -> dict:
    v = np.array([x for x in vals if x is not None and not (isinstance(x, float) and math.isnan(x))], float)
    if len(v) == 0:
        return {"mean": None}
    rng = np.random.default_rng(0)
    boots = [rng.choice(v, len(v)).mean() for _ in range(2000)]
    return {"mean": round(float(v.mean()), 4), "lo": round(float(np.percentile(boots, 2.5)), 4), "hi": round(float(np.percentile(boots, 97.5)), 4), "n": len(v)}


def pooled_auc(runs: list[dict], keep) -> dict:
    """AUC over first mentions pooled across personas, with a bootstrap that resamples whole personas."""
    per = [[f for f in r["first_mentions"] if keep(f)] for r in runs]
    def one(groups):
        rows = [f for g in groups for f in g]
        return auc([f["truth"] for f in rows], [f["score"] for f in rows]) if len({f["truth"] for f in rows}) == 2 else None
    est = one(per)
    rng = np.random.default_rng(0)
    boots = [b for b in (one([per[i] for i in rng.integers(0, len(per), len(per))]) for _ in range(1000)) if b is not None]
    n = sum(len(g) for g in per)
    if est is None or not boots:
        return {"mean": None, "n": n}
    return {"mean": round(est, 4), "lo": round(float(np.percentile(boots, 2.5)), 4), "hi": round(float(np.percentile(boots, 97.5)), 4), "n": n}


def summarize(runs: list[dict]) -> dict:
    by = defaultdict(list)
    for r in runs:
        by[r["config"]].append(r)
    out = {}
    for name, rs in by.items():
        last = [r["checkpoints"][-1] for r in rs if r["checkpoints"]]
        with_probes = [r for r in rs if r["probes"]]
        flips = [v for r in rs for v in r["flip_p_like_after_10"].values()]
        out[name] = {
            "personas": len(rs), "messages_per_persona": int(np.mean([r["messages"] for r in rs])),
            "preference_auc_unmentioned": ci([c.get("mnemo_auc") for c in last]),
            "neural_only_auc_unmentioned": ci([c.get("neural_only_auc") for c in last]),
            "knn_auc_unmentioned": ci([c.get("knn_auc") for c in last]),
            "logreg_auc_unmentioned": ci([c.get("logreg_auc") for c in last]),
            "belief_accuracy": ci([r["belief_accuracy"] for r in rs]),
            "pain_recall": ci([r["pain_recall"] for r in rs]),
            "habit_accuracy_second_half": ci([r["habit_acc_second_half"] for r in rs]),
            **{f"habit_{k}_second_half": ci([r["habit_baselines_second_half"][k] for r in rs]) for k in ("majority", "hour", "markov")},
            "taste_pairwise_final": ci([r["taste_final"] for r in rs]),
            "style_personal_top5": ci([r["style"]["personal_top5"] for r in rs]),
            "style_population_top5": ci([r["style"].get("population_top5") for r in rs]),
            "style_unigram_top5": ci([r["style"]["unigram_top5"] for r in rs]),
            "style_ppl_first_30": ci([r["style_ppl_first_last"][0] for r in rs]), "style_ppl_last_30": ci([r["style_ppl_first_last"][1] for r in rs]),
            "flip_p_like_before": ci([v for r in rs for v in r["flip_p_like_before"].values()]),
            "flip_p_like_10_after": ci(flips),
            "probe_answer_rate": ci([np.mean([p["answered"] for p in r["probes"]]) for r in with_probes]),
            **{f"recall_top3_{mode}": ci([np.mean([p[mode] for p in r["probes"]]) for r in with_probes]) for mode in ("learned", "cosine", "keywords", "recency")},
            "probes_total": sum(len(r["probes"]) for r in rs),
            "first_mention_auc_opening": pooled_auc(rs, lambda f: not f["later"]),
            "first_mention_auc_new_areas": pooled_auc(rs, lambda f: f["later"]),
            "final_params": ci([r["final_params"] for r in rs]), "growth_events": ci([r["growth_events"] for r in rs]),
            "topics": ci([r["topics"] for r in rs]),
        }
    return out


_POP = None


def _job(args) -> dict:
    seed, cfg, days = args
    torch.set_num_threads(1)
    t = time.time()
    r = run(seed, cfg, days, _POP if cfg == "full" else None)
    r["seconds"] = round(time.time() - t, 1)
    print(f"{cfg:16s} persona {seed}: {r['messages']} msgs, auc {r['checkpoints'][-1].get('mnemo_auc')}, knn {r['checkpoints'][-1].get('knn_auc')}, "
          f"beliefs {r['belief_accuracy']:.2f}, habit {r['habit_acc_second_half']:.2f} vs markov {r['habit_baselines_second_half']['markov']:.2f}, "
          f"taste {r['taste_final']:.2f}, params {r['final_params']:,} ({r['seconds']:.0f}s)", flush=True)
    return r


def main(a) -> None:
    global _POP
    t0 = time.time()
    seeds = [a.seed_base + i for i in range(a.personas)]
    _POP = population_model([100 + s for s in range(4)], a.days)  # other people, never the test personas
    jobs = [(s, cfg, a.days) for cfg in a.configs.split(",") for s in seeds]
    if a.workers > 1:
        with multiprocessing.get_context("fork").Pool(a.workers) as pool:
            runs = pool.map(_job, jobs, chunksize=1)
    else:
        runs = [_job(j) for j in jobs]
    summary = summarize(runs)
    out = ROOT / a.out
    out.mkdir(exist_ok=True)
    (out / "eval.json").write_text(json.dumps({"settings": vars(a), "seeds": seeds, "summary": summary, "seconds": round(time.time() - t0)}, indent=1))
    keep = ("seed", "config", "checkpoints", "flip_p_like_after_10", "flip_p_like_before", "flip_curves", "first_mentions", "final_experts",
            "growth_events", "final_params")
    (out / "runs.json").write_text(json.dumps([{k: r[k] for k in keep} for r in runs]))
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--personas", type=int, default=12)
    ap.add_argument("--days", type=int, default=60)
    ap.add_argument("--configs", default=",".join(CONFIGS))
    ap.add_argument("--seed-base", type=int, default=2000, help="test personas start here; 0-15 were used while building, 1000+ once")
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2)))
    ap.add_argument("--out", default="reports")
    main(ap.parse_args())
