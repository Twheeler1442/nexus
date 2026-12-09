"""The local API: REST for everything, a WebSocket for live events and streamed text, and the interface itself.

Security defaults: binds to 127.0.0.1; every /api route needs the token from ~/.nexus/api.token (injected into the page
only for loopback clients); the Host header must be this machine (blocks DNS rebinding); WebSocket origins must match;
no CORS. Secrets are write-only. OpenAPI documentation is served at /api/docs.
"""

from __future__ import annotations

import asyncio
import hmac
import ipaddress
import json
import mimetypes
import os
import re
from pathlib import Path
from typing import Any, Literal

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__, capture, ops
from .app import Nexus
from .config import api_token
from .db import new_id, now
from .documents import Unsupported
from .migrate import migrate
from .orchestrator import MODES, Options
from .providers.base import ProviderError
from .routing import DEFAULT_WEIGHTS, TIER_LABEL, BudgetBlocked, classify, want_tier
from .status import register

WEB = Path(__file__).resolve().parent / "web"

SETTINGS_SCHEMA: dict[str, type | tuple] = {
    "assistant.name": str,
    "assistant.tone": str,
    "assistant.instructions": str,
    "capture.mode": ("off", "review", "auto_stated"),
    "capture.sensitive": bool,
    "capture.excluded_topics": list,
    "memory.enabled": bool,
    "budget.daily_usd": float,
    "budget.monthly_usd": float,
    "budget.per_task_usd": float,
    "budget.max_calls_per_task": int,
    "budget.max_concurrency": int,
    "budget.assumed_in_per_mtok": float,
    "budget.assumed_out_per_mtok": float,
    "routing.weights": dict,
    "routing.preferences": dict,
    "routing.pins": dict,
    "routing.prefer_free": bool,
    "relay.dedicated_windows": bool,
    "council.max_models": int,
    "council.critique_rounds": int,
    "rag.chunk_chars": int,
    "rag.overlap": int,
    "rag.top_k": int,
    "rag.max_context_chars": int,
    "retention.events_days": int,
    "voice.engine": ("browser", "elevenlabs"),
    "voice.voice_id": str,
    "voice.model_id": str,
    "voice.stability": float,
    "voice.similarity": float,
    "voice.speed": float,
    "voice.stt": ("browser", "openai", "elevenlabs"),
    "ui.prefs": dict,
}
LIMITS = {
    "budget.daily_usd": (0, 1000),
    "budget.monthly_usd": (0, 10000),
    "budget.per_task_usd": (0, 100),
    "budget.max_calls_per_task": (1, 40),
    "budget.max_concurrency": (1, 8),
    "council.max_models": (2, 4),
    "council.critique_rounds": (0, 1),
    "rag.top_k": (1, 30),
    "rag.chunk_chars": (200, 4000),
    "rag.max_context_chars": (500, 60000),
    "voice.speed": (0.7, 1.2),
    "voice.stability": (0, 1),
    "voice.similarity": (0, 1),
}


# ------------------------------------------------------------------------------------------------------ bodies
class CostEstimateIn(BaseModel):
    prompts_per_day: int = Field(default=50, ge=0, le=100000)
    input_tokens: int = Field(default=2000, ge=0, le=2_000_000)
    output_tokens: int = Field(default=1000, ge=0, le=500_000)
    calls_per_prompt: int = Field(default=1, ge=1, le=40)
    days: int = Field(default=30, ge=1, le=366)


class ChatIn(BaseModel):
    text: str = Field(default="", max_length=60000)
    conversation_id: str | None = None
    mode: str = "auto"
    provider_id: str | None = None
    model_id: str | None = None
    agent_id: str | None = None
    params: dict[str, Any] = {}
    private: bool = False
    memory: bool = True
    exclude_ids: list[str] = []
    doc_ids: list[str] = []
    council: list[str] = []
    history: list[dict] = []
    budget_usd: float | None = Field(default=None, ge=0, le=100)


class KeyIn(BaseModel):
    key: str = Field(min_length=8, max_length=500)


class ProviderPatch(BaseModel):
    enabled: bool | None = None
    base_url: str | None = None
    default_model: str | None = None
    label: str | None = None


class ModelPatch(BaseModel):
    enabled: bool | None = None
    input_per_mtok: float | None = Field(default=None, ge=0)
    output_per_mtok: float | None = Field(default=None, ge=0)
    capabilities: list[str] | None = None
    benchmark: float | None = Field(default=None, ge=0, le=100)
    context_window: int | None = None


class AttributeIn(BaseModel):
    category_id: str
    attribute_key: str = Field(min_length=1, max_length=80)
    value: Any
    value_type: Literal["text", "number", "boolean", "date", "list"] = "text"
    unit: str | None = None
    sensitivity: Literal["normal", "personal", "sensitive"] | None = None
    local_only: bool | None = None
    valid_from: str | None = None
    valid_to: str | None = None


class AttributePatch(BaseModel):
    value: Any = None
    value_type: Literal["text", "number", "boolean", "date", "list"] | None = None
    attribute_key: str | None = None
    unit: str | None = None
    sensitivity: Literal["normal", "personal", "sensitive"] | None = None
    local_only: bool | None = None
    category_id: str | None = None
    valid_from: str | None = None
    valid_to: str | None = None
    reason: str = "edited"


class StatusIn(BaseModel):
    status: Literal["proposed", "confirmed", "rejected", "archived"]
    reason: str = ""


class EntityIn(BaseModel):
    kind: Literal["person", "pet", "organization", "place", "skill", "tool", "interest", "topic", "other"]
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    relationship: str | None = None
    sensitivity: Literal["normal", "personal", "sensitive"] = "normal"
    local_only: bool = False


class EntityPatch(BaseModel):
    name: str | None = None
    description: str | None = None
    status: Literal["proposed", "confirmed", "rejected", "archived"] | None = None
    sensitivity: Literal["normal", "personal", "sensitive"] | None = None
    local_only: bool | None = None


class LinkIn(BaseModel):
    from_entity_id: str
    to_entity_id: str
    relationship: str = Field(min_length=1, max_length=60)


class ContextLinkIn(BaseModel):
    relationship: str = Field(min_length=1, max_length=60)
    attribute_id: str | None = None
    entity_id: str | None = None
    goal_id: str | None = None
    project_id: str | None = None
    memory_id: str | None = None
    document_id: str | None = None
    target_entity_id: str | None = None


class GoalIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = ""
    horizon: Literal["short", "long"] = "short"
    priority: int = Field(default=3, ge=1, le=5)
    deadline: str | None = None
    project_id: str | None = None
    status: Literal["proposed", "active", "paused", "done", "dropped"] = "active"


class ProjectIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = ""
    priority: int = Field(default=3, ge=1, le=5)
    deadline: str | None = None
    local_only: bool = False
    status: Literal["active", "paused", "done", "dropped"] = "active"


class RowPatch(BaseModel):
    title: str | None = None
    description: str | None = None
    status: str | None = None
    priority: int | None = None
    deadline: str | None = None
    horizon: str | None = None
    project_id: str | None = None
    local_only: bool | None = None


class PermissionIn(BaseModel):
    grantee: str = Field(min_length=1, max_length=80)
    effect: Literal["allow", "deny"] = "allow"
    attribute_id: str | None = None
    category_id: str | None = None
    purpose: str = "any"
    expires_at: str | None = None


class MemoryIn(BaseModel):
    content: str = Field(min_length=1, max_length=4000)
    kind: Literal["episodic", "semantic", "procedural", "project", "shared"] = "semantic"
    importance: float = Field(default=0.6, ge=0, le=1)
    local_only: bool = False
    sensitivity: Literal["normal", "personal", "sensitive"] = "normal"
    project_id: str | None = None
    expires_at: str | None = None


class MemoryPatch(BaseModel):
    content: str | None = None
    kind: str | None = None
    importance: float | None = None
    status: Literal["active", "archived"] | None = None
    local_only: bool | None = None
    sensitivity: str | None = None
    expires_at: str | None = None


class SqlIn(BaseModel):
    sql: str = Field(min_length=1, max_length=20000)


class QuestionIn(BaseModel):
    question: str = Field(min_length=3, max_length=2000)


class ApprovalIn(BaseModel):
    approve: bool


class ValidateIn(BaseModel):
    validation: Literal["unverified", "verified", "rejected"]


class SpeakIn(BaseModel):
    text: str = Field(min_length=1, max_length=5000)
    trace_id: str | None = None
    task_id: str | None = None


class AgentIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    role: str = ""
    provider_id: str | None = None
    model_id: str | None = None
    instructions: str = ""
    categories: list[str] = []
    budget_usd: float | None = Field(default=None, ge=0, le=100)
    autonomy: Literal["manual", "assisted", "supervised"] = "assisted"
    enabled: bool = True


class ParamProfileIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    params: dict[str, Any] = {}
    routing: dict[str, Any] = {}
    is_default: bool = False


class DocPatch(BaseModel):
    local_only: bool | None = None
    sensitivity: Literal["normal", "personal", "sensitive"] | None = None


class BackupIn(BaseModel):
    encrypt: bool = True


class ConfirmIn(BaseModel):
    confirm: str


class AgentModelIn(BaseModel):
    provider_id: str | None = None
    model_id: str | None = None


class RelayAnswerIn(BaseModel):
    text: str = Field(min_length=1, max_length=400_000)


class SessionsOpenIn(BaseModel):
    provider_ids: list[str] = Field(min_length=1, max_length=10)
    dedicated: bool = False  # each chat in its own window that keeps its own sign-in (a browser session manager)


class OAuthIn(BaseModel):
    code: str = Field(min_length=4, max_length=2000)
    verifier: str = Field(min_length=43, max_length=128)


class VaultIn(BaseModel):
    passphrase: str = Field(min_length=1, max_length=500)


MAX_BACKUP = 500 * 1024 * 1024
mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("text/javascript", ".mjs")


# --------------------------------------------------------------------------------------------------------- app
def create_app(home: str | Path | None = None, host: str = "127.0.0.1", nexus: Nexus | None = None) -> FastAPI:
    nx = nexus or Nexus(home, host=host)
    token = api_token(nx.paths)
    allowed_hosts = {"localhost", "127.0.0.1", "[::1]", "::1", "testserver", host} | {
        h.strip() for h in os.environ.get("NEXUS_ALLOWED_HOSTS", "").split(",") if h.strip()
    }
    app = FastAPI(title="NEXUS", version=__version__, docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None)
    app.state.nexus = nx
    app.state.token = token

    def host_ok(h: str | None) -> bool:
        name = (h or "").rsplit(":", 1)[0] if not (h or "").startswith("[") else (h or "").split("]")[0] + "]"
        return name in allowed_hosts or host in ("0.0.0.0", "::")

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if not host_ok(request.headers.get("host")):
            return JSONResponse({"detail": "unexpected Host header"}, status_code=400)
        p = request.url.path
        if p.startswith("/api/") and p not in ("/api/health", "/api/docs", "/api/openapi.json"):
            sent = request.headers.get("x-nexus-token") or request.query_params.get("token") or ""
            if not hmac.compare_digest(sent, token):
                return JSONResponse({"detail": "missing or wrong API token"}, status_code=401)
        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        if p == "/" or p.endswith(".html"):
            resp.headers["Content-Security-Policy"] = (
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
                "media-src 'self' data: blob:; connect-src 'self' ws: wss:; font-src 'self'; frame-ancestors 'none'"
            )
        return resp

    def err(e: Exception, code: int = 400):
        raise HTTPException(code, str(e)[:400])

    # ------------------------------------------------------------------------------------------------ page
    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request):
        html = (WEB / "index.html").read_text()
        client = request.client.host if request.client else ""
        try:
            loopback = ipaddress.ip_address(client).is_loopback
        except ValueError:
            loopback = client in ("testclient", "localhost")
        tok = token if loopback else ""
        return html.replace("</head>", f'<meta name="nexus-token" content="{tok}">\n</head>', 1)

    @app.get("/api/health")
    async def health():
        return {"ok": True, "version": __version__}

    @app.get("/api/state")
    async def state():
        provs = nx.registry.providers()
        return {
            "version": __version__,
            "assistant": nx.db.settings("assistant."),
            "modes": MODES,
            "budget": nx.budget.status(),
            "providers": [
                {k: p[k] for k in ("provider_id", "label", "kind", "role", "enabled", "status", "has_key", "is_local", "default_model", "chat", "needs_key")}
                for p in provs
            ],
            "usable": nx.registry.usable(),
            "review": nx.profile.review_queue()["total"],
            "counts": {
                "facts": nx.db.val("SELECT COUNT(*) FROM profile_attributes WHERE status = 'confirmed'"),
                "memories": nx.db.val("SELECT COUNT(*) FROM memories"),
                "documents": nx.db.val("SELECT COUNT(*) FROM documents"),
            },
            "settings": nx.db.settings(),
            "agents": nx.db.q("SELECT agent_id, name, role, provider_id, model_id FROM agents WHERE enabled = 1 ORDER BY name"),
            "secret_store": nx.secrets.describe(),
            "edition": nx.edition,
            "voice": nx.voice.status(),
            "running": list(nx.orchestrator.running.keys()),
            "pending_approvals": nx.db.q("SELECT * FROM approvals WHERE status = 'pending' ORDER BY created_at DESC"),
        }

    @app.get("/api/status-register")
    async def status_register():
        return register(nx.registry.providers())

    # --------------------------------------------------------------------------------------------- events
    @app.websocket("/ws")
    async def ws(websocket: WebSocket):
        origin = websocket.headers.get("origin")
        if not host_ok(websocket.headers.get("host")) or (origin and not host_ok(re.sub(r"^https?://", "", origin))):
            await websocket.close(code=4403)
            return
        if not hmac.compare_digest(websocket.query_params.get("token", ""), token):
            await websocket.close(code=4401)
            return
        await websocket.accept()
        q = nx.bus.subscribe()
        try:
            await websocket.send_json({"kind": "hello", "recent": nx.bus.recent(150)})
            while True:
                msg = await q.get()
                await websocket.send_json(msg)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            nx.bus.unsubscribe(q)

    @app.get("/api/events/recent")
    async def recent(limit: int = Query(200, ge=1, le=2000)):
        return nx.bus.recent(limit)

    @app.get("/api/traces")
    async def traces(limit: int = Query(50, ge=1, le=500)):
        return nx.bus.traces(limit)

    @app.get("/api/traces/{trace_id}")
    async def trace(trace_id: str):
        return nx.bus.trace(trace_id)

    # ----------------------------------------------------------------------------------------------- chat
    @app.post("/api/chat")
    async def chat(body: ChatIn):
        text = body.text
        if not text.strip():
            if body.mode != "learn":
                err(ValueError("type a message first"))
            text = capture.LEARN_PROMPT  # Learn about me: the standard question, unless you wrote your own
        try:
            opts = Options(**body.model_dump(exclude={"text", "conversation_id"}))
            return await nx.orchestrator.submit(text, opts, body.conversation_id)
        except ValueError as e:
            err(e)

    @app.post("/api/route")
    async def route_preview(body: QuestionIn):
        kind, reasons = classify(body.question)
        want, why = want_tier(kind, body.question)
        ranked = nx.router.rank(kind, request_chars=len(body.question) + 3000, want=want)
        return {
            "kind": kind,
            "reasons": reasons,
            "tier": {"want": want, "reason": why, "label": TIER_LABEL[want]},
            "weights": {**DEFAULT_WEIGHTS, **(nx.db.setting("routing.weights") or {})},
            "ranking": [{"provider_id": c.provider_id, "model_id": c.model_id, "score": c.score, "parts": c.parts} for c in ranked],
        }

    @app.get("/api/tasks")
    async def tasks(limit: int = Query(50, ge=1, le=500)):
        return nx.db.q("SELECT * FROM tasks WHERE parent_task_id IS NULL ORDER BY created_at DESC LIMIT ?", (limit,))

    @app.get("/api/tasks/{task_id}")
    async def task(task_id: str):
        try:
            return nx.orchestrator.task(task_id)
        except KeyError:
            raise HTTPException(404, "no such task") from None

    @app.get("/api/tasks/{task_id}/context")
    async def task_context(task_id: str):
        return nx.context.used_for(task_id)

    @app.post("/api/tasks/{task_id}/cancel")
    async def cancel(task_id: str):
        return {"cancelled": nx.orchestrator.cancel(task_id)}

    @app.get("/api/conversations")
    async def conversations():
        return nx.db.q(
            "SELECT c.*, (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.conversation_id) AS messages FROM conversations c "
            "ORDER BY updated_at DESC LIMIT 200"
        )

    @app.get("/api/conversations/{cid}")
    async def conversation(cid: str):
        c = nx.db.one("SELECT * FROM conversations WHERE conversation_id = ?", (cid,))
        if not c:
            raise HTTPException(404, "no such conversation")
        c["messages"] = nx.db.q(
            "SELECT m.*, t.cost_usd, t.status AS task_status, t.trace_id FROM messages m LEFT JOIN tasks t USING (task_id) "
            "WHERE m.conversation_id = ? ORDER BY message_id",
            (cid,),
        )
        return c

    @app.delete("/api/conversations/{cid}")
    async def delete_conversation(cid: str):
        nx.db.x("DELETE FROM conversations WHERE conversation_id = ?", (cid,))
        nx.db.audit("user", "conversation.delete", cid)
        return {"deleted": cid}

    @app.get("/api/approvals")
    async def approvals(status: str = "pending"):
        return nx.db.q("SELECT a.*, t.plan, t.title FROM approvals a LEFT JOIN tasks t USING (task_id) WHERE a.status = ? ORDER BY a.created_at DESC", (status,))

    @app.post("/api/approvals/{approval_id}")
    async def decide(approval_id: str, body: ApprovalIn):
        try:
            return await nx.orchestrator.decide(approval_id, body.approve)
        except ValueError as e:
            err(e)

    # ------------------------------------------------------------------------------------------ providers
    @app.get("/api/providers")
    async def providers():
        return nx.registry.providers()

    @app.put("/api/providers/{pid}/key")
    async def set_key(pid: str, body: KeyIn):
        try:
            nx.registry.set_key(pid, body.key)
        except ProviderError as e:
            err(e, 404)
        except ValueError as e:
            err(e, 423)
        return {"ok": True, "hint": nx.secrets.hint(f"provider:{pid}")}

    @app.delete("/api/providers/{pid}/key")
    async def delete_key(pid: str):
        try:
            nx.registry.delete_key(pid)
        except ValueError as e:
            err(e, 423)
        return {"ok": True}

    # ------------------------------------------------------- chat sessions: the relay for keyless chatbots
    @app.get("/api/relays")
    async def relays():
        return nx.relays.list()

    @app.post("/api/relays/{rid}/answer")
    async def relay_answer(rid: str, body: RelayAnswerIn):
        try:
            nx.relays.answer(rid, body.text)
        except KeyError as e:
            err(e, 404)
        except ValueError as e:
            err(e)
        return {"ok": True}

    @app.post("/api/relays/{rid}/skip")
    async def relay_skip(rid: str):
        try:
            nx.relays.skip(rid)
        except KeyError as e:
            err(e, 404)
        return {"ok": True}

    @app.post("/api/sessions/open")
    async def sessions_open(body: SessionsOpenIn):
        """Local edition: open your chat sites in their own windows beside NEXUS, in your browser, with your sign-ins."""
        if nx.edition != "local":
            err(ValueError("open the chats from the page in this edition"))
        from .launch import open_window

        opened = []
        for pid in body.provider_ids:
            row = nx.db.one("SELECT label, base_url FROM providers WHERE provider_id = ? AND kind = 'relay'", (pid,))
            if row and str(row["base_url"]).startswith("https://"):
                profile = nx.paths.home / "sessions" / pid if body.dedicated else None
                how = open_window(row["base_url"], profile=profile, size="1100,900")
                opened.append({"label": row["label"], "how": how})
        return {"opened": [o["label"] for o in opened], "windows": opened, "dedicated": body.dedicated}

    @app.post("/api/providers/openrouter/oauth")
    async def openrouter_oauth(body: OAuthIn):
        """Connect OpenRouter without copying a key: exchange the one-time code from its sign-in page for a key."""
        try:
            r = await nx.client.post(
                "https://openrouter.ai/api/v1/auth/keys",
                json={"code": body.code.strip(), "code_verifier": body.verifier, "code_challenge_method": "S256"},
                timeout=20,
            )
        except httpx.HTTPError as e:
            err(ValueError(f"could not reach OpenRouter: {str(e)[:160]}"), 502)
        if r.status_code >= 400 or not (r.json() or {}).get("key"):
            err(ValueError(f"OpenRouter refused the code ({r.status_code}). Codes work once and expire after 10 minutes."), 400)
        try:
            nx.registry.set_key("openrouter", r.json()["key"])
        except ValueError as e:
            err(e, 423)
        nx.registry.update("openrouter", enabled=True)
        nx.db.audit("user", "provider.oauth", "openrouter", "connected")
        return await nx.registry.test("openrouter")

    # ------------------------------------------------------------------- key vault (browser editions only)
    @app.get("/api/vault")
    async def vault():
        return nx.secrets.vault_status()

    @app.post("/api/vault/setup")
    async def vault_setup(body: VaultIn):
        try:
            res = nx.secrets.vault_setup(body.passphrase)
        except ValueError as e:
            err(e)
        nx.db.audit("user", "vault.setup", None, "ok")
        return res

    @app.post("/api/vault/unlock")
    async def vault_unlock(body: VaultIn):
        try:
            res = nx.secrets.vault_unlock(body.passphrase)
        except ValueError as e:
            nx.db.audit("user", "vault.unlock", None, "refused")
            err(e, 403)
        nx.db.audit("user", "vault.unlock", None, "ok")
        return res

    @app.post("/api/vault/lock")
    async def vault_lock():
        return nx.secrets.vault_lock()

    @app.patch("/api/providers/{pid}")
    async def patch_provider(pid: str, body: ProviderPatch):
        try:
            nx.registry.update(pid, **body.model_dump())
        except ValueError as e:
            err(e)
        return nx.registry.row(pid)

    @app.post("/api/providers/{pid}/test")
    async def test_provider(pid: str):
        return await nx.registry.test(pid)

    @app.patch("/api/models/{pid}/{mid:path}")
    async def patch_model(pid: str, mid: str, body: ModelPatch):
        nx.registry.update_model(pid, mid, **body.model_dump())
        return nx.db.one("SELECT * FROM models WHERE provider_id = ? AND model_id = ?", (pid, mid))

    @app.get("/api/param-profiles")
    async def param_profiles():
        rows = nx.db.q("SELECT * FROM param_profiles ORDER BY is_default DESC, name")
        for r in rows:
            r["params"], r["routing"] = json.loads(r["params"]), json.loads(r["routing"])
        return rows

    @app.post("/api/param-profiles")
    async def add_param_profile(body: ParamProfileIn):
        pid = new_id("pp")
        with nx.db.tx() as c:
            if body.is_default:
                c.execute("UPDATE param_profiles SET is_default = 0")
            c.execute(
                "INSERT INTO param_profiles VALUES (?,?,?,?,?,?,?)",
                (pid, body.name, json.dumps(body.params), json.dumps(body.routing), int(body.is_default), now(), now()),
            )
        return {"profile_id": pid}

    @app.patch("/api/param-profiles/{pid}")
    async def patch_param_profile(pid: str, body: ParamProfileIn):
        with nx.db.tx() as c:
            if body.is_default:
                c.execute("UPDATE param_profiles SET is_default = 0")
            c.execute(
                "UPDATE param_profiles SET name = ?, params = ?, routing = ?, is_default = ?, updated_at = ? WHERE profile_id = ?",
                (body.name, json.dumps(body.params), json.dumps(body.routing), int(body.is_default), now(), pid),
            )
        return {"ok": True}

    @app.post("/api/param-profiles/{pid}/duplicate")
    async def dup_param_profile(pid: str):
        r = nx.db.one("SELECT * FROM param_profiles WHERE profile_id = ?", (pid,))
        if not r:
            raise HTTPException(404, "no such profile")
        nid = new_id("pp")
        name = f"{r['name']} copy"
        while nx.db.one("SELECT 1 FROM param_profiles WHERE name = ?", (name,)):
            name += "+"
        nx.db.x("INSERT INTO param_profiles VALUES (?,?,?,?,?,?,?)", (nid, name, r["params"], r["routing"], 0, now(), now()))
        return {"profile_id": nid}

    @app.delete("/api/param-profiles/{pid}")
    async def delete_param_profile(pid: str):
        nx.db.x("DELETE FROM param_profiles WHERE profile_id = ? AND is_default = 0", (pid,))
        return {"ok": True}

    @app.get("/api/budget")
    async def budget():
        return nx.budget.status()

    @app.get("/api/costs")
    async def costs(days: int = 30):
        return nx.budget.report(max(1, min(days, 365)))

    @app.post("/api/costs/estimate")
    async def costs_estimate(body: CostEstimateIn):
        return nx.budget.estimate_monthly(body.prompts_per_day, body.input_tokens, body.output_tokens, body.calls_per_prompt, body.days)

    # -------------------------------------------------------------------------------------------- settings
    @app.get("/api/settings")
    async def settings():
        return nx.db.settings()

    @app.patch("/api/settings")
    async def patch_settings(body: dict[str, Any]):
        for k, v in body.items():
            spec = SETTINGS_SCHEMA.get(k)
            if spec is None:
                raise HTTPException(400, f"unknown setting {k}")
            if isinstance(spec, tuple):
                if v not in spec:
                    raise HTTPException(400, f"{k} must be one of {', '.join(spec)}")
            elif spec is float:
                if not isinstance(v, (int, float)) or isinstance(v, bool):
                    raise HTTPException(400, f"{k} must be a number")
                v = float(v)
            elif not isinstance(v, spec) or (spec is int and isinstance(v, bool)):
                raise HTTPException(400, f"{k} must be {spec.__name__}")
            if k in LIMITS and not LIMITS[k][0] <= v <= LIMITS[k][1]:
                raise HTTPException(400, f"{k} must be between {LIMITS[k][0]} and {LIMITS[k][1]}")
            if k == "capture.excluded_topics":
                v = [str(x).strip()[:60] for x in v if str(x).strip()][:100]
            nx.db.set_setting(k, v)
            if not k.startswith("ui."):
                nx.db.audit("user", "setting.change", k)
        return nx.db.settings()

    # --------------------------------------------------------------------------------------------- profile
    P = nx.profile

    @app.get("/api/profile/summary")
    async def profile_summary():
        return P.summary()

    @app.get("/api/profile/categories")
    async def categories():
        return nx.db.q("SELECT * FROM profile_categories ORDER BY sort")

    @app.get("/api/profile/attributes")
    async def attributes(status: str | None = None, category: str | None = None, q: str | None = None):
        return P.list(status, category, q)

    @app.post("/api/profile/attributes")
    async def add_attribute(body: AttributeIn):
        try:
            return P.add_attribute(
                body.category_id,
                body.attribute_key,
                body.value,
                value_type=body.value_type,
                unit=body.unit,
                sensitivity=body.sensitivity,
                local_only=body.local_only,
                valid_from=body.valid_from,
                valid_to=body.valid_to,
                source={"source_type": "user_entry", "locator": "Profile editor"},
            )
        except ValueError as e:
            err(e)

    @app.get("/api/profile/attributes/{aid}")
    async def attribute(aid: str):
        try:
            return P.detail(aid)
        except KeyError:
            raise HTTPException(404, "no such attribute") from None

    @app.patch("/api/profile/attributes/{aid}")
    async def patch_attribute(aid: str, body: AttributePatch):
        try:
            d = body.model_dump()
            reason = d.pop("reason")
            return P.update(aid, "user", reason, **d)
        except (KeyError, ValueError) as e:
            err(e)

    @app.post("/api/profile/attributes/{aid}/status")
    async def attribute_status(aid: str, body: StatusIn):
        try:
            return P.set_status(aid, body.status, "user", body.reason)
        except (KeyError, ValueError) as e:
            err(e)

    @app.delete("/api/profile/attributes/{aid}")
    async def delete_attribute(aid: str):
        try:
            P.delete(aid)
        except KeyError:
            raise HTTPException(404, "no such attribute") from None
        return {"deleted": aid}

    @app.get("/api/profile/review")
    async def review():
        return P.review_queue()

    @app.get("/api/profile/graph")
    async def graph(proposed: bool = True):
        return P.graph(proposed)

    @app.get("/api/profile/timeline")
    async def timeline():
        return P.timeline()

    @app.get("/api/profile/entities")
    async def entities():
        rows = nx.db.q(
            "SELECT e.*, (SELECT relationship_type FROM profile_links l WHERE l.from_entity_id = 'ent_self' AND l.to_entity_id = e.entity_id) AS relationship "
            "FROM profile_entities e WHERE kind != 'self' ORDER BY kind, name"
        )
        return rows

    @app.post("/api/profile/entities")
    async def add_entity(body: EntityIn):
        return P.add_entity(
            body.kind,
            body.name,
            body.description,
            "confirmed",
            body.sensitivity,
            body.local_only,
            {"source_type": "user_entry", "locator": "Profile editor"},
            body.relationship,
        )

    @app.patch("/api/profile/entities/{eid}")
    async def patch_entity(eid: str, body: EntityPatch):
        return P.update_entity(eid, **body.model_dump())

    @app.delete("/api/profile/entities/{eid}")
    async def delete_entity(eid: str):
        try:
            P.delete_entity(eid)
        except ValueError as e:
            err(e)
        return {"deleted": eid}

    @app.post("/api/profile/links")
    async def add_link(body: LinkIn):
        try:
            return {"link_id": P.link_entities(body.from_entity_id, body.to_entity_id, body.relationship)}
        except Exception as e:
            err(e)

    @app.delete("/api/profile/links/{lid}")
    async def delete_link(lid: str):
        nx.db.x("DELETE FROM profile_links WHERE link_id = ?", (lid,))
        return {"deleted": lid}

    @app.post("/api/profile/context-links")
    async def add_context_link(body: ContextLinkIn):
        try:
            return P.add_context_link(**body.model_dump())
        except Exception as e:
            err(ValueError(f"invalid link: {e}"))

    @app.delete("/api/profile/context-links/{cid}")
    async def delete_context_link(cid: str):
        nx.db.x("DELETE FROM profile_context_links WHERE context_link_id = ?", (cid,))
        return {"deleted": cid}

    @app.get("/api/profile/goals")
    async def goals():
        return nx.db.q("SELECT g.*, p.title AS project FROM goals g LEFT JOIN projects p USING (project_id) ORDER BY g.status, g.priority, g.created_at")

    @app.post("/api/profile/goals")
    async def add_goal(body: GoalIn):
        return P.add_goal(body.title, body.horizon, body.status, body.priority, body.deadline, body.project_id, {"source_type": "user_entry"}, body.description)

    @app.patch("/api/profile/goals/{gid}")
    async def patch_goal(gid: str, body: RowPatch):
        return P.update_row("goals", "goal_id", gid, body.model_dump(), {"title", "description", "status", "priority", "deadline", "horizon", "project_id", "local_only"})

    @app.delete("/api/profile/goals/{gid}")
    async def delete_goal(gid: str):
        P.delete_row("goals", "goal_id", gid)
        return {"deleted": gid}

    @app.get("/api/profile/projects")
    async def projects():
        return nx.db.q("SELECT * FROM projects ORDER BY status, priority, created_at")

    @app.post("/api/profile/projects")
    async def add_project(body: ProjectIn):
        return P.add_project(body.title, body.description, body.status, body.priority, body.deadline, body.local_only)

    @app.patch("/api/profile/projects/{pid}")
    async def patch_project(pid: str, body: RowPatch):
        return P.update_row("projects", "project_id", pid, body.model_dump(), {"title", "description", "status", "priority", "deadline", "local_only"})

    @app.delete("/api/profile/projects/{pid}")
    async def delete_project(pid: str):
        P.delete_row("projects", "project_id", pid)
        return {"deleted": pid}

    @app.get("/api/profile/permissions")
    async def permissions():
        return nx.db.q("SELECT * FROM profile_permissions ORDER BY created_at DESC")

    @app.post("/api/profile/permissions")
    async def add_permission(body: PermissionIn):
        if bool(body.attribute_id) == bool(body.category_id):
            raise HTTPException(400, "give exactly one of attribute_id or category_id")
        return P.add_permission(body.grantee, body.effect, body.attribute_id, body.category_id, body.purpose, body.expires_at)

    @app.delete("/api/profile/permissions/{pid}")
    async def delete_permission(pid: str):
        nx.db.x("DELETE FROM profile_permissions WHERE permission_id = ?", (pid,))
        nx.db.audit("user", "permission.delete", pid)
        return {"deleted": pid}

    # ---------------------------------------------------------------------------------------------- memory
    @app.get("/api/memories")
    async def memories(q: str | None = None):
        return nx.memory.list(q)

    @app.post("/api/memories")
    async def add_memory(body: MemoryIn):
        return nx.memory.add(
            body.content,
            body.kind,
            body.importance,
            {"source_type": "user_entry", "locator": "Memory editor"},
            body.local_only,
            body.sensitivity,
            body.project_id,
            body.expires_at,
        )

    @app.patch("/api/memories/{mid}")
    async def patch_memory(mid: str, body: MemoryPatch):
        return nx.memory.update(mid, **body.model_dump())

    @app.delete("/api/memories/{mid}")
    async def delete_memory(mid: str):
        nx.memory.delete(mid)
        return {"deleted": mid}

    @app.get("/api/search")
    async def search(q: str, types: str = "attribute,entity,goal,project,memory,chunk,finding", k: int = Query(12, ge=1, le=50)):
        hits = nx.index.search(q, [t for t in types.split(",") if t], k)
        for h in hits:
            it = nx.context.load(h["item_type"], h["item_id"], h["score"], h["via"])
            h["text"] = it.text if it else None
            h["label"] = it.label if it else None
        return hits

    # ------------------------------------------------------------------------------------------- documents
    @app.post("/api/documents")
    async def upload(file: UploadFile = File(...), local_only: bool = Form(False), sensitivity: str = Form("normal")):
        data = await file.read()
        try:
            doc = await asyncio.to_thread(
                nx.documents.ingest, file.filename or "upload", data, local_only, sensitivity if sensitivity in ("normal", "personal", "sensitive") else "normal"
            )
        except Unsupported as e:
            err(e, 415)
        except Exception as e:
            err(ValueError(f"could not read the file: {type(e).__name__}: {str(e)[:200]}"), 422)
        tr = new_id("trc")
        nx.bus.emit(
            "documents.parse",
            "ui",
            "documents",
            trace_id=tr,
            chunks=doc.get("chunks"),
            status=doc["status"] if doc["status"] != "failed" else "error",
            bytes=doc["size_bytes"],
            tables=len((doc.get("dataset_table") or "").split(",")) if doc.get("dataset_table") else 0,
        )
        nx.bus.emit("documents.index", "documents", "vector", trace_id=tr, chunks=doc.get("chunks"))
        if doc.get("dataset_table"):
            nx.bus.emit("db.write", "documents", "database", trace_id=tr, tables=doc["dataset_table"])
        return doc

    @app.get("/api/documents")
    async def documents():
        return nx.documents.list()

    @app.get("/api/documents/{did}")
    async def document(did: str, q: str | None = None):
        try:
            d = nx.documents.get(did)
        except KeyError:
            raise HTTPException(404, "no such document") from None
        d["chunk_list"] = nx.documents.chunks(did, q)
        return d

    @app.patch("/api/documents/{did}")
    async def patch_document(did: str, body: DocPatch):
        return nx.documents.update(did, body.local_only, body.sensitivity)

    @app.delete("/api/documents/{did}")
    async def delete_document(did: str):
        try:
            nx.documents.delete(did)
        except KeyError:
            raise HTTPException(404, "no such document") from None
        return {"deleted": did}

    # -------------------------------------------------------------------------------------------- research
    @app.get("/api/research")
    async def research_runs():
        return nx.research.runs()

    @app.get("/api/research/{run_id}")
    async def research_run(run_id: str):
        try:
            return nx.research.run(run_id)
        except KeyError:
            raise HTTPException(404, "no such run") from None

    @app.post("/api/research/findings/{fid}/validate")
    async def validate(fid: str, body: ValidateIn):
        return nx.research.validate(fid, body.validation)

    @app.post("/api/research/findings/{fid}/memory")
    async def finding_memory(fid: str):
        try:
            return nx.research.to_memory(fid)
        except KeyError:
            raise HTTPException(404, "no such finding") from None

    @app.delete("/api/research/{run_id}")
    async def delete_run(run_id: str):
        nx.research.delete_run(run_id)
        return {"deleted": run_id}

    # -------------------------------------------------------------------------------------------- database
    @app.get("/api/db/schema")
    async def db_schema():
        return ops.schema(nx.db)

    @app.get("/api/db/table/{name}")
    async def db_table(name: str, page: int = 0, size: int = 50, sort: str | None = None, desc: bool = False, q: str | None = None):
        try:
            return ops.table_rows(nx.db, name, page, size, sort, desc, q)
        except ValueError as e:
            err(e, 404)

    @app.post("/api/db/query")
    async def db_query(body: SqlIn):
        tr = new_id("trc")
        try:
            res = await asyncio.to_thread(ops.run_sql, nx.db, body.sql)
        except ValueError as e:
            nx.bus.emit("db.query", "ui", "database", trace_id=tr, status="error")
            err(e)
        nx.bus.emit("db.query", "ui", "database", trace_id=tr, duration_ms=res["ms"], rows=len(res["rows"]))
        nx.bus.emit("db.result", "database", "ui", trace_id=tr, rows=len(res["rows"]))
        return res

    @app.get("/api/db/history")
    async def db_history():
        return nx.db.q("SELECT * FROM query_history ORDER BY query_id DESC LIMIT 100")

    @app.post("/api/db/nl")
    async def db_nl(body: QuestionIn):
        prompt = (
            f"SQLite schema (table and column names only):\n{ops.schema_prompt(nx.db)}\n\nWrite one read-only SQLite SELECT query that answers: {body.question}\n"
            "Return only the SQL, no explanation, no code fences."
        )
        try:
            res = await nx.orchestrator.tool_call(f"SQL for: {body.question}", prompt, kind="code", purpose="nl2sql")
        except (ProviderError, BudgetBlocked) as e:
            err(e)
        sql = re.sub(r"^```\w*\s*|\s*```$", "", res["text"].strip()).strip()
        return {
            "sql": sql,
            "provider_id": res["provider_id"],
            "model_id": res["model_id"],
            "fixture": res["fixture"],
            "note": "Generated by a model from table and column names only. Review it before running; the console is read-only.",
        }

    # --------------------------------------------------------------------------------------------- privacy
    @app.get("/api/privacy")
    async def privacy():
        return ops.privacy(nx.db, nx.registry.providers(), nx.secrets, nx.host)

    @app.post("/api/privacy/delete-all")
    async def delete_all(body: ConfirmIn):
        if body.confirm != "DELETE MY DATA":
            raise HTTPException(400, 'type "DELETE MY DATA" to confirm')
        with nx.db.tx() as c:
            for t in (
                "profile_attributes",
                "attribute_versions",
                "profile_links",
                "profile_context_links",
                "profile_permissions",
                "goals",
                "projects",
                "memories",
                "messages",
                "conversations",
                "document_chunks",
                "documents",
                "research_findings",
                "research_runs",
                "context_usage",
                "profile_sources",
                "embeddings",
                "search_fts",
                "events",
                "approvals",
                "provider_calls",
                "tasks",
                "query_history",
            ):
                c.execute(f"DELETE FROM {t}")
            c.execute("DELETE FROM profile_entities WHERE kind != 'self'")
            for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'data_%'").fetchall():
                c.execute(f'DROP TABLE "{r[0]}"')
        for f in nx.paths.files.glob("*"):
            f.unlink(missing_ok=True)
        nx.index._cache.clear()
        nx.db.audit("user", "privacy.delete_all", "", "all personal data deleted")
        return {"ok": True}

    @app.get("/api/export")
    async def export():
        data = await asyncio.to_thread(ops.export_zip, nx.db)
        nx.db.audit("user", "export", "", f"{len(data)} bytes")
        return Response(data, media_type="application/zip", headers={"Content-Disposition": 'attachment; filename="nexus-export.zip"'})

    @app.get("/api/backups")
    async def backups():
        return ops.list_backups(nx.paths.backups)

    @app.post("/api/backups")
    async def make_backup(body: BackupIn):
        return await asyncio.to_thread(ops.backup, nx.db, nx.paths.backups, nx.secrets, body.encrypt)

    @app.post("/api/backups/upload")
    async def upload_backup(file: UploadFile = File(...)):
        """Bring a backup from another copy of NEXUS (the browser edition to this computer, or the reverse)."""
        data = await file.read(MAX_BACKUP + 1)
        if len(data) > MAX_BACKUP:
            err(ValueError("backup is larger than 500 MB"), 413)
        try:
            return await asyncio.to_thread(ops.import_backup, nx.paths.backups, file.filename or "", data, nx.secrets)
        except ValueError as e:
            err(e)

    @app.get("/api/backups/{name}/file")
    async def backup_file(name: str):
        try:
            path = ops.backup_path(nx.paths.backups, name)
        except ValueError as e:
            err(e, 404)
        return Response(path.read_bytes(), media_type="application/octet-stream", headers={"Content-Disposition": f'attachment; filename="{path.name}"'})

    @app.post("/api/backups/{name}/verify")
    async def verify(name: str):
        try:
            return await asyncio.to_thread(ops.verify_backup, nx.paths.backups, name, nx.secrets)
        except ValueError as e:
            err(e)

    @app.post("/api/backups/{name}/restore")
    async def restore(name: str):
        if nx.orchestrator.running:
            raise HTTPException(409, "wait for running tasks to finish")
        try:
            res = await asyncio.to_thread(ops.restore, nx.db, nx.paths.backups, name, nx.secrets)
        except ValueError as e:
            err(e)
        nx.index._cache.clear()
        return res

    @app.get("/api/system/metrics")
    async def metrics():
        return ops.metrics()

    # ----------------------------------------------------------------------------------------------- voice
    @app.get("/api/voice")
    async def voice():
        return nx.voice.status()

    @app.get("/api/voice/voices")
    async def voices():
        try:
            return await nx.voice.voices()
        except ProviderError as e:
            err(e)

    @app.post("/api/voice/speak")
    async def speak(body: SpeakIn):
        try:
            return await nx.voice.speak(body.text, body.trace_id, body.task_id)
        except ProviderError as e:
            err(e)

    @app.post("/api/voice/transcribe")
    async def transcribe(file: UploadFile = File(...), engine: str | None = Form(None)):
        data = await file.read()
        if len(data) > 25 * 1024 * 1024:
            raise HTTPException(413, "audio too long")
        try:
            return await nx.voice.transcribe(data, file.filename or "speech.webm", file.content_type or "audio/webm", engine)
        except ProviderError as e:
            err(e)

    # ---------------------------------------------------------------------------------------------- agents
    @app.get("/api/agents")
    async def agents():
        rows = nx.db.q("SELECT * FROM agents ORDER BY name")
        for r in rows:
            r["categories"] = json.loads(r["categories"])
        return rows

    @app.post("/api/agents")
    async def add_agent(body: AgentIn):
        aid = new_id("agt")
        try:
            nx.db.x(
                "INSERT INTO agents VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    aid,
                    body.name,
                    body.role,
                    body.provider_id,
                    body.model_id,
                    body.instructions,
                    json.dumps(body.categories),
                    body.budget_usd,
                    body.autonomy,
                    int(body.enabled),
                    now(),
                    now(),
                ),
            )
        except Exception as e:
            err(e)
        return {"agent_id": aid}

    @app.put("/api/agents/{aid}/model")
    async def agent_model(aid: str, body: AgentModelIn):
        """Assign the model an agent uses (or none: routed automatically)."""
        if not nx.db.one("SELECT 1 FROM agents WHERE agent_id = ?", (aid,)):
            err(KeyError("no such agent"), 404)
        if body.provider_id and not any(u["provider_id"] == body.provider_id and u["model_id"] == body.model_id for u in nx.registry.usable()):
            err(ValueError("that model is not connected"))
        nx.db.x("UPDATE agents SET provider_id = ?, model_id = ?, updated_at = ? WHERE agent_id = ?", (body.provider_id or None, body.model_id or None, now(), aid))
        return {"ok": True}

    @app.patch("/api/agents/{aid}")
    async def patch_agent(aid: str, body: AgentIn):
        nx.db.x(
            "UPDATE agents SET name=?, role=?, provider_id=?, model_id=?, instructions=?, categories=?, budget_usd=?, autonomy=?, enabled=?, updated_at=? "
            "WHERE agent_id = ?",
            (
                body.name,
                body.role,
                body.provider_id,
                body.model_id,
                body.instructions,
                json.dumps(body.categories),
                body.budget_usd,
                body.autonomy,
                int(body.enabled),
                now(),
                aid,
            ),
        )
        return {"ok": True}

    @app.delete("/api/agents/{aid}")
    async def delete_agent(aid: str):
        nx.db.x("DELETE FROM agents WHERE agent_id = ?", (aid,))
        return {"deleted": aid}

    # ------------------------------------------------------------------------------------------- migration
    @app.post("/api/migrate/mnemo")
    async def migrate_mnemo(file: UploadFile = File(...)):
        import tempfile

        suffix = ".json" if (file.filename or "").endswith(".json") else ".db"
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
            f.write(await file.read())
            path = f.name
        try:
            return await asyncio.to_thread(migrate, nx.profile, path)
        except Exception as e:
            err(ValueError(f"could not read that MNEMO file: {e}"))
        finally:
            Path(path).unlink(missing_ok=True)

    if WEB.exists():  # the browser editions serve the interface themselves
        app.mount("/", StaticFiles(directory=WEB), name="web")
    return app
