"""Beliefs that revise themselves, retrieval, and forgetting."""
import numpy as np

from mnemo.memory import Memory

T = 1767225600.0


def mem():
    return Memory(":memory:", dim=8)


def test_new_reinforce_supersede():
    m = mem()
    assert m.revise("like", "sushi", 1, 0.7, T, 1)["action"] == "new"
    r = m.revise("like", "sushi", 1, 0.7, T + 1, 2)
    assert r["action"] == "reinforce"
    r = m.revise("dislike", "sushi", -1, 0.7, T + 2, 3, explicit_change=True)
    assert r["action"] == "supersede"
    active = {(f["kind"], f["norm"]) for f in m.facts(status=("active",))}
    assert active == {("dislike", "sushi")}


def test_weak_contradiction_is_contested_not_overwritten():
    m = mem()
    m.revise("like", "jazz", 1, 0.9, T, 1)
    m.revise("like", "jazz", 1, 0.9, T + 1, 2)
    r = m.revise("dislike", "jazz", -1, 0.5, T + 2, 3)
    assert r["action"] == "contest"
    assert {f["status"] for f in m.facts() if f["norm"] == "jazz"} == {"contested"}


def test_retract_and_attribute_update():
    m = mem()
    m.revise("like", "opera", 1, 0.7, T, 1)
    assert m.revise("retract", "opera", 0, 1, T + 1, 2)["n"] == 1
    assert not m.facts(status=("active",))
    m.revise("attribute", "denver", 0, 0.8, T, 3, detail="lives in")
    assert m.revise("attribute", "boston", 0, 0.8, T + 5, 4, detail="lives in")["action"] == "update"
    assert [f["norm"] for f in m.facts(status=("active",))] == ["boston"]


def test_penalize_lowers_confidence():
    m = mem()
    fid = m.revise("like", "golf", 1, 0.8, T, 1)["id"]
    before = m.fact_for("golf")["confidence"]
    m.penalize([fid], T + 1, "user corrected a reply")
    assert m.fact_for("golf")["confidence"] < before


def test_retrieval_finds_the_relevant_episode():
    m = mem()
    rng = np.random.default_rng(0)
    target = None
    for i, text in enumerate(["my dog is called Mochi", "traffic was awful", "went climbing", "pizza night"]):
        e = rng.normal(size=8).astype(np.float32)
        eid = m.add_episode("user", text, e / np.linalg.norm(e), T + i * 100)
        if i == 0:
            target, q = eid, e / np.linalg.norm(e)
    m.add_episode("user", "what's my dog called?", q, T + 900)
    got = [r["id"] for r in m.retrieve(q, "what's my dog called?", T + 1000, k=2)]
    assert target in got


def test_forget_erases_facts_and_episodes():
    m = mem()
    e = np.ones(8, np.float32) / np.sqrt(8)
    eid = m.add_episode("user", "i love sushi", e, T)
    m.revise("like", "sushi", 1, 0.7, T, eid)
    out = m.forget("sushi")
    assert out["facts"] == ["sushi"] and out["episodes"] == [eid]
    assert not m.facts(status=("active", "contested", "superseded"))
    assert m.episodes("user") == []
