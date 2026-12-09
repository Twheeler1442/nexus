"""A chat session you are signed into, used through the relay in nexus/relay.py: no key, your subscription."""

from __future__ import annotations

import asyncio
import time

from ..relay import RelayClosed, paste_text
from .base import ChatRequest, ChatResult, DeltaFn, Provider, ProviderError, estimate_tokens


class Relay(Provider):
    kind = "relay"
    needs_key = False
    supported_params: set[str] = set()

    def __init__(self, *a, hub=None, label: str = "", **kw):
        super().__init__(*a, **kw)
        self.hub = hub
        self.label = label or self.id

    def check_ready(self) -> None:
        if self.hub is None:
            raise ProviderError("not_configured", f"{self.label}: the relay is not running")

    async def _stream(self, req: ChatRequest, params: dict, on_delta: DeltaFn | None, cancel: asyncio.Event, t0: float) -> ChatResult:
        prompt = paste_text(req.system, req.messages, req.json_mode)
        try:
            answer = await self.hub.ask(self.id, self.label, self.base_url, prompt, cancel)
        except RelayClosed as e:
            raise ProviderError(e.kind, str(e)) from e
        ttft = (time.perf_counter() - t0) * 1000
        await self.emit(on_delta, answer)
        return ChatResult(
            text=answer,
            model=req.model,
            tokens_in=estimate_tokens(prompt),
            tokens_out=estimate_tokens(answer),
            tokens_source="estimated",
            finish="stop",
            ttft_ms=ttft,
            request_bytes=len(prompt),
            response_bytes=len(answer),
        )

    async def list_models(self) -> list[dict]:
        return [{"model_id": self.id.removesuffix("_web") + "-chat", "label": self.label}]

    async def test(self) -> dict:
        return {"ok": True, "models": 1, "method": "nothing to call: NEXUS prepares each message and waits for the reply you paste"}
