"""Saving what you ask NEXUS to save, and learning about you from a chatbot you connect."""

import asyncio

from nexus import capture
from nexus.orchestrator import Options

PASTE = """add all of this info into memory # profile from my other assistant
- **Cognitive style:** Systems thinker, works backward from objectives, strong independent learner.
- **Strengths:** Strategic reasoning, mechanical visualization, skepticism, adaptability.
- **Likely stressors:** Prolonged unresolved stress, micromanagement, repeated misunderstandings.
- **Likely thrives in:** Autonomous, challenging work with clear objectives.
"""


def run(coro):
    return asyncio.run(coro)


def test_the_save_request_itself_is_recognised_and_removed():
    assert capture.SAVE.search("add all of this info into memory") and capture.SAVE.search("Please save this to my profile")
    assert capture.SAVE.search("store that in your database") and capture.SAVE.search("what is in my memory budget?") is None
    assert not capture.SAVE.search("How do I add memory to my laptop?")
    body = capture.directive_removed(PASTE)
    assert body.startswith("profile from my other assistant") and "add all of this" not in body
    parts = capture.items(body)
    assert len(parts) == 5 and parts[1].startswith("Cognitive style: Systems thinker")
    f = capture.facts(parts)
    assert ("constraints", "likely stressors") == f[2][:2] and f[0][1] == "cognitive style"


def test_add_this_to_memory_writes_to_the_database_and_tells_the_model(make, wire):
    nx = make(fixture=True)

    async def go():
        r = await nx.orchestrator.submit(PASTE, Options(mode="auto"))
        return await nx.orchestrator.wait(r["task_id"], 30)

    t = run(go())
    assert t["status"] == "completed"
    mems = nx.db.q("SELECT content FROM memories ORDER BY created_at")
    assert len(mems) == 5 and any("Systems thinker" in m["content"] for m in mems)
    proposed = nx.db.q("SELECT attribute_key, status, origin FROM profile_attributes WHERE status = 'proposed'")
    assert {p["attribute_key"] for p in proposed} >= {"cognitive style", "strengths", "likely stressors"} and all(p["origin"] == "user_stated" for p in proposed)
    answer = nx.db.one("SELECT content FROM messages WHERE role = 'assistant' ORDER BY created_at DESC LIMIT 1")["content"]
    assert "approved profile or memory" in answer  # the fixture reports the packet it got; the save note rode in it
    assert "memory.store" in [e["type"] for e in nx.db.q("SELECT type FROM events WHERE task_id = ?", (t["task_id"],))]


def test_learn_about_me_asks_a_chat_and_proposes_what_it_says(make):
    nx = make(fixture=False)
    run(nx.registry.test("chatgpt_web"))
    nx.profile.add_attribute("work", "employer project", "Project Bluebird", local_only=True)
    seen = []

    async def go():
        r = await nx.orchestrator.submit(capture.LEARN_PROMPT, Options(mode="learn", provider_id="chatgpt_web", model_id="chatgpt-chat"))
        for _ in range(300):
            for q in nx.relays.list():
                seen.append(q["prompt"])
                nx.relays.answer(q["relay_id"], "work | role | Senior data scientist\ngoals | race | First 50K this summer\nSome prose without a fact.")
            if seen:
                break
            await asyncio.sleep(0.02)
        return await nx.orchestrator.wait(r["task_id"], 30)

    t = run(go())
    assert t["status"] == "completed", t.get("error")
    assert "category | key | value" in seen[0] and "Bluebird" not in seen[0]  # only the question leaves, nothing about you
    got = {(a["attribute_key"], a["origin"]) for a in nx.db.q("SELECT attribute_key, origin FROM profile_attributes WHERE status = 'proposed'")}
    assert {("role", "imported"), ("race", "imported")} <= got
    assert "2 facts from this reply are waiting in Profile, Review" in t["answer"]["content"]
