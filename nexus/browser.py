"""NEXUS inside a browser tab.

The browser editions run this same package under Pyodide (CPython compiled to WebAssembly) in a Web Worker. Nothing is
re-implemented for the browser: the FastAPI app is called in-process through ASGI, so every route, the context policy,
routing, budgets and events behave exactly as on a computer. What differs is wired here:

* HTTP to model providers goes through the browser's fetch (FetchTransport), streamed chunk by chunk. A request the
  browser refuses (the provider does not allow web pages to call it, CORS) fails with a "blocked" error that says so.
* Threads do not exist in WebAssembly, so the few calls that would use a worker thread run inline.
* Keys go to a passphrase vault (see secretstore.py); the database uses a rollback journal because the files are
  persisted to the browser's IndexedDB between sessions by the worker.
* On claude.ai the page can lend capabilities (asking Claude), installed through nexus.host.
"""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any

import httpx

from .providers.base import BLOCKED


def patch_threads() -> None:
    async def inline(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    asyncio.to_thread = inline  # type: ignore[assignment]
    import anyio.to_thread

    async def run_sync(func, *args, abandon_on_cancel=False, cancellable=None, limiter=None):
        return func(*args)

    anyio.to_thread.run_sync = run_sync  # type: ignore[assignment]


# ------------------------------------------------------------------------------------------------- fetch transport
DROP_REQUEST = {"host", "content-length", "connection", "accept-encoding", "user-agent", "keep-alive", "transfer-encoding"}
DROP_RESPONSE = {"content-encoding", "content-length", "transfer-encoding"}  # the browser already decoded the body


class FetchStream(httpx.AsyncByteStream):
    def __init__(self, reader: Any, read_timeout: float | None):
        self.reader = reader
        self.read_timeout = read_timeout

    async def __aiter__(self):
        while True:
            chunk = await asyncio.wait_for(asyncio.ensure_future(self.reader.read()), self.read_timeout)
            if chunk.done:
                break
            yield chunk.value.to_bytes()

    async def aclose(self) -> None:
        try:
            await self.reader.cancel()
        except Exception:
            pass


class FetchTransport(httpx.AsyncBaseTransport):
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        import js
        from pyodide.ffi import to_js

        body = await request.aread()
        headers = [[k, v] for k, v in request.headers.multi_items() if k.lower() not in DROP_REQUEST]
        ctrl = js.AbortController.new()
        init: dict[str, Any] = {"method": request.method, "headers": headers, "redirect": "manual", "credentials": "omit", "cache": "no-store", "signal": ctrl.signal}
        if body:
            init["body"] = to_js(body)
        t = request.extensions.get("timeout") or {}
        try:
            resp = await asyncio.wait_for(asyncio.ensure_future(js.fetch(str(request.url), to_js(init, dict_converter=js.Object.fromEntries))), t.get("connect") or 30)
        except asyncio.TimeoutError as e:
            ctrl.abort()
            raise httpx.ConnectTimeout("timed out", request=request) from e
        except Exception as e:  # a TypeError from fetch: CORS, mixed content, offline, blocked by policy
            raise httpx.ConnectError(
                f"{BLOCKED} the browser would not let this page reach {request.url.host}. Some providers do not accept calls "
                "from web pages; use NEXUS on your computer for this one, or reach the model through OpenRouter.",
                request=request,
            ) from e
        if resp.type == "opaqueredirect" or resp.status == 0:
            raise httpx.ConnectError(f"{BLOCKED} {request.url.host} answered with a redirect, which NEXUS does not follow", request=request)
        rh = [(str(e[0]), str(e[1])) for e in resp.headers.entries() if str(e[0]).lower() not in DROP_RESPONSE]
        stream = FetchStream(resp.body.getReader(), t.get("read") or 120) if resp.body else httpx.ByteStream(b"")
        return httpx.Response(resp.status, headers=rh, stream=stream, request=request)


# ------------------------------------------------------------------------------------------------------- page host
class JsHost:
    """Forwards capability calls to the page (the worker posts them to the main thread)."""

    def __init__(self, call_fn: Any, capabilities: list[str]):
        self.call_fn = call_fn
        self.caps = set(capabilities)

    def has(self, capability: str) -> bool:
        return capability in self.caps

    async def call(self, op: str, payload: dict, on_text=None) -> Any:
        from pyodide.ffi import create_proxy

        proxy = None
        if on_text is not None:

            def cb(text: str) -> None:
                r = on_text(str(text))
                if asyncio.iscoroutine(r):
                    asyncio.ensure_future(r)

            proxy = create_proxy(cb)
        try:
            raw = await self.call_fn(op, json.dumps(payload), proxy)
        except Exception as e:
            raise RuntimeError(str(e).replace("Error: ", "")[:300]) from e
        finally:
            if proxy is not None:
                proxy.destroy()
        return json.loads(str(raw)) if raw else None


# ---------------------------------------------------------------------------------------------------------- bridge
class Bridge:
    """In-process ASGI calls from the page's fetch and WebSocket shims."""

    HOST = "nexus.local"

    def __init__(self, edition: str, home: str = "/nexus", capabilities: list[str] | None = None, host_call: Any = None):
        os.environ.update(NEXUS_EDITION=edition, NEXUS_HOME=home, NEXUS_SECRET_BACKEND="vault", NEXUS_JOURNAL="DELETE")
        patch_threads()
        from . import host
        from .app import Nexus
        from .server import create_app

        if host_call is not None:
            host.install(JsHost(host_call, capabilities or []))
        client = httpx.AsyncClient(transport=FetchTransport(), follow_redirects=False)
        self.nx = Nexus(home, secret_backend="vault", client=client, host=self.HOST)
        self.app = create_app(home, host=self.HOST, nexus=self.nx)
        self.token = self.app.state.token
        self.sockets: dict[int, asyncio.Queue] = {}
        self.edition = edition

    def set_capabilities(self, capabilities: list) -> None:
        from . import host

        if isinstance(host.HOST, JsHost):
            host.HOST.caps = {str(c) for c in capabilities}

    async def start(self) -> dict:
        """First-run work that needs the event loop: mark the page's Claude as connected when the page offers it."""
        from . import host

        if self.edition == "claude" and host.available("sample"):
            row = self.nx.db.one("SELECT status FROM providers WHERE provider_id = 'claude_page'")
            if row and row["status"] != "connected":
                await self.nx.registry.test("claude_page")
        return self.summary()

    def summary(self) -> dict:
        import sys

        db = self.nx.db
        return {
            "python": sys.version.split()[0],
            "tables": db.val("SELECT COUNT(*) FROM sqlite_master WHERE type = 'table'"),
            "migration": db.val("SELECT MAX(version) FROM schema_migrations") if db.val("SELECT 1 FROM sqlite_master WHERE name = 'schema_migrations'") else None,
            "indexed": db.val("SELECT COUNT(*) FROM embeddings"),
            "facts": db.val("SELECT COUNT(*) FROM profile_attributes WHERE status = 'confirmed'"),
            "usable": len(self.nx.registry.usable()),
            "vault": self.nx.secrets.vault_status()["state"],
        }

    def _headers(self, pairs: list) -> list[tuple[bytes, bytes]]:
        out = [(str(k).lower().encode(), str(v).encode("latin-1", "replace")) for k, v in pairs if str(k).lower() not in ("host", "x-nexus-token")]
        return out + [(b"host", self.HOST.encode()), (b"x-nexus-token", self.token.encode())]

    async def http(self, method: str, url: str, headers_json: str, body: Any) -> dict:
        path, _, qs = url.partition("?")
        payload = body.to_bytes() if hasattr(body, "to_bytes") else bytes(body or b"")
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method.upper(),
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": qs.encode(),
            "root_path": "",
            "headers": self._headers(json.loads(headers_json or "[]")),
            "client": ("127.0.0.1", 0),
            "server": (self.HOST, 80),
        }
        done = asyncio.Event()
        sent = False

        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": payload, "more_body": False}
            await done.wait()
            return {"type": "http.disconnect"}

        out: dict[str, Any] = {"status": 500, "headers": [], "body": bytearray()}

        async def send(msg):
            if msg["type"] == "http.response.start":
                out["status"] = msg["status"]
                out["headers"] = [[k.decode("latin-1"), v.decode("latin-1")] for k, v in msg.get("headers", [])]
            elif msg["type"] == "http.response.body":
                out["body"] += msg.get("body", b"")
                if not msg.get("more_body"):
                    done.set()

        try:
            await self.app(scope, receive, send)
        finally:
            done.set()
        return {"status": out["status"], "headers": json.dumps(out["headers"]), "body": bytes(out["body"])}

    async def ws_open(self, cid: int, emit: Any) -> None:
        q: asyncio.Queue = asyncio.Queue()
        self.sockets[cid] = q
        scope = {
            "type": "websocket",
            "asgi": {"version": "3.0"},
            "scheme": "ws",
            "path": "/ws",
            "raw_path": b"/ws",
            "query_string": f"token={self.token}".encode(),
            "root_path": "",
            "headers": [(b"host", self.HOST.encode())],
            "client": ("127.0.0.1", 0),
            "server": (self.HOST, 80),
            "subprotocols": [],
        }
        await q.put({"type": "websocket.connect"})

        async def send(msg):
            t = msg["type"]
            if t == "websocket.accept":
                emit("open", "")
            elif t == "websocket.send":
                emit("message", msg.get("text") if msg.get("text") is not None else (msg.get("bytes") or b"").decode())
            elif t == "websocket.close":
                emit("close", str(msg.get("code", 1000)))

        async def run():
            try:
                await self.app(scope, q.get, send)
            finally:
                self.sockets.pop(cid, None)
                emit("close", "1000")

        asyncio.ensure_future(run())

    def ws_send(self, cid: int, text: str) -> None:
        if cid in self.sockets:
            self.sockets[cid].put_nowait({"type": "websocket.receive", "text": str(text)})

    def ws_close(self, cid: int) -> None:
        if cid in self.sockets:
            self.sockets[cid].put_nowait({"type": "websocket.disconnect", "code": 1000})
