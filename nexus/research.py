"""Research records and source excerpts.

Search results arrive from a search model (Perplexity) as citations. For the top few, NEXUS fetches the page itself
(public http(s) only, private and loopback addresses refused, size and time capped, no cookies, no JavaScript) and
keeps the paragraph that best matches the question, so a finding carries real source text that is visibly separate
from the model's summary. Fetched text is untrusted data: it is stored and quoted, never followed.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from html.parser import HTMLParser
from urllib.parse import urlparse

import httpx
import numpy as np

from .context import Memory
from .db import Database, now
from .index import SearchIndex

MAX_BYTES = 1_500_000


class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "header", "form", "aside"}
    BLOCK = {"p", "div", "li", "h1", "h2", "h3", "h4", "td", "th", "br", "section", "article", "tr", "blockquote", "pre"}

    def __init__(self):
        super().__init__()
        self.depth = 0
        self.out: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.depth += 1
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.depth:
            self.depth -= 1
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.depth:
            self.out.append(data)


def html_text(html: str) -> str:
    p = _Text()
    try:
        p.feed(html)
    except Exception:
        pass
    text = "".join(p.out)
    return re.sub(r"\n\s*\n+", "\n\n", re.sub(r"[ \t\r\f\v]+", " ", text)).strip()


def public_host(url: str) -> bool:
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        return False
    try:
        infos = socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except OSError:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            return False
    return True


class Research:
    def __init__(self, db: Database, index: SearchIndex, memory: Memory, client: httpx.AsyncClient | None = None):
        self.db = db
        self.index = index
        self.memory = memory
        self.client = client or httpx.AsyncClient(follow_redirects=False)

    async def fetch(self, url: str) -> str | None:
        if not await asyncio.to_thread(public_host, url):
            return None
        try:
            async with self.client.stream(
                "GET", url, timeout=httpx.Timeout(8.0), headers={"User-Agent": "NEXUS research fetcher (personal, single user)", "Accept": "text/html,text/plain"}
            ) as r:
                if r.status_code != 200:
                    return None
                ctype = r.headers.get("content-type", "")
                if "html" not in ctype and "text/plain" not in ctype:
                    return None
                buf = bytearray()
                async for chunk in r.aiter_bytes():
                    buf += chunk
                    if len(buf) > MAX_BYTES:
                        break
        except httpx.HTTPError:
            return None
        raw = buf.decode("utf-8", "replace")
        return html_text(raw) if "html" in ctype else raw

    def best_passage(self, text: str, query: str, size: int = 700) -> str:
        paras = [p.strip() for p in re.split(r"\n\s*\n", text) if 80 <= len(p.strip()) <= 4000]
        if not paras:
            return text[:size]
        q = self.index.enc.encode(query)
        sims = self.index.enc.encode_many(paras) @ q
        return paras[int(np.argmax(sims))][:size]

    async def excerpts(self, run, run_id: str, findings: list[dict], max_pages: int = 4) -> int:
        async def one(f: dict) -> bool:
            text = await self.fetch(f["url"])
            if not text:
                return False
            ex = self.best_passage(text, run.text)
            self.db.x("UPDATE research_findings SET excerpt = ? WHERE finding_id = ?", (ex, f["finding_id"]))
            self.index.put("finding", f["finding_id"], f"{f.get('title') or ''} {ex}")
            return True

        res = await asyncio.gather(*[one(f) for f in findings[:max_pages]])
        return sum(res)

    # -------------------------------------------------------------------------------------------------- records
    def runs(self, limit: int = 50) -> list[dict]:
        return self.db.q(
            "SELECT r.*, (SELECT COUNT(*) FROM research_findings f WHERE f.run_id = r.run_id) AS findings FROM research_runs r ORDER BY created_at DESC LIMIT ?", (limit,)
        )

    def run(self, run_id: str) -> dict:
        r = self.db.one("SELECT * FROM research_runs WHERE run_id = ?", (run_id,))
        if not r:
            raise KeyError(run_id)
        r["findings"] = self.db.q("SELECT * FROM research_findings WHERE run_id = ? ORDER BY rank", (run_id,))
        return r

    def validate(self, finding_id: str, validation: str) -> dict:
        if validation not in ("unverified", "verified", "rejected"):
            raise ValueError("bad validation")
        self.db.x("UPDATE research_findings SET validation = ? WHERE finding_id = ?", (validation, finding_id))
        if validation == "rejected":
            self.index.drop("finding", finding_id)
        return self.db.one("SELECT * FROM research_findings WHERE finding_id = ?", (finding_id,))

    def to_memory(self, finding_id: str) -> dict:
        f = self.db.one("SELECT * FROM research_findings WHERE finding_id = ?", (finding_id,))
        if not f:
            raise KeyError(finding_id)
        content = f"{f['title'] or f['url']}: {f['excerpt'] or '(no excerpt fetched)'} (source: {f['url']}, retrieved {f['retrieved_at'][:10]})"
        m = self.memory.add(content, kind="semantic", importance=0.6, source={"source_type": "research", "locator": f["url"], "excerpt": (f["excerpt"] or "")[:300]})
        self.db.x("UPDATE research_findings SET memory_id = ?, validation = 'verified' WHERE finding_id = ?", (m["memory_id"], finding_id))
        return m

    def delete_run(self, run_id: str) -> None:
        ids = [r["finding_id"] for r in self.db.q("SELECT finding_id FROM research_findings WHERE run_id = ?", (run_id,))]
        self.db.x("DELETE FROM research_runs WHERE run_id = ?", (run_id,))
        self.index.drop_many("finding", ids)
        self.db.audit("user", "research.delete", run_id, f"{len(ids)} findings")

    @staticmethod
    def stamp() -> str:
        return now()
