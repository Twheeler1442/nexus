"""Chatbots without API keys: a relay through your own signed-in chat sessions.

NEXUS does not script the chat sites. Their consumer terms rule out automated access and extraction, accounts that
do it get flagged, and the scripts break whenever a site changes. Instead NEXUS does the work around the chat: it
builds the message (the assistant's instructions, the context packet that passed your privacy rules, the conversation
so far), you paste it into your signed-in ChatGPT, Claude, Gemini, Perplexity, Grok or DeepSeek window and paste the
reply back. From there the reply is an ordinary model answer: it can be one of a council, be critiqued, synthesised,
remembered, and it shows in the observatory and the cost ledger ($0, your subscription).
"""

from __future__ import annotations

import asyncio
import time

from .db import new_id, now
from .events import EventBus

# provider_id: (label, chat URL)
SESSIONS = {
    "chatgpt_web": ("ChatGPT (your chat)", "https://chatgpt.com/"),
    "claude_web": ("Claude (your chat)", "https://claude.ai/new"),
    "gemini_web": ("Gemini (your chat)", "https://gemini.google.com/app"),
    "perplexity_web": ("Perplexity (your chat)", "https://www.perplexity.ai/"),
    "grok_web": ("Grok (your chat)", "https://grok.com/"),
    "deepseek_web": ("DeepSeek (your chat)", "https://chat.deepseek.com/"),
}


class RelayClosed(Exception):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind  # skipped | relay_timeout | cancelled


class RelayHub:
    """Requests waiting for a reply you paste. Each one is announced to the interface as it opens and closes."""

    def __init__(self, bus: EventBus, timeout_s: float = 1800):
        self.bus = bus
        self.timeout_s = timeout_s
        self.pending: dict[str, dict] = {}

    def list(self) -> list[dict]:
        return [{k: v for k, v in r.items() if not k.startswith("_")} for r in self.pending.values()]

    async def ask(self, provider_id: str, label: str, url: str, prompt: str, cancel: asyncio.Event) -> str:
        loop = asyncio.get_running_loop()
        rid = new_id("rly")
        fut: asyncio.Future = loop.create_future()
        self.pending[rid] = {
            "relay_id": rid,
            "provider_id": provider_id,
            "label": label,
            "url": url,
            "prompt": prompt,
            "chars": len(prompt),
            "created_at": now(),
            "_fut": fut,
        }
        self.bus.ephemeral({"kind": "relay", "relay_id": rid, "provider_id": provider_id, "label": label, "url": url, "chars": len(prompt)})
        deadline = time.monotonic() + self.timeout_s
        try:
            while not fut.done():
                if cancel.is_set():
                    raise RelayClosed("cancelled", "cancelled by user")
                if time.monotonic() > deadline:
                    raise RelayClosed("relay_timeout", f"no reply was pasted for {label} within {round(self.timeout_s / 60)} minutes")
                await asyncio.wait({fut}, timeout=0.25)
            return fut.result()
        finally:
            self.pending.pop(rid, None)
            self.bus.ephemeral({"kind": "relay_done", "relay_id": rid})

    def answer(self, relay_id: str, text: str) -> None:
        r = self.pending.get(relay_id)
        if not r:
            raise KeyError("that request is no longer waiting")
        if not text.strip():
            raise ValueError("paste the reply first")
        if not r["_fut"].done():
            r["_fut"].set_result(text.strip())

    def skip(self, relay_id: str) -> None:
        r = self.pending.get(relay_id)
        if not r:
            raise KeyError("that request is no longer waiting")
        if not r["_fut"].done():
            r["_fut"].set_exception(RelayClosed("skipped", f"you skipped {r['label']}"))


def paste_text(system: str, messages: list[dict], json_mode: bool = False) -> str:
    """One message to paste into a chat: what the API would have received, written for a person's chat window."""
    parts = []
    if system.strip():
        parts.append(
            "I use a personal assistant app called NEXUS. Below are its standing instructions and the context from my profile "
            "and notes that I approved for this question. Please answer as it would.\n\n" + system.strip()
        )
    prior = messages[:-1]
    if prior:
        parts.append("Our conversation so far:\n\n" + "\n\n".join(f"{'Me' if m.get('role') == 'user' else 'Assistant'}: {m.get('content', '')}" for m in prior))
    last = str(messages[-1].get("content", "")) if messages else ""
    parts.append(("My message:\n\n" if parts else "") + last)
    if json_mode:
        parts.append("Reply with one JSON value only, no other text.")
    return "\n\n---\n\n".join(parts)
