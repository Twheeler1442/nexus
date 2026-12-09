"""HTTP API and the interface. One process, one person, everything on localhost.

    python -m mnemo serve            # http://127.0.0.1:7860

The interface is the same web app that runs the brain in a browser (mnemo/web). Served from here it finds
/api/health, uses the Python brain behind these routes, and keeps everything in the SQLite database in your data folder.
"""
from __future__ import annotations

import hmac
import os
import threading
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .mind import MindConfig, Mnemo

WEB = Path(__file__).resolve().parent / "web"
TABLES = {"beliefs", "people", "messages", "nodes", "links", "ratings", "guesses"}


class ChatIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class FeedbackIn(BaseModel):
    reply_id: str = Field(max_length=64)
    value: int = Field(ge=-1, le=1)


class ForgetIn(BaseModel):
    phrase: str = Field(min_length=2, max_length=200)


class NameIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)


class TeachIn(BaseModel):
    item: str = Field(min_length=1, max_length=60)
    verdict: str = Field(pattern="^(love|meh|hate)$")


class PreviewIn(BaseModel):
    text: str = Field(min_length=1, max_length=20000)
    name: str = Field(default="", max_length=40)


class FactIn(BaseModel):
    kind: str = Field(pattern="^(like|dislike|hobby|pain|goal|person|attribute)$")
    obj: str = Field(min_length=1, max_length=80)
    detail: str = Field(default="", max_length=40)
    sentence: str | None = Field(default=None, max_length=300)


class CommitIn(BaseModel):
    facts: list[FactIn] = Field(max_length=300)
    source: str = Field(default="another bot", max_length=40)


def create_app(data_dir: str | Path | None = None, use_llm: bool | None = None, mind: Mnemo | None = None,
               token: str | None = None) -> FastAPI:
    app = FastAPI(title="MNEMO", docs_url="/api/docs")
    token = token if token is not None else os.environ.get("MNEMO_TOKEN") or None

    @app.middleware("http")
    async def require_token(request: Request, call_next):
        """With MNEMO_TOKEN set (needed whenever the server listens beyond localhost), every API call must carry it."""
        if token and request.url.path.startswith("/api/") and not request.url.path.startswith("/api/docs") and request.url.path != "/api/health":
            given = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
            if not hmac.compare_digest(given, token):
                return JSONResponse({"detail": "missing or wrong token"}, status_code=401)
        return await call_next(request)

    m = mind or Mnemo(data_dir, MindConfig(use_llm=use_llm))
    lock = threading.Lock()
    app.state.mind = m

    def state(extra: dict | None = None) -> JSONResponse:
        return JSONResponse({**(extra or {}), "state": m.ui_snapshot()})

    def saved(out):
        if m.dir:
            m.save()
        return out

    @app.get("/", response_class=HTMLResponse)
    @app.get("/index.html", response_class=HTMLResponse)
    def index():  # the marker tells the page to use this brain instead of starting one in the browser
        return (WEB / "index.html").read_text().replace('<meta charset="utf-8">', '<meta charset="utf-8">\n<meta name="mnemo-backend" content="python">', 1)

    @app.get("/api/health")
    def health():
        return {"brain": "python", "name": m.name}

    @app.get("/api/state")
    def get_state():
        with lock:
            return JSONResponse(m.ui_snapshot())

    @app.post("/api/hatch")
    def hatch(body: NameIn):
        with lock:
            m.hatch(body.name)
            return JSONResponse(saved(m.ui_snapshot()))

    @app.post("/api/rename")
    def rename(body: NameIn):
        with lock:
            m.rename(body.name)
            return state()

    @app.post("/api/chat")
    def chat(body: ChatIn):
        with lock:
            out = m.chat(body.text.strip())
            return state(out)

    @app.post("/api/feedback")
    def feedback(body: FeedbackIn):
        with lock:
            r = m.feedback(body.reply_id, body.value)
            if not r["ok"]:
                raise HTTPException(404, "unknown reply")
            up = m.check_stage(__import__("time").time())
            return state({**r, "stageUp": up})

    @app.get("/api/reply/{rid}")
    def reply(rid: str):
        with lock:
            r = m.reply_info(rid)
            if r is None:
                raise HTTPException(404, "unknown reply")
            return r

    @app.get("/api/next")
    def next_item():
        with lock:
            return m.next_item()

    @app.get("/api/guess")
    def guess(item: str):
        with lock:
            return m.guess(item.strip().lower()[:60])

    @app.post("/api/teach")
    def teach(body: TeachIn):
        with lock:
            return state(m.teach(body.item.strip().lower(), body.verdict))

    @app.get("/api/belief/{fid}")
    def belief(fid: int):
        with lock:
            b = m.belief_detail(fid)
            if b is None:
                raise HTTPException(404, "unknown belief")
            return b

    @app.post("/api/belief/{fid}/correct")
    def correct(fid: int):
        with lock:
            a = m.correct_belief(fid)
            if a is None:
                raise HTTPException(404, "unknown belief")
            return state(a)

    @app.post("/api/forget")
    def forget(body: ForgetIn):
        with lock:
            return state(saved(m.forget(body.phrase)))

    @app.get("/api/complete")
    def complete(prefix: str = ""):
        with lock:
            if not m.style or not prefix.strip() or not m.can("finish"):
                return {"completion": ""}
            return {"completion": m.style.complete(prefix[-300:], max_words=5, temperature=0.5)}

    @app.get("/api/table/{name}")
    def table(name: str, q: str = "", page: int = 0):
        if name not in TABLES:
            raise HTTPException(404, "unknown table")
        with lock:
            return m.table(name, q[:100], max(0, page))

    @app.get("/api/graph")
    def graph():
        with lock:
            return m.graph_view()

    @app.post("/api/import/preview")
    def preview(body: PreviewIn):
        with lock:
            return m.preview_import(body.text, body.name)

    @app.post("/api/import/commit")
    def commit(body: CommitIn):
        with lock:
            return state(m.commit_import([f.model_dump() for f in body.facts], body.source))

    @app.post("/api/sleep")
    def sleep():
        with lock:
            r = m.sleep()
            return state(saved({"consolidated": len(r["consolidated"]), "topicsMerged": r["topics_merged"]}))

    @app.post("/api/reset")
    def reset():
        with lock:
            m.reset()
            return JSONResponse(m.ui_snapshot())

    @app.get("/api/export")
    def export():
        with lock:
            return m.export_all()

    @app.get("/api/predict")
    def predict(items: str):
        with lock:
            return {"predictions": m.predict_likes([i.strip() for i in items.split(",") if i.strip()][:20])}

    app.mount("/", StaticFiles(directory=WEB), name="web")
    return app
