"""Profile rules: consent-based capture, review, conflicts never overwrite confirmed facts, versions, deletion purges
derived data, integrity constraints, persistence across restarts."""

import json
import sqlite3

import pytest


def test_capture_proposes_and_never_confirms_by_default(make):
    nx = make()
    out = nx.profile.capture("I love trail running and my sister is Maya. I want to learn Rust.", message_id=None)
    kinds = sorted(o["type"] for o in out)
    assert kinds == ["attribute", "entity", "goal"]
    assert all(o["status"] == "proposed" for o in out)
    assert nx.profile.list(status="confirmed") == []
    q = nx.profile.review_queue()
    assert q["total"] == 3 and q["attributes"][0]["excerpt"].startswith("I love trail running")


def test_capture_off_and_excluded_topics(make):
    nx = make()
    nx.db.set_setting("capture.excluded_topics", ["hockey"])
    assert nx.profile.capture("I love hockey") == []
    nx.db.set_setting("capture.mode", "off")
    assert nx.profile.capture("I love chess") == []


def test_sensitive_topics_are_not_captured_without_opt_in(make):
    nx = make()
    assert nx.profile.capture("I hate my diabetes medication") == []
    nx.db.set_setting("capture.sensitive", True)
    out = nx.profile.capture("I hate my diabetes medication")
    assert out and out[0]["sensitivity"] == "sensitive" and out[0]["local_only"] and out[0]["category_id"] == "health"


def test_auto_mode_confirms_plain_statements_only(make):
    nx = make()
    nx.db.set_setting("capture.mode", "auto_stated")
    out = nx.profile.capture("I love sushi")
    assert out[0]["status"] == "confirmed"


def test_conflict_is_proposed_and_confirming_archives_the_old_fact(make):
    nx = make()
    old = nx.profile.add_attribute("interests", "likes", "hockey")
    out = nx.profile.capture("Actually I don't like hockey anymore")
    new = [o for o in out if o["type"] == "attribute"][0]
    assert new["status"] == "proposed" and new["conflicts_with"] == old["attribute_id"]
    assert nx.profile.get(old["attribute_id"])["status"] == "confirmed"  # untouched until the user decides
    nx.profile.set_status(new["attribute_id"], "confirmed")
    assert nx.profile.get(old["attribute_id"])["status"] == "archived"
    reasons = [v["change_reason"] for v in nx.profile.detail(old["attribute_id"])["versions"]]
    assert any("superseded" in r for r in reasons)


def test_edits_are_versioned_and_deletion_purges_index_and_versions(make):
    nx = make()
    a = nx.profile.add_attribute("interests", "favourite language", "Python")
    nx.profile.update(a["attribute_id"], value="Rust", reason="changed my mind")
    d = nx.profile.detail(a["attribute_id"])
    assert [v["new_value"] for v in d["versions"]] == ['"Python"', '"Rust"']
    assert nx.index.search("Rust language", ["attribute"])
    nx.profile.delete(a["attribute_id"])
    assert not nx.db.q("SELECT * FROM attribute_versions WHERE attribute_id = ?", (a["attribute_id"],))
    assert not nx.db.q("SELECT * FROM embeddings WHERE item_id = ?", (a["attribute_id"],))
    assert not nx.db.q("SELECT * FROM search_fts WHERE item_id = ?", (a["attribute_id"],))
    audit = nx.db.q("SELECT * FROM audit_log WHERE action = 'attribute.delete'")
    assert audit and "Rust" not in audit[0]["detail"]


def test_duplicates_merge_instead_of_piling_up(make):
    nx = make()
    nx.profile.capture("I love chess")
    nx.profile.capture("i really love chess")
    assert len(nx.profile.list(status="proposed")) == 1


def test_context_links_require_exactly_one_subject_and_existing_targets(make):
    nx = make()
    a = nx.profile.add_attribute("work", "skill", "Python")
    p = nx.profile.add_project("Churn model", "Predict churn for the fiber business")
    link = nx.profile.add_context_link("relevant to", attribute_id=a["attribute_id"], project_id=p["project_id"])
    assert link["relationship_type"] == "relevant to"
    with pytest.raises(sqlite3.IntegrityError):
        nx.profile.add_context_link("bad", attribute_id=a["attribute_id"], project_id="proj_missing")
    with pytest.raises(sqlite3.IntegrityError):
        nx.profile.add_context_link("bad", project_id=p["project_id"])
    g = nx.profile.graph()
    assert any(e["a"] == a["attribute_id"] and e["b"] == p["project_id"] for e in g["edges"])


def test_profile_survives_restart(make, tmp_path):
    nx = make(home=tmp_path / "h")
    a = nx.profile.add_attribute("communication", "prefers", "visual explanations")
    nx.profile.add_entity("pet", "Mochi", relationship="dog")
    nx.db.close()
    nx2 = make(home=tmp_path / "h")
    assert nx2.profile.get(a["attribute_id"])["value"] == "visual explanations"
    assert nx2.db.one("SELECT * FROM profile_entities WHERE name = 'Mochi'")
    assert nx2.db.val("SELECT COUNT(*) FROM schema_migrations") == 1  # migrations ran once


def test_view_exposes_category_and_provenance(make):
    nx = make()
    nx.profile.capture("I live in Colorado Springs", message_id=None)
    row = nx.db.one("SELECT * FROM v_profile_attributes")
    assert row["category"] == "Identity and background" and row["source_type"] == "message" and json.loads(row["typed_value"])


def test_mnemo_migration_goes_to_review(make, tmp_path):
    nx = make()
    db = tmp_path / "mnemo.db"
    c = sqlite3.connect(db)
    c.executescript("""CREATE TABLE episodes(id INTEGER PRIMARY KEY, ts REAL, role TEXT, text TEXT, emb BLOB, topic INT, sentiment REAL, frustration REAL,
                       importance REAL, access INT, last_access REAL, forgotten INT DEFAULT 0);
                       CREATE TABLE facts(id INTEGER PRIMARY KEY, kind TEXT, obj TEXT, norm TEXT, detail TEXT, valence REAL, confidence REAL, status TEXT,
                       first_seen REAL, last_seen REAL, mentions INT, episode_id INT, history TEXT);
                       INSERT INTO episodes(id, text) VALUES (1, 'i love bouldering'), (2, 'my dog is mochi');
                       INSERT INTO facts(kind, obj, detail, confidence, status, episode_id) VALUES ('like','bouldering','',0.8,'active',1),
                         ('person','mochi','dog',0.9,'active',2), ('like','hockey','',0.8,'superseded',NULL);""")
    c.commit()
    c.close()
    from nexus.migrate import migrate

    counts = migrate(nx.profile, db)
    assert counts["attributes"] == 1 and counts["entities"] == 1
    q = nx.profile.review_queue()
    assert q["attributes"][0]["value"] == "bouldering" and q["attributes"][0]["excerpt"] == "i love bouldering"
    assert not nx.profile.list(status="confirmed")
