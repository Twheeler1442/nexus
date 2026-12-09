"""Provider catalog and registry.

The catalog seeds the providers the specification names. Nothing is enabled until the user adds a key (or, for the
local test fixture and Ollama, turns it on) and a connection test passes. Model lists come from each provider's own
model endpoint when it has one; the seeded models carry list prices checked on 9 December 2026 against the providers'
pricing pages (standard tier, short prompts, no caching or batch discounts) and are labelled "catalog" so the interface
can say they are estimates. A price you enter yourself always wins, and a refresh of the catalog never overwrites it.
"""

from __future__ import annotations

import json
import os
import re

import httpx

from ..db import Database, now
from ..relay import SESSIONS
from ..secretstore import SecretStore
from .anthropic import Anthropic
from .base import ChatRequest, ChatResult, Provider, ProviderError, estimate_tokens
from .claude_page import ClaudePage
from .fixture import Fixture
from .gemini import Gemini
from .openai_compat import OpenAICompatible
from .relay import Relay

__all__ = ["Registry", "Provider", "ProviderError", "ChatRequest", "ChatResult", "estimate_tokens", "CATALOG"]

CHAT_KINDS = {"relay", "claude_page", "openai", "anthropic", "gemini", "perplexity", "openrouter", "deepseek", "mistral", "xai", "ollama", "custom", "fixture"}

# provider_id, kind, label, base_url, is_local, role, default model
CATALOG = [
    ("openai", "openai", "OpenAI GPT", "https://api.openai.com/v1", 0, "General reasoning, planning, orchestration, synthesis", "gpt-6-sol"),
    ("anthropic", "anthropic", "Anthropic Claude", "https://api.anthropic.com/v1", 0, "Coding, technical analysis, documents, independent review", "claude-sonnet-5-5"),
    ("gemini", "gemini", "Google Gemini", "https://generativelanguage.googleapis.com/v1beta", 0, "Multimodal and long-context tasks", "gemini-3.8-flash"),
    ("perplexity", "perplexity", "Perplexity", "https://api.perplexity.ai", 0, "Web research, source discovery and citations", "sonar-pro"),
    ("openrouter", "openrouter", "OpenRouter", "https://openrouter.ai/api/v1", 0, "Many hosted models through one key", None),
    ("deepseek", "deepseek", "DeepSeek", "https://api.deepseek.com", 0, "Low-cost reasoning and code", "deepseek-v4-flash"),
    ("mistral", "mistral", "Mistral", "https://api.mistral.ai/v1", 0, "European-hosted general models", "mistral-large-latest"),
    ("xai", "xai", "xAI Grok", "https://api.x.ai/v1", 0, "General models with current-events focus", "grok-4.7"),
    ("ollama", "ollama", "Ollama (local)", "http://127.0.0.1:11434/v1", 1, "Optional models on this computer; nothing leaves the machine", None),
    ("custom", "custom", "Custom OpenAI-compatible", "", 0, "Any endpoint that speaks the OpenAI chat protocol", None),
    ("fixture", "fixture", "Test fixture (not a model)", "", 1, "Exercises the pipeline without a key. Labelled everywhere.", "fixture-echo"),
    ("elevenlabs", "elevenlabs", "ElevenLabs", "https://api.elevenlabs.io/v1", 0, "Speech generation and transcription", None),
]
CATALOG += [
    (pid, "relay", label, url, 0, "Your signed-in chat, no API key: NEXUS prepares each message, you paste the reply back", pid.removesuffix("_web") + "-chat")
    for pid, (label, url) in SESSIONS.items()
]

# provider_id, model_id, capabilities, input $/Mtok, output $/Mtok (None = unknown, the budget assumes a high price)
# Checked 9 December 2026. Gemini 3.8 Flash is on introductory pricing until 31 December 2026; DeepSeek bills peak-hour
# rates here (off-peak output is half). Haiku 5.5 is the price for prompts up to 100,000 tokens.
MODEL_SEEDS = [
    ("openai", "gpt-6-luna", ["fast", "cheap", "code", "writing", "long_context"], 0.10, 0.50),
    ("openai", "gpt-6-sol", ["reasoning", "code", "writing", "vision", "long_context", "planning"], 2.00, 10.00),
    ("openai", "gpt-6-astra", ["reasoning", "code", "review", "writing", "vision", "long_context", "planning"], 10.00, 50.00),
    ("openai", "gpt-5.5", ["reasoning", "code", "writing", "vision", "long_context", "planning"], 2.50, 15.00),
    ("openai", "gpt-5.4-mini", ["fast", "cheap", "code", "writing"], 0.75, 4.50),
    ("anthropic", "claude-haiku-5-5", ["fast", "cheap", "code", "writing"], 0.10, 0.50),
    ("anthropic", "claude-sonnet-5-5", ["code", "review", "writing", "reasoning", "long_context", "vision", "documents"], 2.00, 10.00),
    ("anthropic", "claude-opus-5-5", ["reasoning", "code", "review", "long_context", "documents"], 4.00, 20.00),
    ("anthropic", "claude-fable-5-2", ["reasoning", "code", "review", "long_context", "documents"], None, None),
    ("gemini", "gemini-3.8-flash", ["vision", "long_context", "fast", "reasoning", "documents"], 0.75, 3.75),
    ("deepseek", "deepseek-v4-flash", ["fast", "cheap", "code", "reasoning"], 0.14, 1.32),
    ("deepseek", "deepseek-v4-pro", ["reasoning", "code", "long_context"], 1.32, 3.96),
    ("xai", "grok-4.7", ["reasoning", "code", "writing", "web"], 2.00, 6.00),
    ("perplexity", "sonar", ["web", "fast", "cheap"], 1.00, 1.00),
    ("perplexity", "sonar-pro", ["web", "research"], 3.00, 15.00),
    ("fixture", "fixture-echo", ["fixture"], 0.0, 0.0),
] + [(pid, pid.removesuffix("_web") + "-chat", ["general", "writing", "reasoning", "code", "review", "synthesis", "chat_session"], 0.0, 0.0) for pid in SESSIONS]

# Only in the claude.ai edition: Claude reached through the page's own capability, no key, billed to the viewer's plan.
PAGE_PROVIDER = ("claude_page", "claude_page", "Claude (through claude.ai)", "", 0, "Claude via this claude.ai page: no key, your Claude plan", "claude-page-default")
PAGE_MODELS = [
    ("claude_page", "claude-page-default", ["reasoning", "code", "review", "writing", "long_context", "documents", "planning", "synthesis"], 0.0, 0.0),
    ("claude_page", "claude-page-quick", ["fast", "cheap", "writing"], 0.0, 0.0),
    ("claude_page", "claude-page-complex", ["reasoning", "code", "review", "long_context", "planning"], 0.0, 0.0),
]


def edition() -> str:
    return os.environ.get("NEXUS_EDITION", "local")


NOT_CHAT = re.compile(r"embed|whisper|tts|transcribe|audio|realtime|image|dall-e|moderation|search-preview|sora|vision-preview|guard|rerank", re.I)


class Registry:
    def __init__(self, db: Database, secrets: SecretStore, client: httpx.AsyncClient | None = None):
        self.db = db
        self.secrets = secrets
        self.client = client or httpx.AsyncClient(follow_redirects=False)
        self.seed()

    def seed(self) -> None:
        t = now()
        page = edition() == "claude"
        with self.db.tx() as c:
            for pid, kind, label, url, local, role, default in CATALOG + ([PAGE_PROVIDER] if page else []):
                c.execute(
                    "INSERT OR IGNORE INTO providers(provider_id, kind, label, base_url, is_local, role, default_model, created_at, status) VALUES (?,?,?,?,?,?,?,?,?)",
                    (pid, kind, label, url, local, role, default, t, "untested" if kind in {"fixture", "ollama", "relay"} else "not_configured"),
                )
            for pid, mid, caps, pin, pout in MODEL_SEEDS + (PAGE_MODELS if page else []):
                c.execute(
                    "INSERT OR IGNORE INTO models(provider_id, model_id, label, capabilities, input_per_mtok, output_per_mtok, price_source) VALUES (?,?,?,?,?,?,?)",
                    (pid, mid, mid, json.dumps(caps), pin, pout, "catalog" if pin is not None else "unknown"),
                )
                if pin is not None:  # a newer catalog price replaces an older one, never one you typed
                    c.execute(
                        "UPDATE models SET input_per_mtok = ?, output_per_mtok = ?, price_source = 'catalog' "
                        "WHERE provider_id = ? AND model_id = ? AND price_source != 'user'",
                        (pin, pout, pid, mid),
                    )
            for pid, old, new in (("openai", "gpt-5.5", "gpt-6-sol"), ("deepseek", "deepseek-chat", "deepseek-v4-flash")):
                c.execute("UPDATE providers SET default_model = ? WHERE provider_id = ? AND default_model = ?", (new, pid, old))

    # --------------------------------------------------------------------------------------------------- lookups
    def row(self, pid: str) -> dict:
        r = self.db.one("SELECT * FROM providers WHERE provider_id = ?", (pid,))
        if not r:
            raise ProviderError("not_configured", f"unknown provider {pid}")
        return r

    def secret_name(self, pid: str) -> str:
        return f"provider:{pid}"

    def get(self, pid: str) -> Provider:
        r = self.row(pid)
        key = self.secrets.get(self.secret_name(pid))
        if key is None and self.secrets.locked and self.secrets.has(self.secret_name(pid)):
            raise ProviderError("not_configured", f"{pid}: the key vault is locked; unlock it in the Model lab")
        kind = r["kind"]
        args = (pid, r["base_url"] or "", key, self.client)
        if kind == "anthropic":
            return Anthropic(*args, is_local=bool(r["is_local"]))
        if kind == "gemini":
            return Gemini(*args, is_local=bool(r["is_local"]))
        if kind == "fixture":
            return Fixture(*args, is_local=True)
        if kind == "claude_page":
            return ClaudePage(*args, is_local=False)
        if kind == "relay":
            return Relay(*args, is_local=False, hub=getattr(self, "relays", None), label=r["label"])
        if kind in CHAT_KINDS:
            if not r["base_url"]:
                raise ProviderError("not_configured", f"{pid}: set a base URL first")
            return OpenAICompatible(*args, flavor=kind, is_local=bool(r["is_local"]))
        raise ProviderError("not_configured", f"{pid} is not a chat provider")

    def providers(self) -> list[dict]:
        rows = self.db.q("SELECT * FROM providers ORDER BY rowid")
        for r in rows:
            r["has_key"] = self.secrets.has(self.secret_name(r["provider_id"]))
            r["key_hint"] = self.secrets.hint(self.secret_name(r["provider_id"])) if r["has_key"] else None
            r["needs_key"] = r["kind"] not in {"fixture", "ollama", "claude_page", "relay"}
            r["key_locked"] = r["has_key"] and self.secrets.locked
            r["chat"] = r["kind"] in CHAT_KINDS
            r["models"] = self.db.q("SELECT * FROM models WHERE provider_id = ? ORDER BY discovered, model_id", (r["provider_id"],))
            for m in r["models"]:
                m["capabilities"] = json.loads(m["capabilities"])
            calls = self.db.one(
                "SELECT COUNT(*) n, AVG(status = 'ok') ok, AVG(latency_ms) lat FROM (SELECT * FROM provider_calls WHERE provider_id = ? "
                "ORDER BY started_at DESC LIMIT 50)",
                (r["provider_id"],),
            )
            r["recent"] = calls
        return rows

    def usable(self) -> list[dict]:
        """Enabled chat providers with a key (or none needed) and their enabled models."""
        out = []
        for r in self.providers():
            if not r["chat"] or not r["enabled"]:
                continue
            if r["needs_key"] and not r["has_key"]:
                continue
            for m in r["models"]:
                if m["enabled"]:
                    out.append(
                        {
                            "provider_id": r["provider_id"],
                            "model_id": m["model_id"],
                            "kind": r["kind"],
                            "is_local": bool(r["is_local"]),
                            "capabilities": m["capabilities"],
                            "input_per_mtok": m["input_per_mtok"],
                            "output_per_mtok": m["output_per_mtok"],
                            "price_source": m["price_source"],
                            "benchmark": m["benchmark"],
                            "default": m["model_id"] == r["default_model"],
                            "status": r["status"],
                        }
                    )
        return out

    def price(self, pid: str, mid: str) -> tuple[float | None, float | None, str]:
        m = self.db.one("SELECT input_per_mtok, output_per_mtok, price_source FROM models WHERE provider_id = ? AND model_id = ?", (pid, mid))
        if not m or m["input_per_mtok"] is None:
            return None, None, "unknown"
        return m["input_per_mtok"], m["output_per_mtok"], m["price_source"]

    # ---------------------------------------------------------------------------------------------- management
    def set_key(self, pid: str, key: str) -> None:
        self.row(pid)
        self.secrets.set(self.secret_name(pid), key)
        self.db.x("UPDATE providers SET status = 'untested', last_error = NULL WHERE provider_id = ?", (pid,))
        self.db.audit("user", "key.set", pid)

    def delete_key(self, pid: str) -> None:
        self.secrets.delete(self.secret_name(pid))
        self.db.x("UPDATE providers SET status = 'not_configured', enabled = 0 WHERE provider_id = ?", (pid,))
        self.db.audit("user", "key.delete", pid)

    def update(self, pid: str, **fields) -> None:
        allowed = {"enabled", "base_url", "default_model", "label"}
        sets = {k: v for k, v in fields.items() if k in allowed and v is not None}
        if "base_url" in sets and sets["base_url"] and not re.match(r"^https?://", sets["base_url"]):
            raise ValueError("base URL must start with http:// or https://")
        if sets:
            self.db.x(f"UPDATE providers SET {', '.join(f'{k} = ?' for k in sets)} WHERE provider_id = ?", (*sets.values(), pid))
            self.db.audit("user", "provider.update", pid, json.dumps({k: v for k, v in sets.items() if k != "base_url"}))

    def update_model(self, pid: str, mid: str, **fields) -> None:
        cur = self.db.one("SELECT * FROM models WHERE provider_id = ? AND model_id = ?", (pid, mid))
        if not cur:
            self.db.x("INSERT INTO models(provider_id, model_id, label) VALUES (?,?,?)", (pid, mid, mid))
        sets = {}
        for k in ("enabled", "input_per_mtok", "output_per_mtok", "benchmark", "context_window"):
            if k in fields and fields[k] is not None:
                sets[k] = fields[k]
        if "capabilities" in fields and fields["capabilities"] is not None:
            sets["capabilities"] = json.dumps(fields["capabilities"])
        if "input_per_mtok" in sets or "output_per_mtok" in sets:
            sets["price_source"] = "user"
        if sets:
            self.db.x(f"UPDATE models SET {', '.join(f'{k} = ?' for k in sets)} WHERE provider_id = ? AND model_id = ?", (*sets.values(), pid, mid))

    async def test(self, pid: str) -> dict:
        """Real connection test: list the provider's models (or one tiny billed call where no list exists)."""
        try:
            p = self.get(pid)
            res = await p.test()
            models = await p.list_models() if pid != "perplexity" else []
            self._store_models(pid, models)
            self.db.x("UPDATE providers SET status = 'connected', last_test_at = ?, last_error = NULL, enabled = 1 WHERE provider_id = ?", (now(), pid))
            self.db.audit("user", "provider.test", pid, "ok")
            return {"ok": True, **res}
        except ProviderError as e:
            self.db.x("UPDATE providers SET status = 'error', last_test_at = ?, last_error = ? WHERE provider_id = ?", (now(), e.public(), pid))
            self.db.audit("user", "provider.test", pid, f"error {e.kind}")
            return {"ok": False, "error": e.public(), "kind": e.kind}
        except httpx.HTTPError as e:
            msg = f"network error: {type(e).__name__}"
            self.db.x("UPDATE providers SET status = 'error', last_test_at = ?, last_error = ? WHERE provider_id = ?", (now(), msg, pid))
            return {"ok": False, "error": msg, "kind": "network"}

    def _store_models(self, pid: str, models: list[dict]) -> None:
        chat = [m for m in models if not NOT_CHAT.search(m["model_id"])]
        with self.db.tx() as c:
            for m in chat[:400]:
                pin, pout = m.get("input_per_mtok"), m.get("output_per_mtok")
                c.execute(
                    "INSERT INTO models(provider_id, model_id, label, context_window, input_per_mtok, output_per_mtok, price_source, discovered, enabled) "
                    "VALUES (?,?,?,?,?,?,?,1,0) ON CONFLICT(provider_id, model_id) DO UPDATE SET discovered = 1, "
                    "context_window = COALESCE(excluded.context_window, models.context_window), "
                    "input_per_mtok = CASE WHEN models.price_source = 'user' THEN models.input_per_mtok "
                    "ELSE COALESCE(excluded.input_per_mtok, models.input_per_mtok) END, "
                    "output_per_mtok = CASE WHEN models.price_source = 'user' THEN models.output_per_mtok "
                    "ELSE COALESCE(excluded.output_per_mtok, models.output_per_mtok) END, "
                    "price_source = CASE WHEN models.price_source = 'user' THEN 'user' "
                    "WHEN excluded.input_per_mtok IS NOT NULL THEN 'catalog' ELSE models.price_source END",
                    (pid, m["model_id"], m.get("label") or m["model_id"], m.get("context_window"), pin, pout, "catalog" if pin is not None else "unknown"),
                )
            names = {m["model_id"] for m in chat}
            default = self.db.val("SELECT default_model FROM providers WHERE provider_id = ?", (pid,))
            if names and default not in names:
                pick = sorted(names)[0]
                c.execute("UPDATE providers SET default_model = ? WHERE provider_id = ?", (pick, pid))
                c.execute("UPDATE models SET enabled = 1 WHERE provider_id = ? AND model_id = ?", (pid, pick))
            if default in names:
                c.execute("UPDATE models SET enabled = 1 WHERE provider_id = ? AND model_id = ?", (pid, default))
