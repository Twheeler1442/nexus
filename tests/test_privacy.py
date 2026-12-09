"""Acceptance: what goes to a model is decided by enforced policy and can be proven from the request that left."""

import asyncio

from nexus.orchestrator import Options


def ask(nx, text, **kw):
    async def go():
        r = await nx.orchestrator.submit(text, Options(**kw))
        return await nx.orchestrator.wait(r["task_id"], 30)

    return asyncio.run(go())


def test_local_only_attribute_never_reaches_a_remote_provider(make, wire):
    nx = make(fixture=False, keys=["openai"])
    secret = nx.profile.add_attribute("work", "employer project", "Project Bluebird", local_only=True)
    shared = nx.profile.add_attribute("work", "role", "senior data scientist")
    t = ask(nx, "What do you know about my work and Project Bluebird?", mode="manual", provider_id="openai", model_id="gpt-5.5")
    assert t["status"] == "completed"
    body = wire.bodies("api.openai.com")[-1]
    assert "senior data scientist" in body
    assert "Bluebird" not in body.replace("Project Bluebird?", "")  # only the user's own question mentions it
    used = {(u["item_id"], u["transmitted"], u["reason"]) for u in nx.context.used_for(t["task_id"])}
    assert (secret["attribute_id"], 0, "excluded_local_only") in used
    assert (shared["attribute_id"], 1, "sent") in used


def test_local_only_attribute_is_available_to_a_local_provider(make):
    nx = make()
    secret = nx.profile.add_attribute("work", "employer project", "Project Bluebird", local_only=True)
    t = ask(nx, "Remind me about Project Bluebird", mode="manual", provider_id="fixture", model_id="fixture-echo")
    used = {(u["item_id"], u["transmitted"]) for u in nx.context.used_for(t["task_id"])}
    assert (secret["attribute_id"], 1) in used


def test_sensitive_needs_an_explicit_allow_for_that_provider(make, wire):
    nx = make(fixture=False, keys=["openai"])
    nx.db.set_setting("capture.sensitive", True)
    a = nx.profile.add_attribute("health", "condition", "seasonal allergies", local_only=False)
    assert a["sensitivity"] == "sensitive"
    ask(nx, "Any tips for my seasonal allergies this spring?", mode="manual", provider_id="openai", model_id="gpt-5.5")
    assert "seasonal allergies\"" not in wire.bodies("api.openai.com")[-1].split("<context>")[-1]
    nx.profile.add_permission("openai", "allow", category_id="health")
    t = ask(nx, "Any tips for my seasonal allergies this spring?", mode="manual", provider_id="openai", model_id="gpt-5.5")
    assert "condition: seasonal allergies" in wire.bodies("api.openai.com")[-1]
    assert any(u["item_id"] == a["attribute_id"] and u["transmitted"] for u in nx.context.used_for(t["task_id"]))


def test_memory_off_and_per_message_exclusion(make, wire):
    nx = make(fixture=False, keys=["openai"])
    a = nx.profile.add_attribute("interests", "likes", "trail running")
    ask(nx, "plan my weekend around trail running", mode="manual", provider_id="openai", model_id="gpt-5.5", memory=False)
    assert "likes: trail running" not in wire.bodies("api.openai.com")[-1]
    ask(nx, "plan my weekend around trail running", mode="manual", provider_id="openai", model_id="gpt-5.5", exclude_ids=[a["attribute_id"]])
    assert "likes: trail running" not in wire.bodies("api.openai.com")[-1]
    ask(nx, "plan my weekend around trail running", mode="manual", provider_id="openai", model_id="gpt-5.5")
    assert "likes: trail running" in wire.bodies("api.openai.com")[-1]


def test_proposed_facts_are_never_sent_as_facts(make, wire):
    nx = make(fixture=False, keys=["openai"])
    nx.profile.capture("I love kayaking")
    ask(nx, "ideas for kayaking trips", mode="manual", provider_id="openai", model_id="gpt-5.5")
    assert "likes: kayaking" not in wire.bodies("api.openai.com")[-1]


def test_private_session_stores_nothing(make):
    nx = make()
    t = ask(nx, "I love private things", mode="auto", private=True)
    assert t["status"] == "completed" and t["conversation_id"] is None
    assert nx.db.val("SELECT COUNT(*) FROM messages") == 0
    assert nx.profile.review_queue()["total"] == 0


def test_events_carry_no_content(make):
    nx = make()
    ask(nx, "my secret phrase is aubergine-42", mode="auto")
    assert "aubergine" not in str(nx.db.q("SELECT meta FROM events"))
