"""The personal profile: typed, sourced, versioned characteristics the user has approved, plus the people, places,
goals and projects they relate to.

Rules this module enforces (section 06 and 08 of the specification):
* nothing said in conversation becomes a fact on its own: extracted candidates are "proposed" and wait in a review
  queue (unless the user switched capture to auto-confirm plain statements, and even then sensitive or conflicting
  ones still wait);
* sensitive topics (health, finances, legal, beliefs) are not captured at all unless the user opts in, and are
  local-only by default when they are;
* a confirmed fact is never overwritten by a new candidate: a contradiction becomes a proposed change that names the
  fact it conflicts with, and confirming it archives the old one with a version record;
* every change writes a version row (who, what, why), every fact keeps its source (message, document, import);
* deleting a fact removes its versions, index entries and context links, and leaves only an audit line without the
  value.
"""

from __future__ import annotations

import json
import re
from typing import Any

from .db import Database, new_id, now
from .extract import RuleExtractor
from .index import SearchIndex
from .text import norm_phrase

SENSITIVE = re.compile(
    r"\b(diagnos\w*|medication|medicine|prescri\w*|therap(y|ist)|depress\w*|anxiety|adhd|autis\w*|diabet\w*|cancer|surgery|pregnan\w*|"
    r"doctor|symptom\w*|illness|disease|disorder|allerg\w*|blood pressure|salary|income|debt|loan|mortgage|credit score|bank account|"
    r"savings|net worth|bankrupt\w*|paycheck|lawsuit|court|arrest\w*|convict\w*|attorney|custody|divorce|immigration|visa status|probation|"
    r"religio\w*|church|mosque|synagogue|pray\w*|political|democrat\w*|republican\w*|gay|lesbian|bisexual|transgender)\b",
    re.I,
)
SENSITIVE_CATEGORY = [
    ("health", r"diagnos|medic|prescri|therap|depress|anxiety|adhd|autis|diabet|cancer|surgery|pregnan|doctor|symptom|illness|disease|disorder|allerg|blood"),
    ("finances", r"salary|income|debt|loan|mortgage|credit|bank|savings|net worth|bankrupt|paycheck"),
    ("legal", r"lawsuit|court|arrest|convict|attorney|custody|divorce|immigration|visa|probation"),
]
RELATIONS = {
    "sister",
    "brother",
    "mom",
    "mother",
    "dad",
    "father",
    "wife",
    "husband",
    "partner",
    "boyfriend",
    "girlfriend",
    "fiance",
    "fiancee",
    "son",
    "daughter",
    "friend",
    "best friend",
    "boss",
    "manager",
    "coworker",
    "colleague",
    "roommate",
    "cousin",
    "aunt",
    "uncle",
    "grandma",
    "grandpa",
    "grandmother",
    "grandfather",
    "niece",
    "nephew",
    "mentor",
    "therapist",
    "doctor",
    "teacher",
    "kid",
    "child",
    "baby",
}
PETS = {"dog", "cat", "puppy", "kitten", "pup", "horse", "bird", "parrot", "rabbit", "bunny", "hamster", "fish", "lizard", "snake", "pet"}


def sentence_with(text: str, needle: str) -> str:
    for s in re.split(r"(?<=[.!?])\s+", text):
        if needle.lower() in s.lower():
            return s.strip()[:240]
    return text.strip()[:240]


class Profile:
    def __init__(self, db: Database, index: SearchIndex):
        self.db = db
        self.index = index
        self.extractor = RuleExtractor()

    # ---------------------------------------------------------------------------------------------------- helpers
    def _source(self, c, source: dict | None) -> str | None:
        if not source:
            return None
        sid = new_id("src")
        c.execute(
            "INSERT INTO profile_sources VALUES (?,?,?,?,?,?,?)",
            (
                sid,
                source.get("source_type", "user_entry"),
                source.get("message_id"),
                source.get("document_id"),
                source.get("locator"),
                (source.get("excerpt") or "")[:500] or None,
                now(),
            ),
        )
        return sid

    def _version(self, c, aid: str, prior: dict | None, new: dict | None, reason: str, actor: str) -> None:
        c.execute(
            "INSERT INTO attribute_versions(attribute_id, prior_value, prior_status, new_value, new_status, change_reason, changed_at, actor) VALUES (?,?,?,?,?,?,?,?)",
            (aid, prior and prior.get("typed_value"), prior and prior.get("status"), new and new.get("typed_value"), new and new.get("status"), reason, now(), actor),
        )

    def _index_attr(self, aid: str) -> None:
        a = self.db.one("SELECT a.*, c.name AS category FROM profile_attributes a JOIN profile_categories c USING (category_id) WHERE attribute_id = ?", (aid,))
        if not a or a["status"] in ("rejected", "archived"):
            self.index.drop("attribute", aid)
            return
        self.index.put("attribute", aid, f"{a['category']}: {a['attribute_key']} {json.loads(a['typed_value'])}")

    @staticmethod
    def render(a: dict) -> str:
        v = json.loads(a["typed_value"]) if isinstance(a.get("typed_value"), str) else a.get("typed_value")
        if isinstance(v, list):
            v = ", ".join(map(str, v))
        unit = f" {a['unit']}" if a.get("unit") else ""
        return f"{a['attribute_key']}: {v}{unit}"

    def classify_sensitivity(self, text: str, category_id: str) -> tuple[str, str]:
        """Returns (sensitivity, category). Sensitive matches move to the matching sensitive sub-category."""
        if SENSITIVE.search(text):
            for cat, rx in SENSITIVE_CATEGORY:
                if re.search(rx, text, re.I):
                    return "sensitive", cat
            return "sensitive", "sensitive"
        default = self.db.val("SELECT default_sensitivity FROM profile_categories WHERE category_id = ?", (category_id,)) or "normal"
        return default, category_id

    # -------------------------------------------------------------------------------------------------- attributes
    def add_attribute(
        self,
        category_id: str,
        key: str,
        value: Any,
        *,
        value_type: str = "text",
        unit: str | None = None,
        status: str = "confirmed",
        origin: str = "user_entered",
        sensitivity: str | None = None,
        local_only: bool | None = None,
        confidence: float | None = None,
        valid_from: str | None = None,
        valid_to: str | None = None,
        source: dict | None = None,
        actor: str = "user",
        conflicts_with: str | None = None,
    ) -> dict:
        key = key.strip()[:80]
        if not key:
            raise ValueError("attribute key is required")
        if not self.db.one("SELECT 1 FROM profile_categories WHERE category_id = ?", (category_id,)):
            raise ValueError(f"unknown category {category_id}")
        if value_type == "number":
            value = float(value)
        elif value_type == "boolean":
            value = bool(value)
        elif value_type == "list":
            value = [str(x).strip() for x in (value if isinstance(value, list) else str(value).split(",")) if str(x).strip()]
        else:
            value = str(value).strip()[:1000]
        if value in ("", []):
            raise ValueError("value is required")
        norm = norm_phrase(json.dumps(value) if not isinstance(value, str) else value) or str(value).lower()
        sens_auto, _ = self.classify_sensitivity(f"{key} {value}", category_id)
        sensitivity = sensitivity or sens_auto
        if local_only is None:
            local_only = sensitivity == "sensitive"
        existing = self.db.one(
            "SELECT * FROM profile_attributes WHERE user_id = 'me' AND category_id = ? AND attribute_key = ? AND norm_value = ? AND status IN ('proposed','confirmed')",
            (category_id, key, norm),
        )
        if existing:
            if existing["status"] == "proposed" and status == "confirmed":
                self.set_status(existing["attribute_id"], "confirmed", actor, "confirmed when entered again")
            return {**self.get(existing["attribute_id"]), "duplicate": True}
        aid = new_id("attr")
        t = now()
        with self.db.tx() as c:
            sid = self._source(c, source)
            c.execute(
                "INSERT INTO profile_attributes(attribute_id, user_id, category_id, attribute_key, value_type, typed_value, norm_value, unit, status, origin, "
                "sensitivity, local_only, confidence, conflicts_with, valid_from, valid_to, created_at, updated_at, source_id) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    aid,
                    "me",
                    category_id,
                    key,
                    value_type,
                    json.dumps(value),
                    norm,
                    unit,
                    status,
                    origin,
                    sensitivity,
                    int(bool(local_only)),
                    confidence,
                    conflicts_with,
                    valid_from,
                    valid_to,
                    t,
                    t,
                    sid,
                ),
            )
            self._version(
                c, aid, None, {"typed_value": json.dumps(value), "status": status}, "created" + (" (conflicts with a confirmed fact)" if conflicts_with else ""), actor
            )
        self._index_attr(aid)
        return self.get(aid)

    def get(self, aid: str) -> dict:
        a = self.db.one(
            "SELECT a.*, c.name AS category, s.source_type, s.message_id, s.document_id, s.locator, s.excerpt, s.captured_at "
            "FROM profile_attributes a JOIN profile_categories c USING (category_id) LEFT JOIN profile_sources s USING (source_id) "
            "WHERE attribute_id = ?",
            (aid,),
        )
        if not a:
            raise KeyError(aid)
        a["value"] = json.loads(a["typed_value"])
        a["local_only"] = bool(a["local_only"])
        return a

    def detail(self, aid: str) -> dict:
        a = self.get(aid)
        a["versions"] = self.db.q("SELECT * FROM attribute_versions WHERE attribute_id = ? ORDER BY version_id", (aid,))
        a["permissions"] = self.db.q("SELECT * FROM profile_permissions WHERE attribute_id = ? OR category_id = ?", (aid, a["category_id"]))
        a["links"] = self.context_links(attribute_id=aid)
        a["used"] = self.db.q(
            "SELECT u.provider_id, u.transmitted, u.reason, u.created_at, u.task_id FROM context_usage u WHERE item_type = 'attribute' "
            "AND item_id = ? ORDER BY usage_id DESC LIMIT 30",
            (aid,),
        )
        if a.get("conflicts_with"):
            try:
                a["conflict"] = self.get(a["conflicts_with"])
            except KeyError:
                a["conflict"] = None
        return a

    def list(self, status: str | None = None, category: str | None = None, q: str | None = None, limit: int = 500) -> list[dict]:
        where, args = ["1=1"], []
        if status:
            where.append("a.status = ?")
            args.append(status)
        else:
            where.append("a.status IN ('confirmed','proposed')")
        if category:
            where.append("(a.category_id = ? OR c.parent_category_id = ?)")
            args += [category, category]
        if q:
            where.append("(a.attribute_key LIKE ? OR a.typed_value LIKE ?)")
            args += [f"%{q}%", f"%{q}%"]
        rows = self.db.q(
            f"SELECT a.*, c.name AS category, s.source_type, s.excerpt, s.message_id FROM profile_attributes a JOIN profile_categories c USING (category_id) "
            f"LEFT JOIN profile_sources s USING (source_id) WHERE {' AND '.join(where)} ORDER BY c.sort, a.attribute_key, a.created_at LIMIT ?",
            (*args, limit),
        )
        for r in rows:
            r["value"] = json.loads(r["typed_value"])
            r["local_only"] = bool(r["local_only"])
        return rows

    def update(self, aid: str, actor: str = "user", reason: str = "edited", **fields) -> dict:
        cur = self.get(aid)
        sets: dict[str, Any] = {}
        if "value" in fields and fields["value"] is not None:
            vt = fields.get("value_type") or cur["value_type"]
            v = fields["value"]
            v = float(v) if vt == "number" else bool(v) if vt == "boolean" else ([str(x).strip() for x in v] if isinstance(v, list) else str(v).strip())
            sets["typed_value"] = json.dumps(v)
            sets["norm_value"] = norm_phrase(v if isinstance(v, str) else json.dumps(v)) or str(v).lower()
            sets["value_type"] = vt
        for k in ("attribute_key", "unit", "sensitivity", "category_id", "valid_from", "valid_to", "confidence"):
            if k in fields and fields[k] is not None:
                sets[k] = fields[k]
        if "local_only" in fields and fields["local_only"] is not None:
            sets["local_only"] = int(bool(fields["local_only"]))
        if not sets:
            return cur
        sets["updated_at"] = now()
        with self.db.tx() as c:
            c.execute(f"UPDATE profile_attributes SET {', '.join(f'{k} = ?' for k in sets)} WHERE attribute_id = ?", (*sets.values(), aid))
            self._version(
                c,
                aid,
                cur,
                {"typed_value": sets.get("typed_value", cur["typed_value"]), "status": cur["status"]},
                reason + (": " + ", ".join(k for k in sets if k not in ("updated_at", "norm_value"))),
                actor,
            )
        self._index_attr(aid)
        return self.get(aid)

    def set_status(self, aid: str, status: str, actor: str = "user", reason: str = "") -> dict:
        if status not in ("proposed", "confirmed", "rejected", "archived"):
            raise ValueError("bad status")
        cur = self.get(aid)
        if cur["status"] == status:
            return cur
        with self.db.tx() as c:
            c.execute("UPDATE profile_attributes SET status = ?, updated_at = ? WHERE attribute_id = ?", (status, now(), aid))
            self._version(c, aid, cur, {"typed_value": cur["typed_value"], "status": status}, reason or status, actor)
            if status == "confirmed" and cur.get("conflicts_with"):
                old = c.execute("SELECT * FROM profile_attributes WHERE attribute_id = ?", (cur["conflicts_with"],)).fetchone()
                if old and old["status"] == "confirmed":
                    c.execute(
                        "UPDATE profile_attributes SET status = 'archived', valid_to = ?, updated_at = ? WHERE attribute_id = ?", (now(), now(), old["attribute_id"])
                    )
                    self._version(
                        c,
                        old["attribute_id"],
                        dict(old),
                        {"typed_value": old["typed_value"], "status": "archived"},
                        f"superseded by {aid} ({cur['attribute_key']}: {cur['value']})",
                        actor,
                    )
        self._index_attr(aid)
        if cur.get("conflicts_with"):
            self._index_attr(cur["conflicts_with"])
        return self.get(aid)

    def delete(self, aid: str, actor: str = "user") -> None:
        """Hard delete: the row, its versions, permissions and context links go (cascades), its index entries go, and
        context-usage records keep only the id, which now resolves to nothing."""
        cur = self.get(aid)
        with self.db.tx() as c:
            c.execute("UPDATE profile_attributes SET conflicts_with = NULL WHERE conflicts_with = ?", (aid,))
            c.execute("DELETE FROM profile_attributes WHERE attribute_id = ?", (aid,))
            if (
                cur.get("source_id")
                and not c.execute(
                    "SELECT 1 FROM profile_attributes WHERE source_id = ? UNION SELECT 1 FROM memories WHERE source_id = ?", (cur["source_id"], cur["source_id"])
                ).fetchone()
            ):
                c.execute("DELETE FROM profile_sources WHERE source_id = ?", (cur["source_id"],))
        self.index.drop("attribute", aid)
        self.db.audit(actor, "attribute.delete", aid, f"category {cur['category_id']}, key {cur['attribute_key']}")

    def review_queue(self) -> dict:
        attrs = self.list(status="proposed")
        for a in attrs:
            if a.get("conflicts_with"):
                try:
                    a["conflict"] = self.get(a["conflicts_with"])
                except KeyError:
                    a["conflict"] = None
        ents = self.db.q("SELECT e.*, s.excerpt FROM profile_entities e LEFT JOIN profile_sources s USING (source_id) WHERE e.status = 'proposed' ORDER BY e.created_at")
        goals = self.db.q("SELECT g.*, s.excerpt FROM goals g LEFT JOIN profile_sources s USING (source_id) WHERE g.status = 'proposed' ORDER BY g.created_at")
        return {"attributes": attrs, "entities": ents, "goals": goals, "total": len(attrs) + len(ents) + len(goals)}

    # ------------------------------------------------------------------------------------------- entities, links
    def add_entity(
        self,
        kind: str,
        name: str,
        description: str = "",
        status: str = "confirmed",
        sensitivity: str = "normal",
        local_only: bool = False,
        source: dict | None = None,
        relationship: str | None = None,
    ) -> dict:
        name = name.strip()[:120]
        norm = norm_phrase(name) or name.lower()
        ex = self.db.one("SELECT * FROM profile_entities WHERE user_id = 'me' AND kind = ? AND norm_name = ?", (kind, norm))
        t = now()
        if ex:
            eid = ex["entity_id"]
            if ex["status"] == "proposed" and status == "confirmed":
                self.db.x("UPDATE profile_entities SET status = 'confirmed', updated_at = ? WHERE entity_id = ?", (t, eid))
        else:
            eid = new_id("ent")
            with self.db.tx() as c:
                sid = self._source(c, source)
                c.execute(
                    "INSERT INTO profile_entities(entity_id, user_id, kind, name, norm_name, description, status, sensitivity, local_only, source_id, "
                    "created_at, updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (eid, "me", kind, name, norm, description, status, sensitivity, int(local_only), sid, t, t),
                )
        if relationship:
            self.link_entities("ent_self", eid, relationship)
        e = self.db.one("SELECT * FROM profile_entities WHERE entity_id = ?", (eid,))
        if e["status"] in ("confirmed", "proposed"):
            self.index.put("entity", eid, f"{e['kind']} {e['name']} {e['description']} {relationship or ''}")
        return e

    def update_entity(self, eid: str, **fields) -> dict:
        sets = {k: v for k, v in fields.items() if k in {"name", "description", "status", "sensitivity", "kind"} and v is not None}
        if "local_only" in fields and fields["local_only"] is not None:
            sets["local_only"] = int(bool(fields["local_only"]))
        if "name" in sets:
            sets["norm_name"] = norm_phrase(sets["name"]) or sets["name"].lower()
        if sets:
            sets["updated_at"] = now()
            self.db.x(f"UPDATE profile_entities SET {', '.join(f'{k} = ?' for k in sets)} WHERE entity_id = ?", (*sets.values(), eid))
        e = self.db.one("SELECT * FROM profile_entities WHERE entity_id = ?", (eid,))
        if e and e["status"] in ("confirmed", "proposed"):
            self.index.put("entity", eid, f"{e['kind']} {e['name']} {e['description']}")
        else:
            self.index.drop("entity", eid)
        return e

    def delete_entity(self, eid: str) -> None:
        if eid == "ent_self":
            raise ValueError("the root entity cannot be deleted")
        self.db.x("DELETE FROM profile_entities WHERE entity_id = ?", (eid,))
        self.index.drop("entity", eid)
        self.db.audit("user", "entity.delete", eid)

    def link_entities(self, a: str, b: str, relationship: str, note: str = "") -> str:
        lid = new_id("lnk")
        self.db.x(
            "INSERT OR IGNORE INTO profile_links(link_id, user_id, from_entity_id, to_entity_id, relationship_type, note, created_at) VALUES (?,?,?,?,?,?,?)",
            (lid, "me", a, b, relationship.strip()[:60], note, now()),
        )
        return lid

    def context_links(self, **where) -> list[dict]:
        k, v = next(iter(where.items()))
        return self.db.q(f"SELECT * FROM profile_context_links WHERE {k} = ?", (v,))

    def add_context_link(
        self,
        relationship: str,
        *,
        attribute_id: str | None = None,
        entity_id: str | None = None,
        goal_id: str | None = None,
        project_id: str | None = None,
        memory_id: str | None = None,
        document_id: str | None = None,
        message_id: int | None = None,
        target_entity_id: str | None = None,
    ) -> dict:
        """Validated relationship record: exactly one subject (attribute or entity) and one target, both of which must
        exist (the foreign keys refuse anything else)."""
        cid = new_id("ctx")
        self.db.x(
            "INSERT INTO profile_context_links VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (cid, attribute_id, entity_id, goal_id, project_id, memory_id, document_id, message_id, target_entity_id, relationship.strip()[:60], now()),
        )
        return self.db.one("SELECT * FROM profile_context_links WHERE context_link_id = ?", (cid,))

    # --------------------------------------------------------------------------------------------- goals, projects
    def add_goal(
        self,
        title: str,
        horizon: str = "short",
        status: str = "active",
        priority: int = 3,
        deadline: str | None = None,
        project_id: str | None = None,
        source: dict | None = None,
        description: str = "",
    ) -> dict:
        gid = new_id("goal")
        t = now()
        with self.db.tx() as c:
            sid = self._source(c, source)
            c.execute(
                "INSERT INTO goals(goal_id, user_id, title, description, horizon, status, priority, deadline, project_id, source_id, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (gid, "me", title.strip()[:200], description, horizon, status, priority, deadline, project_id, sid, t, t),
            )
        self.index.put("goal", gid, f"goal {title} {description}")
        return self.db.one("SELECT * FROM goals WHERE goal_id = ?", (gid,))

    def add_project(self, title: str, description: str = "", status: str = "active", priority: int = 3, deadline: str | None = None, local_only: bool = False) -> dict:
        pid = new_id("proj")
        t = now()
        self.db.x(
            "INSERT INTO projects(project_id, user_id, title, description, status, priority, deadline, local_only, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (pid, "me", title.strip()[:200], description, status, priority, deadline, int(local_only), t, t),
        )
        self.index.put("project", pid, f"project {title} {description}")
        return self.db.one("SELECT * FROM projects WHERE project_id = ?", (pid,))

    def update_row(self, table: str, id_col: str, rid: str, fields: dict, allowed: set[str]) -> dict:
        sets = {k: v for k, v in fields.items() if k in allowed and v is not None}
        if "local_only" in sets:
            sets["local_only"] = int(bool(sets["local_only"]))
        if sets:
            sets["updated_at"] = now()
            self.db.x(f"UPDATE {table} SET {', '.join(f'{k} = ?' for k in sets)} WHERE {id_col} = ?", (*sets.values(), rid))
        row = self.db.one(f"SELECT * FROM {table} WHERE {id_col} = ?", (rid,))
        kind = {"goals": "goal", "projects": "project"}[table]
        if row and row["status"] not in ("dropped",):
            self.index.put(kind, rid, f"{kind} {row['title']} {row.get('description', '')}")
        return row

    def delete_row(self, table: str, id_col: str, rid: str) -> None:
        self.db.x(f"DELETE FROM {table} WHERE {id_col} = ?", (rid,))
        self.index.drop({"goals": "goal", "projects": "project"}[table], rid)
        self.db.audit("user", f"{table}.delete", rid)

    # -------------------------------------------------------------------------------------------------- permissions
    def add_permission(
        self, grantee: str, effect: str = "allow", attribute_id: str | None = None, category_id: str | None = None, purpose: str = "any", expires_at: str | None = None
    ) -> dict:
        pid = new_id("perm")
        self.db.x("INSERT INTO profile_permissions VALUES (?,?,?,?,?,?,?,?)", (pid, attribute_id, category_id, grantee, effect, purpose, expires_at, now()))
        self.db.audit("user", "permission.add", attribute_id or category_id or "", f"{effect} {grantee}")
        return self.db.one("SELECT * FROM profile_permissions WHERE permission_id = ?", (pid,))

    # ------------------------------------------------------------------------------------------------------ capture
    def capture(self, text: str, message_id: int | None = None, source_type: str = "message", document_id: str | None = None, locator: str | None = None) -> list[dict]:
        """Turn a message into candidate facts according to the capture settings. Returns what was proposed or
        confirmed (empty when capture is off or the message touches an excluded topic)."""
        mode = self.db.setting("capture.mode")
        if mode == "off":
            return []
        excluded = [t.lower() for t in self.db.setting("capture.excluded_topics") or [] if t.strip()]
        low = text.lower()
        if any(re.search(r"\b" + re.escape(t) + r"\b", low) for t in excluded):
            return []
        allow_sensitive = bool(self.db.setting("capture.sensitive"))
        obs = self.extractor(text)
        out: list[dict] = []
        for f in obs.facts:
            m = re.search(re.escape(f.obj).replace(r"\ ", r"\s+"), text, re.I)  # keep the user's own capitalisation
            if m:
                f.obj = m.group(0)
            if f.kind == "retract":
                for a in self.db.q("SELECT attribute_id FROM profile_attributes WHERE status = 'proposed' AND norm_value = ?", (norm_phrase(f.obj),)):
                    self.set_status(a["attribute_id"], "rejected", "system", "you said you never said this")
                continue
            src = {
                "source_type": source_type,
                "message_id": message_id,
                "document_id": document_id,
                "locator": locator or (f"message #{message_id}" if message_id else None),
                "excerpt": sentence_with(text, f.obj.split()[0]),
            }
            sens_text = f"{f.detail} {f.obj}"
            if SENSITIVE.search(sens_text) and not allow_sensitive:
                continue
            try:
                if f.kind == "goal":
                    out.append({"type": "goal", **self.add_goal(f.obj, status="proposed", source=src)})
                    continue
                if f.kind == "attribute" and (f.detail or "").lower() in RELATIONS | PETS:
                    f.kind = "person"
                if f.kind == "person":
                    rel = f.detail or "knows"
                    kind = "pet" if rel in PETS else "person"
                    e = self.add_entity(kind, f.obj.title(), status="proposed", sensitivity="personal", source=src, relationship=rel)
                    out.append({"type": "entity", **e})
                    continue
                cat, key = self._map(f)
                sens, cat2 = self.classify_sensitivity(sens_text, cat)
                if sens == "sensitive":
                    cat = cat2
                conflict = None
                if f.kind in ("like", "dislike", "hobby"):
                    opposite = "dislikes" if f.kind != "dislike" else "likes"
                    conflict = self.db.val(
                        "SELECT attribute_id FROM profile_attributes WHERE category_id = 'interests' AND attribute_key = ? AND norm_value = ? AND status = 'confirmed'",
                        (opposite, norm_phrase(f.obj)),
                    )
                status = "proposed"
                if mode == "auto_stated" and sens == "normal" and not conflict:
                    status = "confirmed"
                a = self.add_attribute(
                    cat,
                    key,
                    f.obj,
                    status=status,
                    origin="user_stated",
                    sensitivity=sens,
                    confidence=round(f.confidence, 2),
                    source=src,
                    actor="system",
                    conflicts_with=conflict,
                )
                if not a.get("duplicate"):
                    out.append({"type": "attribute", **a})
            except ValueError:
                continue
        return out

    @staticmethod
    def _map(f) -> tuple[str, str]:
        if f.kind in ("like", "dislike"):
            return "interests", "likes" if f.kind == "like" else "dislikes"
        if f.kind == "hobby":
            return "interests", "hobby"
        if f.kind == "pain":
            return "lifestyle", "stressor"
        d = (f.detail or "").lower()
        if d == "lives in":
            return "identity", "location"
        if d == "from":
            return "identity", "hometown"
        if d == "works":
            return "work", "works at or as"
        if d == "is a":
            return "work", "role"
        if d == "birthday":
            return "identity", "birthday"
        if "favorite" in d or "favourite" in d:
            return "interests", d
        return "identity", d or "detail"

    # ------------------------------------------------------------------------------------------------- graph, summary
    def graph(self, include_proposed: bool = True) -> dict:
        nodes: dict[str, dict] = {
            "ent_self": {
                "id": "ent_self",
                "type": "self",
                "label": self.db.val("SELECT display_name FROM users WHERE user_id='me'") or "You",
                "record": {"table": "users", "id": "me"},
            }
        }
        edges: list[dict] = []
        statuses = ("confirmed", "proposed") if include_proposed else ("confirmed",)
        for a in self.list():
            if a["status"] not in statuses:
                continue
            cat = a["category_id"]
            cn = f"cat:{cat}"
            if cn not in nodes:
                nodes[cn] = {"id": cn, "type": "category", "label": a["category"], "record": {"table": "profile_categories", "id": cat}}
                edges.append({"a": "ent_self", "b": cn, "rel": "has"})
            nodes[a["attribute_id"]] = {
                "id": a["attribute_id"],
                "type": "attribute",
                "label": self.render(a),
                "status": a["status"],
                "sensitivity": a["sensitivity"],
                "local_only": a["local_only"],
                "record": {"table": "profile_attributes", "id": a["attribute_id"]},
            }
            edges.append({"a": cn, "b": a["attribute_id"], "rel": a["attribute_key"]})
        for e in self.db.q(f"SELECT * FROM profile_entities WHERE status IN ({','.join('?' * len(statuses))}) AND kind != 'self'", statuses):
            nodes[e["entity_id"]] = {
                "id": e["entity_id"],
                "type": e["kind"],
                "label": e["name"],
                "status": e["status"],
                "local_only": bool(e["local_only"]),
                "record": {"table": "profile_entities", "id": e["entity_id"]},
            }
        for link in self.db.q("SELECT * FROM profile_links"):
            if link["from_entity_id"] in nodes and link["to_entity_id"] in nodes:
                edges.append(
                    {
                        "a": link["from_entity_id"],
                        "b": link["to_entity_id"],
                        "rel": link["relationship_type"],
                        "record": {"table": "profile_links", "id": link["link_id"]},
                    }
                )
        for g in self.db.q("SELECT * FROM goals WHERE status NOT IN ('dropped')"):
            if g["status"] == "proposed" and not include_proposed:
                continue
            nodes[g["goal_id"]] = {"id": g["goal_id"], "type": "goal", "label": g["title"], "status": g["status"], "record": {"table": "goals", "id": g["goal_id"]}}
            edges.append({"a": g["project_id"] or "ent_self", "b": g["goal_id"], "rel": "supports" if g["project_id"] else "goal"})
        for p in self.db.q("SELECT * FROM projects WHERE status != 'dropped'"):
            nodes[p["project_id"]] = {
                "id": p["project_id"],
                "type": "project",
                "label": p["title"],
                "status": p["status"],
                "local_only": bool(p["local_only"]),
                "record": {"table": "projects", "id": p["project_id"]},
            }
            edges.append({"a": "ent_self", "b": p["project_id"], "rel": "works on"})
        for c in self.db.q("SELECT * FROM profile_context_links"):
            a = c["attribute_id"] or c["entity_id"]
            b = c["goal_id"] or c["project_id"] or c["memory_id"] or c["document_id"] or c["target_entity_id"] or (f"msg:{c['message_id']}" if c["message_id"] else None)
            if c["memory_id"] and c["memory_id"] not in nodes:
                m = self.db.one("SELECT * FROM memories WHERE memory_id = ?", (c["memory_id"],))
                if m:
                    nodes[m["memory_id"]] = {"id": m["memory_id"], "type": "memory", "label": m["content"][:60], "record": {"table": "memories", "id": m["memory_id"]}}
            if c["document_id"] and c["document_id"] not in nodes:
                d = self.db.one("SELECT * FROM documents WHERE document_id = ?", (c["document_id"],))
                if d:
                    nodes[d["document_id"]] = {"id": d["document_id"], "type": "document", "label": d["name"], "record": {"table": "documents", "id": d["document_id"]}}
            if a in nodes and b in nodes:
                edges.append({"a": a, "b": b, "rel": c["relationship_type"], "record": {"table": "profile_context_links", "id": c["context_link_id"]}})
        return {"nodes": list(nodes.values()), "edges": edges}

    def summary(self) -> dict:
        counts = (
            self.db.one(
                "SELECT SUM(status='confirmed') confirmed, SUM(status='proposed') proposed, SUM(status='archived') archived, "
                "SUM(local_only=1 AND status IN ('confirmed','proposed')) local_only, SUM(sensitivity='sensitive' AND status IN ('confirmed','proposed')) sensitive "
                "FROM profile_attributes"
            )
            or {}
        )
        by_cat = self.db.q(
            "SELECT c.category_id, c.name, c.parent_category_id, c.description, c.default_sensitivity, "
            "SUM(a.status='confirmed') confirmed, SUM(a.status='proposed') proposed FROM profile_categories c "
            "LEFT JOIN profile_attributes a ON a.category_id = c.category_id GROUP BY c.category_id ORDER BY c.sort"
        )
        return {
            "counts": {k: v or 0 for k, v in counts.items()},
            "categories": by_cat,
            "entities": self.db.val("SELECT COUNT(*) FROM profile_entities WHERE kind != 'self' AND status IN ('confirmed','proposed')"),
            "goals": self.db.val("SELECT COUNT(*) FROM goals WHERE status NOT IN ('dropped','done')"),
            "projects": self.db.val("SELECT COUNT(*) FROM projects WHERE status NOT IN ('dropped','done')"),
            "review": self.review_queue()["total"],
        }

    def timeline(self, limit: int = 100) -> list[dict]:
        return self.db.q(
            "SELECT v.*, a.attribute_key, a.category_id FROM attribute_versions v JOIN profile_attributes a USING (attribute_id) ORDER BY v.version_id DESC LIMIT ?",
            (limit,),
        )
