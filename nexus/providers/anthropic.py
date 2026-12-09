"""Anthropic Messages API (Claude). Thinking blocks, when enabled, are not shown or stored: NEXUS displays answers,
never a model's private reasoning."""

from __future__ import annotations

import asyncio
import json
import os
import time

from .base import TIMEOUT, ChatRequest, ChatResult, DeltaFn, Provider, ProviderError, estimate_tokens, raise_for, sse

THINKING_BUDGET = {"low": 1024, "medium": 4096, "high": 16000}


class Anthropic(Provider):
    kind = "anthropic"
    supported_params = {"temperature", "top_p", "top_k", "max_tokens", "stop", "reasoning_effort"}
    version = "2023-06-01"

    def headers(self) -> dict:
        h = {"x-api-key": self.key or "", "anthropic-version": self.version, "content-type": "application/json"}
        if os.environ.get("NEXUS_EDITION") == "web":  # the browser edition calls the API straight from the page
            h["anthropic-dangerous-direct-browser-access"] = "true"
        return h

    def body(self, req: ChatRequest, params: dict) -> dict:
        msgs = []
        for m in req.messages:  # Claude needs alternating turns; merge accidental repeats
            if msgs and msgs[-1]["role"] == m["role"]:
                msgs[-1]["content"] += "\n\n" + m["content"]
            else:
                msgs.append({"role": m["role"], "content": m["content"]})
        b: dict = {"model": req.model, "messages": msgs, "stream": True, "max_tokens": int(params.get("max_tokens") or 1024)}
        if req.system:
            b["system"] = req.system
        effort = params.get("reasoning_effort")
        if effort in THINKING_BUDGET:
            budget = THINKING_BUDGET[effort]
            b["thinking"] = {"type": "enabled", "budget_tokens": budget}
            b["max_tokens"] = max(b["max_tokens"], budget + 512)
        else:
            for k in ("temperature", "top_p", "top_k"):
                if k in params:
                    b[k] = params[k]
        if "stop" in params:
            b["stop_sequences"] = params["stop"] if isinstance(params["stop"], list) else [params["stop"]]
        if req.json_mode:
            b["system"] = (b.get("system", "") + "\n\nRespond with a single JSON object and nothing else.").strip()
        return b

    async def _stream(self, req: ChatRequest, params: dict, on_delta: DeltaFn | None, cancel: asyncio.Event, t0: float) -> ChatResult:
        raw = json.dumps(self.body(req, params))
        parts: list[str] = []
        tin = tout = None
        finish = ""
        ttft = None
        model = req.model
        nbytes = 0
        async with self.client.stream("POST", f"{self.base_url}/messages", content=raw, headers=self.headers(), timeout=TIMEOUT) as resp:
            await raise_for(resp)
            async for event, data in sse(resp):
                if cancel.is_set():
                    raise ProviderError("cancelled", "cancelled by user")
                nbytes += len(data)
                try:
                    d = json.loads(data)
                except json.JSONDecodeError:
                    continue
                t = d.get("type") or event
                if t == "message_start":
                    msg = d.get("message", {})
                    model = msg.get("model", model)
                    tin = (msg.get("usage") or {}).get("input_tokens")
                elif t == "content_block_delta":
                    delta = d.get("delta", {})
                    if delta.get("type") == "text_delta" and delta.get("text"):
                        if ttft is None:
                            ttft = (time.perf_counter() - t0) * 1000
                        parts.append(delta["text"])
                        await self.emit(on_delta, delta["text"])
                elif t == "message_delta":
                    tout = (d.get("usage") or {}).get("output_tokens", tout)
                    finish = (d.get("delta") or {}).get("stop_reason") or finish
                elif t == "error":
                    raise ProviderError("server", str(d.get("error"))[:300])
        text = "".join(parts)
        src = "provider" if tin is not None and tout is not None else "estimated"
        return ChatResult(
            text=text,
            model=model,
            tokens_in=int(tin if tin is not None else estimate_tokens(req.size())),
            tokens_out=int(tout if tout is not None else estimate_tokens(text)),
            tokens_source=src,
            finish=finish,
            ttft_ms=ttft,
            request_bytes=len(raw),
            response_bytes=nbytes,
        )

    async def list_models(self) -> list[dict]:
        self.check_ready()
        r = await self.client.get(f"{self.base_url}/models?limit=100", headers=self.headers(), timeout=TIMEOUT)
        await raise_for(r)
        return [{"model_id": m["id"], "label": m.get("display_name") or m["id"]} for m in r.json().get("data", []) if m.get("id")]
