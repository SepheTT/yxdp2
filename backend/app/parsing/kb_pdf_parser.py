"""KB-specific PDF parse router — thin wrapper around pdf_router.

Routes KB document parsing to the appropriate engine based on parse_strategy.
KB path uses vlm_page_limit_mode="fail" (default) so that VLM OCR
returns failed for PDFs exceeding the page limit, preserving existing behavior.
"""
from __future__ import annotations

from pathlib import Path

from app.parsing.docling_parser import ParseResult
from app.parsing.pdf_router import parse_pdf_routed


def parse_kb_document(path: Path, *, parse_strategy: str | None) -> ParseResult:
    """Route KB document parsing based on parse_strategy.

    Delegates to parse_pdf_routed with vlm_page_limit_mode="fail" (default).
    KB behavior is fully preserved: non-PDF files use legacy, router-disabled
    forces legacy, VLM OCR fails on overlimit PDFs.
    """
    # vlm_page_limit_mode defaults to "fail" — KB behavior unchanged
    return parse_pdf_routed(path, parse_strategy=parse_strategy or "legacy")
