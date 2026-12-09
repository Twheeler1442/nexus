"""Budgets and model routing.

Budget: every model call is priced before it is made (input estimate plus the requested output cap) and refused if it
would cross the per-task, daily or monthly limit, or the per-task call cap. Prices come from the model table; when a
price is unknown NEXUS assumes a deliberately high one (configurable) rather than treating the call as free. Spend is
measured afterwards from the tokens the provider reports, or the provider's own cost figure when it returns one.

Routing: a request is classified by simple, inspectable rules (code, web, documents, planning, review, long context,
general), then every usable model is scored on capability fit, observed reliability, estimated cost, observed latency,
the role the user assigned each provider, and an optional user-entered benchmark score. The full table of scores is
recorded with the decision, so a routing choice can always be explained.

Tiers: every model sits in one of four intelligence tiers: local (this computer, no token fees), light (models marked
fast or cheap), advanced (output up to $15 per million tokens) and frontier (above that, or price unknown). A model with
no capabilities set counts as light up to $4. Each request gets a wanted tier from its kind and a few plain signals, and the tier fit
is one more weighted, visible part of the score. When a budget would be crossed, NEXUS falls back to the free and local
models you have connected instead of stopping.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from .db import Database
from .providers import Registry, estimate_tokens


class BudgetBlocked(Exception):
    """kind 'money' (a dollar limit) or 'calls' (the per-task call cap): only the first can fall back to free models."""

    def __init__(self, message: str, kind: str = "money"):
        super().__init__(message)
        self.kind = kind


TIERS = ["local", "light", "advanced", "frontier"]
TIER_LABEL = {
    "local": "Local: on this computer, no token fees",
    "light": "Light: everyday chat, summaries, extraction",
    "advanced": "Advanced: code, data science, research, planning",
    "frontier": "Frontier: hard reasoning and validation",
    "chat": "Your chat subscription: no per-token cost",
}
LIGHT_MAX_OUT, ADVANCED_MAX_OUT = 4.0, 15.0  # $ per million output tokens

HARD = re.compile(
    r"\b(prove|proof|derive|rigorous|formal(ly)?|architect(ure)?|design (a|the) system|trade-?offs?|edge cases|step[- ]by[- ]step|"
    r"validate|verify|why exactly|complex|difficult|tricky|optimi[sz]e)\b",
    re.I,
)
SIMPLE = re.compile(r"^\s*(what|who|when|where|define|is|are|does|do|convert|translate|spell|how many)\b", re.I)


def tier_of(kind: str, is_local: bool, out_price: float | None, caps=()) -> str:
    """Place first (this computer, or your chat subscription), then a model's own fast/cheap label, then its output price."""
    if is_local or kind in ("ollama", "fixture"):
        return "local"
    if kind in ("relay", "claude_page"):
        return "chat"
    caps = set(caps or ())
    if caps & {"fast", "cheap"}:
        return "advanced" if out_price is not None and out_price > ADVANCED_MAX_OUT else "light"
    if out_price is None:
        return "frontier"  # unknown price: treated as the expensive end, like the budget does
    if not caps and out_price <= LIGHT_MAX_OUT:
        return "light"
    return "advanced" if out_price <= ADVANCED_MAX_OUT else "frontier"


def want_tier(kind: str, text: str = "") -> tuple[str, str]:
    """The tier a request should start from, and the plain reason."""
    if text and HARD.search(text):
        return "frontier", f'asks for hard reasoning ("{HARD.search(text).group(0)}")'
    if kind in ("code", "planning", "review", "long_context", "web", "documents", "synthesis"):
        return ("light", "summary or extraction from documents") if kind == "documents" else ("advanced", f"{kind} request")
    if text and len(text) < 140 and SIMPLE.search(text):
        return "local", "short, simple question"
    return "light", "everyday request"


def tier_fit(have: str, want: str) -> float:
    """1.0 on target; a stronger tier than needed still works (costs more), a weaker one may not."""
    if have == "chat":
        have = "advanced"
    d = TIERS.index(have) - TIERS.index(want)
    if d == 0:
        return 1.0
    return {1: 0.7, 2: 0.45, 3: 0.3}[d] if d > 0 else {-1: 0.5, -2: 0.2, -3: 0.05}[d]


@dataclass
class TaskBudget:
    task_id: str
    calls: int = 0
    spent: float = 0.0
    cap: float | None = None
    max_calls: int | None = None


class Budget:
    def __init__(self, db: Database, registry: Registry):
        self.db = db
        self.registry = registry

    def prices(self, pid: str, mid: str) -> tuple[float, float, str]:
        pin, pout, src = self.registry.price(pid, mid)
        row = self.db.one("SELECT is_local, kind FROM providers WHERE provider_id = ?", (pid,))
        if row and (row["is_local"] or row["kind"] in ("fixture", "claude_page", "relay")):
            return 0.0, 0.0, "none"
        if pin is None:
            return float(self.db.setting("budget.assumed_in_per_mtok")), float(self.db.setting("budget.assumed_out_per_mtok")), "assumed"
        return float(pin), float(pout or 0), src

    def tier(self, pid: str, mid: str) -> str:
        row = self.db.one("SELECT is_local, kind FROM providers WHERE provider_id = ?", (pid,))
        _, pout, _ = self.registry.price(pid, mid)
        m = self.db.one("SELECT capabilities FROM models WHERE provider_id = ? AND model_id = ?", (pid, mid))
        caps = json.loads(m["capabilities"]) if m and m["capabilities"] else []
        return tier_of(row["kind"] if row else "", bool(row and row["is_local"]), pout, caps)

    def cost(self, pid: str, mid: str, tin: int, tout: int, provider_cost: float | None = None) -> tuple[float, str]:
        if provider_cost is not None:
            return round(provider_cost, 6), "provider"
        pin, pout, src = self.prices(pid, mid)
        return round((tin * pin + tout * pout) / 1e6, 6), src

    def estimate(self, pid: str, mid: str, request_chars: int, max_out: int) -> float:
        pin, pout, _ = self.prices(pid, mid)
        return (estimate_tokens(request_chars) * pin + max_out * pout) / 1e6

    def spent_since(self, since: datetime) -> float:
        return float(self.db.val("SELECT COALESCE(SUM(cost_usd), 0) FROM provider_calls WHERE started_at >= ?", (since.strftime("%Y-%m-%dT%H:%M:%S"),)) or 0)

    def status(self) -> dict:
        t = datetime.now(timezone.utc)
        day = t.replace(hour=0, minute=0, second=0, microsecond=0)
        month = day.replace(day=1)
        s = self.db.settings("budget.")
        sources = self.db.q(
            "SELECT cost_source, COUNT(*) n, COALESCE(SUM(cost_usd),0) usd FROM provider_calls WHERE started_at >= ? GROUP BY cost_source",
            (month.strftime("%Y-%m-%dT%H:%M:%S"),),
        )
        return {
            "daily": {"cap": s["budget.daily_usd"], "spent": self.spent_since(day)},
            "monthly": {"cap": s["budget.monthly_usd"], "spent": self.spent_since(month)},
            "per_task": s["budget.per_task_usd"],
            "max_calls_per_task": s["budget.max_calls_per_task"],
            "max_concurrency": s["budget.max_concurrency"],
            "cost_sources": sources,
            "assumed_prices": {"in": s["budget.assumed_in_per_mtok"], "out": s["budget.assumed_out_per_mtok"]},
            "note": "Costs are estimated from token counts and list prices unless the provider reported the cost.",
        }

    def report(self, days: int = 30) -> dict:
        """Where the money went: by model and tier, by day, the most recent tasks, and the pace this month is on."""
        t = datetime.now(timezone.utc)
        since = (t - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
        models = self.db.q(
            "SELECT provider_id, model_id, COUNT(*) calls, COALESCE(SUM(tokens_in),0) tokens_in, COALESCE(SUM(tokens_out),0) tokens_out, "
            "COALESCE(SUM(cost_usd),0) usd, SUM(cost_source = 'provider') reported, MAX(is_fixture) fixture FROM provider_calls "
            "WHERE started_at >= ? AND status IN ('ok','error') GROUP BY provider_id, model_id ORDER BY usd DESC, calls DESC",
            (since,),
        )
        tiers: dict[str, dict] = {k: {"tier": k, "calls": 0, "usd": 0.0, "tokens": 0} for k in [*TIERS, "chat"]}
        for m in models:
            m["tier"] = self.tier(m["provider_id"], m["model_id"])
            b = tiers[m["tier"]]
            b["calls"] += m["calls"]
            b["usd"] += m["usd"]
            b["tokens"] += m["tokens_in"] + m["tokens_out"]
        total_calls = sum(b["calls"] for b in tiers.values()) or 1
        for b in tiers.values():
            b["share"] = round(b["calls"] / total_calls, 3)
            b["usd"] = round(b["usd"], 6)
            b["label"] = TIER_LABEL[b["tier"]]
        days_rows = self.db.q(
            "SELECT substr(started_at, 1, 10) day, COUNT(*) calls, COALESCE(SUM(cost_usd),0) usd FROM provider_calls WHERE started_at >= ? GROUP BY day ORDER BY day",
            (since,),
        )
        tasks = self.db.q(
            "SELECT t.task_id, t.title, t.mode, t.status, t.cost_usd, t.tokens_in, t.tokens_out, t.created_at, "
            "(SELECT COUNT(*) FROM provider_calls c WHERE c.task_id = t.task_id) calls FROM tasks t WHERE t.created_at >= ? "
            "ORDER BY t.created_at DESC LIMIT 15",
            (since,),
        )
        week = self.spent_since(t - timedelta(days=7))
        month_start = t.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        month = self.spent_since(month_start)
        s = self.db.settings("budget.")
        return {
            "days": days,
            "models": models,
            "tiers": list(tiers.values()),
            "by_day": days_rows,
            "tasks": tasks,
            "pace": {
                "last_7_days": round(week, 6),
                "monthly_at_this_pace": round(week / 7 * 30, 4),
                "this_month": round(month, 6),
                "monthly_cap": s["budget.monthly_usd"],
            },
            "note": "Measured from the tokens each provider reported and the price table, or the provider's own cost figure when it sends one.",
        }

    def estimate_monthly(self, prompts_per_day: int, input_tokens: int, output_tokens: int, calls_per_prompt: int = 1, days: int = 30) -> dict:
        """What a month would cost on each priced model, for a usage pattern you describe. Uses the same price table as the budget."""
        usable = {(m["provider_id"], m["model_id"]) for m in self.registry.usable()}
        rows = self.db.q(
            "SELECT m.provider_id, m.model_id, m.input_per_mtok, m.output_per_mtok, m.price_source, m.capabilities, p.kind, p.is_local, p.label FROM models m "
            "JOIN providers p ON p.provider_id = m.provider_id WHERE p.kind NOT IN ('fixture','elevenlabs') AND (m.input_per_mtok IS NOT NULL OR p.is_local = 1 "
            "OR p.kind IN ('relay','claude_page'))"
        )
        calls = prompts_per_day * calls_per_prompt * days
        out = []
        for r in rows:
            free = bool(r["is_local"]) or r["kind"] in ("relay", "claude_page")
            if free and (r["provider_id"], r["model_id"]) not in usable:
                continue  # free options are listed only when you have them connected
            pin, pout = (0.0, 0.0) if free else (float(r["input_per_mtok"]), float(r["output_per_mtok"] or 0))
            per_call = (input_tokens * pin + output_tokens * pout) / 1e6
            out.append(
                {
                    "provider_id": r["provider_id"],
                    "model_id": r["model_id"],
                    "label": r["label"],
                    "tier": tier_of(r["kind"], bool(r["is_local"]), None if free else pout, json.loads(r["capabilities"] or "[]")),
                    "input_per_mtok": pin,
                    "output_per_mtok": pout,
                    "price_source": "none" if free else r["price_source"],
                    "connected": (r["provider_id"], r["model_id"]) in usable,
                    "per_call": round(per_call, 6),
                    "monthly": round(per_call * calls, 2),
                }
            )
        out.sort(key=lambda x: (x["monthly"], x["model_id"]))
        return {
            "calls_per_month": calls,
            "tokens_per_month": calls * (input_tokens + output_tokens),
            "days": days,
            "models": out,
            "note": "List prices, short prompts, no caching or batch discounts. Reasoning tokens, tool fees and long-context rates can add to this.",
        }

    def check(self, tb: TaskBudget, pid: str, mid: str, est: float) -> None:
        s = self.db.settings("budget.")
        cap = tb.cap if tb.cap is not None else s["budget.per_task_usd"]
        max_calls = tb.max_calls if tb.max_calls is not None else s["budget.max_calls_per_task"]
        if tb.calls + 1 > max_calls:
            raise BudgetBlocked(f"this task already made {tb.calls} model calls (limit {max_calls})", kind="calls")
        if est > 0 and tb.spent + est > cap:
            raise BudgetBlocked(f"this call could cost ${est:.4f}; the task has ${max(0.0, cap - tb.spent):.4f} left of its ${cap:.2f} limit")
        if est > 0:
            st = self.status()
            for k in ("daily", "monthly"):
                if st[k]["spent"] + est > st[k]["cap"]:
                    raise BudgetBlocked(f"the {k} budget (${st[k]['cap']:.2f}) would be exceeded: ${st[k]['spent']:.4f} spent, this call up to ${est:.4f}")


# ------------------------------------------------------------------------------------------------------ routing
KIND_RULES: list[tuple[str, re.Pattern]] = [
    ("code", re.compile(r"```|\b(code|function|bug|stack ?trace|exception|python|javascript|typescript|sql|regex|refactor|compile|api endpoint|unit test)\b", re.I)),
    ("web", re.compile(r"\b(latest|today|this week|news|current(ly)?|recent|price of|search|look up|cite|citations?|sources?|as of 20\d\d)\b", re.I)),
    ("review", re.compile(r"\b(review|critique|double[- ]check|proofread|audit|what's wrong with)\b", re.I)),
    ("planning", re.compile(r"\b(plan|roadmap|strategy|steps to|break (it|this) down|prioriti[sz]e|schedule)\b", re.I)),
    ("documents", re.compile(r"\b(this (document|pdf|file|spreadsheet|contract)|the attached|summari[sz]e (the|this) (doc|file|report))\b", re.I)),
]
# the roles section 01 of the specification assigns by default
ROLE_PREFERENCE = {
    "general": ["openai"],
    "planning": ["openai"],
    "synthesis": ["openai"],
    "code": ["anthropic"],
    "review": ["anthropic"],
    "documents": ["anthropic", "gemini"],
    "vision": ["gemini"],
    "long_context": ["gemini", "anthropic"],
    "web": ["perplexity"],
}


def classify(text: str, n_doc_chars: int = 0) -> tuple[str, list[str]]:
    if len(text) + n_doc_chars > 48000:
        return "long_context", [f"{len(text) + n_doc_chars} characters of input"]
    for kind, rx in KIND_RULES:
        m = rx.search(text)
        if m:
            return kind, [f'matched "{m.group(0)[:30]}"']
    return "general", ["no specialist signal"]


@dataclass
class Choice:
    provider_id: str
    model_id: str
    score: float
    parts: dict = field(default_factory=dict)
    kind: str = "general"


DEFAULT_WEIGHTS = {"capability": 1.0, "reliability": 0.6, "cost": 0.5, "latency": 0.3, "preference": 0.8, "benchmark": 0.4, "tier": 0.6}


class Router:
    def __init__(self, db: Database, registry: Registry, budget: Budget):
        self.db = db
        self.registry = registry
        self.budget = budget

    def stats(self, pid: str, mid: str) -> tuple[float, float]:
        r = self.db.one(
            "SELECT COUNT(*) n, AVG(status = 'ok') ok, AVG(latency_ms) lat FROM (SELECT status, latency_ms FROM provider_calls "
            "WHERE provider_id = ? AND model_id = ? AND status IN ('ok','error') ORDER BY started_at DESC LIMIT 50)",
            (pid, mid),
        )
        if not r or not r["n"]:
            return 0.9, 4000.0
        return float(r["ok"]), float(r["lat"] or 4000.0)

    def rank(
        self, kind: str, request_chars: int = 2000, max_out: int = 1024, only: list[str] | None = None, free_only: bool = False, want: str | None = None
    ) -> list[Choice]:
        """Score every usable model. free_only keeps the models that cost nothing per call (local, your chat sessions),
        which is where NEXUS falls back when a budget is reached."""
        w = {**DEFAULT_WEIGHTS, **(self.db.setting("routing.weights") or {})}
        prefs = self.db.setting("routing.preferences", {}) or {}
        preferred = prefs.get(kind) or ROLE_PREFERENCE.get(kind, [])
        want = want or want_tier(kind)[0]
        prefer_free = bool(self.db.setting("routing.prefer_free", False))
        out = []
        usable = self.registry.usable()
        # a chat session waits for you to paste: routing picks one only when you name it, when nothing else is
        # connected, or when the budget leaves only free models
        automatic_ok = free_only or not any(m["kind"] != "relay" for m in usable)
        for m in usable:
            if only and m["provider_id"] not in only:
                continue
            if m["kind"] == "relay" and not only and not automatic_ok:
                continue
            est = self.budget.estimate(m["provider_id"], m["model_id"], request_chars, max_out)
            if free_only and est > 0:
                continue
            caps = set(m["capabilities"])
            if "fixture" in caps:
                cap = 0.05
            elif kind in caps:
                cap = 1.0
            elif kind in {"general", "planning", "synthesis"} and caps & {"reasoning", "writing"}:
                cap = 0.8
            elif kind == "web":
                cap = 0.1  # can answer, but cannot search
            else:
                cap = 0.4
            if m["kind"] == "relay":
                cap *= 0.6  # among picked models, one that answers by itself goes first (a council's synthesis, say)
            rel, lat = self.stats(m["provider_id"], m["model_id"])
            cost = 1.0 - min(1.0, est / 0.05)
            latency = 1.0 - min(1.0, lat / 15000.0)
            pref = 1.0 if m["provider_id"] in preferred else 0.0
            pref += 0.15 if m["default"] else 0.0
            if prefer_free and est == 0 and "fixture" not in caps:
                pref += 0.5
            bench = (m["benchmark"] or 0) / 100.0
            tier = tier_of(m["kind"], bool(m.get("is_local")), m.get("output_per_mtok"), m["capabilities"])
            parts = {"capability": cap, "reliability": rel, "cost": cost, "latency": latency, "preference": pref, "benchmark": bench, "tier": tier_fit(tier, want)}
            score = sum(w.get(k, 0) * v for k, v in parts.items())
            parts["est_usd"] = round(est, 5)
            parts["model_tier"] = tier
            parts["want_tier"] = want
            out.append(Choice(m["provider_id"], m["model_id"], round(score, 4), {k: round(v, 3) if isinstance(v, float) else v for k, v in parts.items()}, kind=kind))
        out.sort(key=lambda c: -c.score)
        return self.apply_pins(kind, out)

    def pins(self, kind: str) -> dict:
        """Your primary and secondary model for this kind of request; a kind's own choice beats the one for all requests."""
        allp = self.db.setting("routing.pins", {}) or {}
        merged = {**(allp.get("all") or {})}
        merged.update({k: v for k, v in (allp.get(kind) or {}).items() if v})
        return merged

    def apply_pins(self, kind: str, out: list[Choice]) -> list[Choice]:
        pins = self.pins(kind)
        for slot in ("secondary", "primary"):  # primary last, so it ends up first
            want = pins.get(slot)
            hit = next((c for c in out if f"{c.provider_id}/{c.model_id}" == want), None)
            if hit:
                out.remove(hit)
                out.insert(0, hit)
                hit.parts["pinned"] = slot
        return out
