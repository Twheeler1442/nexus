"""Operations: the read-only SQL console and table browser, backups (optionally encrypted) with restore tests, full
export, the privacy dashboard and local system metrics."""

from __future__ import annotations

import csv
import io
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from .db import Database, now
from .secretstore import SecretStore

INTERNAL = re.compile(r"^(sqlite_|search_fts_|schema_migrations$)")
USER_TABLES = [
    "users",
    "profile_categories",
    "profile_attributes",
    "attribute_versions",
    "profile_sources",
    "profile_entities",
    "profile_links",
    "goals",
    "projects",
    "profile_context_links",
    "profile_permissions",
    "memories",
    "conversations",
    "messages",
    "documents",
    "document_chunks",
    "research_runs",
    "research_findings",
    "agents",
    "param_profiles",
    "settings",
    "tasks",
    "provider_calls",
    "context_usage",
    "approvals",
    "audit_log",
]
KEY_TABLES = ["profile_attributes", "memories", "messages", "documents", "events"]


# ------------------------------------------------------------------------------------------------------ database
def schema(db: Database) -> list[dict]:
    out = []
    for t in db.q("SELECT name, type, sql FROM sqlite_master WHERE type IN ('table','view') ORDER BY type, name"):
        if INTERNAL.match(t["name"]):
            continue
        cols = db.q(f'PRAGMA table_info("{t["name"]}")')
        fks = db.q(f'PRAGMA foreign_key_list("{t["name"]}")') if t["type"] == "table" else []
        idx = db.q(f'PRAGMA index_list("{t["name"]}")') if t["type"] == "table" else []
        n = db.val(f'SELECT COUNT(*) FROM "{t["name"]}"') if t["name"] != "search_fts" else db.val("SELECT COUNT(*) FROM search_fts")
        out.append(
            {
                "name": t["name"],
                "type": t["type"],
                "rows": n,
                "columns": [{"name": c["name"], "type": c["type"], "pk": bool(c["pk"]), "notnull": bool(c["notnull"])} for c in cols],
                "foreign_keys": [{"from": f["from"], "table": f["table"], "to": f["to"], "on_delete": f["on_delete"]} for f in fks],
                "indexes": [i["name"] for i in idx],
                "dataset": t["name"].startswith("data_"),
                "sql": t["sql"],
            }
        )
    return out


def table_rows(db: Database, table: str, page: int = 0, size: int = 50, sort: str | None = None, desc: bool = False, q: str | None = None) -> dict:
    names = {r["name"] for r in db.q("SELECT name FROM sqlite_master WHERE type IN ('table','view')")}
    if table not in names or INTERNAL.match(table):
        raise ValueError("unknown table")
    cols = [c["name"] for c in db.q(f'PRAGMA table_info("{table}")')]
    where, args = "", []
    if q:
        text_cols = [c for c in cols if c not in ("vec",)]
        where = "WHERE " + " OR ".join(f'CAST("{c}" AS TEXT) LIKE ?' for c in text_cols)
        args = [f"%{q}%"] * len(text_cols)
    order = f'ORDER BY "{sort}" {"DESC" if desc else "ASC"}' if sort in cols else ""
    size = max(1, min(size, 500))
    total = db.val(f'SELECT COUNT(*) FROM "{table}" {where}', args)
    rows = db.q(f'SELECT * FROM "{table}" {where} {order} LIMIT ? OFFSET ?', (*args, size, page * size))
    for r in rows:
        for k, v in r.items():
            if isinstance(v, bytes):
                r[k] = f"<{len(v)} bytes>"
    return {"table": table, "columns": cols, "rows": rows, "total": total, "page": page, "size": size}


def run_sql(db: Database, sql: str, limit: int = 1000) -> dict:
    """Read-only by construction: separate read-only connection plus an authorizer that refuses writes and ATTACH."""
    sql = sql.strip().rstrip(";")
    if not sql:
        raise ValueError("empty query")
    if ";" in sql:
        raise ValueError("one statement at a time")
    t0 = time.perf_counter()
    conn = db.readonly()
    try:
        cur = conn.execute(sql)
        cols = [d[0] for d in cur.description or []]
        rows = cur.fetchmany(limit + 1)
        ms = (time.perf_counter() - t0) * 1000
        out = {
            "columns": cols,
            "rows": [[f"<{len(v)} bytes>" if isinstance(v, bytes) else v for v in r] for r in rows[:limit]],
            "truncated": len(rows) > limit,
            "ms": round(ms, 2),
        }
        db.x("INSERT INTO query_history(sql, ok, row_count, ms, created_at) VALUES (?,?,?,?,?)", (sql[:4000], 1, len(out["rows"]), ms, now()))
        return out
    except sqlite3.Error as e:
        db.x("INSERT INTO query_history(sql, ok, ms, error, created_at) VALUES (?,?,?,?,?)", (sql[:4000], 0, (time.perf_counter() - t0) * 1000, str(e)[:300], now()))
        msg = "this console is read-only" if "not authorized" in str(e) else str(e)
        raise ValueError(msg) from e
    finally:
        conn.close()


def schema_prompt(db: Database) -> str:
    """Table and column names only (never data) for natural-language query generation."""
    lines = []
    for t in schema(db):
        if t["name"] in ("embeddings", "search_fts", "settings", "audit_log", "query_history"):
            continue
        lines.append(f"{t['name']}({', '.join(c['name'] + ' ' + (c['type'] or '') for c in t['columns'])})")
    return "\n".join(lines)


# -------------------------------------------------------------------------------------------------------- backups
def _fernet(secrets: SecretStore):
    from cryptography.fernet import Fernet

    k = secrets.get("backup:key")
    if not k:
        k = Fernet.generate_key().decode()
        secrets.set("backup:key", k)
    return Fernet(k.encode())


def backup(db: Database, folder: Path, secrets: SecretStore, encrypt: bool = True) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    t = datetime.now(timezone.utc)
    stamp = t.strftime("%Y%m%d-%H%M%S-") + f"{t.microsecond // 1000:03d}"
    tmp = Path(tempfile.mkstemp(suffix=".db")[1])
    try:
        dst = sqlite3.connect(tmp)
        with db.lock:
            db.conn.backup(dst)
        dst.close()
        data = tmp.read_bytes()
    finally:
        tmp.unlink(missing_ok=True)
    name = f"nexus-{stamp}.db" + (".enc" if encrypt else "")
    n = 1
    while (folder / name).exists():  # never overwrite an existing backup
        n += 1
        name = f"nexus-{stamp}-{n}.db" + (".enc" if encrypt else "")
    path = folder / name
    path.write_bytes(_fernet(secrets).encrypt(data) if encrypt else data)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    db.audit("user", "backup.create", name, f"{len(data)} bytes, encrypted={encrypt}")
    return {"name": name, "bytes": path.stat().st_size, "encrypted": encrypt, "created_at": now()}


def list_backups(folder: Path) -> list[dict]:
    if not folder.exists():
        return []
    return [
        {
            "name": p.name,
            "bytes": p.stat().st_size,
            "encrypted": p.suffix == ".enc",
            "created_at": datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        for p in sorted(folder.glob("nexus-*.db*"), reverse=True)
    ]


def _materialize(folder: Path, name: str, secrets: SecretStore) -> Path:
    if "/" in name or "\\" in name or not re.fullmatch(r"nexus-[0-9\-]+\.db(\.enc)?", name):
        raise ValueError("bad backup name")
    src = folder / name
    if not src.exists():
        raise ValueError("no such backup")
    data = src.read_bytes()
    if name.endswith(".enc"):
        data = _fernet(secrets).decrypt(data)
    tmp = Path(tempfile.mkstemp(suffix=".db")[1])
    tmp.write_bytes(data)
    return tmp


def backup_path(folder: Path, name: str) -> Path:
    if "/" in name or "\\" in name or not re.fullmatch(r"nexus-[0-9\-]+\.db(\.enc)?", name) or not (folder / name).exists():
        raise ValueError("no such backup")
    return folder / name


def import_backup(folder: Path, filename: str, data: bytes, secrets: SecretStore) -> dict:
    """Store a backup made by another copy of NEXUS under a fresh name, then run the restore test on it. Plain backups
    move between copies; an encrypted one opens only where its key lives (the copy that made it)."""
    encrypted = not data.startswith(b"SQLite format 3\x00")
    if encrypted and not data[:4] == b"gAAA":
        raise ValueError("that file is not a NEXUS backup (neither a SQLite database nor an encrypted backup)")
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    name = f"nexus-{stamp}-{int(time.time() * 1000) % 1000:03d}.db" + (".enc" if encrypted else "")
    (folder / name).write_bytes(data)
    try:
        check = verify_backup(folder, name, secrets)
    except Exception as e:
        (folder / name).unlink(missing_ok=True)
        hint = " It is encrypted with a key that lives in the copy that made it: make a plain backup there instead." if encrypted else ""
        raise ValueError(f"the backup did not pass the restore test: {str(e)[:160]}.{hint}") from e
    return {"name": name, "from": filename[:120], **check}


def verify_backup(folder: Path, name: str, secrets: SecretStore) -> dict:
    """Restore test without touching the live database: decrypt to a temporary file, run SQLite's integrity check and
    count the key tables."""
    tmp = _materialize(folder, name, secrets)
    try:
        conn = sqlite3.connect(tmp)
        ok = conn.execute("PRAGMA integrity_check").fetchone()[0]
        fk = conn.execute("PRAGMA foreign_key_check").fetchall()
        counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in KEY_TABLES}
        version = conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
        conn.close()
        return {"name": name, "integrity": ok, "foreign_key_violations": len(fk), "counts": counts, "schema_version": version, "ok": ok == "ok" and not fk}
    finally:
        tmp.unlink(missing_ok=True)


def restore(db: Database, folder: Path, name: str, secrets: SecretStore) -> dict:
    check = verify_backup(folder, name, secrets)
    if not check["ok"]:
        raise ValueError("the backup failed its integrity check; nothing was restored")
    tmp = _materialize(folder, name, secrets)
    safety = backup(db, folder, secrets, encrypt=True)  # the current state, in case the restore was a mistake
    try:
        with db.lock:
            db.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            db.close()
            for ext in ("-wal", "-shm"):
                Path(db.path + ext).unlink(missing_ok=True)
            shutil.copyfile(tmp, db.path)
            db.reopen()
            db.migrate()
    finally:
        tmp.unlink(missing_ok=True)
    db.audit("user", "backup.restore", name, f"safety copy {safety['name']}")
    return {"restored": name, "safety_backup": safety["name"], "check": check}


# --------------------------------------------------------------------------------------------------------- export
def export_zip(db: Database) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        manifest = {"format": "nexus-export", "version": 1, "exported_at": now(), "tables": {}}
        for t in USER_TABLES:
            rows = db.q(f"SELECT * FROM {t}")
            z.writestr(f"json/{t}.json", json.dumps(rows, ensure_ascii=False, indent=1, default=str))
            manifest["tables"][t] = len(rows)
        for name in ("v_profile_attributes",):
            rows = db.q(f"SELECT * FROM {name}")
            s = io.StringIO()
            if rows:
                w = csv.DictWriter(s, fieldnames=list(rows[0].keys()))
                w.writeheader()
                w.writerows(rows)
            z.writestr("profile_attributes.csv", s.getvalue())
        for t in [r["name"] for r in db.q("SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'data_%'")]:
            rows = db.q(f'SELECT * FROM "{t}"')
            s = io.StringIO()
            if rows:
                w = csv.DictWriter(s, fieldnames=list(rows[0].keys()))
                w.writeheader()
                w.writerows(rows)
            z.writestr(f"datasets/{t}.csv", s.getvalue())
        lines = [f"# Your NEXUS profile\n\nExported {manifest['exported_at']}\n"]
        for r in db.q("SELECT category, attribute_key, typed_value, status, source_type FROM v_profile_attributes WHERE status = 'confirmed' ORDER BY category"):
            lines.append(f"- **{r['category']}**, {r['attribute_key']}: {json.loads(r['typed_value'])}")
        z.writestr("profile.md", "\n".join(lines) + "\n")
        manifest["note"] = "Credentials are never exported. Events and embeddings are omitted; they are derived and rebuilt."
        z.writestr("manifest.json", json.dumps(manifest, indent=1))
    return buf.getvalue()


# -------------------------------------------------------------------------------------------------------- privacy
def privacy(db: Database, providers: list[dict], secrets: SecretStore, host: str) -> dict:
    counts = {
        t: db.val(f"SELECT COUNT(*) FROM {t}")
        for t in ("profile_attributes", "profile_entities", "goals", "projects", "memories", "messages", "documents", "document_chunks", "research_findings", "events")
    }
    local = {
        "attributes": db.val("SELECT COUNT(*) FROM profile_attributes WHERE local_only = 1 AND status IN ('confirmed','proposed')"),
        "documents": db.val("SELECT COUNT(*) FROM documents WHERE local_only = 1"),
        "memories": db.val("SELECT COUNT(*) FROM memories WHERE local_only = 1"),
        "projects": db.val("SELECT COUNT(*) FROM projects WHERE local_only = 1"),
    }
    sensitive = db.val("SELECT COUNT(*) FROM profile_attributes WHERE sensitivity = 'sensitive' AND status IN ('confirmed','proposed')")
    transfers = db.q(
        "SELECT c.call_id, c.started_at, c.provider_id, c.model_id, c.purpose, c.status, c.request_bytes, c.is_fixture, "
        "SUM(u.transmitted = 1) AS items_sent, SUM(u.transmitted = 0) AS items_withheld "
        "FROM provider_calls c LEFT JOIN context_usage u ON u.call_id = c.call_id GROUP BY c.call_id ORDER BY c.started_at DESC LIMIT 40"
    )
    destinations = db.q("SELECT provider_id, COUNT(*) calls, SUM(request_bytes) bytes, MAX(started_at) last FROM provider_calls GROUP BY provider_id ORDER BY last DESC")
    withheld = db.q("SELECT reason, COUNT(*) n FROM context_usage WHERE transmitted = 0 GROUP BY reason ORDER BY n DESC")
    return {
        "stored_locally": counts,
        "local_only": local,
        "sensitive_attributes": sensitive,
        "recent_transfers": transfers,
        "destinations": destinations,
        "withheld": withheld,
        "secret_store": secrets.describe(),
        "providers": [
            {
                "provider_id": p["provider_id"],
                "label": p["label"],
                "has_key": p["has_key"],
                "enabled": bool(p["enabled"]),
                "status": p["status"],
                "is_local": bool(p["is_local"]),
            }
            for p in providers
        ],
        "settings": {k: v for k, v in db.settings().items() if k.split(".")[0] in ("capture", "memory", "retention")},
        "network": {"bound_to": host, "exposed": host not in ("127.0.0.1", "localhost", "::1"), "token_required": True},
        "database_file": db.path,
    }


def metrics() -> dict:
    out: dict = {"measured": True, "time": now()}
    try:
        import psutil

        vm = psutil.virtual_memory()
        du = psutil.disk_usage(str(Path.home()))
        net = psutil.net_io_counters()
        out.update(
            {
                "cpu_percent": psutil.cpu_percent(interval=None),
                "cpu_count": psutil.cpu_count(),
                "ram_used_gb": round(vm.used / 1e9, 2),
                "ram_total_gb": round(vm.total / 1e9, 2),
                "ram_percent": vm.percent,
                "disk_free_gb": round(du.free / 1e9, 1),
                "disk_percent": du.percent,
                "net_sent_mb": round(net.bytes_sent / 1e6, 1),
                "net_recv_mb": round(net.bytes_recv / 1e6, 1),
                "process_rss_mb": round(psutil.Process().memory_info().rss / 1e6, 1),
            }
        )
    except Exception:
        out["measured"] = False
        out["note"] = "Install the 'metrics' extra (psutil) to see CPU, memory, disk and network."
    out["gpu"] = "not available to the server (the browser reports its own renderer)"
    return out
