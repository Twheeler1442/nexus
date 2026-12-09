"""The event bus: every observable step of NEXUS's work becomes one event, stored and streamed to the interface.

Contract (section 15): event_id, trace_id, task_id, timestamp, source module, destination module, event type, status,
duration, safe metadata, provider/model/agent ids. Metadata is filtered: counts, sizes, ids, model names and reasons
only. Message text, document text and secrets never enter an event; the interface gets streamed text separately
(ephemeral "delta" messages that are not stored).

The interface draws each event as dots travelling from the source module to the destination module, so nothing it
shows is invented: no event, no motion.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import asdict, dataclass, field
from typing import Any

from .db import Database, new_id

# module ids the interface knows how to place; providers are "provider:<id>"
MODULES = ["ui", "orchestrator", "router", "profile", "memory", "vector", "database", "documents", "research", "speech", "compute", "approvals", "budget"]
SECRET_KEYS = re.compile(r"key|token|secret|password|authorization|cookie", re.I)
TEXT_KEYS = {"text", "content", "prompt", "messages", "body", "answer", "excerpt", "value", "query_text"}


@dataclass
class Event:
    type: str
    source: str
    destination: str | None
    status: str
    trace_id: str
    task_id: str | None = None
    duration_ms: float | None = None
    provider_id: str | None = None
    model_id: str | None = None
    agent_id: str | None = None
    fixture: bool = False
    meta: dict[str, Any] = field(default_factory=dict)
    event_id: str = field(default_factory=lambda: new_id("evt"))
    ts: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["kind"] = "event"
        return d


def safe_meta(meta: dict[str, Any]) -> dict[str, Any]:
    """Keep metadata that describes work, drop anything that could carry content or credentials."""
    out: dict[str, Any] = {}
    for k, v in (meta or {}).items():
        if SECRET_KEYS.search(k) and k not in {"tokens_in", "tokens_out", "tokens_source", "max_tokens"}:
            continue
        if k in TEXT_KEYS:
            continue
        if isinstance(v, str):
            out[k] = v[:160]
        elif isinstance(v, (int, float, bool)) or v is None:
            out[k] = v
        elif isinstance(v, (list, tuple)):
            out[k] = [x if isinstance(x, (int, float, bool)) else str(x)[:80] for x in list(v)[:24]]
        elif isinstance(v, dict):
            out[k] = {str(a)[:40]: (b if isinstance(b, (int, float, bool)) or b is None else str(b)[:80]) for a, b in list(v.items())[:24]}
    return out


class EventBus:
    def __init__(self, db: Database):
        self.db = db
        self.subscribers: set[asyncio.Queue] = set()

    def emit(
        self,
        type: str,
        source: str,
        destination: str | None = None,
        *,
        trace_id: str,
        status: str = "ok",
        task_id: str | None = None,
        duration_ms: float | None = None,
        provider_id: str | None = None,
        model_id: str | None = None,
        agent_id: str | None = None,
        fixture: bool = False,
        **meta: Any,
    ) -> Event:
        ev = Event(
            type=type,
            source=source,
            destination=destination,
            status=status,
            trace_id=trace_id,
            task_id=task_id,
            duration_ms=None if duration_ms is None else round(duration_ms, 1),
            provider_id=provider_id,
            model_id=model_id,
            agent_id=agent_id,
            fixture=fixture,
            meta=safe_meta(meta),
        )
        self.db.x(
            "INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                ev.event_id,
                ev.trace_id,
                ev.task_id,
                ev.ts,
                ev.source,
                ev.destination,
                ev.type,
                ev.status,
                ev.duration_ms,
                ev.provider_id,
                ev.model_id,
                ev.agent_id,
                int(ev.fixture),
                json.dumps(ev.meta),
            ),
        )
        self._fan(ev.to_dict())
        return ev

    def ephemeral(self, message: dict) -> None:
        """Streamed to live interfaces only, never stored (used for answer text as it arrives)."""
        self._fan(message)

    def _fan(self, message: dict) -> None:
        for q in list(self.subscribers):
            try:
                q.put_nowait(message)
            except asyncio.QueueFull:
                pass  # a stalled client loses live events; it can replay the trace from storage

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=2000)
        self.subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self.subscribers.discard(q)

    # ------------------------------------------------------------------------------------------------------ replay
    def trace(self, trace_id: str) -> list[dict]:
        rows = self.db.q("SELECT * FROM events WHERE trace_id = ? ORDER BY ts", (trace_id,))
        for r in rows:
            r["meta"] = json.loads(r["meta"])
            r["fixture"] = bool(r["fixture"])
            r["kind"] = "event"
        return rows

    def traces(self, limit: int = 50) -> list[dict]:
        return self.db.q(
            "SELECT e.trace_id, MIN(e.ts) AS start, MAX(e.ts) AS end, COUNT(*) AS events, MAX(e.fixture) AS fixture, "
            "SUM(e.status = 'error') AS errors, t.mode, t.title, t.status AS task_status "
            "FROM events e LEFT JOIN tasks t ON t.trace_id = e.trace_id AND t.parent_task_id IS NULL "
            "GROUP BY e.trace_id ORDER BY start DESC LIMIT ?",
            (limit,),
        )

    def recent(self, limit: int = 200) -> list[dict]:
        rows = self.db.q("SELECT * FROM events ORDER BY ts DESC LIMIT ?", (limit,))
        for r in rows:
            r["meta"] = json.loads(r["meta"])
            r["fixture"] = bool(r["fixture"])
            r["kind"] = "event"
        return rows[::-1]

    def prune(self, days: int) -> int:
        if days <= 0:
            return 0
        return self.db.x("DELETE FROM events WHERE ts < ?", (time.time() - days * 86400,)).rowcount
