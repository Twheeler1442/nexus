"""Paths and process-level configuration. Everything NEXUS stores lives under one home folder (default ~/.nexus)."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Paths:
    home: Path

    @property
    def db(self) -> Path:
        return self.home / "nexus.db"

    @property
    def files(self) -> Path:
        return self.home / "files"

    @property
    def backups(self) -> Path:
        return self.home / "backups"

    @property
    def cache(self) -> Path:
        return self.home / "cache"

    @property
    def token_file(self) -> Path:
        return self.home / "api.token"

    def ensure(self) -> Paths:
        for p in (self.home, self.files, self.backups, self.cache):
            p.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.home, 0o700)
        except OSError:
            pass
        return self


def default_home() -> Path:
    return Path(os.environ.get("NEXUS_HOME") or Path.home() / ".nexus").expanduser()


def api_token(paths: Paths) -> str:
    """A random token for the local API, created once and kept in the home folder (mode 600)."""
    env = os.environ.get("NEXUS_TOKEN")
    if env:
        return env
    f = paths.token_file
    if f.exists():
        return f.read_text().strip()
    tok = secrets.token_urlsafe(32)
    f.write_text(tok)
    try:
        os.chmod(f, 0o600)
    except OSError:
        pass
    return tok
