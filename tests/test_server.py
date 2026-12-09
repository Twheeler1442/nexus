"""The local API: token and host guards, chat over HTTP with live events, settings validation, backups, export."""

import io
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

from nexus.server import create_app


@pytest.fixture
def client(make):
    nx = make()
    app = create_app(nexus=nx)
    with TestClient(app) as c:
        c.headers["X-Nexus-Token"] = app.state.token
        c.nx = nx
        c.token = app.state.token
        yield c


def wait(client, task_id, status=("completed", "failed", "blocked", "cancelled"), timeout=20):
    t0 = time.time()
    while time.time() - t0 < timeout:
        t = client.get(f"/api/tasks/{task_id}").json()
        if t["status"] in status:
            return t
        time.sleep(0.05)
    raise AssertionError("task did not finish")


def test_token_and_host_guards(client):
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/state", headers={"X-Nexus-Token": "wrong"}).status_code == 401
    assert client.get("/api/state", headers={"Host": "evil.example"}).status_code == 400
    page = client.get("/")
    assert page.status_code == 200 and "nexus-token" in page.text and "Content-Security-Policy" in page.headers


def test_keys_are_write_only(client):
    r = client.put("/api/providers/openai/key", json={"key": "sk-test-abcdefghijklmnop"})
    assert r.json()["hint"] == "••••mnop"
    provs = client.get("/api/providers").text
    assert "abcdefghijklmnop" not in provs and "sk-test" not in provs
    assert "abcdefghijklmnop" not in client.get("/api/state").text


def test_chat_end_to_end_with_live_events(client):
    with client.websocket_connect(f"/ws?token={client.token}") as ws:
        assert ws.receive_json()["kind"] == "hello"
        r = client.post("/api/chat", json={"text": "I love trail running. Suggest a weekend plan.", "mode": "auto"}).json()
        kinds, types = set(), []
        while True:
            m = ws.receive_json()
            kinds.add(m["kind"])
            if m["kind"] == "event":
                types.append(m["type"])
            if m["kind"] in ("done", "failed"):
                break
    assert "delta" in kinds and "done" in kinds
    assert types[0] == "task.created" and "model.request" in types and "model.response" in types
    t = wait(client, r["task_id"])
    assert t["status"] == "completed" and t["answer"]["content"].startswith("[Test fixture")
    assert client.get("/api/profile/review").json()["total"] == 1
    trace = client.get(f"/api/traces/{r['trace_id']}").json()
    assert all(e["fixture"] for e in trace if e["type"].startswith("model."))


def test_ws_requires_token(client):
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/ws?token=nope") as ws:
        ws.receive_json()


def test_settings_are_validated(client):
    assert client.patch("/api/settings", json={"budget.daily_usd": 5}).status_code == 200
    assert client.patch("/api/settings", json={"budget.daily_usd": -1}).status_code == 400
    assert client.patch("/api/settings", json={"capture.mode": "everything"}).status_code == 400
    assert client.patch("/api/settings", json={"not.a.setting": 1}).status_code == 400


def test_profile_crud_through_the_api(client):
    a = client.post("/api/profile/attributes", json={"category_id": "communication", "attribute_key": "prefers", "value": "visual examples"}).json()
    assert a["status"] == "confirmed" and a["source_type"] == "user_entry"
    client.patch(f"/api/profile/attributes/{a['attribute_id']}", json={"local_only": True, "reason": "keep it here"})
    d = client.get(f"/api/profile/attributes/{a['attribute_id']}").json()
    assert d["local_only"] and len(d["versions"]) == 2
    g = client.get("/api/profile/graph").json()
    assert any(n["id"] == a["attribute_id"] for n in g["nodes"])
    assert client.delete(f"/api/profile/attributes/{a['attribute_id']}").status_code == 200


def test_upload_query_and_route_preview(client):
    r = client.post("/api/documents", files={"file": ("runs.csv", b"day,miles\nmon,3\ntue,5\n", "text/csv")}).json()
    assert r["dataset_table"] == "data_runs"
    q = client.post("/api/db/query", json={"sql": "SELECT SUM(miles) FROM data_runs"}).json()
    assert q["rows"] == [[8]]
    assert client.post("/api/db/query", json={"sql": "DELETE FROM data_runs"}).status_code == 400
    p = client.post("/api/route", json={"question": "debug this python stack trace"}).json()
    assert p["kind"] == "code" and p["ranking"][0]["provider_id"] == "fixture"


def test_backup_verify_restore_and_export(client):
    client.post("/api/profile/attributes", json={"category_id": "interests", "attribute_key": "likes", "value": "chess"})
    b = client.post("/api/backups", json={"encrypt": True}).json()
    assert b["encrypted"] and b["name"].endswith(".enc")
    v = client.post(f"/api/backups/{b['name']}/verify").json()
    assert v["ok"] and v["counts"]["profile_attributes"] == 1
    client.post("/api/profile/attributes", json={"category_id": "interests", "attribute_key": "likes", "value": "go"})
    r = client.post(f"/api/backups/{b['name']}/restore").json()
    assert r["restored"] == b["name"]
    assert [a["value"] for a in client.get("/api/profile/attributes").json()] == ["chess"]
    z = zipfile.ZipFile(io.BytesIO(client.get("/api/export").content))
    names = z.namelist()
    assert "manifest.json" in names and "profile_attributes.csv" in names and "json/profile_attributes.json" in names
    assert "test-key" not in str([z.read(n) for n in names])


def test_status_register_marks_unconfigured_providers(client):
    reg = client.get("/api/status-register").json()
    openai = [r for r in reg if r["feature"] == "OpenAI GPT"][0]
    assert openai["status"] == "not_configured"
