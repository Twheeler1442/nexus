"""Claude through the claude.ai page that hosts the NEXUS artifact edition.

The page's `sample` capability asks Claude on the viewer's own plan: no API key, no per-token bill, and Claude is told
nothing beyond what this request carries (the capability is memoryless). It has no system role, so the system packet is
placed at the top of the first user turn, marked as reference data like every other context packet. It reports no
token counts, so they are estimated and labelled as such, and it has no web search, so NEXUS never routes research here.
"""

from __future__ import annotations

import asyncio
import time

from .. import host
from .base import ChatRequest, ChatResult, DeltaFn, Provider, ProviderError, estimate_tokens

TIERS = {"claude-page-default": "default", "claude-page-quick": "quick", "claude-page-complex": "complex"}


class ClaudePage(Provider):
    kind = "claude_page"
    needs_key = False
    supported_params = {"max_tokens"}

    def check_ready(self) -> None:
        if not host.available("sample"):
            raise ProviderError("not_configured", "Claude through claude.ai is only available in the NEXUS page on claude.ai")

    @staticmethod
    def messages(req: ChatRequest) -> list[dict]:
        out: list[dict] = []
        for m in req.messages:
            role = "assistant" if m.get("role") == "assistant" else "user"
            if out and out[-1]["role"] == role:
                out[-1]["content"] += "\n\n" + str(m.get("content", ""))
            else:
                out.append({"role": role, "content": str(m.get("content", ""))})
        if not out or out[-1]["role"] != "user":
            out.append({"role": "user", "content": "Continue."})
        sysblock = req.system.strip()
        if req.json_mode:
            sysblock += "\n\nAnswer with one JSON value only, no prose and no code fences."
        if sysblock:
            first = next(i for i, m in enumerate(out) if m["role"] == "user")
            out[first]["content"] = f"<nexus_instructions>\n{sysblock}\n</nexus_instructions>\n\n{out[first]['content']}"
        return out

    async def _stream(self, req: ChatRequest, params: dict, on_delta: DeltaFn | None, cancel: asyncio.Event, t0: float) -> ChatResult:
        assert host.HOST is not None
        msgs = self.messages(req)
        sent = 0
        ttft: list[float] = []

        async def on_text(whole: str) -> None:
            nonlocal sent
            if cancel.is_set():
                return
            if not ttft and whole:
                ttft.append((time.perf_counter() - t0) * 1000)
            delta = whole[sent:]
            sent = len(whole)
            await self.emit(on_delta, delta)

        payload = {"messages": msgs, "modelTier": TIERS.get(req.model, "default"), "stream": on_delta is not None}
        call = asyncio.ensure_future(host.HOST.call("sample", payload, on_text))
        while not call.done():
            if cancel.is_set():
                call.cancel()
                await host.HOST.call("abort", {})
                raise ProviderError("cancelled", "cancelled by user")
            await asyncio.wait({call}, timeout=0.1)
        try:
            res = call.result()
        except ProviderError:
            raise
        except Exception as e:  # the page rejected: not_granted, rate_limited, or a refusal
            code = getattr(e, "code", "") or str(e).split(":", 1)[0]
            kind = "rate_limit" if "rate" in code else "auth" if "grant" in code else "server"
            raise ProviderError(kind, f"claude.ai: {str(e)[:200]}") from e
        text = (res or {}).get("text", "") if isinstance(res, dict) else str(res or "")
        if len(text) > sent:  # anything the stream did not deliver
            await self.emit(on_delta, text[sent:])
        size = sum(len(m["content"]) for m in msgs)
        return ChatResult(
            text=text,
            model=req.model,
            tokens_in=estimate_tokens(size),
            tokens_out=estimate_tokens(text),
            tokens_source="estimated",
            finish="length" if (res or {}).get("truncated") else "stop",
            ttft_ms=ttft[0] if ttft else None,
            request_bytes=size,
            response_bytes=len(text),
        )

    async def list_models(self) -> list[dict]:
        return [{"model_id": m, "label": f"Claude ({t} tier, through claude.ai)"} for m, t in TIERS.items()]

    async def test(self) -> dict:
        self.check_ready()
        return {"ok": True, "models": len(TIERS), "method": "the page's Claude capability is present (no call made)"}
