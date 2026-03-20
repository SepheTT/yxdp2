"""KB-specific PDF parse router.

Routes KB document parsing to the appropriate engine based on parse_strategy.
Non-PDF documents and legacy strategy always fall through to parse_document().
"""
from __future__ import annotations

from pathlib import Path

from app.parsing.docling_parser import ParseResult, parse_document
from app.parsing.opendataloader_parser import parse_pdf_with_opendataloader
from app.parsing.vlm_ocr import parse_pdf_with_vlm


def parse_kb_document(path: Path, *, parse_strategy: str | None) -> ParseResult:
    """Route KB document parsing based on parse_strategy.

    - Non-PDF files: always use parse_document() regardless of strategy
    - PDF + opendataloader: use OpenDataLoader (in-process library)
    - PDF + vlm_ocr: use VLM Vision API (remote)
    - PDF + legacy/None: use existing parse_document()
    """
    if path.suffix.lower() != ".pdf":
        return parse_document(path)

    if parse_strategy == "opendataloader":
        return parse_pdf_with_opendataloader(path)
    if parse_strategy == "vlm_ocr":
        return parse_pdf_with_vlm(path)

    # legacy / None / unknown → existing parser
    return parse_document(path)
