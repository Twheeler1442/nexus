"""Growth stages, the guess game, the knowledge graph and importing from other bots, in the Python brain."""

from conftest import T0, talk

from mnemo.raising import stage_info, to_first_person


def test_stages_unlock_skills_in_order(mind):
    assert mind.stage()["stage"]["id"] == "hatchling" and not mind.can("recall")
    s = stage_info({"messages": 60, "beliefs": 20, "vocab": 90, "ratings": 0})
    assert s["stage"]["id"] == "teen" and s["next"]["id"] == "adult"
    assert {k["id"] for k in s["skills"] if k["unlocked"]} == {"remember", "curious", "guess", "finish", "recall", "rhythm"}


def test_hatchling_asks_and_kid_guesses(mind):
    mind.hatch("Pip", T0)
    out = talk(mind, ["hello"])
    assert out["reply"].endswith("?")
    talk(
        mind,
        [
            "i love hiking",
            "i love camping",
            "i love kayaking",
            "i hate traffic",
            "my dog's name is Mochi",
            "i live in Denver",
            "i love fishing",
            "i love jazz",
            "ok",
            "nice",
            "cool",
            "i love skiing",
        ],
        t0=T0 + 1000,
    )
    assert mind.stage()["stage"]["id"] == "kid" and mind.can("guess")


def test_a_yes_answers_the_pending_guess(mind):
    mind.hatch("Pip", T0)
    mind._set_bot("pending", {"item": "camping", "ts": T0})
    talk(mind, ["yes"])
    assert any(f["kind"] == "like" and f["norm"] == "camping" for f in mind.memory.facts())


def test_guess_game_scores_then_learns(mind):
    for item, v in [("hiking", "love"), ("camping", "love"), ("reality tv", "hate"), ("game shows", "hate"), ("chess", "meh")]:
        mind.teach(item, v, ts=T0)
    rows = mind.memory.db.execute("SELECT COUNT(*) FROM guesses").fetchone()[0]
    assert rows == 4
    assert mind.guess("kayaking")["p"] > mind.guess("sitcoms")["p"]


def test_graph_follows_beliefs(mind):
    talk(mind, ["i love hiking and camping", "my dog's name is Mochi"])
    g = mind.graph_view()
    ids = {n["id"] for n in g["nodes"]}
    assert {"you", "thing:hiking", "pet:mochi"} <= ids
    assert any(e["rel"] == "mentioned with" for e in g["edges"])
    talk(mind, ["actually i don't like hiking anymore"], t0=T0 + 5000)
    live = {(e["a"], e["rel"], e["b"]) for e in mind.graph_view()["edges"]}
    assert ("you", "dislikes", "thing:hiking") in live and ("you", "likes", "thing:hiking") not in live


def test_import_from_another_bot():
    assert to_first_person("- Likes trail running") == "I like trail running"
    assert to_first_person("Has a dog named Max") == "my dog's name is Max"
    assert to_first_person("Here is what I know:") is None


def test_import_commit_marks_the_source(mind):
    rows = mind.preview_import("- Likes trail running\n- Stressed about deadlines\n- Has a sister named Ava")
    facts = [{**f, "sentence": r["sentence"]} for r in rows for f in r["facts"]]
    mind.commit_import(facts, "Gemini", ts=T0)
    src = {(f["kind"], f["norm"]): f["source"] for f in mind.memory.facts()}
    assert src[("like", "trail running")] == "import:Gemini" and ("pain", "deadlines") in src and ("person", "ava") in src


def test_tables_and_snapshot(mind):
    talk(mind, ["i love hiking", "my dog's name is Mochi"])
    assert mind.table("beliefs", q="hik")["total"] == 1
    s = mind.ui_snapshot()
    assert s["stage"]["stage"]["id"] == "hatchling" and s["store"]["nodes"] >= 3 and len(s["log"]) == 4
