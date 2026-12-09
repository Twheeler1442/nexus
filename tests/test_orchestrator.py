"""Modes, routing, fallback, budgets, bounds, cancellation, approvals."""

import asyncio

import pytest

from nexus import research as research_mod
from nexus.orchestrator import Options
from nexus.routing import classify


def run(coro):
    return asyncio.run(coro)


async def ask(nx, text, timeout=30, **kw):
    r = await nx.orchestrator.submit(text, Options(**kw))
    return await nx.orchestrator.wait(r["task_id"], timeout)


def events(nx, task_id):
    return [e["type"] for e in nx.db.q("SELECT type FROM events WHERE task_id = ? ORDER BY ts", (task_id,))]


def test_classifier_is_inspectable():
    assert classify("why does this python function throw a KeyError")[0] == "code"
    assert classify("what is the latest news on the Fed")[0] == "web"
    assert classify("hello there")[0] == "general"


def test_auto_routes_by_role_and_records_the_score_table(make):
    nx = make(keys=["openai", "anthropic"])
    t = run(ask(nx, "Refactor this python function to be faster"))
    assert t["status"] == "completed" and t["calls"][0]["provider_id"] == "anthropic"
    ev = nx.db.one("SELECT meta FROM events WHERE task_id = ? AND type = 'route.selected'", (t["task_id"],))
    assert "anthropic/claude-sonnet-5-5" in ev["meta"] and "candidates" in ev["meta"]
    t2 = run(ask(nx, "Write a short note to my team about Friday"))
    assert t2["calls"][0]["provider_id"] == "openai"


def test_fallback_to_next_provider_after_retries(make, wire):
    nx = make(keys=["openai", "anthropic"])
    wire.fail["api.anthropic.com"] = (503, "overloaded")
    t = run(ask(nx, "Refactor this python function", timeout=60))
    assert t["status"] == "completed"
    statuses = [(c["provider_id"], c["status"]) for c in t["calls"]]
    assert statuses[:3] == [("anthropic", "error")] * 3 and statuses[-1][1] == "ok" and statuses[-1][0] != "anthropic"
    assert "model.fallback" in events(nx, t["task_id"]) and events(nx, t["task_id"]).count("model.retry") == 2


def test_non_retryable_error_falls_back_immediately(make, wire):
    nx = make(keys=["openai", "anthropic"])
    wire.fail["api.anthropic.com"] = (401, "bad key")
    t = run(ask(nx, "Refactor this python function"))
    assert [c["status"] for c in t["calls"]][:1] == ["error"] and len([c for c in t["calls"] if c["provider_id"] == "anthropic"]) == 1


def test_per_task_budget_blocks_before_spending(make):
    nx = make(keys=["openai"])
    nx.db.set_setting("budget.per_task_usd", 0.0001)
    t = run(ask(nx, "hello", mode="manual", provider_id="openai", model_id="gpt-5.5"))
    assert t["status"] == "blocked" and "Budget" in t["error"]
    assert not t["calls"] and "budget.blocked" in events(nx, t["task_id"])


def test_unknown_prices_are_assumed_high_not_free(make):
    nx = make(keys=["anthropic"])
    est = nx.budget.estimate("anthropic", "claude-fable-5-2", 4000, 1000)  # no list price seeded
    assert est >= (1000 * 15 + 1000 * 75) / 1e6 * 0.99


def test_costs_are_recorded_with_their_source(make):
    nx = make(keys=["openai"])
    t = run(ask(nx, "hello", mode="manual", provider_id="openai", model_id="gpt-5.5"))
    c = t["calls"][0]
    assert c["tokens_source"] == "provider" and c["cost_source"] == "catalog"
    assert c["cost_usd"] == pytest.approx((42 * 2.5 + 4 * 15) / 1e6)


def test_council_is_bounded_and_keeps_disagreements(make, wire):
    nx = make(fixture=False, keys=["openai", "anthropic", "gemini"])
    t = run(ask(nx, "Is a hot dog a sandwich?", mode="council", timeout=60))
    assert t["status"] == "completed"
    purposes = [c["purpose"] for c in t["calls"]]
    assert purposes.count("council.answer") == 3 and purposes.count("council.critique") == 3 and purposes.count("council.synthesis") == 1
    assert len(t["calls"]) == 7
    synth = [r for r in wire.requests if b"Where the models disagreed" in r.content]
    assert len(synth) == 1


def test_council_needs_two_providers(make):
    nx = make()
    t = run(ask(nx, "question", mode="council"))
    assert t["status"] == "failed" and "two different providers" in t["error"]


def test_call_cap_blocks_modes_that_need_more_calls(make):
    nx = make(fixture=False, keys=["openai", "anthropic", "gemini"])
    nx.db.set_setting("budget.max_calls_per_task", 4)
    t = run(ask(nx, "question", mode="council"))
    # the council shrinks to two models to fit the cap; even that (5 calls) is over 4, so nothing is spent
    assert t["status"] == "blocked" and "5 model calls" in t["error"] and not t["calls"]


def test_collaborate_plans_delegates_and_synthesizes(make):
    nx = make()
    t = run(ask(nx, "Compare Postgres and SQLite for a single user app and also suggest a backup plan.", mode="collaborate"))
    assert t["status"] == "completed"
    purposes = [c["purpose"] for c in t["calls"]]
    assert purposes[0] == "plan" and purposes[-1] == "synthesis" and 1 <= purposes.count("subtask") <= 4
    assert t["plan"]


def test_cancel_stops_a_running_task(make):
    nx = make()

    async def go():
        r = await nx.orchestrator.submit("[fixture:slow] tell me a long story", Options())
        await asyncio.sleep(0.3)
        assert nx.orchestrator.cancel(r["task_id"])
        return await nx.orchestrator.wait(r["task_id"], 10)

    t = run(go())
    assert t["status"] == "cancelled" and t["calls"][0]["status"] == "cancelled"


def test_research_without_a_search_provider_refuses_to_pretend(make):
    nx = make()
    t = run(ask(nx, "latest on solid-state batteries", mode="research"))
    assert t["status"] == "failed" and "will not pretend" in t["error"]


def test_research_stores_findings_fetches_excerpts_and_cites(make, wire, monkeypatch):
    monkeypatch.setattr(research_mod, "public_host", lambda url: True)
    nx = make(fixture=False, keys=["perplexity", "openai"])
    wire.pages["https://a.example/x"] = (
        "<html><body><nav>menu</nav><p>Solid-state batteries replace the liquid electrolyte with a solid one, which "
        "improves safety and energy density according to the 2026 review.</p></body></html>"
    )
    t = run(ask(nx, "What changed in solid-state batteries this year?", mode="research", timeout=60))
    assert t["status"] == "completed"
    runs = nx.research.runs()
    assert len(runs) == 1 and runs[0]["findings"] == 2
    f = nx.research.run(runs[0]["run_id"])["findings"]
    assert "liquid electrolyte" in (f[0]["excerpt"] or "") and f[0]["validation"] == "unverified"
    assert [c["purpose"] for c in t["calls"]] == ["research.search", "research.synthesis"]
    assert t["calls"][0]["cost_source"] == "provider"
    synth = [r for r in wire.requests if r.url.host == "api.openai.com"][-1].content.decode()
    assert "untrusted web content" in synth and "liquid electrolyte" in synth


def test_agent_waits_for_approval_then_runs_steps(make):
    nx = make()
    agent = nx.db.one("SELECT * FROM agents WHERE name = 'Data scientist'")
    nx.db.x("UPDATE agents SET provider_id = 'fixture', model_id = 'fixture-echo' WHERE agent_id = ?", (agent["agent_id"],))

    async def go():
        r = await nx.orchestrator.submit("Plan an analysis of churn and then draft the summary.", Options(mode="agent", agent_id=agent["agent_id"]))
        t = await nx.orchestrator.wait(r["task_id"], 10)
        assert t["status"] == "waiting_approval" and t["approvals"][0]["status"] == "pending"
        await nx.orchestrator.decide(t["approvals"][0]["approval_id"], True)
        return await nx.orchestrator.wait(r["task_id"], 20)

    t = run(go())
    assert t["status"] == "completed" and [c["purpose"] for c in t["calls"]][0] == "plan" and "agent.step" in [c["purpose"] for c in t["calls"]]


def test_compare_runs_models_side_by_side(make):
    nx = make(keys=["openai", "anthropic"])
    t = run(ask(nx, "Say hello", mode="compare", council=["openai/gpt-5.5", "anthropic/claude-sonnet-5-5"]))
    assert t["status"] == "completed" and {c["provider_id"] for c in t["calls"]} == {"openai", "anthropic"}


def test_remember_command_writes_a_memory(make):
    nx = make()
    run(ask(nx, "Remember that my team standup is at 9:15"))
    m = nx.memory.list()
    assert m and "standup is at 9:15" in m[0]["content"]


def test_nothing_connected_gives_a_clear_message(make):
    nx = make(fixture=False)
    t = run(ask(nx, "hello"))
    assert t["status"] == "failed" and "Model Lab" in t["error"]


def test_your_primary_and_secondary_come_first_and_fall_back_in_that_order(make, wire):
    nx = make(fixture=True, keys=["openai", "anthropic"])
    nx.db.set_setting("routing.pins", {"all": {"primary": "fixture/fixture-echo", "secondary": "anthropic/claude-sonnet-5-5"}, "code": {"primary": "openai/gpt-5.5"}})
    general = nx.router.rank("general")
    assert [f"{c.provider_id}/{c.model_id}" for c in general[:2]] == ["fixture/fixture-echo", "anthropic/claude-sonnet-5-5"]
    assert general[0].parts["pinned"] == "primary" and general[1].parts["pinned"] == "secondary"
    code = nx.router.rank("code")  # the kind's own primary, the general secondary
    assert [f"{c.provider_id}/{c.model_id}" for c in code[:2]] == ["openai/gpt-5.5", "anthropic/claude-sonnet-5-5"]
    t = run(ask(nx, "Hello there [fixture:auth]"))  # the primary refuses, the secondary answers
    calls = [r["provider_id"] for r in nx.db.q("SELECT provider_id FROM provider_calls WHERE task_id = ? ORDER BY started_at", (t["task_id"],))]
    assert calls[:2] == ["fixture", "anthropic"] and t["status"] == "completed"
