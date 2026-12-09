"""Provider adapters share one request and result shape, so the orchestrator can route, retry and fall back between
models without caring which company serves them, while each adapter keeps its provider's own parameters.

Adapters talk HTTP directly (httpx): no vendor SDKs, so a new OpenAI-compatible provider is one catalog row.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

DeltaFn = Callable[[str], Awaitable[None] | None]
KEYLIKE = re.compile(r"(sk|pk|key|AIza)[-_A-Za-z0-9]{12,}")


@dataclass
class ChatRequest:
    model: str
    messages: list[dict]  # [{"role": "user"|"assistant", "content": str}]
    system: str = ""
    params: dict[str, Any] = field(default_factory=dict)  # temperature, top_p, top_k, max_tokens, reasoning_effort, seed, ...
    json_mode: bool = False

    def size(self) -> int:
        return len(self.system) + sum(len(str(m.get("content", ""))) for m in self.messages)


@dataclass
class ChatResult:
    text: str
    model: str
    tokens_in: int
    tokens_out: int
    tokens_source: str  # provider | estimated
    finish: str = ""
    ttft_ms: float | None = None
    latency_ms: float = 0.0
    citations: list[dict] = field(default_factory=list)  # [{"url", "title", "date"}]
    provider_cost: float | None = None  # when the provider reports what the call cost
    dropped_params: list[str] = field(default_factory=list)
    request_bytes: int = 0
    response_bytes: int = 0


# Prefix the browser editions' fetch transport puts on a request the browser refused (CORS, mixed content, offline).
BLOCKED = "blocked_by_browser:"


class ProviderError(Exception):
    def __init__(self, kind: str, message: str, status: int | None = None):
        super().__init__(message)
        self.kind = kind  # auth | rate_limit | timeout | server | bad_request | network | blocked | cancelled | not_configured | budget
        self.status = status

    @property
    def retryable(self) -> bool:
        return self.kind in {"rate_limit", "timeout", "server", "network"}

    def public(self) -> str:
        return KEYLIKE.sub("[redacted]", str(self))[:300]


def estimate_tokens(text_or_len: str | int) -> int:
    n = text_or_len if isinstance(text_or_len, int) else len(text_or_len)
    return max(1, round(n / 4))


async def sse(resp: httpx.Response) -> AsyncIterator[tuple[str | None, str]]:
    """Server-sent events: yields (event name, data) pairs."""
    event, data = None, []
    async for line in resp.aiter_lines():
        if line == "":
            if data:
                yield event, "\n".join(data)
            event, data = None, []
            continue
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())
    if data:
        yield event, "\n".join(data)


async def raise_for(resp: httpx.Response) -> None:
    if resp.status_code < 400:
        return
    body = (await resp.aread()).decode("utf-8", "replace")
    try:
        j = json.loads(body)
        err = j.get("error", j)
        msg = err.get("message") if isinstance(err, dict) else str(err)
    except Exception:
        msg = body[:300]
    s = resp.status_code
    kind = "auth" if s in (401, 403) else "rate_limit" if s == 429 else "timeout" if s == 408 else "server" if s >= 500 else "bad_request"
    raise ProviderError(kind, f"{s}: {KEYLIKE.sub('[redacted]', msg or '')}"[:400], s)


class Provider:
    """Base adapter. Subclasses implement _stream, list_models and test."""

    kind = "base"
    needs_key = True
    supported_params: set[str] = {"temperature", "top_p", "max_tokens"}

    def __init__(self, provider_id: str, base_url: str, api_key: str | None, client: httpx.AsyncClient, is_local: bool = False):
        self.id = provider_id
        self.base_url = (base_url or "").rstrip("/")
        self.key = api_key
        self.client = client
        self.is_local = is_local
        self.fixture = False

    def check_ready(self) -> None:
        if self.needs_key and not self.key:
            raise ProviderError("not_configured", f"{self.id}: no API key set")

    async def chat(self, req: ChatRequest, on_delta: DeltaFn | None, cancel: asyncio.Event | None = None) -> ChatResult:
        """Stream one completion. Parameters the model rejects are dropped once and the call retried, so a profile that
        sets temperature still works on a reasoning model that refuses it."""
        self.check_ready()
        params = {k: v for k, v in req.params.items() if v is not None and k in self.supported_params}
        dropped: list[str] = []
        for _ in range(3):
            try:
                t0 = time.perf_counter()
                res = await self._stream(req, params, on_delta, cancel or asyncio.Event(), t0)
                res.dropped_params = dropped
                res.latency_ms = (time.perf_counter() - t0) * 1000
                return res
            except ProviderError as e:
                bad = self._rejected_param(str(e), params) if e.kind == "bad_request" else None
                if not bad:
                    raise
                params.pop(bad, None)
                dropped.append(bad)
            except httpx.TimeoutException as e:
                raise ProviderError("timeout", f"timed out: {type(e).__name__}") from e
            except httpx.HTTPError as e:
                if str(e).startswith(BLOCKED):
                    raise ProviderError("blocked", str(e)[len(BLOCKED) :].strip()) from e
                raise ProviderError("network", f"network error: {type(e).__name__}") from e
        raise ProviderError("bad_request", "parameters rejected repeatedly")

    @staticmethod
    def _rejected_param(message: str, params: dict) -> str | None:
        low = message.lower()
        if "unsupported" not in low and "not supported" not in low and "does not support" not in low and "unknown" not in low and "invalid" not in low:
            return None
        aliases = {"max_tokens": ["max_tokens", "max_completion_tokens", "maxoutputtokens"], "top_p": ["top_p", "topp"], "top_k": ["top_k", "topk"]}
        for p in params:
            for a in aliases.get(p, [p]):
                if a in low.replace(" ", "_") or a in low:
                    return p
        return None

    async def _stream(self, req: ChatRequest, params: dict, on_delta: DeltaFn | None, cancel: asyncio.Event, t0: float) -> ChatResult:
        raise NotImplementedError

    async def list_models(self) -> list[dict]:
        return []

    async def test(self) -> dict:
        models = await self.list_models()
        return {"ok": True, "models": len(models), "method": "listed models"}

    @staticmethod
    async def emit(on_delta: DeltaFn | None, text: str) -> None:
        if on_delta and text:
            r = on_delta(text)
            if asyncio.iscoroutine(r):
                await r


TIMEOUT = httpx.Timeout(connect=10.0, read=120.0, write=30.0, pool=10.0)
