from __future__ import annotations

import html
import re
import shutil
import subprocess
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


def _clean_text(value: str) -> str:
    cleaned = (value or "").replace("\r\n", "\n").replace("\r", "\n")
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _extract_docx_text(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as zf:
            xml = zf.read("word/document.xml").decode("utf-8", errors="ignore")
    except Exception:
        return ""

    words = re.findall(r"<w:t[^>]*>(.*?)</w:t>", xml)
    if not words:
        return ""
    return _clean_text(html.unescape(" ".join(words)))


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
            timeout=45,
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


def parse_document(path: Path) -> ParseResult:
    if not path.exists():
        return ParseResult(text="", pages=[], total_pages=1, ocr_pages=0, parse_status="success_placeholder")

    suffix = path.suffix.lower()
    if suffix == ".pdf":
        raw_pages = _extract_pdf_pages(path)
        total_pages = max(1, len(raw_pages))
        normalized_pages = [_clean_text(item) for item in raw_pages]
        empty_page_count = sum(1 for item in normalized_pages if not item)

        if empty_page_count == total_pages:
            ocr_text = ensure_text_layer(str(path))
            ocr_pages = _split_ocr_text(ocr_text, expected_pages=total_pages)
            if ocr_pages:
                pages = [
                    {"page_no": idx + 1, "text": text, "source": "ocr"}
                    for idx, text in enumerate(ocr_pages)
                    if text
                ]
                merged = "\n\n".join(item["text"] for item in pages).strip()
                return ParseResult(
                    text=merged[:400000],
                    pages=pages,
                    total_pages=max(total_pages, len(pages)),
                    ocr_pages=max(total_pages, len(pages)),
                    parse_status="success_approx",
                )

        pages = [
            {"page_no": idx + 1, "text": text, "source": "text_layer"}
            for idx, text in enumerate(normalized_pages)
            if text
        ]
        merged = "\n\n".join(item["text"] for item in pages).strip()
        parse_status = "success_approx" if merged else "success_placeholder"
        return ParseResult(
            text=merged[:400000],
            pages=pages,
            total_pages=total_pages,
            ocr_pages=empty_page_count,
            parse_status=parse_status,
        )

    if suffix in {".docx", ".doc", ".rtf"}:
        text = _extract_docx_text(path) if suffix == ".docx" else ""
        if not text:
            text = _extract_text_with_textutil(path)
    else:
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
