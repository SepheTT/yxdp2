"""Global PDF parse router.

Routes PDF parsing to the appropriate engine based on parse_strategy.
Non-PDF documents fall through to parse_non_pdf_document().

Respects PDF_ENGINE_ROUTER_ENABLED (falls back to KB_PDF_ENGINE_ROUTER_ENABLED):
when False, all PDFs use fast text-layer parsing regardless of parse_strategy.

The vlm_page_limit_mode parameter controls VLM OCR behavior when selected OCR
pages exceed the page limit: "fail" (default, KB behavior) returns failed;
"truncate" (review) processes only the first N OCR pages.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from app.parsing.non_pdf_parser import parse_non_pdf_document
from app.parsing.types import ParseResult

logger = logging.getLogger(__name__)


def _is_router_enabled() -> bool:
    """Check if the PDF engine router is enabled.

    Priority: PDF_ENGINE_ROUTER_ENABLED (if explicitly set) > KB_PDF_ENGINE_ROUTER_ENABLED.
    """
    from app.core.config import get_settings
    s = get_settings()
    # New field: None means "not explicitly set, fall back to old field"
    new_flag = getattr(s, "pdf_engine_router_enabled", None)
    if new_flag is not None:
        return new_flag
    if os.getenv("KB_PDF_ENGINE_ROUTER_ENABLED") is not None:
        logger.warning("KB_PDF_ENGINE_ROUTER_ENABLED is deprecated; use PDF_ENGINE_ROUTER_ENABLED")
    return s.kb_pdf_engine_router_enabled


def parse_pdf_routed(
    path: Path,
    *,
    parse_strategy: str,
    vlm_page_limit_mode: str = "fail",
    trace_context: dict | None = None,
) -> ParseResult:
    """Route PDF parsing based on parse_strategy.

    Args:
        path: Path to the file to parse.
        parse_strategy: Required. One of "fast", "vlm_ocr".
        vlm_page_limit_mode: "fail" (default, KB) or "truncate" (review).
            Controls VLM OCR behavior when selected OCR pages exceed vlm_ocr_max_pages.

    Routing rules:
    - Non-PDF files: always use parse_non_pdf_document() regardless of strategy.
    - PDF_ENGINE_ROUTER_ENABLED=false: force fast text-layer parsing for all PDFs.
    - "fast": PyMuPDF text layer only, no OCR fallback.
    - "vlm_ocr": selective GLM-OCR fallback for weak text-layer pages.
    - "opendataloader" / "adaptive": historical aliases for "vlm_ocr".
    - "legacy" / unknown: fail closed.

    Degradation:
    - VLM disabled: degrade to fast + logger.warning.
    - Removed or unknown strategies return a failed ParseResult.
    """
    if path.suffix.lower() != ".pdf":
        return parse_non_pdf_document(path)

    strategy = _normalize_strategy(parse_strategy)
    if strategy is None:
        return _invalid_strategy_result(path, parse_strategy)

    if not _is_router_enabled():
        from app.parsing.fast_parser import parse_pdf_fast
        logger.warning("PDF engine router disabled; falling back to fast parser: %s", path.name)
        result = parse_pdf_fast(path)
        result.parse_sources = ["fast_router_disabled"]
        return result

    if strategy == "fast":
        from app.parsing.fast_parser import parse_pdf_fast
        return parse_pdf_fast(path)

    if strategy == "vlm_ocr":
        return _route_vlm_ocr(
            path,
            vlm_page_limit_mode=vlm_page_limit_mode,
            trace_context=trace_context,
        )

    return _invalid_strategy_result(path, parse_strategy)


def _normalize_strategy(parse_strategy: str | None) -> str | None:
    strategy = (parse_strategy or "vlm_ocr").strip().lower()
    if strategy in {"opendataloader", "adaptive"}:
        logger.warning("PDF parse_strategy=%s is deprecated; routing to vlm_ocr", strategy)
        return "vlm_ocr"
    if strategy == "legacy":
        logger.warning("PDF parse_strategy=legacy has been removed after P1-B backfill")
        return None
    if strategy in {"fast", "vlm_ocr"}:
        return strategy
    logger.warning("Unknown PDF parse_strategy=%s; refusing to parse", strategy)
    return None


def _invalid_strategy_result(path: Path, parse_strategy: str | None) -> ParseResult:
    return ParseResult(
        text="",
        pages=[],
        total_pages=0,
        ocr_pages=0,
        parse_status="failed",
        parse_failed_pages=0,
        skipped_pages=0,
        parse_sources=["invalid_parse_strategy"],
    )


def _route_vlm_ocr(
    path: Path,
    *,
    vlm_page_limit_mode: str,
    trace_context: dict | None = None,
) -> ParseResult:
    """Route to VLM OCR; degrade to fast if VLM is disabled."""
    from app.core.config import get_settings
    if not get_settings().vlm_ocr_enabled:
        logger.warning("VLM OCR disabled but parse_strategy=vlm_ocr, falling back to fast: %s", path.name)
        from app.parsing.fast_parser import parse_pdf_fast
        result = parse_pdf_fast(path)
        result.parse_sources = ["fast_vlm_disabled"]
        return result

    from app.parsing.vlm_ocr_parser import parse_pdf_with_vlm
    return parse_pdf_with_vlm(
        path,
        on_page_limit=vlm_page_limit_mode,
        trace_context=trace_context,
    )
