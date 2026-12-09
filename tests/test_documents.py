"""Documents: locators, tables you can query, honest notes about what could not be read."""

import io
import zipfile

import pytest

from nexus import ops
from nexus.documents import Unsupported


def xlsx_bytes():
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sales"
    ws.append(["region", "units", "price"])
    for r in [("west", 10, 2.5), ("east", 7, 3.0), ("north", 3, 4.25)]:
        ws.append(list(r))
    ws["D1"] = "revenue"
    ws["D2"] = "=B2*C2"
    ws2 = wb.create_sheet("Targets")
    ws2.append(["region", "target"])
    ws2.append(["west", 12])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def pdf_bytes(pages):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    w = PdfWriter()
    for text in pages:
        page = w.add_blank_page(612, 792)
        if text:
            font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                                     NameObject("/BaseFont"): NameObject("/Helvetica")})
            page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): w._add_object(font)})})
            s = DecodedStreamObject()
            s.set_data(f"BT /F1 12 Tf 72 700 Td ({text}) Tj ET".encode())
            page[NameObject("/Contents")] = w._add_object(s)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def test_csv_becomes_a_queryable_table(make):
    nx = make()
    d = nx.documents.ingest("runs.csv", b"date,miles,pace\n2026-11-01,5.2,8.1\n2026-11-03,7.0,8.4\n2026-11-05,3.1,7.9\n")
    assert d["dataset_table"] == "data_runs" and d["chunks"] >= 1
    res = ops.run_sql(nx.db, "SELECT ROUND(SUM(miles), 1) AS total, typeof(miles) AS t FROM data_runs")
    assert res["rows"][0] == [15.3, "real"]


def test_multi_sheet_excel_reads_cached_values_and_says_so(make):
    nx = make()
    d = nx.documents.ingest("sales.xlsx", xlsx_bytes())
    assert set(d["dataset_table"].split(",")) == {"data_sales_sales", "data_sales_targets"}
    assert "formula cells" in d["parse_notes"] and "does not recalculate" in d["parse_notes"]
    chunks = nx.documents.chunks(d["document_id"])
    assert chunks[0]["locator"].startswith("Sales!A1:")
    assert ops.run_sql(nx.db, "SELECT units FROM data_sales_sales WHERE region = 'east'")["rows"] == [[7]]


def test_pdf_with_a_scanned_page_is_partial_not_invented(make):
    nx = make()
    d = nx.documents.ingest("report.pdf", pdf_bytes(["Quarterly churn fell to four percent in the fiber segment.", None]))
    assert d["status"] == "partial" and "no text layer" in d["parse_notes"] and "pages 2" in d["parse_notes"]
    ch = nx.documents.chunks(d["document_id"])
    assert ch[0]["locator"] == "p. 1" and "churn" in ch[0]["text"]


def test_docx_sections_have_locators(make):
    import docx

    doc = docx.Document()
    doc.add_heading("Goals", 1)
    doc.add_paragraph("Ship the churn model by March.")
    doc.add_heading("Risks", 1)
    doc.add_paragraph("Labels arrive late.")
    buf = io.BytesIO()
    doc.save(buf)
    nx = make()
    d = nx.documents.ingest("plan.docx", buf.getvalue())
    locs = [c["locator"] for c in nx.documents.chunks(d["document_id"])]
    assert any(loc.startswith("Goals") for loc in locs) and any(loc.startswith("Risks") for loc in locs)


def test_attached_document_is_cited_in_the_packet(make):
    import asyncio

    from nexus.orchestrator import Options

    nx = make()
    d = nx.documents.ingest("notes.md", b"# Notes\n\nThe migration window is Saturday 02:00 to 04:00 Mountain time.\n")

    async def go():
        r = await nx.orchestrator.submit("When is the migration window?", Options(doc_ids=[d["document_id"]]))
        return await nx.orchestrator.wait(r["task_id"])

    t = asyncio.run(go())
    used = nx.context.used_for(t["task_id"])
    assert any(u["item_type"] == "chunk" and u["transmitted"] for u in used)


def test_delete_removes_chunks_index_table_and_file(make):
    nx = make()
    d = nx.documents.ingest("runs.csv", b"a,b\n1,2\n")
    path = d["stored_path"]
    nx.documents.delete(d["document_id"])
    assert not nx.db.q("SELECT * FROM document_chunks")
    assert not nx.db.q("SELECT * FROM embeddings WHERE item_type = 'chunk'")
    assert not nx.db.one("SELECT 1 FROM sqlite_master WHERE name = 'data_runs'")
    import os

    assert not os.path.exists(path)


def test_archives_and_zip_bombs_are_refused(make):
    nx = make()
    with pytest.raises(Unsupported):
        nx.documents.ingest("x.zip", b"PK\x03\x04")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/huge.xml", "0" * 50_000_000)
    with pytest.raises(Unsupported):
        nx.documents.ingest("bomb.xlsx", buf.getvalue())


def test_sql_console_is_read_only(make):
    nx = make()
    for bad in ["DELETE FROM users", "DROP TABLE users", "ATTACH DATABASE '/tmp/x.db' AS x", "UPDATE settings SET value = '1'", "SELECT 1; DELETE FROM users"]:
        with pytest.raises(ValueError):
            ops.run_sql(nx.db, bad)
    assert ops.run_sql(nx.db, "SELECT COUNT(*) FROM users")["rows"] == [[1]]
