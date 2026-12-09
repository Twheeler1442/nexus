"""Optional Claude layer: richer perception and natural replies. MNEMO works without it.

Enabled when ANTHROPIC_API_KEY is set. Every call is capped (MNEMO_MAX_CALLS_PER_HOUR, default 120), timed out,
and logged with token usage; any failure falls back to the offline path for that turn and is recorded as an event,
so the learning pipeline never depends on the network.
"""
from __future__ import annotations

import json
import os
import re
import time
from collections import deque

from .extract import Fact, Observation

EXTRACT_SYSTEM = """You extract durable facts about the user from one chat message. Return only JSON:
{"facts":[{"kind":"like|dislike|hobby|pain|goal|person|attribute|retract","obj":"short lowercase phrase","valence":1|-1|0,
"confidence":0.0-1.0,"detail":"relation for person (sister, dog...) or attribute name (lives in, works...), else empty",
"explicit_change":true|false}],
"sentiment":-1.0..1.0,"frustration":0.0..1.0,"correction":true|false,"forget":null|"what to forget","memory_query":true|false}
Rules: only facts the user states about themselves; "pain" = recurring problems or stressors; "retract" = the user says a belief
about them was never true; explicit_change = the user says something changed ("anymore", "now", "actually"); correction = the
user says the assistant got something wrong. Keep obj to 1-4 words. No commentary."""

REPLY_SYSTEM = """You are MNEMO, a personal AI that learns from every conversation with one person. Be warm, direct and specific.
Use what you know about them naturally; never invent facts about them. If a belief is marked contested, ask about it.
Never use em dashes. Mirror their writing style as described.
Return only JSON: {"candidates":[{"text":"..."},{"text":"..."},{"text":"..."}]} with three replies that differ in length and
tone: one short (1 sentence), one medium (2-3 sentences, may reference a memory), one that ends with a question."""


class Claude:
    def __init__(self, model: str | None = None, api_key: str | None = None, timeout: float = 30.0):
        key = api_key or os.environ.get("ANTHROPIC_API_KEY")
        self.model = model or os.environ.get("MNEMO_MODEL", "claude-sonnet-5-5")
        self.cap = int(os.environ.get("MNEMO_MAX_CALLS_PER_HOUR", "120"))
        self.calls: deque = deque()
        self.usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0, "errors": 0}
        self.client = None
        if key:
            try:
                import anthropic
                self.client = anthropic.Anthropic(api_key=key, timeout=timeout, max_retries=2)
            except Exception:  # package missing or bad configuration: stay offline
                self.client = None

    @property
    def enabled(self) -> bool:
        return self.client is not None

    def _allowed(self) -> bool:
        now = time.time()
        while self.calls and now - self.calls[0] > 3600:
            self.calls.popleft()
        return len(self.calls) < self.cap

    def json(self, system: str, user: str, max_tokens: int = 700) -> dict | None:
        if not self.enabled or not self._allowed():
            return None
        self.calls.append(time.time())
        try:
            msg = self.client.messages.create(model=self.model, max_tokens=max_tokens, system=system,
                                              messages=[{"role": "user", "content": user}])
            self.usage["calls"] += 1
            self.usage["input_tokens"] += getattr(msg.usage, "input_tokens", 0)
            self.usage["output_tokens"] += getattr(msg.usage, "output_tokens", 0)
            text = "".join(getattr(b, "text", "") for b in msg.content)
            m = re.search(r"\{.*\}", text, re.S)
            return json.loads(m.group(0)) if m else None
        except Exception:
            self.usage["errors"] += 1
            return None


def llm_observation(claude: Claude, text: str) -> Observation | None:
    d = claude.json(EXTRACT_SYSTEM, text, 500)
    if not d:
        return None
    obs = Observation(source="claude", sentiment=float(d.get("sentiment", 0) or 0), frustration=float(d.get("frustration", 0) or 0),
                      correction=bool(d.get("correction")), forget=d.get("forget") or None, memory_query=bool(d.get("memory_query")),
                      question=text.strip().endswith("?"))
    for f in d.get("facts", [])[:12]:
        kind = f.get("kind")
        if kind not in {"like", "dislike", "hobby", "pain", "goal", "person", "attribute", "retract"} or not f.get("obj"):
            continue
        obs.facts.append(Fact(kind, str(f["obj"]).lower()[:60], float(f.get("valence", 0) or 0), float(f.get("confidence", 0.7) or 0.7),
                              str(f.get("detail") or ""), bool(f.get("explicit_change"))))
    return obs


def merge(rules: Observation, llm: Observation | None) -> Observation:
    if llm is None:
        return rules
    keys = {(f.kind, f.obj) for f in llm.facts}
    llm.facts += [f for f in rules.facts if (f.kind, f.obj) not in keys]
    llm.correction = llm.correction or rules.correction
    llm.forget = llm.forget or rules.forget
    llm.memory_query = llm.memory_query or rules.memory_query
    llm.source = "claude+rules"
    return llm


def llm_candidates(claude: Claude, context: str, text: str) -> list[str] | None:
    d = claude.json(REPLY_SYSTEM, f"{context}\n\nTheir message: {text}", 900)
    if not d:
        return None
    out = [c.get("text", "").replace("—", ", ").strip() for c in d.get("candidates", []) if isinstance(c, dict)]
    return [c for c in out if c][:4] or None
