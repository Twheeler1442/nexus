"""OpenAI-style chat completions: OpenAI itself and every provider that speaks the same protocol (OpenRouter,
DeepSeek, Mistral, xAI Grok, Perplexity, Ollama, any custom endpoint)."""

from __future__ import annotations

import asyncio
import json
import time

from .base import TIMEOUT, ChatRequest, ChatResult, DeltaFn, Provider, ProviderError, estimate_tokens, raise_for, sse

USAGE_IN_STREAM = {"openai", "openrouter", "deepseek", "xai"}


class OpenAICompatible(Provider):
    kind = "openai_compatible"
    supported_params = {
        "temperature",
        "top_p",
        "max_tokens",
        "seed",
        "frequency_penalty",
        "presence_penalty",
        "stop",
        "reasoning_effort",
        "search_recency_filter",
        "search_context_size",
    }

    def __init__(self, *a, flavor: str = "openai_compatible", **kw):
        super().__init__(*a, **kw)
        self.flavor = flavor
        self.needs_key = flavor != "ollama"

    def headers(self) -> dict:
        h = {"Content-Type": "application/json"}
        if self.key:
            h["Authorization"] = f"Bearer {self.key}"
        if self.flavor == "openrouter":
            h["X-Title"] = "NEXUS"
        return h

    def body(self, req: ChatRequest, params: dict) -> dict:
        msgs = ([{"role": "system", "content": req.system}] if req.system else []) + req.messages
        b: dict = {"model": req.model, "messages": msgs, "stream": True}
        for k, v in params.items():
            if k == "max_tokens":
                b["max_completion_tokens" if self.flavor == "openai" else "max_tokens"] = int(v)
            elif k == "reasoning_effort":
                if self.flavor in {"openai", "openrouter", "xai"}:
                    b["reasoning_effort"] = v
            elif k == "search_context_size":
                if self.flavor == "perplexity":
                    b.setdefault("web_search_options", {})["search_context_size"] = v
            elif k == "search_recency_filter":
                if self.flavor == "perplexity":
                    b["search_recency_filter"] = v
            else:
                b[k] = v
        if req.json_mode and self.flavor != "perplexity":
            b["response_format"] = {"type": "json_object"}
        if self.flavor in USAGE_IN_STREAM:
            b["stream_options"] = {"include_usage": True}
        return b

    async def _stream(self, req: ChatRequest, params: dict, on_delta: DeltaFn | None, cancel: asyncio.Event, t0: float) -> ChatResult:
        body = self.body(req, params)
        raw = json.dumps(body)
        parts: list[str] = []
        usage: dict = {}
        citations: list[dict] = []
        urls: list[str] = []
        finish = ""
        ttft = None
        cost = None
        model = req.model
        nbytes = 0
        async with self.client.stream("POST", f"{self.base_url}/chat/completions", content=raw, headers=self.headers(), timeout=TIMEOUT) as resp:
            await raise_for(resp)
            async for _, data in sse(resp):
                if cancel.is_set():
                    raise ProviderError("cancelled", "cancelled by user")
                if data.strip() == "[DONE]":
                    break
                nbytes += len(data)
                try:
                    chunk = json.loads(data)
                except json.JSONDecodeError:
                    continue
                if "error" in chunk:
                    raise ProviderError("server", str(chunk["error"])[:300])
                model = chunk.get("model") or model
                if chunk.get("usage"):
                    usage = chunk["usage"]
                    c = (usage.get("cost") or {}) if isinstance(usage.get("cost"), dict) else {}
                    if "total_cost" in c:
                        cost = float(c["total_cost"])
                if chunk.get("search_results"):
                    citations = [
                        {"url": r.get("url"), "title": r.get("title"), "date": r.get("date") or r.get("last_updated")} for r in chunk["search_results"] if r.get("url")
                    ]
                if chunk.get("citations"):
                    urls = [u for u in chunk["citations"] if isinstance(u, str)]
                for ch in chunk.get("choices") or []:
                    delta = ch.get("delta") or {}
                    text = delta.get("content") or ""
                    if text:
                        if ttft is None:
                            ttft = (time.perf_counter() - t0) * 1000
                        parts.append(text)
                        await self.emit(on_delta, text)
                    if ch.get("finish_reason"):
                        finish = ch["finish_reason"]
        if not citations and urls:
            citations = [{"url": u, "title": None, "date": None} for u in urls]
        text = "".join(parts)
        tin, tout = usage.get("prompt_tokens"), usage.get("completion_tokens")
        src = "provider" if tin is not None and tout is not None else "estimated"
        return ChatResult(
            text=text,
            model=model,
            tokens_in=int(tin if tin is not None else estimate_tokens(req.size())),
            tokens_out=int(tout if tout is not None else estimate_tokens(text)),
            tokens_source=src,
            finish=finish,
            ttft_ms=ttft,
            citations=citations,
            provider_cost=cost,
            request_bytes=len(raw),
            response_bytes=nbytes,
        )

    async def list_models(self) -> list[dict]:
        self.check_ready()
        r = await self.client.get(f"{self.base_url}/models", headers=self.headers(), timeout=TIMEOUT)
        await raise_for(r)
        out = []
        for m in r.json().get("data", []):
            row = {"model_id": m.get("id"), "label": m.get("name") or m.get("id"), "context_window": m.get("context_length")}
            pr = m.get("pricing") or {}
            try:  # OpenRouter publishes per-token prices
                if pr.get("prompt") is not None:
                    row["input_per_mtok"] = float(pr["prompt"]) * 1e6
                    row["output_per_mtok"] = float(pr.get("completion", 0)) * 1e6
            except (TypeError, ValueError):
                pass
            if row["model_id"]:
                out.append(row)
        return out

    async def test(self) -> dict:
        if self.flavor == "perplexity":  # no model list endpoint: one tiny search costs a fraction of a cent
            res = await self.chat(ChatRequest(model="sonar", messages=[{"role": "user", "content": "Reply with OK."}], params={"max_tokens": 3}), None)
            return {"ok": True, "models": 0, "method": "one-token chat (Perplexity has no model list; this call is billed)", "cost": res.provider_cost}
        models = await self.list_models()
        return {"ok": True, "models": len(models), "method": "listed models (not billed)"}
