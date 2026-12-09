"""Document ingestion: keep the original file, extract text with a locator for every piece (page, sheet and cell range,
row range, section and paragraph, line range), index it for retrieval, and load tabular files into real SQLite tables
you can query in the Database Studio.

Honesty rules: a PDF page with no text layer is reported as unread (OCR is not configured), Excel formulas are read
as the values Excel last saved (not recalculated), and nothing is invented to fill a gap. SQL files are read as text and
never executed. Archives are refused for now.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import zipfile
from pathlib import Path

from .db import Database, new_id, now
from .index import SearchIndex
from .research import html_text

MAX_FILE = 50 * 1024 * 1024
MAX_UNZIPPED = 300 * 1024 * 1024
MAX_ROWS = 200_000
TEXT_EXT = {".txt", ".md", ".markdown", ".sql", ".py", ".r", ".js", ".ts", ".yaml", ".yml", ".xml", ".log", ".ini", ".toml"}


class Unsupported(Exception):
    pass


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    return (s or "data")[:40]


def infer(values: list) -> str:
    vals = [v for v in values if v not in (None, "")]
    if not vals:
        return "TEXT"
    if all(isinstance(v, bool) for v in vals):
        return "INTEGER"
    try:
        if all(float(v) == int(float(v)) and not isinstance(v, float) and "." not in str(v) for v in vals):
            return "INTEGER"
    except (ValueError, TypeError, OverflowError):
        return "TEXT"
    try:
        [float(v) for v in vals]
        return "REAL"
    except (ValueError, TypeError):
        return "TEXT"


class Documents:
    def __init__(self, db: Database, index: SearchIndex, files_dir: Path):
        self.db = db
        self.index = index
        self.dir = files_dir

    # -------------------------------------------------------------------------------------------------- ingest
    def ingest(self, name: str, data: bytes, local_only: bool = False, sensitivity: str = "normal", project_id: str | None = None) -> dict:
        if len(data) > MAX_FILE:
            raise Unsupported(f"file is larger than {MAX_FILE // 1024 // 1024} MB")
        ext = Path(name).suffix.lower()
        sha = hashlib.sha256(data).hexdigest()
        dup = self.db.one("SELECT * FROM documents WHERE sha256 = ?", (sha,))
        if dup:
            return {**dup, "duplicate": True}
        if ext in {".xlsx", ".xlsm", ".docx", ".pptx"}:
            self._check_zip(data)
        if ext in {".zip", ".7z", ".rar", ".gz", ".tar"}:
            raise Unsupported("archives are not unpacked yet; extract the files you want and drop them in")
        chunks, notes, units, tables, status, mime = self._parse(name, ext, data)
        did = new_id("doc")
        stored = self.dir / f"{sha[:16]}{ext}"
        stored.write_bytes(data)
        size = int(self.db.setting("rag.chunk_chars"))
        rows = []
        for ord_, (loc, method, text) in enumerate(self._split(chunks, size)):
            rows.append((new_id("chk"), did, ord_, loc, method, text))
        with self.db.tx() as c:
            c.execute(
                "INSERT INTO documents(document_id, name, mime, sha256, size_bytes, stored_path, project_id, local_only, sensitivity, status, parse_notes, units, "
                "dataset_table, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    did,
                    name[:200],
                    mime,
                    sha,
                    len(data),
                    str(stored),
                    project_id,
                    int(local_only),
                    sensitivity,
                    status,
                    "\n".join(notes),
                    units,
                    ",".join(tables) or None,
                    now(),
                ),
            )
            c.executemany("INSERT INTO document_chunks VALUES (?,?,?,?,?,?)", rows)
        for cid, _, _, loc, _, text in rows:
            self.index.put("chunk", cid, f"{name} {loc}: {text}")
        return self.get(did)

    def _check_zip(self, data: bytes) -> None:
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                total = sum(i.file_size for i in z.infolist())
                if total > MAX_UNZIPPED or (len(data) and total / len(data) > 200):
                    raise Unsupported("the file expands to an unsafe size (possible zip bomb)")
        except zipfile.BadZipFile as e:
            raise Unsupported("the file is not a valid Office document") from e

    def _split(self, chunks: list[tuple[str, str, str]], size: int):
        for loc, method, text in chunks:
            text = text.strip()
            if not text:
                continue
            if len(text) <= size * 1.3:
                yield loc, method, text
                continue
            paras = re.split(r"\n\s*\n", text)
            buf, part = "", 1
            for p in paras:
                while len(p) > size * 1.5:  # one enormous paragraph: cut it
                    yield f"{loc} (part {part})", method, (buf + "\n\n" + p[:size]).strip()
                    buf, p, part = "", p[size:], part + 1
                if len(buf) + len(p) > size and buf:
                    yield f"{loc} (part {part})", method, buf.strip()
                    buf, part = "", part + 1
                buf += "\n\n" + p
            if buf.strip():
                yield (f"{loc} (part {part})" if part > 1 else loc), method, buf.strip()

    def _parse(self, name: str, ext: str, data: bytes):
        notes: list[str] = []
        tables: list[str] = []
        status = "parsed"
        if ext == ".pdf":
            from pypdf import PdfReader

            r = PdfReader(io.BytesIO(data))
            chunks, empty = [], []
            for i, page in enumerate(r.pages, 1):
                try:
                    t = page.extract_text() or ""
                except Exception:
                    t = ""
                if len(t.strip()) < 20:
                    empty.append(i)
                else:
                    chunks.append((f"p. {i}", "pdf-text", t))
            if empty:
                notes.append(
                    f"{len(empty)} of {len(r.pages)} pages have no text layer (likely scanned): pages {self._ranges(empty)}. "
                    "OCR is not configured, so they were not read."
                )
                status = "failed" if len(empty) == len(r.pages) else "partial"
            meta = r.metadata or {}
            if meta.get("/Title"):
                notes.append(f"Title in metadata: {meta.get('/Title')}")
            return chunks, notes, len(r.pages), tables, status, "application/pdf"
        if ext == ".docx":
            import docx

            d = docx.Document(io.BytesIO(data))
            chunks, heading, buf, start = [], "Start", [], 1
            for i, p in enumerate(d.paragraphs, 1):
                if p.style is not None and p.style.name.lower().startswith("heading") and p.text.strip():
                    if buf:
                        chunks.append((f"{heading} (¶{start}-{i - 1})", "docx", "\n".join(buf)))
                    heading, buf, start = p.text.strip()[:80], [], i
                elif p.text.strip():
                    buf.append(p.text)
            if buf:
                chunks.append((f"{heading} (¶{start}-{len(d.paragraphs)})", "docx", "\n".join(buf)))
            for ti, t in enumerate(d.tables, 1):
                rows = ["\t".join(c.text.strip() for c in r.cells) for r in t.rows]
                chunks.append((f"table {ti}", "docx-table", "\n".join(rows)))
            return chunks, notes, len(d.paragraphs), tables, status, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        if ext in {".xlsx", ".xlsm"}:
            import openpyxl

            wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            wbf = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=False)
            chunks = []
            formulas = 0
            for ws in wbf.worksheets:
                for row in ws.iter_rows(values_only=True):
                    formulas += sum(1 for v in row if isinstance(v, str) and v.startswith("="))
            for ws in wb.worksheets:
                rows = [list(r) for r in ws.iter_rows(values_only=True)]
                rows = [r for r in rows if any(v not in (None, "") for v in r)]
                if not rows:
                    continue
                tname = self._load_table(f"{Path(name).stem}_{ws.title}", rows)
                if tname:
                    tables.append(tname)
                width = max(len(r) for r in rows)
                for s in range(0, len(rows), 40):
                    block = rows[s : s + 40]
                    end_col = openpyxl.utils.get_column_letter(max(1, width))
                    text = "\n".join("\t".join("" if v is None else str(v) for v in r) for r in ([rows[0]] if s else []) + block)
                    chunks.append((f"{ws.title}!A{s + 1}:{end_col}{s + len(block)}", "xlsx-values", text))
            names = list(wb.defined_names.keys()) if hasattr(wb.defined_names, "keys") else []
            if formulas:
                notes.append(f"{formulas} formula cells: values shown are the results Excel last saved; NEXUS reads formulas, it does not recalculate them.")
            if names:
                notes.append("Named ranges: " + ", ".join(names[:20]))
            notes.append(f"{len(wb.worksheets)} sheets; loaded as tables: {', '.join(tables) or 'none'}")
            return chunks, notes, len(wb.worksheets), tables, status, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if ext in {".csv", ".tsv"}:
            text = self._decode(data)
            try:
                dialect = csv.Sniffer().sniff(text[:20000], delimiters=",\t;|")
            except csv.Error:
                dialect = csv.excel_tab if ext == ".tsv" else csv.excel
            rows = [r for r in csv.reader(io.StringIO(text), dialect) if any(x.strip() for x in r)]
            if not rows:
                raise Unsupported("the file has no rows")
            tname = self._load_table(Path(name).stem, rows)
            if tname:
                tables.append(tname)
            chunks = []
            for s in range(1, len(rows), 40):
                block = rows[s : s + 40]
                chunks.append((f"rows {s}-{s + len(block) - 1}", "csv", "\n".join(",".join(r) for r in [rows[0]] + block)))
            notes.append(f"Delimiter {repr(getattr(dialect, 'delimiter', ','))}; {len(rows) - 1} data rows; loaded as table {tname}.")
            return chunks or [("header", "csv", ",".join(rows[0]))], notes, len(rows) - 1, tables, status, "text/csv"
        if ext == ".json":
            text = self._decode(data)
            try:
                obj = json.loads(text)
                pretty = json.dumps(obj, indent=1, ensure_ascii=False)
                chunks = [(f"lines {i + 1}-{i + 60}", "json", "\n".join(pretty.splitlines()[i : i + 60])) for i in range(0, len(pretty.splitlines()), 60)]
                return chunks, notes, len(pretty.splitlines()), tables, status, "application/json"
            except json.JSONDecodeError as e:
                notes.append(f"Invalid JSON ({e.msg} at line {e.lineno}); read as plain text.")
                return self._lines(text), notes, text.count("\n") + 1, tables, "partial", "application/json"
        if ext in {".html", ".htm"}:
            text = html_text(self._decode(data))
            return self._lines(text), notes, text.count("\n") + 1, tables, status, "text/html"
        if ext in TEXT_EXT or not ext:
            text = self._decode(data)
            if ext == ".sql":
                notes.append("SQL is shown as text and never executed.")
            return self._lines(text), notes, text.count("\n") + 1, tables, status, "text/plain"
        raise Unsupported(f"{ext} files are not supported yet (supported: PDF, DOCX, XLSX, CSV/TSV, JSON, HTML, TXT, Markdown, SQL and code)")

    @staticmethod
    def _decode(data: bytes) -> str:
        for enc in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
            try:
                t = data.decode(enc)
                if enc == "utf-16" and "\x00" in t[:200]:
                    continue
                return t
            except UnicodeDecodeError:
                continue
        return data.decode("utf-8", "replace")

    @staticmethod
    def _lines(text: str, per: int = 40) -> list[tuple[str, str, str]]:
        lines = text.splitlines()
        return [(f"lines {i + 1}-{min(len(lines), i + per)}", "text", "\n".join(lines[i : i + per])) for i in range(0, len(lines), per)]

    @staticmethod
    def _ranges(nums: list[int]) -> str:
        out, start, prev = [], None, None
        for n in nums + [None]:
            if start is None:
                start = prev = n
            elif n == prev + 1:
                prev = n
            else:
                out.append(f"{start}" if start == prev else f"{start}-{prev}")
                start = prev = n
        return ", ".join(out[:12])

    def _load_table(self, base: str, rows: list[list]) -> str | None:
        """Create a real table from tabular data: first row as column names, types inferred per column."""
        if len(rows) < 2:
            return None
        header = [slug(str(h)) if h not in (None, "") else f"col_{i + 1}" for i, h in enumerate(rows[0])]
        seen: dict[str, int] = {}
        cols = []
        for h in header:
            seen[h] = seen.get(h, 0) + 1
            cols.append(h if seen[h] == 1 else f"{h}_{seen[h]}")
        width = len(cols)
        body = [list(r[:width]) + [None] * (width - len(r)) for r in rows[1 : MAX_ROWS + 1]]
        types = [infer([r[i] for r in body[:2000]]) for i in range(width)]
        name = f"data_{slug(base)}"
        n = 1
        while self.db.one("SELECT 1 FROM sqlite_master WHERE name = ?", (name,)):
            n += 1
            name = f"data_{slug(base)}_{n}"
        col_sql = ", ".join(f'"{c}" {t}' for c, t in zip(cols, types))

        def conv(v, t):
            if v in (None, ""):
                return None
            try:
                return int(float(v)) if t == "INTEGER" else float(v) if t == "REAL" else str(v)
            except (ValueError, TypeError):
                return str(v)

        with self.db.tx() as c:
            c.execute(f'CREATE TABLE "{name}" (_row INTEGER PRIMARY KEY, {col_sql})')
            c.executemany(
                f'INSERT INTO "{name}" ({", ".join(chr(34) + c + chr(34) for c in cols)}) VALUES ({",".join("?" * width)})',
                [[conv(v, t) for v, t in zip(r, types)] for r in body],
            )
        return name

    # ------------------------------------------------------------------------------------------------ records
    def get(self, did: str) -> dict:
        d = self.db.one("SELECT * FROM documents WHERE document_id = ?", (did,))
        if not d:
            raise KeyError(did)
        d["chunks"] = self.db.val("SELECT COUNT(*) FROM document_chunks WHERE document_id = ?", (did,))
        d["local_only"] = bool(d["local_only"])
        return d

    def list(self) -> list[dict]:
        rows = self.db.q("SELECT d.*, (SELECT COUNT(*) FROM document_chunks c WHERE c.document_id = d.document_id) AS chunks FROM documents d ORDER BY created_at DESC")
        for r in rows:
            r["local_only"] = bool(r["local_only"])
        return rows

    def chunks(self, did: str, q: str | None = None) -> list[dict]:
        if q:
            return self.db.q("SELECT * FROM document_chunks WHERE document_id = ? AND text LIKE ? ORDER BY ord", (did, f"%{q}%"))
        return self.db.q("SELECT * FROM document_chunks WHERE document_id = ? ORDER BY ord", (did,))

    def update(self, did: str, local_only: bool | None = None, sensitivity: str | None = None) -> dict:
        if local_only is not None:
            self.db.x("UPDATE documents SET local_only = ? WHERE document_id = ?", (int(local_only), did))
        if sensitivity:
            self.db.x("UPDATE documents SET sensitivity = ? WHERE document_id = ?", (sensitivity, did))
        return self.get(did)

    def delete(self, did: str) -> None:
        d = self.get(did)
        ids = [r["chunk_id"] for r in self.db.q("SELECT chunk_id FROM document_chunks WHERE document_id = ?", (did,))]
        with self.db.tx() as c:
            c.execute("DELETE FROM documents WHERE document_id = ?", (did,))
            for t in (d.get("dataset_table") or "").split(","):
                if re.fullmatch(r"data_[a-z0-9_]+", t or ""):
                    c.execute(f'DROP TABLE IF EXISTS "{t}"')
        self.index.drop_many("chunk", ids)
        try:
            if d.get("stored_path"):
                Path(d["stored_path"]).unlink(missing_ok=True)
        except OSError:
            pass
        self.db.audit("user", "document.delete", did, f"{len(ids)} chunks")
