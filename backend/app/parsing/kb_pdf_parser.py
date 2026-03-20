"""KB-specific PDF parse router.

Routes KB document parsing to the appropriate engine based on parse_strategy.
Non-PDF documents and legacy strategy always fall through to parse_document().

Respects KB_PDF_ENGINE_ROUTER_ENABLED: when False, all PDFs use legacy parser
regardless of parse_strategy, providing a rollback switch during incidents.
"""
from __future__ import annotations

from pathlib import Path

from app.parsing.docling_parser import ParseResult, parse_document
from app.parsing.opendataloader_parser import parse_pdf_with_opendataloader
from app.parsing.vlm_ocr import parse_pdf_with_vlm


def parse_kb_document(path: Path, *, parse_strategy: str | None) -> ParseResult:
    """Route KB document parsing based on parse_strategy.

    - Non-PDF files: always use parse_document() regardless of strategy
    - KB_PDF_ENGINE_ROUTER_ENABLED=false: force legacy for all PDFs
    - PDF + opendataloader: use OpenDataLoader (in-process library)
    - PDF + vlm_ocr: use VLM Vision API (remote)
    - PDF + legacy/None: use existing parse_document()
    """
    if path.suffix.lower() != ".pdf":
        return parse_document(path)

    # Rollback switch: force all PDFs to legacy parser.
    # Override parse_sources so the audit trail reflects what actually ran.
    from app.core.config import get_settings
    if not get_settings().kb_pdf_engine_router_enabled:
        result = parse_document(path)
        result.parse_sources = ["legacy_rollback"]
        return result

    if parse_strategy == "opendataloader":
        return parse_pdf_with_opendataloader(path)
    if parse_strategy == "vlm_ocr":
        # Honor VLM_OCR_ENABLED — fall back to legacy if disabled after doc was stamped
        if not get_settings().vlm_ocr_enabled:
            import logging
            logging.getLogger(__name__).warning(
                "VLM OCR disabled but doc has parse_strategy=vlm_ocr, falling back to legacy: %s", path.name)
            result = parse_document(path)
            result.parse_sources = ["legacy_vlm_disabled"]
            return result
        return parse_pdf_with_vlm(path)

    # legacy / None / unknown → existing parser
    return parse_document(path)
