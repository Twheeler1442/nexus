"""Wires the services together. One Nexus instance per home folder."""

from __future__ import annotations

import os
from pathlib import Path

import httpx

from .config import Paths, default_home
from .context import ContextBuilder, Memory
from .db import Database, new_id, now
from .documents import Documents
from .events import EventBus
from .index import SearchIndex
from .orchestrator import Orchestrator
from .profile import Profile
from .providers import Registry
from .relay import RelayHub
from .research import Research
from .routing import Budget, Router
from .secretstore import SecretStore
from .text import Encoder
from .voice import Voice

AGENTS = [
    ("General assistant", "Everyday help", "Be practical and concise. Ask one question when the request is ambiguous.", []),
    (
        "Data scientist",
        "Data science and statistics",
        "Think in terms of data, assumptions and uncertainty. Show the method, name the test, give effect sizes with intervals.",
        ["work", "goals", "communication"],
    ),
    (
        "Research analyst",
        "Research and synthesis",
        "Separate what sources show from what you infer. Flag weak or dated sources.",
        ["work", "goals", "communication", "interests"],
    ),
    (
        "Software engineer",
        "Software development and code review",
        "Write correct, idiomatic code. Point out edge cases, tests and security issues.",
        ["work", "communication"],
    ),
    (
        "Career coach",
        "Career development and job search",
        "Be specific to the user's actual experience and goals. No generic advice.",
        ["work", "goals", "identity", "communication"],
    ),
    (
        "Database administrator",
        "SQL, schemas and data engineering",
        "Prefer clear, indexed, set-based SQL. Explain trade-offs in schema design.",
        ["work", "communication"],
    ),
]

_ENCODER: Encoder | None = None


def encoder() -> Encoder:
    global _ENCODER
    if _ENCODER is None:
        _ENCODER = Encoder()
    return _ENCODER


class Nexus:
    def __init__(self, home: str | Path | None = None, *, secret_backend: str | None = None, client: httpx.AsyncClient | None = None, host: str = "127.0.0.1"):
        self.paths = Paths(Path(home) if home else default_home()).ensure()
        self.host = host
        self.edition = os.environ.get("NEXUS_EDITION", "local")  # local | web | claude
        self.db = Database(self.paths.db)
        self.secrets = SecretStore(self.paths.home, backend=secret_backend)
        self.bus = EventBus(self.db)
        self.client = client or httpx.AsyncClient(follow_redirects=False, limits=httpx.Limits(max_connections=20, max_keepalive_connections=10))
        self.registry = Registry(self.db, self.secrets, self.client)
        self.relays = RelayHub(self.bus, float(self.db.setting("relay.timeout_min") or 30) * 60)
        self.registry.relays = self.relays
        self.index = SearchIndex(self.db, encoder())
        self.profile = Profile(self.db, self.index)
        self.memory = Memory(self.db, self.index)
        self.context = ContextBuilder(self.db, self.index, self.profile)
        self.budget = Budget(self.db, self.registry)
        self.router = Router(self.db, self.registry, self.budget)
        self.research = Research(self.db, self.index, self.memory, self.client)
        self.orchestrator = Orchestrator(self.db, self.bus, self.registry, self.budget, self.router, self.context, self.profile, self.memory, self.research)
        self.documents = Documents(self.db, self.index, self.paths.files)
        self.voice = Voice(self.db, self.bus, self.registry)
        self._seed_agents()
        self.bus.prune(int(self.db.setting("retention.events_days")))

    def _seed_agents(self) -> None:
        if self.db.val("SELECT COUNT(*) FROM agents"):
            return
        import json

        t = now()
        with self.db.tx() as c:
            for name, role, instr, cats in AGENTS:
                c.execute(
                    "INSERT INTO agents(agent_id, name, role, instructions, categories, autonomy, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                    (new_id("agt"), name, role, instr, json.dumps(cats), "assisted", t, t),
                )
            c.execute(
                "INSERT OR IGNORE INTO param_profiles(profile_id, name, params, routing, is_default, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                ("pp_default", "Balanced", json.dumps({"temperature": 0.5, "max_tokens": 1500}), "{}", 1, t, t),
            )
            c.execute(
                "INSERT OR IGNORE INTO param_profiles(profile_id, name, params, routing, is_default, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                ("pp_precise", "Precise", json.dumps({"temperature": 0.1, "max_tokens": 2000, "reasoning_effort": "medium"}), "{}", 0, t, t),
            )
            c.execute(
                "INSERT OR IGNORE INTO param_profiles(profile_id, name, params, routing, is_default, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                ("pp_creative", "Creative", json.dumps({"temperature": 0.9, "top_p": 0.95, "max_tokens": 1500}), "{}", 0, t, t),
            )

    async def aclose(self) -> None:
        await self.client.aclose()
        self.db.close()
