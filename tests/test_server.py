"""The HTTP API the interface talks to."""
from fastapi.testclient import TestClient

from mnemo.mind import MindConfig, Mnemo
from mnemo.server import create_app


def client(tmp_path, enc):
    m = Mnemo(tmp_path / "srv", MindConfig(use_llm=False), seed=0, encoder=enc)
    return TestClient(create_app(mind=m))


def test_ui_and_state(tmp_path, enc):
    c = client(tmp_path, enc)
    assert c.get("/").status_code == 200
    s = c.get("/api/state").json()
    assert s["counts"]["user_messages"] == 0 and s["params"] > 0


def test_chat_feedback_complete_predict_forget(tmp_path, enc):
    c = client(tmp_path, enc)
    r = c.post("/api/chat", json={"text": "i love hockey"}).json()
    assert r["reply"] and r["state"]["counts"]["user_messages"] == 1
    assert c.post("/api/feedback", json={"reply_id": r["reply_id"], "value": 1}).json()["ok"]
    assert "completion" in c.get("/api/complete", params={"prefix": "i love"}).json()
    p = c.get("/api/predict", params={"items": "hockey,opera"}).json()
    assert [r["item"] for r in p["predictions"]] == ["hockey", "opera"]
    f = c.post("/api/forget", json={"phrase": "hockey"}).json()
    assert "hockey" in f["result"]["facts"]


def test_bad_input_is_rejected(tmp_path, enc):
    c = client(tmp_path, enc)
    assert c.post("/api/chat", json={"text": ""}).status_code == 422
    assert c.post("/api/chat", json={"text": "x" * 5000}).status_code == 422
    assert c.post("/api/feedback", json={"reply_id": "nope", "value": 1}).status_code == 404
    assert c.post("/api/feedback", json={"reply_id": "x", "value": 5}).status_code == 422


def test_token_guards_the_api(tmp_path, enc):
    m = Mnemo(tmp_path / "tok", MindConfig(use_llm=False), seed=0, encoder=enc)
    c = TestClient(create_app(mind=m, token="s3cret"))
    assert c.get("/").status_code == 200  # the page itself is static
    assert c.get("/api/state").status_code == 401
    assert c.get("/api/state", headers={"authorization": "Bearer wrong"}).status_code == 401
    assert c.get("/api/state", headers={"authorization": "Bearer s3cret"}).status_code == 200
