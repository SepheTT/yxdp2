from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

from app.parsing.types import ParseResult


def _clean_text(value: str) -> str:
    cleaned = (value or "").replace("\r\n", "\n").replace("\r", "\n")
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


def _extract_image_text(path: Path) -> str:
    try:
        from app.parsing.paddle_ocr import ocr_text_fallback
    except Exception:
        return ""
    try:
        return _clean_text(ocr_text_fallback(path.read_bytes()))
    except Exception:
        return ""


def parse_non_pdf_document(path: Path) -> ParseResult:
    if not path.exists():
        return ParseResult(text="", pages=[], total_pages=1, ocr_pages=0, parse_status="success_placeholder")

    suffix = path.suffix.lower()
    if suffix == ".docx":
        text = _extract_docx_text(path)
        if text:
            return _single_page_result(text, source="docx_native", status="success_docx_native")
        text = _extract_text_with_textutil(path)
        if text:
            return _single_page_result(text, source="textutil", status="success_textutil")
        return _single_page_result("", source="plain", status="success_placeholder")

    if suffix in {".doc", ".rtf"}:
        text = _extract_text_with_textutil(path)
        if text:
            return _single_page_result(text, source="textutil", status="success_textutil")
        return _single_page_result("", source="plain", status="success_placeholder")

    if suffix in {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"}:
        text = _extract_image_text(path)
        return _single_page_result(text, source="paddle_ocr", status="success_paddle_ocr", ocr_pages=1 if text else 0)

    if suffix == ".xlsx":
        text = _extract_xlsx_text(path)
    elif suffix == ".xls":
        text = _extract_xls_text(path)
    elif suffix in {".csv", ".tsv"}:
        text = _extract_csv_text(path, delimiter="\t" if suffix == ".tsv" else ",")
    else:
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            try:
                text = path.read_bytes().decode("utf-8", errors="ignore")
            except Exception:
                text = ""

    return _single_page_result(text, source="plain", status="success_approx")
