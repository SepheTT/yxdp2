from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import sys
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

from app.parsing.types import ParseResult


PLAIN_TEXT_PARSE_CONTRACT_VERSION = "plain_text_utf8_complete/v1"
PLAIN_TEXT_MAX_SOURCE_BYTES = 400_000
DOCX_TEXT_PARSE_CONTRACT_VERSION = "docx_native_compatible_projection/v2"
DOCX_MAX_SOURCE_BYTES = 10_000_000
DOCX_MAX_TEXT_BYTES = 400_000


def _sha256_uri(value: bytes) -> str:
    return "sha256:" + hashlib.sha256(value).hexdigest()


def _plain_text_failure(
    *,
    source_bytes: bytes,
    reason: str,
) -> ParseResult:
    identity = {
        "schema_version": "plain-text-source-identity/v1",
        "parser_contract_version": PLAIN_TEXT_PARSE_CONTRACT_VERSION,
        "source_bytes_hash": _sha256_uri(source_bytes),
        "source_byte_count": len(source_bytes),
        "coverage_status": "not_verified",
        "truncated": False,
        "text_transformations": [],
        "failure_reason": reason,
    }
    return ParseResult(
        text="",
        pages=[],
        total_pages=1,
        ocr_pages=0,
        parse_status="failed",
        parse_sources=["plain_text_utf8"],
        metadata={
            "parser_backend": "plain_text_utf8",
            "plain_text_contract_version": PLAIN_TEXT_PARSE_CONTRACT_VERSION,
            "coverage_status": "not_verified",
            "failure_reason": reason,
            "source_byte_count": len(source_bytes),
            "source_bytes_hash": _sha256_uri(source_bytes),
            "truncated": False,
            "text_transformations": [],
            "page_semantics": "logical_partition",
            "source_text_identity": identity,
        },
    )


def _parse_plain_text(path: Path) -> ParseResult:
    """Parse a bounded UTF-8 TXT without lossy decoding or text cleanup.

    This is the only non-PDF path that claims an exact successful parse.  The
    byte ceiling prevents the old 400k-character truncation from being
    mistaken for complete source coverage.  A UTF-8 BOM is treated as an
    encoding marker and its removal is recorded explicitly.
    """

    try:
        source_bytes = path.read_bytes()
    except Exception:
        return _plain_text_failure(source_bytes=b"", reason="plain_text_read_failed")
    if len(source_bytes) > PLAIN_TEXT_MAX_SOURCE_BYTES:
        return _plain_text_failure(
            source_bytes=source_bytes,
            reason="plain_text_source_too_large",
        )
    has_bom = source_bytes.startswith(b"\xef\xbb\xbf")
    try:
        text = source_bytes.decode("utf-8-sig" if has_bom else "utf-8")
    except UnicodeDecodeError:
        return _plain_text_failure(
            source_bytes=source_bytes,
            reason="plain_text_invalid_utf8",
        )
    if "\x00" in text:
        return _plain_text_failure(
            source_bytes=source_bytes,
            reason="plain_text_nul_not_allowed",
        )
    if not text.strip():
        return _plain_text_failure(
            source_bytes=source_bytes,
            reason="plain_text_empty",
        )
    decoded_bytes = text.encode("utf-8")
    transformations = ["utf8_bom_removed"] if has_bom else []
    identity = {
        "schema_version": "plain-text-source-identity/v1",
        "parser_contract_version": PLAIN_TEXT_PARSE_CONTRACT_VERSION,
        "source_bytes_hash": _sha256_uri(source_bytes),
        "source_byte_count": len(source_bytes),
        "decoded_text_hash": _sha256_uri(decoded_bytes),
        "decoded_char_count": len(text),
        "decoded_utf8_byte_count": len(decoded_bytes),
        "coverage_status": "complete",
        "truncated": False,
        "text_transformations": transformations,
    }
    return ParseResult(
        text=text,
        pages=[{"page_no": 1, "text": text, "source": "plain_text_utf8"}],
        total_pages=1,
        ocr_pages=0,
        parse_status="success",
        parse_sources=["plain_text_utf8"],
        metadata={
            "parser_backend": "plain_text_utf8",
            "plain_text_contract_version": PLAIN_TEXT_PARSE_CONTRACT_VERSION,
            "coverage_status": "complete",
            "source_byte_count": len(source_bytes),
            "source_bytes_hash": _sha256_uri(source_bytes),
            "decoded_char_count": len(text),
            "decoded_utf8_byte_count": len(decoded_bytes),
            "decoded_text_hash": _sha256_uri(decoded_bytes),
            "truncated": False,
            "text_transformations": transformations,
            "page_semantics": "logical_partition",
            "source_text_identity": identity,
        },
    )


def _clean_text(value: str) -> str:
    # NUL carries no text and PostgreSQL text columns reject it; one stray
    # byte in a saved web page used to fail the whole document's indexing.
    cleaned = (value or "").replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _single_page_result(
    text: str,
    *,
    source: str,
    status: str,
    ocr_pages: int = 0,
) -> ParseResult:
    cleaned = _clean_text(text)
    pages = [{"page_no": 1, "text": cleaned, "source": source}] if cleaned else []
    return ParseResult(
        text=cleaned[:400000],
        pages=pages,
        total_pages=1,
        ocr_pages=ocr_pages,
        parse_status=status if cleaned else "success_placeholder",
    )


def _extract_docx_text(path: Path) -> str:
    script = (
        "import re,sys,zipfile,xml.etree.ElementTree as ET\n"
        "NS = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}\n"
        "path = sys.argv[1]\n"
        "try:\n"
        "    with zipfile.ZipFile(path) as zf:\n"
        "        xml = zf.read('word/document.xml')\n"
        "except Exception:\n"
        "    sys.exit(0)\n"
        "try:\n"
        "    root = ET.fromstring(xml)\n"
        "except Exception:\n"
        "    sys.exit(0)\n"
        "body = root.find('w:body', NS)\n"
        "if body is None:\n"
        "    sys.exit(0)\n"
        "lines = []\n"
        "for paragraph in body.findall('.//w:p', NS):\n"
        "    parts = []\n"
        "    for node in paragraph.iter():\n"
        "        if node.tag == '{%s}t' % NS['w']:\n"
        "            parts.append(node.text or '')\n"
        "        elif node.tag == '{%s}tab' % NS['w']:\n"
        "            parts.append('\\t')\n"
        "        elif node.tag == '{%s}br' % NS['w']:\n"
        "            parts.append('\\n')\n"
        "    line = ''.join(parts).strip()\n"
        "    if line:\n"
        "        lines.append(line)\n"
        "text = '\\n'.join(lines)\n"
        "text = re.sub(r'\\n{3,}', '\\n\\n', text)\n"
        "sys.stdout.write(text)\n"
    )
    try:
        completed = subprocess.run(
            [sys.executable, "-c", script, str(path)],
            check=False,
            capture_output=True,
            text=True,
            timeout=8,
        )
    except Exception:
        return ""
    if completed.returncode != 0:
        return ""
    words = completed.stdout
    if not words:
        return ""
    return _clean_text(words)


def _docx_failure(*, source_bytes: bytes, reason: str) -> ParseResult:
    return ParseResult(
        text="",
        pages=[],
        total_pages=1,
        ocr_pages=0,
        parse_status="failed",
        parse_sources=["docx_native"],
        metadata={
            "parser_backend": "docx_native",
            "docx_contract_version": DOCX_TEXT_PARSE_CONTRACT_VERSION,
            "coverage_status": "not_verified",
            "failure_reason": reason,
            "source_byte_count": len(source_bytes),
            "source_bytes_hash": _sha256_uri(source_bytes),
            "truncated": False,
            "page_semantics": "logical_partition",
        },
    )


def _parse_docx_compatible(path: Path) -> ParseResult:
    """Preserve the native DOCX text projection and report its coverage limits.

    Existing upload/preview consumers keep receiving the body text they received
    before the controlled evidence experiment.  The parser no longer promotes a
    structurally limited projection to complete evidence: callers can inspect
    ``coverage_status``/``structure_limitations`` and the controlled enrollment
    gate rejects the limited variant.
    """

    try:
        source_bytes = path.read_bytes()
    except Exception:
        return _docx_failure(source_bytes=b"", reason="docx_read_failed")
    if len(source_bytes) > DOCX_MAX_SOURCE_BYTES:
        return _docx_failure(source_bytes=source_bytes, reason="docx_source_too_large")
    try:
        with zipfile.ZipFile(path) as archive:
            document_xml = archive.read("word/document.xml")
            unsupported_parts = {
                name
                for name in archive.namelist()
                if name in {"word/footnotes.xml", "word/endnotes.xml", "word/comments.xml"}
            }
    except (OSError, KeyError, zipfile.BadZipFile):
        return _docx_failure(source_bytes=source_bytes, reason="docx_container_invalid")
    try:
        root = ET.fromstring(document_xml)
    except ET.ParseError:
        return _docx_failure(source_bytes=source_bytes, reason="docx_document_xml_invalid")

    namespace = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    tag = lambda local: f"{{{namespace}}}{local}"
    body = root.find(tag("body"))
    if body is None:
        return _docx_failure(source_bytes=source_bytes, reason="docx_body_missing")
    structure_limitations = sorted(
        [f"omitted_part:{Path(name).stem}" for name in unsupported_parts]
        + [
            f"body_structure:{name}"
            for name in ("tbl", "drawing", "pict", "del")
            if next(body.iter(tag(name)), None) is not None
        ]
    )

    paragraphs: list[str] = []
    # Descendant traversal intentionally includes paragraphs inside content
    # controls and tables, matching the pre-experiment native projection.
    for paragraph in body.iter(tag("p")):
        parts: list[str] = []
        for node in paragraph.iter():
            if node.tag == tag("t"):
                parts.append(node.text or "")
            elif node.tag == tag("tab"):
                parts.append("\t")
            elif node.tag in {tag("br"), tag("cr")}:
                parts.append("\n")
        value = "".join(parts)
        if value:
            paragraphs.append(value)
    text = "\n".join(paragraphs)
    if not text.strip():
        return _docx_failure(source_bytes=source_bytes, reason="docx_empty")
    text_bytes = text.encode("utf-8")
    if len(text_bytes) > DOCX_MAX_TEXT_BYTES:
        return _docx_failure(source_bytes=source_bytes, reason="docx_text_too_large")
    coverage_status = (
        "body_text_projection_with_limits"
        if structure_limitations
        else "complete_body_text_projection"
    )
    source_identity = {
        "schema_version": "docx-source-identity/v1",
        "parser_contract_version": DOCX_TEXT_PARSE_CONTRACT_VERSION,
        "source_bytes_hash": _sha256_uri(source_bytes),
        "source_byte_count": len(source_bytes),
        "decoded_text_hash": _sha256_uri(text_bytes),
        "decoded_utf8_byte_count": len(text_bytes),
        "coverage_status": coverage_status,
        "truncated": False,
        "text_transformations": ["docx_xml_text_projection"],
        "structure_limitations": structure_limitations,
    }
    return ParseResult(
        text=text,
        pages=[{"page_no": 1, "text": text, "source": "docx_native"}],
        total_pages=1,
        ocr_pages=0,
        parse_status="success",
        parse_sources=(
            ["docx_native", "docx_structure_limited"]
            if structure_limitations
            else ["docx_native"]
        ),
        metadata={
            "parser_backend": "docx_native",
            "docx_contract_version": DOCX_TEXT_PARSE_CONTRACT_VERSION,
            "coverage_status": coverage_status,
            "source_byte_count": len(source_bytes),
            "source_bytes_hash": _sha256_uri(source_bytes),
            "decoded_text_hash": _sha256_uri(text_bytes),
            "decoded_utf8_byte_count": len(text_bytes),
            "truncated": False,
            "text_transformations": ["docx_xml_text_projection"],
            "structure_limitations": structure_limitations,
            "page_semantics": "logical_partition",
            "source_text_identity": source_identity,
        },
    )


# Kept as a private compatibility alias for fixed probes that imported the
# earlier experiment helper.  Its semantics are now the versioned v2 parser.
_parse_simple_docx = _parse_docx_compatible


def _extract_xlsx_text(path: Path) -> str:
    try:
        import openpyxl
        wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    except Exception:
        return ""
    parts: list[str] = []
    try:
        for ws in wb.worksheets:
            parts.append(f"# {ws.title}")
            for row in ws.iter_rows(values_only=True):
                cells = [str(c) if c is not None else "" for c in row]
                if any(cells):
                    parts.append("\t".join(cells))
    finally:
        wb.close()
    return _clean_text("\n".join(parts))


def _extract_xls_text(path: Path) -> str:
    try:
        import xlrd
        wb = xlrd.open_workbook(str(path))
    except Exception:
        return ""
    parts: list[str] = []
    for sheet in wb.sheets():
        parts.append(f"# {sheet.name}")
        for rx in range(sheet.nrows):
            cells = [str(sheet.cell_value(rx, cx)) for cx in range(sheet.ncols)]
            if any(cells):
                parts.append("\t".join(cells))
    return _clean_text("\n".join(parts))


def _extract_csv_text(path: Path, delimiter: str = ",") -> str:
    import csv as csv_mod
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""
    parts: list[str] = []
    try:
        reader = csv_mod.reader(content.splitlines(), delimiter=delimiter)
        for row in reader:
            if any(row):
                parts.append("\t".join(row))
    except Exception:
        return content
    return _clean_text("\n".join(parts))


def _extract_text_with_textutil(path: Path) -> str:
    if not shutil.which("textutil"):
        return ""
    try:
        completed = subprocess.run(
            ["textutil", "-convert", "txt", "-stdout", str(path)],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except Exception:
        return ""
    if completed.returncode != 0:
        return ""
    return _clean_text(completed.stdout)


def parse_non_pdf_document(path: Path) -> ParseResult:
    if not path.exists():
        return ParseResult(text="", pages=[], total_pages=1, ocr_pages=0, parse_status="success_placeholder")

    suffix = path.suffix.lower()
    from app.core.config import get_settings

    # Binary Word has no portable legacy reader (textutil is macOS-only).
    # Use the already bundled, resource-bounded parser on every host.
    if suffix == ".doc" or get_settings().non_pdf_parser_backend == "anydoc":
        from app.parsing.anydoc_contract import ANYDOC_ACTIVATED_SUFFIXES
        from app.parsing.anydoc_parser import parse_with_anydoc

        if suffix in ANYDOC_ACTIVATED_SUFFIXES:
            return parse_with_anydoc(path)

    if suffix == ".docx":
        return _parse_docx_compatible(path)

    if suffix in {".doc", ".rtf"}:
        text = _extract_text_with_textutil(path)
        if text:
            return _single_page_result(text, source="textutil", status="success_textutil")
        return _single_page_result("", source="plain", status="success_placeholder")

    if suffix in {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"}:
        return _single_page_result("", source="plain", status="success_placeholder")

    if suffix == ".txt":
        return _parse_plain_text(path)

    if suffix == ".xlsx":
        text = _extract_xlsx_text(path)
    elif suffix == ".xls":
        text = _extract_xls_text(path)
    elif suffix in {".csv", ".tsv"}:
        text = _extract_csv_text(path, delimiter="\t" if suffix == ".tsv" else ",")
    elif suffix in {".html", ".htm"}:
        # A saved page indexed as raw source put tags, scripts and the site's
        # menus into search and answers; keep only its readable text.
        from app.parsing.html_text import html_text
        text = html_text(path.read_bytes().decode("utf-8", errors="ignore"))
    else:
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            try:
                text = path.read_bytes().decode("utf-8", errors="ignore")
            except Exception:
                text = ""

    return _single_page_result(text, source="plain", status="success_approx")
