"""The whole mind: learning loop, self-correction, forgetting, persistence."""
import numpy as np
from conftest import T0, talk

from mnemo.llm import Claude
from mnemo.mind import MindConfig, Mnemo
from mnemo.responder import self_check

STAGES = ["perceive", "remember", "revise", "learn", "recall", "anticipate", "verify", "choose"]


def test_chat_runs_the_whole_pipeline(mind):
    out = mind.chat("i love hockey and my dog's name is Mochi", ts=T0)
    stages = [s["stage"] for s in out["trace"]]
    assert all(s in stages for s in STAGES)
    assert out["reply"] and out["reply_id"]
    kinds = {(f["kind"], f["norm"]) for f in mind.memory.facts()}
    assert ("like", "hockey") in kinds and ("person", "mochi") in kinds
    assert not any("mochi" in n for k, n in kinds if k == "like")


def test_explicit_change_relabels_what_the_network_learned(mind):
    talk(mind, ["i love sushi", "sushi is the best", "i'm really into sushi"])
    assert mind.prefs.episodic["sushi"][1] == 1
    out = mind.chat("actually i don't like sushi anymore", ts=T0 + 9000)
    revise = next(s for s in out["trace"] if s["stage"] == "revise")
    assert "supersede" in revise["summary"]
    assert mind.prefs.episodic["sushi"][1] == 0
    assert all(it["y"] == 0 for it in mind.prefs.replay.items if it["key"] == "sushi")


def test_user_correction_scores_the_last_reply(mind):
    talk(mind, ["i love jazz"])
    out = mind.chat("no, that's wrong", ts=T0 + 5000)
    assert mind.memory.counts()["rated"] >= 1
    assert out["reply"]


def test_forget_is_exact_unlearning(mind):
    talk(mind, ["i love hockey", "hockey is my favorite", "my dog's name is Mochi"])
    mind.forget("hockey", ts=T0 + 9000)
    assert "hockey" not in mind.prefs.episodic
    assert all(it["key"] != "hockey" for it in mind.prefs.replay.items)
    assert all("hockey" not in e["text"] for e in mind.memory.episodes("user"))
    assert "hockey" not in mind.style.stoi or mind.style.counts.get("hockey", 0) == 0
    assert ("person", "mochi") in {(f["kind"], f["norm"]) for f in mind.memory.facts()}


def test_forget_request_in_chat_does_not_crash(mind):
    talk(mind, ["i love hockey and my dog Mochi", "actually i hate hockey now"])
    out = mind.chat("forget about hockey", ts=T0 + 9000)
    assert "erased" in out["reply"].lower()


def test_state_survives_a_restart(tmp_path, enc):
    d = tmp_path / "m"
    a = Mnemo(d, MindConfig(use_llm=False), seed=0, encoder=enc)
    talk(a, ["i love hiking", "i can't stand traffic", "my sister Ava lives in Denver", "i really enjoy jazz"])
    a.save()
    b = Mnemo(d, MindConfig(use_llm=False), seed=0, encoder=enc)
    assert b.memory.counts() == a.memory.counts()
    assert b.total_params() == a.total_params()
    items = ["climbing", "opera", "rush hour"]
    assert np.allclose([r["p_like"] for r in a.predict_likes(items)], [r["p_like"] for r in b.predict_likes(items)], atol=2e-3)


def test_feedback_trains_the_reply_taste_model(mind):
    out = mind.chat("i love tacos", ts=T0)
    r = mind.feedback(out["reply_id"], 1, ts=T0 + 10)
    assert r["ok"] and 0.0 <= r["predicted"] <= 1.0
    assert mind.taste.steps == 1


def test_self_check_blocks_a_reply_that_contradicts_a_belief():
    facts = [{"kind": "dislike", "norm": "sushi", "status": "active"}]
    assert self_check("Since you love sushi, try the new place.", facts)
    assert self_check("Want to skip sushi tonight?", facts) is None


def test_claude_is_off_without_a_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    c = Claude()
    assert not c.enabled
    assert c.json("system", "user") is None


def test_sleep_consolidates(mind):
    talk(mind, [f"i love thing{i}" for i in range(6)])
    out = mind.sleep(ts=T0 + 99999)
    assert out["consolidated"] and mind.prefs.ewc_anchor
