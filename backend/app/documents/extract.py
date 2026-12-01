"""Safe local text/table extraction from uploaded schedule documents.

Uploads are untrusted: we check the extension AND the file signature, cap sizes, guard against
zip bombs (DOCX/XLSX are zip files), cap pages/rows, and never execute anything inside them
(no macros, formulas are read as cached values only).
"""
from __future__ import annotations

import csv
import io
import zipfile
from dataclasses import dataclass, field

ALLOWED = {"pdf", "docx", "txt", "csv", "xlsx", "ics"}
MAX_PAGES = 40
MAX_ROWS = 2000
MAX_TEXT = 200_000
ZIP_MAX_UNCOMPRESSED = 60 * 1024 * 1024
ZIP_MAX_ENTRIES = 3000


class ExtractionError(ValueError):
    pass


@dataclass
class Extracted:
    text: str = ""
    tables: list[list[list[str]]] = field(default_factory=list)  # tables -> rows -> cells


def detect_kind(filename: str, head: bytes) -> str:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in ALLOWED:
        raise ExtractionError("Only PDF, DOCX, TXT, CSV, XLSX and ICS files are accepted.")
    if ext == "pdf" and not head.startswith(b"%PDF"):
        raise ExtractionError("This file isn't really a PDF.")
    if ext in ("docx", "xlsx") and not head.startswith(b"PK\x03\x04"):
        raise ExtractionError(f"This file isn't really a .{ext} document.")
    if ext in ("txt", "csv", "ics"):
        if b"\x00" in head[:4096]:
            raise ExtractionError("Text files must not contain binary data.")
    return ext


def _check_zip(data: bytes) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            infos = z.infolist()
            if len(infos) > ZIP_MAX_ENTRIES or sum(i.file_size for i in infos) > ZIP_MAX_UNCOMPRESSED:
                raise ExtractionError("The document expands to an unreasonable size (possible zip bomb).")
            if any(i.filename.lower().endswith("vbaproject.bin") for i in infos):
                pass  # macros are never run; we only read text, so this is harmless but noted
    except zipfile.BadZipFile as exc:
        raise ExtractionError("Corrupted document.") from exc


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def extract(kind: str, data: bytes) -> Extracted:
    out = Extracted()
    if kind == "txt" or kind == "ics":
        out.text = _decode(data)[:MAX_TEXT]
    elif kind == "csv":
        text = _decode(data)[:MAX_TEXT]
        rows = [[c.strip() for c in r] for r in csv.reader(io.StringIO(text))][:MAX_ROWS]
        out.tables.append([r for r in rows if any(r)])
        out.text = "\n".join(" | ".join(r) for r in rows)
    elif kind == "pdf":
        from pypdf import PdfReader
        try:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                raise ExtractionError("Password-protected PDFs aren't supported.")
            parts = []
            for page in reader.pages[:MAX_PAGES]:
                parts.append(page.extract_text() or "")
                if sum(len(p) for p in parts) > MAX_TEXT:
                    break
        except ExtractionError:
            raise
        except Exception as exc:
            raise ExtractionError(f"Couldn't read the PDF ({type(exc).__name__}).") from exc
        out.text = "\n".join(parts)[:MAX_TEXT]
        if not out.text.strip():
            raise ExtractionError("No text found - this PDF is probably a scanned image (OCR isn't supported yet).")
    elif kind == "docx":
        _check_zip(data)
        import docx
        d = docx.Document(io.BytesIO(data))
        out.text = "\n".join(p.text for p in d.paragraphs)[:MAX_TEXT]
        for t in d.tables[:20]:
            out.tables.append([[c.text.strip() for c in row.cells] for row in t.rows][:MAX_ROWS])
    elif kind == "xlsx":
        _check_zip(data)
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        for ws in wb.worksheets[:10]:
            rows = []
            for row in ws.iter_rows(values_only=True):
                rows.append(["" if v is None else (v.strftime("%H:%M") if hasattr(v, "strftime") and not hasattr(v, "year")
                                                   else str(v)) for v in row])
                if len(rows) >= MAX_ROWS:
                    break
            out.tables.append([r for r in rows if any(c.strip() for c in r)])
        wb.close()
        out.text = "\n".join(" | ".join(r) for t in out.tables for r in t)[:MAX_TEXT]
    else:
        raise ExtractionError("Unsupported file type.")
    return out
