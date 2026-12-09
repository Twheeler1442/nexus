"""Speech: ElevenLabs text-to-speech (with character timings, which drive the face's lip sync) and transcription by
ElevenLabs Scribe or OpenAI. When no speech provider is configured the interface uses the browser's own voices and
recognition and says so; NEXUS never fakes audio.

ElevenLabs bills in subscription credits per character, so calls are logged with characters and no dollar figure.
"""

from __future__ import annotations

import time

import httpx

from .db import Database, new_id, now
from .events import EventBus
from .providers import Registry
from .providers.base import ProviderError, raise_for

TTS_TIMEOUT = httpx.Timeout(connect=10.0, read=60.0, write=30.0, pool=10.0)


class Voice:
    def __init__(self, db: Database, bus: EventBus, registry: Registry):
        self.db = db
        self.bus = bus
        self.registry = registry

    @property
    def client(self) -> httpx.AsyncClient:
        return self.registry.client

    def key(self, pid: str) -> str:
        k = self.registry.secrets.get(f"provider:{pid}")
        if not k:
            raise ProviderError("not_configured", f"{pid}: no API key set")
        return k

    def status(self) -> dict:
        s = self.db.settings("voice.")
        return {
            "engine": s["voice.engine"],
            "stt": s["voice.stt"],
            "voice_id": s["voice.voice_id"],
            "model_id": s["voice.model_id"],
            "elevenlabs_key": self.registry.secrets.has("provider:elevenlabs"),
            "openai_key": self.registry.secrets.has("provider:openai"),
            "settings": s,
        }

    async def voices(self) -> list[dict]:
        r = await self.client.get("https://api.elevenlabs.io/v1/voices", headers={"xi-api-key": self.key("elevenlabs")}, timeout=TTS_TIMEOUT)
        await raise_for(r)
        return [
            {"voice_id": v["voice_id"], "name": v.get("name"), "category": v.get("category"), "labels": v.get("labels") or {}, "preview_url": v.get("preview_url")}
            for v in r.json().get("voices", [])
        ]

    def _log(self, trace_id: str, task_id: str | None, pid: str, model: str, purpose: str, status: str, chars: int, ms: float, error: str | None = None) -> None:
        self.db.x(
            "INSERT INTO provider_calls(call_id, task_id, trace_id, provider_id, model_id, purpose, status, started_at, latency_ms, tokens_out, tokens_source, "
            "cost_usd, cost_source, request_bytes, error) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                new_id("call"),
                task_id if task_id and self.db.one("SELECT 1 FROM tasks WHERE task_id = ?", (task_id,)) else None,
                trace_id,
                pid,
                model,
                purpose,
                status,
                now(),
                round(ms),
                chars,
                "estimated",
                None,
                "none",
                chars,
                error,
            ),
        )

    async def speak(self, text: str, trace_id: str | None = None, task_id: str | None = None) -> dict:
        s = self.db.settings("voice.")
        voice_id = s["voice.voice_id"]
        if not voice_id:
            raise ProviderError("not_configured", "Pick an ElevenLabs voice in Settings > Voice first")
        trace = trace_id or new_id("trc")
        text = text.strip()[:5000]
        model = s["voice.model_id"] or "eleven_flash_v2_5"
        self.bus.emit("speech.request", "orchestrator", "speech", trace_id=trace, task_id=task_id, provider_id="elevenlabs", model_id=model, chars=len(text))
        t0 = time.perf_counter()
        body = {
            "text": text,
            "model_id": model,
            "voice_settings": {"stability": s["voice.stability"], "similarity_boost": s["voice.similarity"], "speed": s["voice.speed"]},
        }
        try:
            r = await self.client.post(
                f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/with-timestamps?output_format=mp3_44100_128",
                json=body,
                headers={"xi-api-key": self.key("elevenlabs")},
                timeout=TTS_TIMEOUT,
            )
            await raise_for(r)
        except (ProviderError, httpx.HTTPError) as e:
            msg = e.public() if isinstance(e, ProviderError) else type(e).__name__
            self._log(trace, task_id, "elevenlabs", model, "speech", "error", len(text), (time.perf_counter() - t0) * 1000, msg)
            self.bus.emit(
                "speech.error", "speech", "orchestrator", trace_id=trace, task_id=task_id, status="error", provider_id="elevenlabs", kind=getattr(e, "kind", "network")
            )
            raise
        ms = (time.perf_counter() - t0) * 1000
        j = r.json()
        self._log(trace, task_id, "elevenlabs", model, "speech", "ok", len(text), ms)
        self.bus.emit(
            "speech.response",
            "speech",
            "ui",
            trace_id=trace,
            task_id=task_id,
            provider_id="elevenlabs",
            model_id=model,
            duration_ms=ms,
            chars=len(text),
            bytes=len(j.get("audio_base64", "")) * 3 // 4,
        )
        a = j.get("normalized_alignment") or j.get("alignment") or {}
        return {
            "audio_base64": j.get("audio_base64"),
            "mime": "audio/mpeg",
            "alignment": {"chars": a.get("characters", []), "start": a.get("character_start_times_seconds", []), "end": a.get("character_end_times_seconds", [])},
            "trace_id": trace,
        }

    async def transcribe(self, audio: bytes, filename: str, mime: str, engine: str | None = None) -> dict:
        engine = engine or self.db.setting("voice.stt")
        trace = new_id("trc")
        t0 = time.perf_counter()
        self.bus.emit("speech.transcribe", "ui", "speech", trace_id=trace, bytes=len(audio), engine=engine)
        if engine == "elevenlabs":
            files = {"file": (filename, audio, mime)}
            r = await self.client.post(
                "https://api.elevenlabs.io/v1/speech-to-text",
                data={"model_id": self.db.setting("voice.stt_model", "scribe_v1")},
                files=files,
                headers={"xi-api-key": self.key("elevenlabs")},
                timeout=TTS_TIMEOUT,
            )
            pid, model = "elevenlabs", "scribe"
        elif engine == "openai":
            files = {"file": (filename, audio, mime)}
            base = self.db.val("SELECT base_url FROM providers WHERE provider_id = 'openai'") or "https://api.openai.com/v1"
            r = await self.client.post(
                f"{base}/audio/transcriptions",
                data={"model": "gpt-4o-mini-transcribe"},
                files=files,
                headers={"Authorization": f"Bearer {self.key('openai')}"},
                timeout=TTS_TIMEOUT,
            )
            pid, model = "openai", "gpt-4o-mini-transcribe"
        else:
            raise ProviderError("not_configured", "Server transcription is off; the browser's own recognition is used instead")
        try:
            await raise_for(r)
        except ProviderError:
            self._log(trace, None, pid, model, "transcription", "error", 0, (time.perf_counter() - t0) * 1000, f"{r.status_code}")
            self.bus.emit("speech.error", "speech", "ui", trace_id=trace, status="error", provider_id=pid)
            raise
        text = (r.json() or {}).get("text", "")
        ms = (time.perf_counter() - t0) * 1000
        self._log(trace, None, pid, model, "transcription", "ok", len(text), ms)
        self.bus.emit("speech.transcribed", "speech", "ui", trace_id=trace, provider_id=pid, model_id=model, duration_ms=ms, chars=len(text))
        return {"text": text, "engine": engine, "trace_id": trace}
