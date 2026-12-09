"""Budgets and model routing.

Budget: every model call is priced before it is made (input estimate plus the requested output cap) and refused if it
would cross the per-task, daily or monthly limit, or the per-task call cap. Prices come from the model table; when a
price is unknown NEXUS assumes a deliberately high one (configurable) rather than treating the call as free. Spend is
measured afterwards from the tokens the provider reports, or the provider's own cost figure when it returns one.

Routing: a request is classified by simple, inspectable rules (code, web, documents, planning, review, long context,
general), then every usable model is scored on capability fit, observed reliability, estimated cost, observed latency,
the role the user assigned each provider, and an optional user-entered benchmark score. The full table of scores is
recorded with the decision, so a routing choice can always be explained.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .db import Database
from .providers import Registry, estimate_tokens


class BudgetBlocked(Exception):
    pass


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

    def check(self, tb: TaskBudget, pid: str, mid: str, est: float) -> None:
        s = self.db.settings("budget.")
        cap = tb.cap if tb.cap is not None else s["budget.per_task_usd"]
        max_calls = tb.max_calls if tb.max_calls is not None else s["budget.max_calls_per_task"]
        if tb.calls + 1 > max_calls:
            raise BudgetBlocked(f"this task already made {tb.calls} model calls (limit {max_calls})")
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

    def rank(self, kind: str, request_chars: int = 2000, max_out: int = 1024, only: list[str] | None = None) -> list[Choice]:
        w = self.db.setting("routing.weights")
        prefs = self.db.setting("routing.preferences", {}) or {}
        preferred = prefs.get(kind) or ROLE_PREFERENCE.get(kind, [])
        out = []
        usable = self.registry.usable()
        # a chat session waits for you to paste: routing picks one only when you name it, or when nothing else is connected
        automatic_ok = not any(m["kind"] != "relay" for m in usable)
        for m in usable:
            if only and m["provider_id"] not in only:
                continue
            if m["kind"] == "relay" and not only and not automatic_ok:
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
            est = self.budget.estimate(m["provider_id"], m["model_id"], request_chars, max_out)
            cost = 1.0 - min(1.0, est / 0.05)
            latency = 1.0 - min(1.0, lat / 15000.0)
            pref = 1.0 if m["provider_id"] in preferred else 0.0
            pref += 0.15 if m["default"] else 0.0
            bench = (m["benchmark"] or 0) / 100.0
            parts = {"capability": cap, "reliability": rel, "cost": cost, "latency": latency, "preference": pref, "benchmark": bench}
            score = sum(w.get(k, 0) * v for k, v in parts.items())
            parts["est_usd"] = round(est, 5)
            out.append(Choice(m["provider_id"], m["model_id"], round(score, 4), {k: round(v, 3) if isinstance(v, float) else v for k, v in parts.items()}))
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
