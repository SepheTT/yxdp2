"""Global PDF parse router.

Routes PDF parsing to the appropriate engine based on parse_strategy.
Non-PDF documents fall through to parse_non_pdf_document().

Respects PDF_ENGINE_ROUTER_ENABLED (falls back to KB_PDF_ENGINE_ROUTER_ENABLED):
when False, ordinary PDFs use fast text-layer parsing; force_vlm_ocr refuses to
parse so it cannot silently violate the forced-OCR contract.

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
    progress_callback=None,
    check_cancelled=None,
) -> ParseResult:
    """Route PDF parsing based on parse_strategy.

    Args:
        path: Path to the file to parse.
        parse_strategy: Required. One of "fast", "vlm_ocr", "force_vlm_ocr", "mineru_table_first".
        vlm_page_limit_mode: "fail" (default, KB) or "truncate" (review).
            Controls VLM OCR behavior when selected OCR pages exceed vlm_ocr_max_pages.

    Routing rules:
    - Non-PDF files: always use parse_non_pdf_document() regardless of strategy.
    - PDF_ENGINE_ROUTER_ENABLED=false: force fast text-layer parsing for all PDFs.
    - "fast": PyMuPDF text layer only, no OCR fallback.
    - "vlm_ocr": selective OCR adapter fallback for weak text-layer pages.
    - "force_vlm_ocr": every page must be parsed by the OCR adapter; no text-layer fallback.
    - "mineru_table_first": every page must be parsed by the OCR adapter and preserve table structure.
    - "legacy" / "opendataloader" / "adaptive" / unknown: fail closed.

    Degradation:
    - VLM disabled: selective vlm_ocr degrades to fast + logger.warning;
      force_vlm_ocr fails closed.
    - Removed or unknown strategies return a failed ParseResult.
    """
    if path.suffix.lower() != ".pdf":
        return parse_non_pdf_document(path)

    strategy = _normalize_strategy(parse_strategy)
    if strategy is None:
        return _invalid_strategy_result(path, parse_strategy)

    if not _is_router_enabled():
        if strategy in {"force_vlm_ocr", "mineru_table_first"}:
            logger.warning("PDF engine router disabled; refusing force_vlm_ocr parse: %s", path.name)
            return _unavailable_force_ocr_result(path)
        from app.parsing.fast_parser import parse_pdf_fast
        logger.warning("PDF engine router disabled; falling back to fast parser: %s", path.name)
        result = parse_pdf_fast(path)
        result.parse_sources = ["fast_router_disabled"]
        return result

    if strategy == "fast":
        from app.parsing.fast_parser import parse_pdf_fast
        return parse_pdf_fast(path)

    if strategy in {"vlm_ocr", "force_vlm_ocr", "mineru_table_first"}:
        return _route_vlm_ocr(
            path,
            vlm_page_limit_mode=vlm_page_limit_mode,
            trace_context=trace_context,
            force_all_pages=(strategy in {"force_vlm_ocr", "mineru_table_first"}),
            **({"progress_callback": progress_callback, "check_cancelled": check_cancelled}
               if progress_callback is not None or check_cancelled is not None else {}),
        )

    return _invalid_strategy_result(path, parse_strategy)


def _normalize_strategy(parse_strategy: str | None) -> str | None:
    strategy = (parse_strategy or "force_vlm_ocr").strip().lower()
    if strategy in {"legacy", "opendataloader", "adaptive"}:
        logger.warning("PDF parse_strategy=%s has been removed after P1-B strategy backfill", strategy)
        return None
    if strategy in {"fast", "vlm_ocr", "force_vlm_ocr", "mineru_table_first"}:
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


def _unavailable_force_ocr_result(path: Path) -> ParseResult:
    return ParseResult(
        text="",
        pages=[],
        total_pages=0,
        ocr_pages=0,
        parse_status="failed",
        parse_failed_pages=0,
        skipped_pages=0,
        parse_sources=["force_vlm_ocr_unavailable"],
    )


def _route_vlm_ocr(
    path: Path,
    *,
    vlm_page_limit_mode: str,
    trace_context: dict | None = None,
    progress_callback=None,
    check_cancelled=None,
    force_all_pages: bool = False,
) -> ParseResult:
    """Route to VLM OCR; selective mode may degrade to fast, forced mode fails closed."""
    from app.core.config import get_settings
    settings = get_settings()
    if not settings.vlm_ocr_enabled:
        if force_all_pages:
            logger.warning("VLM OCR disabled; refusing force_vlm_ocr parse: %s", path.name)
            return _unavailable_force_ocr_result(path)
        logger.warning("VLM OCR disabled but parse_strategy=vlm_ocr, falling back to fast: %s", path.name)
        from app.parsing.fast_parser import parse_pdf_fast
        result = parse_pdf_fast(path)
        result.parse_sources = ["fast_vlm_disabled"]
        return result
    if force_all_pages and not settings.vlm_ocr_internal_token:
        logger.warning("VLM OCR internal token missing; refusing force_vlm_ocr parse: %s", path.name)
        return _unavailable_force_ocr_result(path)

    from app.parsing.vlm_ocr_parser import parse_pdf_with_vlm
    return parse_pdf_with_vlm(
        path,
        on_page_limit=vlm_page_limit_mode,
        trace_context=trace_context,
        force_all_pages=force_all_pages,
        **({"progress_callback": progress_callback, "check_cancelled": check_cancelled}
           if progress_callback is not None or check_cancelled is not None else {}),
    )
