"""The browser editions: the passphrase vault, Claude through the claude.ai page, moving backups between copies, and
the in-process ASGI bridge the browser worker uses (exercised here with CPython; in the browser it runs on Pyodide)."""

import asyncio
import json
import os

import anyio.to_thread
import httpx
import pytest

from nexus import host, ops
from nexus.app import Nexus
from nexus.orchestrator import Options
from nexus.providers.base import ProviderError
from nexus.secretstore import SecretStore


def run(coro):
    return asyncio.run(coro)


# ------------------------------------------------------------------------------------------------------- vault
def test_vault_keeps_keys_only_behind_the_passphrase(tmp_path):
    s = SecretStore(tmp_path, backend="vault")
    assert s.vault_status()["state"] == "not_set"
    s.set("provider:openai", "sk-session-only-0000000000")
    assert not (tmp_path / "secrets.vault").exists()  # session only until a passphrase is set
    with pytest.raises(ValueError):
        s.vault_setup("short")
    s.vault_setup("correct horse battery", iterations=2000)
    assert s.get("provider:openai") == "sk-session-only-0000000000"
    raw = (tmp_path / "secrets.vault").read_bytes() + (tmp_path / "vault.json").read_bytes()
    assert b"sk-session-only" not in raw and b"correct horse" not in raw

    again = SecretStore(tmp_path, backend="vault")  # a new tab: locked
    assert again.vault_status()["state"] == "locked" and again.locked
    assert again.has("provider:openai") and again.get("provider:openai") is None
    assert again.hint("provider:openai") == "locked"
    with pytest.raises(ValueError):
        again.set("provider:gemini", "x" * 20)
    with pytest.raises(ValueError, match="wrong passphrase"):
        again.vault_unlock("wrong horse battery")
    again.vault_unlock("correct horse battery")
    assert again.get("provider:openai") == "sk-session-only-0000000000"
    again.vault_lock()
    assert again.get("provider:openai") is None


def test_a_locked_vault_is_reported_as_locked_not_missing(tmp_path, monkeypatch):
    nx = Nexus(tmp_path / "h", secret_backend="vault", client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500))))
    nx.secrets.vault_setup("correct horse battery", iterations=2000)
    nx.registry.set_key("openai", "sk-test-0000000000000000")
    nx.secrets.vault_lock()
    row = next(p for p in nx.registry.providers() if p["provider_id"] == "openai")
    assert row["has_key"] and row["key_locked"]
    with pytest.raises(ProviderError, match="vault is locked"):
        nx.registry.get("openai")


# ------------------------------------------------------------------------------------------ claude.ai edition
class FakePage:
    def __init__(self):
        self.payloads = []

    def has(self, capability):
        return capability == "sample"

    async def call(self, op, payload, on_text=None):
        if op == "abort":
            return None
        self.payloads.append(payload)
        text = "Answer from the page's Claude."
        acc = ""
        for w in text.split(" "):
            acc += w + " "
            if on_text:
                r = on_text(acc)
                if asyncio.iscoroutine(r):
                    await r
        return {"text": acc.strip(), "truncated": False}


@pytest.fixture
def claude_edition(tmp_path, monkeypatch):
    monkeypatch.setenv("NEXUS_EDITION", "claude")
    page = FakePage()
    host.install(page)
    nx = Nexus(tmp_path / "h", secret_backend="memory", client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500))))
    yield nx, page
    host.install(None)


def test_claude_page_answers_free_and_keeps_local_only_items_home(claude_edition):
    nx, page = claude_edition
    assert run(nx.registry.test("claude_page"))["ok"]
    secret = nx.profile.add_attribute("work", "employer project", "Project Bluebird", local_only=True)
    nx.profile.add_attribute("interests", "hobby", "trail running")

    async def go():
        r = await nx.orchestrator.submit("What do I like doing on weekends with trail running and Bluebird?", Options(mode="auto"))
        return await nx.orchestrator.wait(r["task_id"], 30)

    t = run(go())
    assert t["status"] == "completed"
    sent = json.dumps(page.payloads)
    assert "<nexus_instructions>" in sent and "trail running" in sent
    assert "Bluebird" not in sent.split("<nexus_instructions>")[1].split("</nexus_instructions>")[0]  # withheld from the packet
    call = nx.db.one("SELECT provider_id, cost_usd, cost_source, tokens_source FROM provider_calls ORDER BY started_at DESC LIMIT 1")
    assert call == {"provider_id": "claude_page", "cost_usd": 0, "cost_source": "none", "tokens_source": "estimated"}
    used = nx.db.q("SELECT item_id, reason FROM context_usage WHERE item_id = ?", (secret["attribute_id"],))
    assert used and all(u["reason"] == "excluded_local_only" for u in used)


def test_claude_page_is_absent_elsewhere(tmp_path, monkeypatch):
    monkeypatch.delenv("NEXUS_EDITION", raising=False)
    nx = Nexus(tmp_path / "h", secret_backend="memory")
    assert not nx.db.one("SELECT 1 FROM providers WHERE provider_id = 'claude_page'")


# ------------------------------------------------------------------------------------- moving between copies
def test_a_plain_backup_moves_between_copies(tmp_path):
    a = Nexus(tmp_path / "a", secret_backend="memory")
    a.profile.add_attribute("interests", "hobby", "trail running")
    made = ops.backup(a.db, a.paths.backups, a.secrets, encrypt=False)
    data = (a.paths.backups / made["name"]).read_bytes()

    b = Nexus(tmp_path / "b", secret_backend="memory")
    got = ops.import_backup(b.paths.backups, "from-browser.db", data, b.secrets)
    assert got["ok"] and got["counts"]["profile_attributes"] == 1
    ops.restore(b.db, b.paths.backups, got["name"], b.secrets)
    assert b.db.val("SELECT COUNT(*) FROM profile_attributes") == 1
    with pytest.raises(ValueError, match="not a NEXUS backup"):
        ops.import_backup(b.paths.backups, "x.db", b"hello world", b.secrets)


# ---------------------------------------------------------------------------------------- the browser bridge
def test_bridge_serves_the_api_and_the_event_socket_in_process(tmp_path):
    saved_env, saved = dict(os.environ), (asyncio.to_thread, anyio.to_thread.run_sync)
    try:
        from nexus.browser import Bridge

        async def go():
            b = Bridge("web", str(tmp_path / "web-home"))
            r = await b.http("GET", "/api/state", "[]", b"")
            state = json.loads(r["body"])
            assert r["status"] == 200 and state["edition"] == "web" and state["secret_store"]["backend"] == "vault"
            r = await b.http("POST", "/api/vault/setup", json.dumps([["content-type", "application/json"]]), json.dumps({"passphrase": "correct horse battery"}).encode())
            assert r["status"] == 200 and json.loads(r["body"])["state"] == "unlocked"
            r = await b.http("PATCH", "/api/providers/fixture", json.dumps([["content-type", "application/json"]]), b'{"enabled": true}')
            assert r["status"] == 200
            got = []
            await b.ws_open(1, lambda ev, data: got.append((ev, data)))
            for _ in range(50):
                if any(e == "message" for e, _ in got):
                    break
                await asyncio.sleep(0.02)
            assert got[0][0] == "open" and json.loads(got[1][1])["kind"] == "hello"
            b.ws_close(1)
            return b

        b = run(go())
        assert b.nx.db.one("SELECT enabled FROM providers WHERE provider_id = 'fixture'")["enabled"] == 1
    finally:
        os.environ.clear()
        os.environ.update(saved_env)
        asyncio.to_thread, anyio.to_thread.run_sync = saved
