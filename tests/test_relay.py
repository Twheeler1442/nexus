"""Chatbots without API keys: the relay through your own chat sessions, and connecting OpenRouter without a key."""

import asyncio
import json

import httpx
from fastapi.testclient import TestClient

from nexus.orchestrator import Options
from nexus.server import create_app


def run(coro):
    return asyncio.run(coro)


async def answer_when_asked(nx, reply, want=1, seen=None, skip=False):
    done = 0
    for _ in range(400):
        for r in nx.relays.list():
            if seen is not None:
                seen.append(r)
            (nx.relays.skip if skip else lambda rid: nx.relays.answer(rid, reply))(r["relay_id"])
            done += 1
        if done >= want:
            return
        await asyncio.sleep(0.02)


def test_a_chat_session_answers_through_the_relay_and_keeps_local_only_items_home(make):
    nx = make(fixture=False)
    run(nx.registry.test("chatgpt_web"))
    nx.profile.add_attribute("interests", "hobby", "trail running")
    secret = nx.profile.add_attribute("work", "employer project", "Project Bluebird", local_only=True)
    seen = []

    async def go():
        r = await nx.orchestrator.submit(
            "What should I do this weekend? Think about trail running and Bluebird.", Options(mode="manual", provider_id="chatgpt_web", model_id="chatgpt-chat")
        )
        await answer_when_asked(nx, "Go for a long trail run on Saturday.", seen=seen)
        return await nx.orchestrator.wait(r["task_id"], 30)

    t = run(go())
    assert t["status"] == "completed"
    prompt = seen[0]["prompt"]
    assert "trail running" in prompt and "My message:" in prompt and "Project Bluebird" not in prompt.split("My message:")[0]
    msg = nx.db.one("SELECT content FROM messages WHERE role = 'assistant' ORDER BY created_at DESC LIMIT 1")
    assert "long trail run" in msg["content"]
    call = nx.db.one("SELECT provider_id, cost_usd, cost_source, tokens_source FROM provider_calls ORDER BY started_at DESC LIMIT 1")
    assert call == {"provider_id": "chatgpt_web", "cost_usd": 0, "cost_source": "none", "tokens_source": "estimated"}
    assert nx.db.one("SELECT reason FROM context_usage WHERE item_id = ?", (secret["attribute_id"],))["reason"] == "excluded_local_only"


def test_routing_uses_a_chat_session_only_when_named_or_when_nothing_else_is_connected(make):
    nx = make(fixture=True)
    run(nx.registry.test("gemini_web"))
    assert all(c.provider_id != "gemini_web" for c in nx.router.rank("general"))
    assert nx.router.rank("general", only=["gemini_web"])[0].provider_id == "gemini_web"
    nx.registry.update("fixture", enabled=False)
    assert nx.router.rank("general")[0].provider_id == "gemini_web"


def test_a_council_can_mix_an_api_model_and_your_chat(make):
    nx = make(fixture=True)
    run(nx.registry.test("claude_web"))

    async def go():
        r = await nx.orchestrator.submit("Should I run the 50K in June or September?", Options(mode="council", council=["fixture", "claude_web"]))
        helper = asyncio.ensure_future(answer_when_asked(nx, "September: cooler and more time to build.", want=99))
        t = await nx.orchestrator.wait(r["task_id"], 30)
        helper.cancel()
        return t

    t = run(go())
    assert t["status"] == "completed"
    providers = [r["provider_id"] for r in nx.db.q("SELECT provider_id FROM provider_calls WHERE task_id = ? ORDER BY started_at", (t["task_id"],))]
    assert "claude_web" in providers and "fixture" in providers
    synth = nx.db.one("SELECT provider_id FROM provider_calls WHERE task_id = ? AND purpose = 'council.synthesis'", (t["task_id"],))
    assert synth["provider_id"] == "fixture"  # the model that answers by itself synthesises


def test_skipping_a_chat_ends_that_call_without_retrying(make):
    nx = make(fixture=False)
    run(nx.registry.test("grok_web"))

    async def go():
        r = await nx.orchestrator.submit("Hello", Options(mode="manual", provider_id="grok_web", model_id="grok-chat"))
        await answer_when_asked(nx, "", skip=True)
        return await nx.orchestrator.wait(r["task_id"], 30)

    t = run(go())
    assert t["status"] != "completed"
    assert nx.db.val("SELECT COUNT(*) FROM provider_calls WHERE provider_id = 'grok_web'") == 1
    assert not nx.relays.list()


def test_connect_openrouter_with_a_one_time_code(tmp_path, monkeypatch):
    sent = {}

    def openrouter(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/v1/auth/keys":
            sent.update(json.loads(req.content))
            return httpx.Response(200, json={"key": "sk-or-v1-from-oauth-000000000000"})
        if req.url.path.endswith("/models"):
            assert req.headers["authorization"] == "Bearer sk-or-v1-from-oauth-000000000000"
            return httpx.Response(200, json={"data": [{"id": "meta-llama/llama-3.3-70b-instruct:free", "pricing": {"prompt": "0", "completion": "0"}}]})
        return httpx.Response(404)

    from nexus.app import Nexus

    nx = Nexus(tmp_path / "h", secret_backend="memory", client=httpx.AsyncClient(transport=httpx.MockTransport(openrouter)))
    app = create_app(tmp_path / "h", nexus=nx)
    with TestClient(app) as c:
        h = {"x-nexus-token": app.state.token}
        r = c.post("/api/providers/openrouter/oauth", json={"code": "one-time-code", "verifier": "v" * 64}, headers=h)
        assert r.status_code == 200 and r.json()["ok"]
        assert "sk-or" not in r.text  # the key never comes back
    assert sent == {"code": "one-time-code", "code_verifier": "v" * 64, "code_challenge_method": "S256"}
    assert nx.secrets.get("provider:openrouter") == "sk-or-v1-from-oauth-000000000000"
    assert any(m["model_id"].endswith(":free") for m in nx.registry.usable() if m["provider_id"] == "openrouter")
