"""Global PDF parse router.

Routes PDF parsing to the appropriate engine based on parse_strategy.
Non-PDF documents always fall through to parse_document().

Respects PDF_ENGINE_ROUTER_ENABLED (falls back to KB_PDF_ENGINE_ROUTER_ENABLED):
when False, all PDFs use legacy parser regardless of parse_strategy.

The vlm_page_limit_mode parameter controls VLM OCR behavior when a PDF exceeds
the page limit: "fail" (default, KB behavior) returns failed; "truncate" (review)
processes only the first N pages.
"""
from __future__ import annotations

import logging
from pathlib import Path

from app.parsing.docling_parser import ParseResult, parse_document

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
    return s.kb_pdf_engine_router_enabled


def parse_pdf_routed(
    path: Path,
    *,
    parse_strategy: str,
    vlm_page_limit_mode: str = "fail",
) -> ParseResult:
    """Route PDF parsing based on parse_strategy.

    Args:
        path: Path to the file to parse.
        parse_strategy: Required. One of "legacy", "opendataloader", "vlm_ocr", "adaptive".
        vlm_page_limit_mode: "fail" (default, KB) or "truncate" (review).
            Controls VLM OCR behavior when PDF exceeds vlm_ocr_max_pages.

    Routing rules:
    - Non-PDF files: always use parse_document() regardless of strategy.
    - PDF_ENGINE_ROUTER_ENABLED=false: force legacy for all PDFs.
    - "vlm_ocr": check VLM_OCR_ENABLED; if disabled, degrade to legacy.
    - "opendataloader": try to import ODL; if unavailable, degrade to legacy.
    - "legacy" or unknown: use parse_document().

    Degradation:
    - ODL unavailable: degrade to legacy + logger.warning (normal in API container).
    - VLM disabled: degrade to legacy + logger.warning.
    - Never raises — legacy is always available as fallback.
    """
    if path.suffix.lower() != ".pdf":
        return parse_document(path)

    # adaptive is always honored (explicitly requested by Chat upload),
    # regardless of the router-enabled flag.
    if parse_strategy == "adaptive":
        from app.parsing.adaptive_parser import parse_pdf_adaptive
        return parse_pdf_adaptive(path)

    if not _is_router_enabled():
        result = parse_document(path)
        result.parse_sources = ["legacy_rollback"]
        return result

    if parse_strategy == "opendataloader":
        return _route_opendataloader(path)

    if parse_strategy == "vlm_ocr":
        return _route_vlm_ocr(path, vlm_page_limit_mode=vlm_page_limit_mode)

    # legacy / unknown → existing parser
    return parse_document(path)


def _route_opendataloader(path: Path) -> ParseResult:
    """Try ODL; degrade to legacy if unavailable or if ODL returns a failed result.

    opendataloader_parser.parse_pdf_with_opendataloader() internally catches
    ImportError (missing package) and Java errors, returning ParseResult with
    parse_status="failed" and empty text. We check for that and degrade to
    legacy so that review runs in the API container (no Java) don't hard-fail.
    """
    try:
        from app.parsing.opendataloader_parser import parse_pdf_with_opendataloader
    except ImportError:
        logger.warning("ODL unavailable (opendataloader_pdf not installed), falling back to legacy: %s", path.name)
        result = parse_document(path)
        result.parse_sources = ["legacy_odl_unavailable"]
        return result

    odl_result = parse_pdf_with_opendataloader(path)
    if odl_result.parse_status == "failed" or not odl_result.text.strip():
        logger.warning("ODL parse failed or produced empty output, falling back to legacy: %s", path.name)
        result = parse_document(path)
        result.parse_sources = ["legacy_odl_failed"]
        return result
    return odl_result


def _route_vlm_ocr(path: Path, *, vlm_page_limit_mode: str) -> ParseResult:
    """Route to VLM OCR; degrade to legacy if VLM is disabled."""
    from app.core.config import get_settings
    if not get_settings().vlm_ocr_enabled:
        logger.warning("VLM OCR disabled but parse_strategy=vlm_ocr, falling back to legacy: %s", path.name)
        result = parse_document(path)
        result.parse_sources = ["legacy_vlm_disabled"]
        return result

    from app.parsing.vlm_ocr import parse_pdf_with_vlm
    return parse_pdf_with_vlm(path, on_page_limit=vlm_page_limit_mode)
