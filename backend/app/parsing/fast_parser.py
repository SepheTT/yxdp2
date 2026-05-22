from __future__ import annotations

import logging
from pathlib import Path

from app.parsing.types import ParseResult

logger = logging.getLogger(__name__)

PAGE_TEXT_THRESHOLD = 50


def _page_text(page) -> str:
    try:
        blocks = page.get_text("blocks") or []
        parts: list[str] = []
        for block in blocks:
            if not isinstance(block, (tuple, list)) or len(block) < 7:
                continue
            if block[6] != 0:
                continue
            text = block[4] if isinstance(block[4], str) else ""
            if text.strip():
                parts.append(text.rstrip())
        return "\n".join(parts).strip()
    except Exception:
        try:
            return (page.get_text() or "").strip()
        except Exception:
            return ""


def parse_pdf_fast(path: Path) -> ParseResult:
    """Extract PDF text layer only with PyMuPDF; never invoke OCR fallback."""
    import fitz

    try:
        doc = fitz.open(str(path))
    except Exception as exc:
        logger.warning("fast_parser: cannot open %s: %s", path.name, exc)
        return ParseResult(
            text="",
            pages=[],
            total_pages=0,
            ocr_pages=0,
            parse_status="failed",
            parse_sources=["pymupdf"],
        )

    page_results: list[dict] = []
    try:
        total_pages = len(doc)
        for idx in range(total_pages):
            raw = _page_text(doc[idx])
            stripped = raw.strip().replace("\n", "").replace(" ", "")
            text = raw if len(stripped) >= PAGE_TEXT_THRESHOLD else ""
            page_results.append({"page_no": idx + 1, "text": text, "source": "pymupdf"})
    finally:
        doc.close()

    full_text = "\n\n".join(page["text"] for page in page_results if page["text"])
    return ParseResult(
        text=full_text,
        pages=page_results,
        total_pages=len(page_results),
        ocr_pages=0,
        parse_status="success" if full_text else "failed",
        parse_failed_pages=0,
        parse_sources=["pymupdf"],
    )
