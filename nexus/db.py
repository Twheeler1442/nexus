"""SQLite storage: one local database, versioned migrations, foreign keys on, WAL journal.

The schema follows section 07 of the specification: a normalized personal profile with stable identifiers, provenance,
version history and permissions, plus the operational tables (conversations, documents, memories, providers, tasks,
provider calls, context usage, events, research). Credentials are never stored here (see secretstore.py).
"""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def new_id(prefix: str) -> str:
    """Time-ordered, collision-resistant id: prefix_<ms hex><random>."""
    return f"{prefix}_{int(time.time() * 1000):x}{secrets.token_hex(5)}"


SENS = "CHECK ({col} IN ('normal','personal','sensitive'))"

MIGRATIONS: list[tuple[int, str, str]] = [
    (
        1,
        "initial schema",
        f"""
CREATE TABLE users(
  user_id TEXT PRIMARY KEY,
  display_name TEXT NOT NULL DEFAULT '',
  locale TEXT, timezone TEXT,
  created_at TEXT NOT NULL);

CREATE TABLE profile_categories(
  category_id TEXT PRIMARY KEY,
  parent_category_id TEXT REFERENCES profile_categories(category_id) ON DELETE RESTRICT,
  name TEXT NOT NULL UNIQUE,
  description TEXT NOT NULL DEFAULT '',
  default_sensitivity TEXT NOT NULL DEFAULT 'normal' {SENS.format(col="default_sensitivity")},
  sort INTEGER NOT NULL DEFAULT 0);

CREATE TABLE projects(
  project_id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
  title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','paused','done','dropped')),
  priority INTEGER NOT NULL DEFAULT 3 CHECK (priority BETWEEN 1 AND 5),
  deadline TEXT,
  entity_id TEXT REFERENCES profile_entities(entity_id) ON DELETE SET NULL,
  local_only INTEGER NOT NULL DEFAULT 0 CHECK (local_only IN (0,1)),
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);

CREATE TABLE conversations(
  conversation_id TEXT PRIMARY KEY,
  title TEXT NOT NULL DEFAULT '',
  project_id TEXT REFERENCES projects(project_id) ON DELETE SET NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);

CREATE TABLE messages(
  message_id INTEGER PRIMARY KEY,
  conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK (role IN ('user','assistant')),
  content TEXT NOT NULL,
  task_id TEXT, provider_id TEXT, model_id TEXT, mode TEXT,
  created_at TEXT NOT NULL);
CREATE INDEX ix_messages_conv ON messages(conversation_id, message_id);

CREATE TABLE documents(
  document_id TEXT PRIMARY KEY,
  name TEXT NOT NULL, mime TEXT, sha256 TEXT NOT NULL UNIQUE, size_bytes INTEGER NOT NULL,
  stored_path TEXT,
  project_id TEXT REFERENCES projects(project_id) ON DELETE SET NULL,
  local_only INTEGER NOT NULL DEFAULT 0 CHECK (local_only IN (0,1)),
  sensitivity TEXT NOT NULL DEFAULT 'normal' {SENS.format(col="sensitivity")},
  status TEXT NOT NULL DEFAULT 'parsed' CHECK (status IN ('parsed','partial','failed')),
  parse_notes TEXT NOT NULL DEFAULT '',
  units INTEGER, dataset_table TEXT,
  created_at TEXT NOT NULL);

CREATE TABLE document_chunks(
  chunk_id TEXT PRIMARY KEY,
  document_id TEXT NOT NULL REFERENCES documents(document_id) ON DELETE CASCADE,
  ord INTEGER NOT NULL, locator TEXT NOT NULL, method TEXT NOT NULL, text TEXT NOT NULL);
CREATE INDEX ix_chunks_doc ON document_chunks(document_id, ord);

CREATE TABLE profile_sources(
  source_id TEXT PRIMARY KEY,
  source_type TEXT NOT NULL CHECK (source_type IN ('user_entry','message','document','import','migration','research')),
  message_id INTEGER REFERENCES messages(message_id) ON DELETE SET NULL,
  document_id TEXT REFERENCES documents(document_id) ON DELETE SET NULL,
  locator TEXT, excerpt TEXT,
  captured_at TEXT NOT NULL);

CREATE TABLE profile_attributes(
  attribute_id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
  category_id TEXT NOT NULL REFERENCES profile_categories(category_id) ON DELETE RESTRICT,
  attribute_key TEXT NOT NULL,
  value_type TEXT NOT NULL DEFAULT 'text' CHECK (value_type IN ('text','number','boolean','date','list')),
  typed_value TEXT NOT NULL,
  norm_value TEXT NOT NULL,
  unit TEXT,
  status TEXT NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed','confirmed','rejected','archived')),
  origin TEXT NOT NULL DEFAULT 'user_stated' CHECK (origin IN ('user_stated','user_entered','observed','inferred','imported')),
  sensitivity TEXT NOT NULL DEFAULT 'normal' {SENS.format(col="sensitivity")},
  local_only INTEGER NOT NULL DEFAULT 0 CHECK (local_only IN (0,1)),
  confidence REAL CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 1),
  conflicts_with TEXT REFERENCES profile_attributes(attribute_id) ON DELETE SET NULL,
  valid_from TEXT, valid_to TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  source_id TEXT REFERENCES profile_sources(source_id) ON DELETE SET NULL);
CREATE UNIQUE INDEX ux_attr_live ON profile_attributes(user_id, category_id, attribute_key, norm_value) WHERE status IN ('proposed','confirmed');
CREATE INDEX ix_attr_status ON profile_attributes(status, category_id);

CREATE TABLE attribute_versions(
  version_id INTEGER PRIMARY KEY,
  attribute_id TEXT NOT NULL REFERENCES profile_attributes(attribute_id) ON DELETE CASCADE,
  prior_value TEXT, prior_status TEXT, new_value TEXT, new_status TEXT,
  change_reason TEXT NOT NULL,
  changed_at TEXT NOT NULL,
  actor TEXT NOT NULL CHECK (actor IN ('user','system','migration','model')));
CREATE INDEX ix_versions_attr ON attribute_versions(attribute_id, version_id);

CREATE TABLE profile_entities(
  entity_id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK (kind IN ('self','person','pet','organization','place','skill','tool','interest','topic','other')),
  name TEXT NOT NULL, norm_name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'confirmed' CHECK (status IN ('proposed','confirmed','rejected','archived')),
  sensitivity TEXT NOT NULL DEFAULT 'normal' {SENS.format(col="sensitivity")},
  local_only INTEGER NOT NULL DEFAULT 0 CHECK (local_only IN (0,1)),
  source_id TEXT REFERENCES profile_sources(source_id) ON DELETE SET NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  UNIQUE (user_id, kind, norm_name));

CREATE TABLE profile_links(
  link_id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
  from_entity_id TEXT NOT NULL REFERENCES profile_entities(entity_id) ON DELETE CASCADE,
  to_entity_id TEXT NOT NULL REFERENCES profile_entities(entity_id) ON DELETE CASCADE,
  relationship_type TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  source_id TEXT REFERENCES profile_sources(source_id) ON DELETE SET NULL,
  valid_from TEXT, valid_to TEXT, created_at TEXT NOT NULL,
  CHECK (from_entity_id <> to_entity_id),
  UNIQUE (from_entity_id, to_entity_id, relationship_type));

CREATE TABLE goals(
  goal_id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
  title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
  horizon TEXT NOT NULL DEFAULT 'short' CHECK (horizon IN ('short','long')),
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('proposed','active','paused','done','dropped')),
  priority INTEGER NOT NULL DEFAULT 3 CHECK (priority BETWEEN 1 AND 5),
  deadline TEXT,
  project_id TEXT REFERENCES projects(project_id) ON DELETE SET NULL,
  entity_id TEXT REFERENCES profile_entities(entity_id) ON DELETE SET NULL,
  local_only INTEGER NOT NULL DEFAULT 0 CHECK (local_only IN (0,1)),
  source_id TEXT REFERENCES profile_sources(source_id) ON DELETE SET NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);

CREATE TABLE memories(
  memory_id TEXT PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('episodic','semantic','procedural','project','shared')),
  content TEXT NOT NULL,
  importance REAL NOT NULL DEFAULT 0.5 CHECK (importance BETWEEN 0 AND 1),
  project_id TEXT REFERENCES projects(project_id) ON DELETE SET NULL,
  source_id TEXT REFERENCES profile_sources(source_id) ON DELETE SET NULL,
  local_only INTEGER NOT NULL DEFAULT 0 CHECK (local_only IN (0,1)),
  sensitivity TEXT NOT NULL DEFAULT 'normal' {SENS.format(col="sensitivity")},
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','archived')),
  created_at TEXT NOT NULL, last_used_at TEXT, expires_at TEXT);

CREATE TABLE profile_context_links(
  context_link_id TEXT PRIMARY KEY,
  attribute_id TEXT REFERENCES profile_attributes(attribute_id) ON DELETE CASCADE,
  entity_id TEXT REFERENCES profile_entities(entity_id) ON DELETE CASCADE,
  goal_id TEXT REFERENCES goals(goal_id) ON DELETE CASCADE,
  project_id TEXT REFERENCES projects(project_id) ON DELETE CASCADE,
  memory_id TEXT REFERENCES memories(memory_id) ON DELETE CASCADE,
  document_id TEXT REFERENCES documents(document_id) ON DELETE CASCADE,
  message_id INTEGER REFERENCES messages(message_id) ON DELETE CASCADE,
  target_entity_id TEXT REFERENCES profile_entities(entity_id) ON DELETE CASCADE,
  relationship_type TEXT NOT NULL,
  created_at TEXT NOT NULL,
  CHECK ((attribute_id IS NOT NULL) + (entity_id IS NOT NULL) = 1),
  CHECK ((goal_id IS NOT NULL) + (project_id IS NOT NULL) + (memory_id IS NOT NULL) + (document_id IS NOT NULL)
         + (message_id IS NOT NULL) + (target_entity_id IS NOT NULL) = 1));

CREATE TABLE profile_permissions(
  permission_id TEXT PRIMARY KEY,
  attribute_id TEXT REFERENCES profile_attributes(attribute_id) ON DELETE CASCADE,
  category_id TEXT REFERENCES profile_categories(category_id) ON DELETE CASCADE,
  grantee TEXT NOT NULL,
  effect TEXT NOT NULL DEFAULT 'allow' CHECK (effect IN ('allow','deny')),
  purpose TEXT NOT NULL DEFAULT 'any',
  expires_at TEXT,
  created_at TEXT NOT NULL,
  CHECK ((attribute_id IS NOT NULL) + (category_id IS NOT NULL) = 1));

CREATE VIRTUAL TABLE search_fts USING fts5(item_type UNINDEXED, item_id UNINDEXED, text, tokenize='porter unicode61');
CREATE TABLE embeddings(
  item_type TEXT NOT NULL, item_id TEXT NOT NULL, vec BLOB NOT NULL,
  PRIMARY KEY (item_type, item_id));

CREATE TABLE providers(
  provider_id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  label TEXT NOT NULL,
  base_url TEXT,
  enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0,1)),
  is_local INTEGER NOT NULL DEFAULT 0 CHECK (is_local IN (0,1)),
  role TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'not_configured' CHECK (status IN ('not_configured','untested','connected','error')),
  last_test_at TEXT, last_error TEXT,
  default_model TEXT,
  created_at TEXT NOT NULL);

CREATE TABLE models(
  provider_id TEXT NOT NULL REFERENCES providers(provider_id) ON DELETE CASCADE,
  model_id TEXT NOT NULL,
  label TEXT,
  capabilities TEXT NOT NULL DEFAULT '[]',
  context_window INTEGER,
  input_per_mtok REAL, output_per_mtok REAL,
  price_source TEXT NOT NULL DEFAULT 'unknown' CHECK (price_source IN ('catalog','user','unknown')),
  benchmark REAL,
  enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0,1)),
  discovered INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (provider_id, model_id));

CREATE TABLE param_profiles(
  profile_id TEXT PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  params TEXT NOT NULL DEFAULT '{{}}',
  routing TEXT NOT NULL DEFAULT '{{}}',
  is_default INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);

CREATE TABLE agents(
  agent_id TEXT PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  role TEXT NOT NULL DEFAULT '',
  provider_id TEXT REFERENCES providers(provider_id) ON DELETE SET NULL,
  model_id TEXT,
  instructions TEXT NOT NULL DEFAULT '',
  categories TEXT NOT NULL DEFAULT '[]',
  budget_usd REAL,
  autonomy TEXT NOT NULL DEFAULT 'assisted' CHECK (autonomy IN ('manual','assisted','supervised')),
  enabled INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);

CREATE TABLE tasks(
  task_id TEXT PRIMARY KEY,
  trace_id TEXT NOT NULL,
  parent_task_id TEXT REFERENCES tasks(task_id) ON DELETE CASCADE,
  conversation_id TEXT,
  mode TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('queued','running','waiting_approval','completed','failed','cancelled','blocked')),
  title TEXT NOT NULL DEFAULT '',
  agent_id TEXT,
  created_at TEXT NOT NULL, started_at TEXT, finished_at TEXT,
  tokens_in INTEGER NOT NULL DEFAULT 0, tokens_out INTEGER NOT NULL DEFAULT 0,
  cost_usd REAL NOT NULL DEFAULT 0,
  error TEXT,
  plan TEXT);
CREATE INDEX ix_tasks_created ON tasks(created_at);

CREATE TABLE provider_calls(
  call_id TEXT PRIMARY KEY,
  task_id TEXT REFERENCES tasks(task_id) ON DELETE CASCADE,
  trace_id TEXT NOT NULL,
  provider_id TEXT NOT NULL, model_id TEXT NOT NULL,
  purpose TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('running','ok','error','cancelled','blocked')),
  started_at TEXT NOT NULL,
  latency_ms INTEGER, ttft_ms INTEGER,
  tokens_in INTEGER, tokens_out INTEGER,
  tokens_source TEXT CHECK (tokens_source IN ('provider','estimated')),
  cost_usd REAL, cost_source TEXT CHECK (cost_source IN ('provider','catalog','user','assumed','none')),
  request_bytes INTEGER, response_bytes INTEGER,
  is_fixture INTEGER NOT NULL DEFAULT 0,
  error TEXT);
CREATE INDEX ix_calls_started ON provider_calls(started_at);
CREATE INDEX ix_calls_model ON provider_calls(provider_id, model_id, started_at);

CREATE TABLE context_usage(
  usage_id INTEGER PRIMARY KEY,
  task_id TEXT, call_id TEXT,
  provider_id TEXT NOT NULL,
  item_type TEXT NOT NULL, item_id TEXT NOT NULL,
  transmitted INTEGER NOT NULL CHECK (transmitted IN (0,1)),
  reason TEXT NOT NULL,
  purpose TEXT NOT NULL DEFAULT 'answer',
  score REAL,
  created_at TEXT NOT NULL);
CREATE INDEX ix_usage_task ON context_usage(task_id);
CREATE INDEX ix_usage_item ON context_usage(item_type, item_id);

CREATE TABLE events(
  event_id TEXT PRIMARY KEY,
  trace_id TEXT NOT NULL, task_id TEXT,
  ts REAL NOT NULL,
  source TEXT NOT NULL, destination TEXT,
  type TEXT NOT NULL, status TEXT NOT NULL,
  duration_ms REAL,
  provider_id TEXT, model_id TEXT, agent_id TEXT,
  fixture INTEGER NOT NULL DEFAULT 0,
  meta TEXT NOT NULL DEFAULT '{{}}');
CREATE INDEX ix_events_trace ON events(trace_id, ts);
CREATE INDEX ix_events_ts ON events(ts);

CREATE TABLE research_runs(
  run_id TEXT PRIMARY KEY,
  task_id TEXT,
  query TEXT NOT NULL, mode TEXT NOT NULL,
  provider_id TEXT, model_id TEXT,
  status TEXT NOT NULL,
  summary TEXT,
  created_at TEXT NOT NULL);

CREATE TABLE research_findings(
  finding_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL REFERENCES research_runs(run_id) ON DELETE CASCADE,
  url TEXT NOT NULL, title TEXT, author TEXT, published TEXT,
  retrieved_at TEXT NOT NULL,
  excerpt TEXT, rank INTEGER,
  validation TEXT NOT NULL DEFAULT 'unverified' CHECK (validation IN ('unverified','verified','rejected')),
  memory_id TEXT REFERENCES memories(memory_id) ON DELETE SET NULL);

CREATE TABLE approvals(
  approval_id TEXT PRIMARY KEY,
  task_id TEXT REFERENCES tasks(task_id) ON DELETE CASCADE,
  kind TEXT NOT NULL, summary TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','denied','expired')),
  created_at TEXT NOT NULL, decided_at TEXT);

CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);

CREATE TABLE audit_log(
  audit_id INTEGER PRIMARY KEY,
  ts TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, target TEXT, detail TEXT);

CREATE TABLE query_history(
  query_id INTEGER PRIMARY KEY,
  sql TEXT NOT NULL, ok INTEGER NOT NULL, row_count INTEGER, ms REAL, error TEXT, created_at TEXT NOT NULL);

CREATE VIEW v_profile_attributes AS
SELECT a.attribute_id, c.name AS category, a.attribute_key, a.typed_value, a.value_type, a.unit, a.status, a.origin,
       a.sensitivity, a.local_only, a.confidence, a.valid_from, a.valid_to, a.created_at, a.updated_at,
       s.source_type, s.locator AS source_locator, s.excerpt AS source_excerpt, s.captured_at
FROM profile_attributes a JOIN profile_categories c USING (category_id) LEFT JOIN profile_sources s USING (source_id);
""",
    ),
]

CATEGORIES = [
    ("identity", None, "Identity and background", "Preferred name, languages, location preferences, education, career history", "normal"),
    ("communication", None, "Personality and communication", "Communication style, preferred detail, learning style, self-described traits, decisions", "normal"),
    ("interests", None, "Interests and preferences", "Hobbies, likes and dislikes, favourite topics, tools, routines, travel and entertainment", "normal"),
    ("goals", None, "Goals and development", "Short and long-term goals, milestones, skills, study plans, career objectives", "normal"),
    ("work", None, "Work and projects", "Roles, skills, portfolios, project objectives, datasets, workflows", "normal"),
    ("lifestyle", None, "Lifestyle and routines", "Usual schedules, activities, habits and practical constraints", "personal"),
    ("relationships", None, "Relationships and entities", "Approved people, pets, organizations, roles and relationship context", "personal"),
    ("constraints", None, "Personal constraints", "Time, budget, accessibility, boundaries and user-defined restrictions", "personal"),
    ("sensitive", None, "Sensitive", "Only when explicitly opted in; local-only by default", "sensitive"),
    ("health", "sensitive", "Health", "Opt-in only; local-only by default", "sensitive"),
    ("finances", "sensitive", "Finances", "Opt-in only; local-only by default", "sensitive"),
    ("legal", "sensitive", "Legal", "Opt-in only; local-only by default", "sensitive"),
]

DEFAULT_SETTINGS: dict[str, Any] = {
    "assistant.name": "NEXUS",
    "assistant.tone": "Direct, precise and warm. Short answers unless depth is asked for.",
    "assistant.instructions": "",
    "relay.timeout_min": 30,
    "relay.dedicated_windows": False,
    "capture.mode": "review",  # off | review | auto_stated
    "capture.sensitive": False,
    "capture.excluded_topics": [],
    "memory.enabled": True,
    "budget.daily_usd": 2.0,
    "budget.monthly_usd": 20.0,
    "budget.per_task_usd": 0.5,
    "budget.max_calls_per_task": 8,
    "budget.max_concurrency": 3,
    "budget.assumed_in_per_mtok": 15.0,
    "budget.assumed_out_per_mtok": 75.0,
    "routing.weights": {"capability": 1.0, "reliability": 0.6, "cost": 0.5, "latency": 0.3, "preference": 0.8, "benchmark": 0.4, "tier": 0.6},
    "routing.prefer_free": False,
    "routing.version": 1,
    # your own order on top of the scores: {"all" or a kind of request: {"primary": "provider/model", "secondary": "provider/model"}}
    "routing.pins": {},
    "council.max_models": 3,
    "council.critique_rounds": 1,
    "rag.chunk_chars": 900,
    "rag.overlap": 150,
    "rag.top_k": 6,
    "rag.max_context_chars": 6000,
    "retention.events_days": 90,
    "voice.engine": "browser",  # browser | elevenlabs
    "voice.voice_id": "",
    "voice.model_id": "eleven_flash_v2_5",
    "voice.stability": 0.5,
    "voice.similarity": 0.75,
    "voice.speed": 1.0,
    "voice.stt": "browser",  # browser | openai | elevenlabs
}


class Database:
    """A thread-safe SQLite handle. One connection, serialized by a lock: plenty for a single user."""

    def __init__(self, path: str | Path):
        self.path = str(path)
        self.lock = threading.RLock()
        self.conn = self._connect(self.path)
        self.migrate()

    @staticmethod
    def _connect(path: str) -> sqlite3.Connection:
        conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        if path != ":memory:":
            conn.execute(f"PRAGMA journal_mode = {'DELETE' if os.environ.get('NEXUS_JOURNAL', '').upper() == 'DELETE' else 'WAL'}")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    # -------------------------------------------------------------------------------------------------- queries
    def q(self, sql: str, args: tuple | list | dict = ()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def one(self, sql: str, args: tuple | list | dict = ()) -> dict | None:
        with self.lock:
            r = self.conn.execute(sql, args).fetchone()
            return dict(r) if r else None

    def val(self, sql: str, args: tuple | list | dict = ()) -> Any:
        with self.lock:
            r = self.conn.execute(sql, args).fetchone()
            return r[0] if r else None

    def x(self, sql: str, args: tuple | list | dict = ()) -> sqlite3.Cursor:
        with self.lock:
            return self.conn.execute(sql, args)

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """A write transaction: everything inside commits together or not at all."""
        with self.lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield self.conn
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            else:
                self.conn.execute("COMMIT")

    # ------------------------------------------------------------------------------------------------ migrations
    def migrate(self) -> None:
        with self.lock:
            self.conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)")
            have = {r[0] for r in self.conn.execute("SELECT version FROM schema_migrations")}
            for version, name, sql in MIGRATIONS:
                if version in have:
                    continue
                self.conn.execute("BEGIN IMMEDIATE")
                try:
                    for stmt in _statements(sql):
                        self.conn.execute(stmt)
                    self.conn.execute("INSERT INTO schema_migrations VALUES (?,?,?)", (version, name, now()))
                    self.conn.execute("COMMIT")
                except BaseException:
                    self.conn.execute("ROLLBACK")
                    raise
            self.seed()

    def seed(self) -> None:
        t = now()
        with self.tx() as c:
            c.execute("INSERT OR IGNORE INTO users(user_id, display_name, created_at) VALUES ('me', '', ?)", (t,))
            for i, (cid, parent, name, desc, sens) in enumerate(CATEGORIES):
                c.execute("INSERT OR IGNORE INTO profile_categories VALUES (?,?,?,?,?,?)", (cid, parent, name, desc, sens, i))
            c.execute(
                "INSERT OR IGNORE INTO profile_entities(entity_id, user_id, kind, name, norm_name, created_at, updated_at) "
                "VALUES ('ent_self', 'me', 'self', 'You', 'you', ?, ?)",
                (t, t),
            )
            for k, v in DEFAULT_SETTINGS.items():
                c.execute("INSERT OR IGNORE INTO settings VALUES (?,?,?)", (k, json.dumps(v), t))

    # ------------------------------------------------------------------------------------------------- settings
    def setting(self, key: str, default: Any = None) -> Any:
        v = self.val("SELECT value FROM settings WHERE key = ?", (key,))
        return json.loads(v) if v is not None else DEFAULT_SETTINGS.get(key, default)

    def settings(self, prefix: str = "") -> dict[str, Any]:
        rows = self.q("SELECT key, value FROM settings WHERE key LIKE ? ORDER BY key", (prefix + "%",))
        return {r["key"]: json.loads(r["value"]) for r in rows}

    def set_setting(self, key: str, value: Any) -> None:
        self.x(
            "INSERT INTO settings VALUES (?,?,?) ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at", (key, json.dumps(value), now())
        )

    def audit(self, actor: str, action: str, target: str = "", detail: str = "") -> None:
        self.x("INSERT INTO audit_log(ts, actor, action, target, detail) VALUES (?,?,?,?,?)", (now(), actor, action, target, detail[:500]))

    # ---------------------------------------------------------------------------------------------- read-only SQL
    def readonly(self) -> sqlite3.Connection:
        """A separate read-only connection for the SQL console: the file is opened read-only and an authorizer refuses
        anything but reading, so a typed query can never change data or attach another file."""
        if self.path == ":memory:":
            raise RuntimeError("the SQL console needs a database file")
        conn = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}

        def auth(action, a1, a2, dbname, trigger):
            if action in allowed:
                return sqlite3.SQLITE_OK
            if action == sqlite3.SQLITE_PRAGMA and a1 in {"table_info", "table_xinfo", "index_list", "foreign_key_list"}:
                return sqlite3.SQLITE_OK
            return sqlite3.SQLITE_DENY

        conn.set_authorizer(auth)
        return conn

    def close(self) -> None:
        with self.lock:
            self.conn.close()

    def reopen(self) -> None:
        with self.lock:
            self.conn = self._connect(self.path)


def _statements(sql: str) -> list[str]:
    """Split a migration into statements (sqlite3.complete_statement handles semicolons inside strings)."""
    out, buf = [], ""
    for line in sql.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            if buf.strip():
                out.append(buf.strip())
            buf = ""
    if buf.strip():
        out.append(buf.strip())
    return out
