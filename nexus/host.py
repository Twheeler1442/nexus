"""Services the page around NEXUS can lend it, used only by the browser editions.

Inside claude.ai the page can ask Claude through its own capability; the Python backend runs in a Web Worker and
cannot reach that directly, so the browser bridge installs a Host here that forwards the request to the page. Locally
and on a plain website nothing is installed and `available()` is false.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, Protocol


class Host(Protocol):
    def has(self, capability: str) -> bool: ...

    async def call(self, op: str, payload: dict, on_text: Callable[[str], Awaitable[None] | None] | None = None) -> Any: ...


HOST: Host | None = None


def install(host: Host | None) -> None:
    global HOST
    HOST = host


def available(capability: str) -> bool:
    return HOST is not None and HOST.has(capability)
