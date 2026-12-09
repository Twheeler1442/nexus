"""The HTTP API the interface talks to when the Python brain is running."""
from fastapi.testclient import TestClient

from mnemo.mind import MindConfig, Mnemo
from mnemo.server import create_app


def client(tmp_path, enc, token=None):
    m = Mnemo(tmp_path / "srv", MindConfig(use_llm=False), seed=0, encoder=enc)
    return TestClient(create_app(mind=m, token=token))


def test_page_and_health(tmp_path, enc):
    c = client(tmp_path, enc)
    page = c.get("/")
    assert page.status_code == 200 and 'name="mnemo-backend"' in page.text
    assert c.get("/app.js").status_code == 200 and c.get("/data/stages.json").status_code == 200
    assert c.get("/api/health").json()["brain"] == "python"
    s = c.get("/api/state").json()
    assert s["name"] == "" and s["stage"]["stage"]["id"] == "hatchling"


def test_raising_a_bot_over_http(tmp_path, enc):
    c = client(tmp_path, enc)
    assert c.post("/api/hatch", json={"name": "Pip"}).json()["name"] == "Pip"
    r = c.post("/api/chat", json={"text": "i love hockey and hiking"}).json()
    assert r["reply"] and r["id"] and r["state"]["metrics"]["messages"] == 1
    assert [t["stage"] for t in r["trace"] if not t["active"]] == ["recall", "anticipate", "verify", "choose"]
    assert c.post("/api/feedback", json={"reply_id": r["id"], "value": 1}).json()["ok"]
    assert c.get(f"/api/reply/{r['id']}").json()["trace"]
    item = c.get("/api/next").json()["item"]
    t = c.post("/api/teach", json={"item": item, "verdict": "love"}).json()
    assert t["correct"] in (True, False) and t["state"]["guesses"]["total"] >= 1
    bid = t["state"]["profile"]["like"][0]["id"]
    assert c.get(f"/api/belief/{bid}").json()["obj"]
    assert c.post(f"/api/belief/{bid}/correct", json={}).json()["state"]["revisions"]
    assert c.get("/api/table/beliefs").json()["total"] >= 2
    assert any(n["id"] == "you" for n in c.get("/api/graph").json()["nodes"])
    prev = c.post("/api/import/preview", json={"text": "- Likes trail running\n- Lives in Denver"}).json()
    facts = [{**f, "sentence": p["sentence"]} for p in prev for f in p["facts"]]
    assert len(facts) == 2
    out = c.post("/api/import/commit", json={"facts": facts, "source": "ChatGPT"}).json()
    assert any(b["source"] == "import:ChatGPT" for b in out["state"]["profile"]["like"])
    f = c.post("/api/forget", json={"phrase": "hockey"}).json()
    assert "hockey" in f["facts"]
    assert c.get("/api/export").json()["format"] == "mnemo-python-export"


def test_bad_input_is_rejected(tmp_path, enc):
    c = client(tmp_path, enc)
    assert c.post("/api/chat", json={"text": ""}).status_code == 422
    assert c.post("/api/chat", json={"text": "x" * 5000}).status_code == 422
    assert c.post("/api/feedback", json={"reply_id": "nope", "value": 1}).status_code == 404
    assert c.post("/api/feedback", json={"reply_id": "x", "value": 5}).status_code == 422
    assert c.post("/api/teach", json={"item": "jazz", "verdict": "maybe"}).status_code == 422
    assert c.get("/api/table/secrets").status_code == 404
    assert c.post("/api/import/commit", json={"facts": [{"kind": "password", "obj": "x"}]}).status_code == 422


def test_token_guards_the_api(tmp_path, enc):
    c = client(tmp_path, enc, token="s3cret")
    assert c.get("/").status_code == 200  # the page itself is static
    assert c.get("/api/state").status_code == 401
    assert c.get("/api/state", headers={"authorization": "Bearer wrong"}).status_code == 401
    assert c.get("/api/state", headers={"authorization": "Bearer s3cret"}).status_code == 200
