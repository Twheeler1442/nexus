"""Google Gemini API (generateContent, server-sent events). Thought parts are skipped, as with every provider."""

from __future__ import annotations

import asyncio
import json
import time

from .base import TIMEOUT, ChatRequest, ChatResult, DeltaFn, Provider, ProviderError, estimate_tokens, raise_for, sse


class Gemini(Provider):
    kind = "gemini"
    supported_params = {"temperature", "top_p", "top_k", "max_tokens", "seed", "stop", "frequency_penalty", "presence_penalty", "reasoning_effort"}

    def headers(self) -> dict:
        return {"x-goog-api-key": self.key or "", "Content-Type": "application/json"}

    def body(self, req: ChatRequest, params: dict) -> dict:
        contents = [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]} for m in req.messages]
        cfg: dict = {}
        names = {
            "temperature": "temperature",
            "top_p": "topP",
            "top_k": "topK",
            "max_tokens": "maxOutputTokens",
            "seed": "seed",
            "frequency_penalty": "frequencyPenalty",
            "presence_penalty": "presencePenalty",
        }
        for k, v in params.items():
            if k in names:
                cfg[names[k]] = v
            elif k == "stop":
                cfg["stopSequences"] = v if isinstance(v, list) else [v]
            elif k == "reasoning_effort":
                cfg["thinkingConfig"] = {"thinkingBudget": {"low": 1024, "medium": 4096, "high": 16384}.get(v, -1), "includeThoughts": False}
        if req.json_mode:
            cfg["responseMimeType"] = "application/json"
        b: dict = {"contents": contents, "generationConfig": cfg}
        if req.system:
            b["systemInstruction"] = {"parts": [{"text": req.system}]}
        return b

    async def _stream(self, req: ChatRequest, params: dict, on_delta: DeltaFn | None, cancel: asyncio.Event, t0: float) -> ChatResult:
        raw = json.dumps(self.body(req, params))
        model = req.model.removeprefix("models/")
        url = f"{self.base_url}/models/{model}:streamGenerateContent?alt=sse"
        parts: list[str] = []
        usage: dict = {}
        finish = ""
        ttft = None
        nbytes = 0
        async with self.client.stream("POST", url, content=raw, headers=self.headers(), timeout=TIMEOUT) as resp:
            await raise_for(resp)
            async for _, data in sse(resp):
                if cancel.is_set():
                    raise ProviderError("cancelled", "cancelled by user")
                nbytes += len(data)
                try:
                    d = json.loads(data)
                except json.JSONDecodeError:
                    continue
                if "error" in d:
                    raise ProviderError("server", str(d["error"])[:300])
                usage = d.get("usageMetadata") or usage
                for c in d.get("candidates") or []:
                    finish = c.get("finishReason") or finish
                    for p in (c.get("content") or {}).get("parts") or []:
                        if p.get("thought") or not p.get("text"):
                            continue
                        if ttft is None:
                            ttft = (time.perf_counter() - t0) * 1000
                        parts.append(p["text"])
                        await self.emit(on_delta, p["text"])
        text = "".join(parts)
        tin, tout = usage.get("promptTokenCount"), usage.get("candidatesTokenCount")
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
        r = await self.client.get(f"{self.base_url}/models?pageSize=200", headers=self.headers(), timeout=TIMEOUT)
        await raise_for(r)
        out = []
        for m in r.json().get("models", []):
            if "generateContent" not in (m.get("supportedGenerationMethods") or []):
                continue
            out.append({"model_id": m["name"].removeprefix("models/"), "label": m.get("displayName"), "context_window": m.get("inputTokenLimit")})
        return out
