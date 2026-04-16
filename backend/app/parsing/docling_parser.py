from __future__ import annotations

import html
import re
import shutil
import subprocess
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path

from app.parsing.ocrmypdf_runner import ensure_text_layer


@dataclass
class ParseResult:
    text: str
    pages: list[dict]
    total_pages: int
    ocr_pages: int
    parse_status: str
    parse_failed_pages: int = 0
    skipped_pages: int = 0
    parse_sources: list[str] | None = None


def _clean_text(value: str) -> str:
    cleaned = (value or "").replace("\r\n", "\n").replace("\r", "\n")
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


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


def _extract_xlsx_text(path: Path) -> str:
    """Extract text from .xlsx using openpyxl (read-only, data-only)."""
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
    """Extract text from .xls using xlrd."""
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
    """Extract text from CSV/TSV using stdlib csv."""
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
        return content  # fallback to raw text
    return _clean_text("\n".join(parts))


def _extract_text_with_textutil(path: Path) -> str:
    """
    macOS fallback for Word/RTF documents.
    Converts to plain text via system `textutil` when available.
    """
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


def _extract_pdf_pages_with_pypdf(path: Path) -> list[str]:
    try:
        from pypdf import PdfReader  # type: ignore
    except Exception:
        return []

    try:
        reader = PdfReader(str(path))
    except Exception:
        return []

    pages: list[str] = []
    for page in reader.pages:
        try:
            text = page.extract_text() or ""
        except Exception:
            text = ""
        pages.append(_clean_text(text))
    return pages


def _extract_pdf_pages_heuristic(path: Path) -> list[str]:
    try:
        raw = path.read_bytes()
    except OSError:
        return []

    # Split by page object markers first, then recover literal text operators per segment.
    segments = re.split(rb"/Type\s*/Page(?!s)", raw)
    pages: list[str] = []

    if len(segments) > 1:
        for segment in segments[1:]:
            literals = re.findall(rb"\(([^)]{2,600})\)", segment)
            texts: list[str] = []
            for part in literals[:6000]:
                decoded = part.decode("utf-8", errors="ignore").strip()
                if len(decoded) < 2:
                    continue
                if not any(ch.isalpha() or ("\u4e00" <= ch <= "\u9fff") for ch in decoded):
                    continue
                texts.append(decoded)
            pages.append(_clean_text("\n".join(texts)))

    if any(pages):
        return pages

    # Final fallback: decode bytes and keep only printable chars.
    decoded = raw.decode("utf-8", errors="ignore")
    cleaned = "".join(ch if ch.isprintable() else " " for ch in decoded)
    cleaned = _clean_text(cleaned)
    return [cleaned] if cleaned else []


def _extract_pdf_pages(path: Path) -> list[str]:
    pages = _extract_pdf_pages_with_pypdf(path)
    if pages:
        return pages
    return _extract_pdf_pages_heuristic(path)


def _extract_pdf_pages_with_paddle(path: Path) -> list[str]:
    """
    OCR fallback using PaddleOCR on rendered PDF pages.
    Requires PyMuPDF + paddleocr runtime.
    """
    try:
        import fitz  # type: ignore
    except Exception:
        return []

    try:
        from app.parsing.paddle_ocr import ocr_text_fallback
    except Exception:
        return []

    pages: list[str] = []
    try:
        doc = fitz.open(str(path))
    except Exception:
        return []

    try:
        for idx in range(doc.page_count):
            page = doc.load_page(idx)
            pix = page.get_pixmap(dpi=220, alpha=False)
            text = ocr_text_fallback(pix.tobytes("png"))
            pages.append(_clean_text(text))
    except Exception:
        return []
    finally:
        try:
            doc.close()
        except Exception:
            pass
    return pages


def _split_ocr_text(ocr_text: str, expected_pages: int) -> list[str]:
    normalized = _clean_text(ocr_text)
    if not normalized:
        return []

    if "\f" in ocr_text:
        pages = [_clean_text(item) for item in ocr_text.split("\f")]
        pages = [item for item in pages if item]
        if pages:
            return pages

    # If no page delimiter exists, keep one page payload.
    if expected_pages <= 1:
        return [normalized]
    return [normalized]


def _to_page_rows(texts: list[str], *, source: str) -> list[dict]:
    rows: list[dict] = []
    for idx, text in enumerate(texts, start=1):
        cleaned = _clean_text(text)
        if not cleaned:
            continue
        rows.append({"page_no": idx, "text": cleaned, "source": source})
    return rows


def _char_count(pages: list[dict]) -> int:
    return sum(len(str(item.get("text") or "")) for item in pages)


def _compose_parse_status(sources: list[str]) -> str:
    ordered: list[str] = []
    seen: set[str] = set()
    for item in sources:
        token = str(item or "").strip().lower()
        if not token or token in seen:
            continue
        seen.add(token)
        ordered.append(token)
    if not ordered:
        return "success_placeholder"
    return "success_" + "_".join(ordered)


def _extract_docling_text(document_or_result: object) -> str:
    for attr in ("export_to_markdown", "to_markdown", "export_to_text", "to_text"):
        func = getattr(document_or_result, attr, None)
        if callable(func):
            try:
                value = func()
            except Exception:
                continue
            if isinstance(value, str) and value.strip():
                return _clean_text(value)

    for attr in ("text", "markdown", "content"):
        value = getattr(document_or_result, attr, None)
        if isinstance(value, str) and value.strip():
            return _clean_text(value)
    return ""


def _extract_docling_pages(document_or_result: object) -> list[dict]:
    raw_pages = getattr(document_or_result, "pages", None)
    if not isinstance(raw_pages, list):
        return []

    pages: list[dict] = []
    for idx, page in enumerate(raw_pages, start=1):
        page_no = idx
        text = ""
        if isinstance(page, dict):
            page_no = int(page.get("page_no") or idx)
            text = str(page.get("text") or page.get("content") or page.get("markdown") or "")
        else:
            candidate_no = getattr(page, "page_no", None)
            if isinstance(candidate_no, int) and candidate_no > 0:
                page_no = candidate_no
            for attr in ("text", "content", "markdown"):
                value = getattr(page, attr, None)
                if isinstance(value, str) and value.strip():
                    text = value
                    break
            if not text:
                for attr in ("export_to_text", "to_text", "export_to_markdown", "to_markdown"):
                    fn = getattr(page, attr, None)
                    if callable(fn):
                        try:
                            value = fn()
                        except Exception:
                            continue
                        if isinstance(value, str) and value.strip():
                            text = value
                            break
        text = _clean_text(text)
        if not text:
            continue
        pages.append({"page_no": page_no, "text": text, "source": "docling"})
    return pages


def _parse_with_docling(path: Path) -> ParseResult | None:
    try:
        from docling.document_converter import DocumentConverter  # type: ignore
    except Exception:
        return None

    try:
        converter = DocumentConverter()
        result = converter.convert(str(path))
    except Exception:
        return None

    document = getattr(result, "document", None)
    text = ""
    pages: list[dict] = []
    if document is not None:
        text = _extract_docling_text(document)
        pages = _extract_docling_pages(document)
    if not text:
        text = _extract_docling_text(result)
    if not pages:
        pages = _extract_docling_pages(result)

    text = _clean_text(text)
    if not text and pages:
        text = _clean_text("\n\n".join(str(item.get("text") or "") for item in pages))
    if not text:
        return None
    if not pages:
        pages = [{"page_no": 1, "text": text, "source": "docling"}]
    return ParseResult(
        text=text[:400000],
        pages=pages,
        total_pages=max(1, len(pages)),
        ocr_pages=0,
        parse_status="success_docling",
    )


def parse_document(path: Path) -> ParseResult:
    if not path.exists():
        return ParseResult(text="", pages=[], total_pages=1, ocr_pages=0, parse_status="success_placeholder")

    suffix = path.suffix.lower()
    docling_result: ParseResult | None = None
    if suffix == ".docx":
        text = _extract_docx_text(path)
        if text:
            return ParseResult(
                text=text[:400000],
                pages=[{"page_no": 1, "text": text, "source": "docx_native"}],
                total_pages=1,
                ocr_pages=0,
                parse_status="success_docx_native",
            )
        text = _extract_text_with_textutil(path)
        if text:
            return ParseResult(
                text=text[:400000],
                pages=[{"page_no": 1, "text": text, "source": "textutil"}],
                total_pages=1,
                ocr_pages=0,
                parse_status="success_textutil",
            )
    elif suffix in {".doc", ".rtf"}:
        text = _extract_text_with_textutil(path)
        if text:
            return ParseResult(
                text=text[:400000],
                pages=[{"page_no": 1, "text": text, "source": "textutil"}],
                total_pages=1,
                ocr_pages=0,
                parse_status="success_textutil",
            )
    elif suffix in {".pdf", ".txt", ".md"}:
        docling_result = _parse_with_docling(path)

    if suffix == ".pdf":
        parse_sources: list[str] = []
        raw_pages = _extract_pdf_pages(path)
        total_pages = max(1, len(raw_pages))
        normalized_pages = [_clean_text(item) for item in raw_pages]
        empty_page_count = sum(1 for item in normalized_pages if not item)
        text_layer_pages = _to_page_rows(normalized_pages, source="text_layer")

        base_pages: list[dict] = []
        if docling_result and docling_result.pages:
            parse_sources.append("docling")
            base_pages = [
                {
                    "page_no": int(item.get("page_no") or idx + 1),
                    "text": _clean_text(str(item.get("text") or "")),
                    "source": "docling",
                }
                for idx, item in enumerate(docling_result.pages)
                if _clean_text(str(item.get("text") or ""))
            ]

        # Choose the stronger textual source between Docling and embedded text layer.
        if text_layer_pages:
            layer_chars = _char_count(text_layer_pages)
            base_chars = _char_count(base_pages)
            if not base_pages or layer_chars > int(max(220, base_chars * 1.15)):
                base_pages = text_layer_pages

        ocr_pages_seen = 0
        needs_ocr_boost = not base_pages or _char_count(base_pages) < 320 or empty_page_count > 0

        if needs_ocr_boost:
            ocr_text = ensure_text_layer(str(path))
            ocr_pages = _to_page_rows(_split_ocr_text(ocr_text, expected_pages=total_pages), source="ocr")
            if ocr_pages:
                parse_sources.append("ocrmypdf")
                ocr_pages_seen = max(ocr_pages_seen, len(ocr_pages))
                if not base_pages or _char_count(ocr_pages) > int(max(260, _char_count(base_pages) * 1.1)):
                    base_pages = ocr_pages

            if not base_pages or _char_count(base_pages) < 320:
                paddle_pages = _to_page_rows(_extract_pdf_pages_with_paddle(path), source="paddle_ocr")
                if paddle_pages:
                    parse_sources.append("paddleocr")
                    ocr_pages_seen = max(ocr_pages_seen, len(paddle_pages))
                    if not base_pages or _char_count(paddle_pages) > int(max(260, _char_count(base_pages) * 1.1)):
                        base_pages = paddle_pages

        if not parse_sources and base_pages:
            parse_sources.append("textlayer")

        merged = "\n\n".join(str(item.get("text") or "") for item in base_pages).strip()
        return ParseResult(
            text=merged[:400000],
            pages=base_pages,
            total_pages=total_pages,
            ocr_pages=max(empty_page_count, ocr_pages_seen),
            parse_status=_compose_parse_status(parse_sources) if merged else "success_placeholder",
        )

    if suffix in {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"}:
        try:
            from app.parsing.paddle_ocr import ocr_text_fallback
        except Exception:
            ocr_text = ""
        else:
            try:
                ocr_text = ocr_text_fallback(path.read_bytes())
            except Exception:
                ocr_text = ""
        text = _clean_text(ocr_text)
        pages = [{"page_no": 1, "text": text, "source": "paddle_ocr"}] if text else []
        return ParseResult(
            text=text[:400000],
            pages=pages,
            total_pages=1,
            ocr_pages=1 if text else 0,
            parse_status="success_paddle_ocr" if text else "success_placeholder",
        )

    if suffix == ".xlsx":
        text = _extract_xlsx_text(path)
    elif suffix == ".xls":
        text = _extract_xls_text(path)
    elif suffix in {".csv", ".tsv"}:
        text = _extract_csv_text(path, delimiter="\t" if suffix == ".tsv" else ",")
    elif suffix in {".docx", ".doc", ".rtf"}:
        if docling_result and docling_result.text:
            return docling_result
        text = ""
    else:
        if docling_result and docling_result.text:
            return docling_result
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            try:
                text = path.read_bytes().decode("utf-8", errors="ignore")
            except Exception:
                text = ""
        text = _clean_text(text)

    pages = [{"page_no": 1, "text": text, "source": "plain"}] if text else []
    status = "success_approx" if text else "success_placeholder"
    return ParseResult(
        text=text[:400000],
        pages=pages,
        total_pages=1,
        ocr_pages=0,
        parse_status=status,
    )


def parse_pdf_to_text(path: Path) -> str:
    return parse_document(path).text or f"[binary-pdf-content] source={path.name}"
