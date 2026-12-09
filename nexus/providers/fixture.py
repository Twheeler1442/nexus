"""A labelled test fixture, not a model.

It exists so the whole pipeline (routing, context packets, budgets, events, the holographic view) can be exercised and
tested without an API key. Every answer starts with "[Test fixture]", every event it causes is flagged fixture=true and
drawn hollow in the interface, and it is disabled until the user turns it on in the Model Lab. It never pretends to
reason: it reports what it was sent.
"""

from __future__ import annotations

import asyncio
import json
import re
import time

from .base import ChatRequest, ChatResult, DeltaFn, Provider, ProviderError, estimate_tokens


class Fixture(Provider):
    kind = "fixture"
    needs_key = False
    supported_params = {"temperature", "top_p", "max_tokens", "seed"}

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fixture = True
        self.delay = 0.012

    def answer(self, req: ChatRequest) -> str:
        user = req.messages[-1]["content"] if req.messages else ""
        if req.json_mode:
            if "subtasks" in req.system.lower() or "subtasks" in user.lower():
                parts = [s.strip() for s in re.split(r"(?<=[.?!])\s+|\band\b", user) if len(s.strip()) > 8][:3] or [user[:200]]
                return json.dumps({"subtasks": [{"title": f"Part {i + 1}", "instruction": p, "kind": "general"} for i, p in enumerate(parts)]})
            return json.dumps({"facts": []})
        facts = len(re.findall(r"^- ", req.system, re.M))
        excerpts = len(re.findall(r"^\[(?:doc|mem)", req.system, re.M))
        words = len(user.split())
        return (
            f"[Test fixture, not a model] I received your message ({words} words) and a context packet with {facts} approved profile or memory "
            f"lines and {excerpts} excerpts. Connect a real provider in the Model Lab to get answers; everything else you just saw "
            "(routing, retrieval, budget checks, events) ran for real."
        )

    async def _stream(self, req: ChatRequest, params: dict, on_delta: DeltaFn | None, cancel: asyncio.Event, t0: float) -> ChatResult:
        user = req.messages[-1]["content"] if req.messages else ""
        if "[fixture:error]" in user:
            await asyncio.sleep(0.05)
            raise ProviderError("server", "503: fixture asked to fail")
        if "[fixture:auth]" in user:
            raise ProviderError("auth", "401: fixture asked to reject the key")
        text = self.answer(req)
        delay = 0.25 if "[fixture:slow]" in user else self.delay
        out = []
        ttft = None
        for tok in re.findall(r"\S+\s*", text):
            if cancel.is_set():
                raise ProviderError("cancelled", "cancelled by user")
            await asyncio.sleep(delay)
            if ttft is None:
                ttft = (time.perf_counter() - t0) * 1000
            out.append(tok)
            await self.emit(on_delta, tok)
        body = "".join(out)
        return ChatResult(
            text=body,
            model=req.model,
            tokens_in=estimate_tokens(req.size()),
            tokens_out=estimate_tokens(body),
            tokens_source="estimated",
            finish="stop",
            ttft_ms=ttft,
            request_bytes=req.size(),
            response_bytes=len(body),
        )

    async def list_models(self) -> list[dict]:
        return [{"model_id": "fixture-echo", "label": "Test fixture (not a model)"}]

    async def test(self) -> dict:
        return {"ok": True, "models": 1, "method": "local fixture, no network"}
