"""Shared helpers. Remote providers are exercised against recorded protocol fixtures served by httpx.MockTransport:
the adapters parse real wire formats, and every outgoing request body is captured so privacy rules can be checked
against what would actually have left the machine."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nexus.app import Nexus  # noqa: E402

OPENAI_SSE = [
    {"id": "c1", "model": "gpt-5.5", "choices": [{"index": 0, "delta": {"role": "assistant", "content": "Hello"}}]},
    {"choices": [{"index": 0, "delta": {"content": " from GPT"}, "finish_reason": "stop"}]},
    {"choices": [], "usage": {"prompt_tokens": 42, "completion_tokens": 4}},
]
ANTHROPIC_SSE = [
    ("message_start", {"type": "message_start", "message": {"model": "claude-sonnet-5-5", "usage": {"input_tokens": 40, "output_tokens": 1}}}),
    ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "PRIVATE REASONING"}}),
    ("content_block_delta", {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "Hello from Claude"}}),
    ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 5}}),
    ("message_stop", {"type": "message_stop"}),
]
GEMINI_SSE = [
    {
        "candidates": [{"content": {"parts": [{"text": "PRIVATE THOUGHT", "thought": True}, {"text": "Hello"}], "role": "model"}}],
        "usageMetadata": {"promptTokenCount": 30, "candidatesTokenCount": 1},
    },
    {"candidates": [{"content": {"parts": [{"text": " from Gemini"}]}, "finishReason": "STOP"}], "usageMetadata": {"promptTokenCount": 30, "candidatesTokenCount": 3}},
]
PERPLEXITY_SSE = [
    {
        "model": "sonar-pro",
        "choices": [{"delta": {"content": "Sources say X [1] and Y [2]."}}],
        "citations": ["https://a.example/x", "https://b.example/y"],
        "search_results": [{"title": "Source A", "url": "https://a.example/x", "date": "2026-11-01"}, {"title": "Source B", "url": "https://b.example/y"}],
    },
    {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 12, "completion_tokens": 9, "cost": {"total_cost": 0.0061}}},
]


def sse(chunks, named=False, done=True) -> bytes:
    out = ""
    for c in chunks:
        if named:
            out += f"event: {c[0]}\ndata: {json.dumps(c[1])}\n\n"
        else:
            out += f"data: {json.dumps(c)}\n\n"
    if done and not named:
        out += "data: [DONE]\n\n"
    return out.encode()


class Wire:
    """Records every request and answers like the real providers."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.fail: dict[str, tuple[int, str]] = {}
        self.pages: dict[str, str] = {}

    def bodies(self, host: str | None = None) -> list[str]:
        return [r.content.decode() for r in self.requests if host is None or r.url.host == host]

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        host = req.url.host
        if host in self.fail:
            code, msg = self.fail[host]
            return httpx.Response(code, json={"error": {"message": msg}})
        if host == "api.openai.com":
            if req.url.path.endswith("/models"):
                return httpx.Response(200, json={"data": [{"id": "gpt-5.5"}, {"id": "gpt-5.4-mini"}, {"id": "text-embedding-3-small"}]})
            body = json.loads(req.content)
            if body.get("temperature") is not None and body["model"] == "o-reasoner":
                return httpx.Response(400, json={"error": {"message": "Unsupported parameter: 'temperature' is not supported with this model."}})
            return httpx.Response(200, content=sse(OPENAI_SSE), headers={"content-type": "text/event-stream"})
        if host == "api.anthropic.com":
            if req.url.path.endswith("/models"):
                return httpx.Response(200, json={"data": [{"id": "claude-sonnet-5-5", "display_name": "Claude Sonnet 5.5"}]})
            return httpx.Response(200, content=sse(ANTHROPIC_SSE, named=True), headers={"content-type": "text/event-stream"})
        if host == "generativelanguage.googleapis.com":
            if req.url.path.endswith("/models"):
                return httpx.Response(200, json={"models": [{"name": "models/gemini-3.8-flash", "supportedGenerationMethods": ["generateContent"]}]})
            return httpx.Response(200, content=sse(GEMINI_SSE, done=False), headers={"content-type": "text/event-stream"})
        if host == "api.perplexity.ai":
            return httpx.Response(200, content=sse(PERPLEXITY_SSE), headers={"content-type": "text/event-stream"})
        if host in ("a.example", "b.example"):
            page = self.pages.get(str(req.url), "<html><body><p>Unrelated navigation text that is long enough to count as a paragraph for testing.</p></body></html>")
            return httpx.Response(200, text=page, headers={"content-type": "text/html; charset=utf-8"})
        return httpx.Response(404, json={"error": {"message": "not found"}})


@pytest.fixture
def wire():
    return Wire()


@pytest.fixture
def make(tmp_path, wire):
    made = []

    def _make(home=None, fixture=True, keys=()):
        nx = Nexus(home or tmp_path / "home", secret_backend="memory", client=httpx.AsyncClient(transport=httpx.MockTransport(wire)))
        if fixture:
            nx.registry.update("fixture", enabled=True)
        for pid in keys:
            nx.registry.set_key(pid, f"test-key-for-{pid}-0000")
            nx.registry.update(pid, enabled=True)
        made.append(nx)
        return nx

    yield _make
    for nx in made:
        nx.db.close()
