"""HTTP API and the holographic interface. One process, one person, everything on localhost.

    python -m mnemo serve            # http://127.0.0.1:7860
"""
from __future__ import annotations

import hmac
import os
import threading
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .mind import MindConfig, Mnemo

UI = Path(__file__).resolve().parent / "ui"


class ChatIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class FeedbackIn(BaseModel):
    reply_id: str
    value: int = Field(ge=-1, le=1)


class ForgetIn(BaseModel):
    phrase: str = Field(min_length=2, max_length=200)


def create_app(data_dir: str | Path | None = None, use_llm: bool | None = None, mind: Mnemo | None = None,
               token: str | None = None) -> FastAPI:
    app = FastAPI(title="MNEMO", docs_url="/api/docs")
    token = token if token is not None else os.environ.get("MNEMO_TOKEN") or None

    @app.middleware("http")
    async def require_token(request: Request, call_next):
        """With MNEMO_TOKEN set (needed whenever the server listens beyond localhost), every API call must carry it."""
        if token and request.url.path.startswith("/api/") and not request.url.path.startswith("/api/docs"):
            given = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
            if not hmac.compare_digest(given, token):
                return JSONResponse({"detail": "missing or wrong token"}, status_code=401)
        return await call_next(request)

    m = mind or Mnemo(data_dir, MindConfig(use_llm=use_llm))
    lock = threading.Lock()
    app.state.mind = m

    @app.get("/")
    def index():
        return FileResponse(UI / "index.html")

    @app.get("/api/state")
    def state():
        with lock:
            return JSONResponse(m.snapshot())

    @app.post("/api/chat")
    def chat(body: ChatIn):
        with lock:
            out = m.chat(body.text.strip())
            out["state"] = m.snapshot()
            return JSONResponse(out)

    @app.post("/api/feedback")
    def feedback(body: FeedbackIn):
        with lock:
            r = m.feedback(body.reply_id, body.value)
            if not r["ok"]:
                raise HTTPException(404, "unknown reply")
            return JSONResponse({**r, "state": m.snapshot()})

    @app.post("/api/sleep")
    def sleep():
        with lock:
            r = m.sleep()
            m.save()
            return JSONResponse({"result": r, "state": m.snapshot()})

    @app.post("/api/forget")
    def forget(body: ForgetIn):
        with lock:
            r = m.forget(body.phrase)
            m.save()
            return JSONResponse({"result": r, "state": m.snapshot()})

    @app.post("/api/reset")
    def reset():
        with lock:
            m.reset()
            return JSONResponse(m.snapshot())

    @app.get("/api/complete")
    def complete(prefix: str = ""):
        with lock:
            if not m.style or m.style.n_msgs < 5 or not prefix.strip():
                return {"completion": ""}
            return {"completion": m.style.complete(prefix, max_words=5, temperature=0.5)}

    @app.get("/api/predict")
    def predict(items: str):
        with lock:
            return {"predictions": m.predict_likes([i.strip() for i in items.split(",") if i.strip()][:20])}

    app.mount("/ui", StaticFiles(directory=UI), name="ui")
    return app
