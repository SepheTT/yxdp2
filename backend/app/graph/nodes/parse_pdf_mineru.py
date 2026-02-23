"""MinerU-based PDF parsing for layout-aware document understanding.

Replaces basic PDF text extraction with MinerU's DocLayout-YOLO
model for accurate recognition of:
- Tables → structured HTML
- Headers/sections → hierarchical segmentation
- Medical orders → preserved formatting
- Multi-column layouts → correct reading order

Falls back to the existing parse_pdf logic if MinerU is not installed.

Usage:
    from app.graph.nodes.parse_pdf_mineru import parse_pdf_mineru
    state = parse_pdf_mineru(state)
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.graph.state import GraphState

logger = logging.getLogger(__name__)


def parse_pdf_mineru(state: GraphState) -> GraphState:
    """Parse PDF files using MinerU for layout-aware extraction.

    Falls back to existing parse_pdf if MinerU is unavailable.
    """
    settings = get_settings()

    if not settings.mineru_enabled:
        from app.graph.nodes.parse_pdf import parse_pdf
        return parse_pdf(state)

    files = state.get("files", [])
    all_text_parts: list[str] = []
    all_pages: list[dict[str, Any]] = []

    for file_info in files:
        file_path = Path(str(file_info.get("parsed_path") or file_info.get("file_path", "")))
        if not file_path.exists():
            logger.warning("File not found: %s", file_path)
            continue

        suffix = file_path.suffix.lower()
        if suffix == ".pdf":
            text, pages = _parse_with_mineru(file_path)
        elif suffix in {".txt", ".md"}:
            text = file_path.read_text(encoding="utf-8", errors="replace")
            pages = [{"page_no": 1, "text": text, "tables": []}]
        else:
            text = file_path.read_text(encoding="utf-8", errors="replace")
            pages = [{"page_no": 1, "text": text, "tables": []}]

        all_text_parts.append(text)
        all_pages.extend(pages)

    state["parsed_text"] = "\n\n".join(all_text_parts)
    state["parsed_pages"] = all_pages
    return state


def _parse_with_mineru(pdf_path: Path) -> tuple[str, list[dict[str, Any]]]:
    """Parse a PDF file using MinerU.

    Returns:
        Tuple of (full_text, list_of_page_dicts).
    """
    try:
        from magic_pdf.data.data_reader_writer import FileBasedDataReader
        from magic_pdf.pipe.UNIPipe import UNIPipe

        reader = FileBasedDataReader("")
        pdf_bytes = reader.read(str(pdf_path))

        pipe = UNIPipe(pdf_bytes, [], image_writer=None)
        pipe.pipe_classify()
        pipe.pipe_analyze()
        pipe.pipe_parse()

        md_content = pipe.pipe_mk_markdown(image_dir=None)

        # Extract per-page content
        pages: list[dict[str, Any]] = []
        tables: list[str] = []

        # Extract tables from markdown (```html blocks or | table | syntax)
        import re
        table_pattern = re.compile(r"<table.*?</table>", re.DOTALL | re.IGNORECASE)
        for match in table_pattern.finditer(md_content):
            tables.append(match.group())

        # Split by page markers if available, otherwise treat as single page
        page_marker = re.compile(r"---\s*Page\s+(\d+)\s*---", re.IGNORECASE)
        page_splits = page_marker.split(md_content)

        if len(page_splits) > 1:
            for i in range(1, len(page_splits), 2):
                page_no = int(page_splits[i])
                page_text = page_splits[i + 1] if i + 1 < len(page_splits) else ""
                page_tables = [t for t in tables if t in page_text]
                pages.append({
                    "page_no": page_no,
                    "text": page_text.strip(),
                    "tables": page_tables,
                })
        else:
            pages = [{"page_no": 1, "text": md_content, "tables": tables}]

        return md_content, pages

    except ImportError:
        logger.warning("MinerU (magic-pdf) not installed, falling back to basic parsing")
        return _fallback_parse(pdf_path)
    except Exception as exc:
        logger.error("MinerU parsing failed: %s, falling back", exc)
        return _fallback_parse(pdf_path)


def _fallback_parse(pdf_path: Path) -> tuple[str, list[dict[str, Any]]]:
    """Fallback to pymupdf-based parsing."""
    try:
        import fitz  # pymupdf

        doc = fitz.open(str(pdf_path))
        pages: list[dict[str, Any]] = []
        all_text: list[str] = []

        for page_num, page in enumerate(doc, 1):
            text = page.get_text("text")
            all_text.append(text)
            pages.append({
                "page_no": page_num,
                "text": text,
                "tables": [],
            })

        doc.close()
        return "\n\n".join(all_text), pages
    except Exception as exc:
        logger.error("Fallback PDF parsing also failed: %s", exc)
        return "", []
