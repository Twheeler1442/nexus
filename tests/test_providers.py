"""Adapters against recorded wire formats: text, usage, citations, private reasoning never surfaced, parameter
rejection handled, errors mapped, cancellation honoured."""

import asyncio

import httpx
import pytest

from nexus.providers import ChatRequest, ProviderError


def run(coro):
    return asyncio.run(coro)


def req(model, **params):
    return ChatRequest(model=model, messages=[{"role": "user", "content": "hi"}], system="sys", params={"max_tokens": 50, **params})


def test_openai_stream_usage_and_max_completion_tokens(make, wire):
    nx = make(keys=["openai"])
    got = []
    res = run(nx.registry.get("openai").chat(req("gpt-5.5", temperature=0.3), got.append))
    assert res.text == "Hello from GPT" and "".join(got) == res.text
    assert (res.tokens_in, res.tokens_out, res.tokens_source) == (42, 4, "provider")
    body = wire.bodies("api.openai.com")[-1]
    assert '"max_completion_tokens": 50' in body and '"stream": true' in body and '"role": "system"' in body
    assert wire.requests[-1].headers["authorization"] == "Bearer test-key-for-openai-0000"


def test_rejected_parameter_is_dropped_once_and_reported(make, wire):
    nx = make(keys=["openai"])
    res = run(nx.registry.get("openai").chat(req("o-reasoner", temperature=0.7), None))
    assert res.text == "Hello from GPT" and res.dropped_params == ["temperature"]
    assert len(wire.bodies("api.openai.com")) == 2


def test_anthropic_never_surfaces_thinking(make):
    nx = make(keys=["anthropic"])
    got = []
    res = run(nx.registry.get("anthropic").chat(req("claude-sonnet-5-5", reasoning_effort="low"), got.append))
    assert res.text == "Hello from Claude" and "PRIVATE" not in "".join(got)
    assert (res.tokens_in, res.tokens_out) == (40, 5)


def test_anthropic_sends_thinking_without_temperature(make, wire):
    nx = make(keys=["anthropic"])
    run(nx.registry.get("anthropic").chat(req("claude-sonnet-5-5", temperature=0.2, reasoning_effort="low"), None))
    body = wire.bodies("api.anthropic.com")[-1]
    assert '"thinking"' in body and '"temperature"' not in body and wire.requests[-1].headers["x-api-key"]


def test_gemini_skips_thought_parts(make):
    nx = make(keys=["gemini"])
    res = run(nx.registry.get("gemini").chat(req("gemini-3.8-flash"), None))
    assert res.text == "Hello from Gemini" and (res.tokens_in, res.tokens_out) == (30, 3)


def test_perplexity_citations_and_reported_cost(make):
    nx = make(keys=["perplexity"])
    res = run(nx.registry.get("perplexity").chat(req("sonar-pro"), None))
    assert [c["url"] for c in res.citations] == ["https://a.example/x", "https://b.example/y"]
    assert res.provider_cost == pytest.approx(0.0061)


def test_errors_are_mapped_and_keys_redacted(make, wire):
    nx = make(keys=["openai"])
    wire.fail["api.openai.com"] = (401, "Incorrect API key provided: sk-abcdefghijklmnopqrstuvwxyz")
    with pytest.raises(ProviderError) as e:
        run(nx.registry.get("openai").chat(req("gpt-5.5"), None))
    assert e.value.kind == "auth" and not e.value.retryable and "abcdefghijklmnop" not in e.value.public()
    wire.fail["api.openai.com"] = (429, "slow down")
    with pytest.raises(ProviderError) as e:
        run(nx.registry.get("openai").chat(req("gpt-5.5"), None))
    assert e.value.kind == "rate_limit" and e.value.retryable


def test_missing_key_is_not_configured(make):
    nx = make()
    with pytest.raises(ProviderError) as e:
        run(nx.registry.get("openai").chat(req("gpt-5.5"), None))
    assert e.value.kind == "not_configured"


def test_connection_test_discovers_models_and_filters_non_chat(make):
    nx = make()
    nx.registry.set_key("openai", "test-key-for-openai-0000")
    res = run(nx.registry.test("openai"))
    assert res["ok"] and res["models"] == 3
    ids = {m["model_id"] for m in nx.db.q("SELECT model_id FROM models WHERE provider_id = 'openai'")}
    assert "text-embedding-3-small" not in ids and "gpt-5.4-mini" in ids
    assert nx.registry.row("openai")["status"] == "connected"


def test_cancellation_stops_the_stream(make):
    nx = make()

    async def go():
        cancel = asyncio.Event()
        p = nx.registry.get("fixture")
        p.delay = 0.05

        async def stopper():
            await asyncio.sleep(0.12)
            cancel.set()

        asyncio.create_task(stopper())
        await p.chat(req("fixture-echo"), None, cancel)

    with pytest.raises(ProviderError) as e:
        run(go())
    assert e.value.kind == "cancelled"


def test_network_failure_maps_to_network_error(make):
    from nexus.providers.openai_compat import OpenAICompatible

    def boom(request):
        raise httpx.ConnectError("refused")

    p = OpenAICompatible("x", "https://api.example.com/v1", "key-000000000000", httpx.AsyncClient(transport=httpx.MockTransport(boom)), flavor="custom")
    with pytest.raises(ProviderError) as e:
        run(p.chat(req("m"), None))
    assert e.value.kind == "network" and e.value.retryable
