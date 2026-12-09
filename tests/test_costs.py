"""Cost control: intelligence tiers, falling back to free models at a budget limit, debate mode, the cost report and the
monthly calculator, and catalog prices that never overwrite yours."""

import asyncio

from nexus.orchestrator import Options
from nexus.routing import tier_fit, tier_of, want_tier


def run(coro):
    return asyncio.run(coro)


async def ask(nx, text, timeout=30, **kw):
    r = await nx.orchestrator.submit(text, Options(**kw))
    return await nx.orchestrator.wait(r["task_id"], timeout)


def types(nx, task_id):
    return [e["type"] for e in nx.db.q("SELECT type FROM events WHERE task_id = ? ORDER BY ts", (task_id,))]


def test_tiers_come_from_place_and_price():
    assert tier_of("ollama", True, None) == "local"
    assert tier_of("relay", False, 0.0) == "chat"
    assert tier_of("openai", False, 0.50) == "light"  # GPT-6 Luna
    assert tier_of("anthropic", False, 10.0) == "advanced"  # Sonnet 5.5
    assert tier_of("anthropic", False, 20.0) == "frontier"  # Opus 5.5
    assert tier_of("anthropic", False, None) == "frontier"  # unknown price: the expensive end, like the budget
    assert tier_of("deepseek", False, 3.96, ["reasoning", "code"]) == "advanced"  # cheap output, but not a light model
    assert tier_of("gemini", False, 3.75, ["fast", "vision"]) == "light"
    assert want_tier("general", "what is the capital of France?")[0] == "local"
    assert want_tier("code", "fix this python bug")[0] == "advanced"
    assert want_tier("general", "prove that this scheduling algorithm is optimal")[0] == "frontier"
    assert want_tier("general", "write a note to my team about Friday")[0] == "light"
    # a stronger tier than needed still fits better than a weaker one
    assert tier_fit("frontier", "advanced") > tier_fit("light", "advanced") and tier_fit("advanced", "advanced") == 1.0


def test_routing_records_the_wanted_tier_and_each_models_tier(make):
    nx = make(keys=["openai", "anthropic"])
    t = run(ask(nx, "Refactor this python function to be faster"))
    meta = nx.db.one("SELECT meta FROM events WHERE task_id = ? AND type = 'route.selected'", (t["task_id"],))["meta"]
    assert "advanced tier" in meta and "model_tier" in meta
    ranked = nx.router.rank("code", want="advanced")
    assert all("model_tier" in c.parts and "tier" in c.parts for c in ranked)


def test_a_budget_limit_falls_back_to_free_models_instead_of_stopping(make):
    nx = make(keys=["openai"])  # the labelled test fixture is on and costs nothing
    nx.db.set_setting("budget.daily_usd", 0.000001)
    t = run(ask(nx, "Write a short note to my team about Friday"))
    assert t["status"] == "completed", t.get("error")
    ev = types(nx, t["task_id"])
    assert "budget.blocked" in ev and "budget.fallback" in ev
    assert t["calls"][-1]["provider_id"] == "fixture" and not any(c["provider_id"] == "openai" for c in t["calls"])


def test_with_nothing_free_connected_the_limit_stops_and_says_what_to_do(make):
    nx = make(fixture=False, keys=["openai"])
    nx.db.set_setting("budget.daily_usd", 0.000001)
    t = run(ask(nx, "Write a short note to my team about Friday"))
    assert t["status"] == "blocked" and "No free or local model" in t["error"] and not t["calls"]


def test_the_call_cap_is_not_dodged_by_falling_back(make):
    nx = make(keys=["openai"])
    nx.db.set_setting("budget.max_calls_per_task", 1)
    nx.db.set_setting("budget.daily_usd", 0.000001)
    t = run(ask(nx, "hello"))
    assert len(t["calls"]) <= 1


def test_debate_mode_answers_critiques_rebuts_then_synthesises(make):
    nx = make(fixture=False, keys=["openai", "anthropic"])
    t = run(ask(nx, "Should a small team use microservices?", mode="debate"))
    assert t["status"] == "completed", t.get("error")
    purposes = [c["purpose"] for c in t["calls"]]
    assert purposes.count("council.answer") == 2 and purposes.count("council.critique") == 2
    assert purposes.count("debate.rebuttal") == 2 and purposes[-1] == "council.synthesis"
    assert "debate.rebutted" in types(nx, t["task_id"])


def test_cost_report_and_monthly_calculator(make):
    nx = make(keys=["openai"])
    run(ask(nx, "hello", mode="manual", provider_id="openai", model_id="gpt-6-sol"))
    r = nx.budget.report(30)
    row = next(m for m in r["models"] if m["model_id"] == "gpt-6-sol")
    assert row["calls"] == 1 and row["tier"] == "advanced" and row["usd"] > 0
    assert {t["tier"] for t in r["tiers"]} >= {"local", "light", "advanced", "frontier"}
    assert r["pace"]["monthly_at_this_pace"] >= 0 and r["tasks"]
    # 200 prompts a day, 2,000 tokens in and 1,000 out on GPT-6 Sol ($2 / $10): 6,000 calls x $0.014 = $84 a month
    e = nx.budget.estimate_monthly(200, 2000, 1000, 1)
    sol = next(m for m in e["models"] if m["model_id"] == "gpt-6-sol")
    assert sol["monthly"] == 84.0
    luna = next(m for m in e["models"] if m["model_id"] == "gpt-6-luna")
    astra = next(m for m in e["models"] if m["model_id"] == "gpt-6-astra")
    assert luna["monthly"] < sol["monthly"] < astra["monthly"] and luna["tier"] == "light" and astra["tier"] == "frontier"
    assert [m["monthly"] for m in e["models"]] == sorted(m["monthly"] for m in e["models"])


def test_catalog_prices_refresh_but_never_overwrite_yours(make, tmp_path):
    home = tmp_path / "keep"
    nx = make(home=home)
    nx.registry.update_model("openai", "gpt-6-sol", input_per_mtok=1.5, output_per_mtok=7.0)
    nx.registry.seed()
    row = nx.db.one("SELECT input_per_mtok, output_per_mtok, price_source FROM models WHERE provider_id = 'openai' AND model_id = 'gpt-6-sol'")
    assert (row["input_per_mtok"], row["output_per_mtok"], row["price_source"]) == (1.5, 7.0, "user")
    nx.db.x("UPDATE models SET input_per_mtok = 9, output_per_mtok = 9, price_source = 'catalog' WHERE provider_id = 'anthropic' AND model_id = 'claude-haiku-5-5'")
    nx.registry.seed()
    hk = nx.db.one("SELECT input_per_mtok, output_per_mtok FROM models WHERE provider_id = 'anthropic' AND model_id = 'claude-haiku-5-5'")
    assert (hk["input_per_mtok"], hk["output_per_mtok"]) == (0.10, 0.50)
