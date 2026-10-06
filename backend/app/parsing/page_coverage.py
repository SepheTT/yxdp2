"""Physical PDF coverage checks shared by ingest and the read-only audit.

Only inspect text existence and rendered pixels; never return document text.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

PAGE_CONTENT_MISSING = "page_content_missing"


def source_page_state(page: Any) -> str:
    """Conservatively exempt empty pages and nearly white, uniform scans."""
    import fitz

    try:
        if page.get_text().strip():
            return "text"
        # A faint vector or annotation is source content even if rendering loses it.
        if page.get_drawings() or list(page.annots()):
            return "image_or_graphics"
        pixels = page.get_pixmap(matrix=fitz.Matrix(1, 1), colorspace=fitz.csGRAY, alpha=False).samples
        if pixels and min(pixels) >= 245 and max(pixels) - min(pixels) <= 8:
            return "blank"
        return "image_or_graphics"
    except Exception:
        return "source_check_unavailable"


def pdf_page_states(path: Path) -> dict[int, str]:
    import fitz

    with fitz.open(path) as pdf:
        return {idx + 1: source_page_state(page) for idx, page in enumerate(pdf)}


def ir_content_pages(ir: dict) -> set[int]:
    """Count all physical fragments of merged tables, not just their first page."""
    pages = set()
    for kind in ("blocks", "tables", "table_cells", "figures"):
        for unit in ir.get(kind) or []:
            if kind == "blocks" and not str(unit.get("text") or "").strip():
                continue
            numbers = unit.get("page_numbers") or [unit.get("page_no")]
            pages.update(n for n in numbers if isinstance(n, int) and not isinstance(n, bool) and n > 0)
    return pages


def coverage_receipt(states: dict[int, str], covered: set[int], *, previous: dict | None = None) -> dict:
    previous = previous or {}
    return {
        "schema_version": "pdf_page_coverage/v1",
        "pages": [{"page_no": n, "source_state": state,
                   "status": "suspected_blank" if state == "blank" and n not in covered else
                             "success" if n in covered else "failed",
                   "failure_reason": PAGE_CONTENT_MISSING if n not in covered and state != "blank" else None,
                   "retry_count": int(next((p.get("retry_count", 0) for p in previous.get("pages", [])
                                            if p["page_no"] == n), 0))}
                  for n, state in states.items()],
        "missing_page_numbers": [n for n, state in states.items() if n not in covered and state != "blank"],
    }
