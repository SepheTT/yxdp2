"""OpenDataLoader PDF parser — in-process library + JVM.

Calls opendataloader_pdf.convert() to produce Markdown + JSON output,
then reconstructs a ParseResult from the output files.

Requires:
- Java 11+ runtime (openjdk-11-jre-headless)
- pip install "opendataloader-pdf" (or opendataloader-pdf[hybrid] for VLM fallback)

SDK API (opendataloader_pdf v2.x):
    convert(
        input_path: str,          # single file path
        output_dir: str,          # where to write output files
        format: str,              # "markdown,json" for both formats
        hybrid: str | None,       # hybrid VLM model name (optional)
        hybrid_mode: str | None,  # "fast" | "balanced" | "quality"
        hybrid_url: str | None,   # VLM API endpoint
        hybrid_timeout: str,      # per-page timeout
        hybrid_fallback: bool,    # fallback to non-hybrid on failure
        pages: str | None,        # page range e.g. "1-10"
    ) -> None

Output: writes .md and .json files to output_dir.
"""
from __future__ import annotations

import json
import logging
import shutil
import tempfile
from pathlib import Path

from app.core.config import get_settings
from app.parsing.docling_parser import ParseResult

logger = logging.getLogger(__name__)


def parse_pdf_with_opendataloader(path: Path) -> ParseResult:
    """Parse a PDF using OpenDataLoader (in-process library + JVM).

    Flow:
    1. Create temp output directory
    2. Call opendataloader_pdf.convert(input_path, output_dir, format="markdown,json")
    3. Read output .md / .json files
    4. Reconstruct ParseResult from file contents
    5. Clean up temp directory
    """
    try:
        from opendataloader_pdf import convert  # type: ignore[import-untyped]
    except ImportError:
        logger.error("opendataloader_pdf not installed — pip install opendataloader-pdf")
        return ParseResult(
            text="",
            pages=[],
            total_pages=0,
            ocr_pages=0,
            parse_status="failed",
            parse_failed_pages=0,
            parse_sources=["opendataloader"],
        )

    s = get_settings()
    tmpdir = None

    try:
        tmpdir = Path(tempfile.mkdtemp(prefix="odl_parse_"))

        # Build convert kwargs — ODL v2 uses 'hybrid' for OCR enhancement
        convert_kwargs: dict = {
            "input_path": str(path),
            "output_dir": str(tmpdir),
            "format": "markdown,json",
        }
        # If ODL_FORCE_OCR is set, enable hybrid mode for better scanned-PDF support.
        # ODL's hybrid mode uses an external VLM for pages that lack extractable text.
        if s.odl_force_ocr:
            convert_kwargs["hybrid"] = s.vlm_ocr_model or "glm-4v-flash"
            if s.vlm_ocr_api_base:
                convert_kwargs["hybrid_url"] = s.vlm_ocr_api_base
            convert_kwargs["hybrid_fallback"] = True  # fall back to non-hybrid on failure

        logger.info("ODL converting %s → %s", path.name, tmpdir)
        convert(**convert_kwargs)

        # Read output files — ODL names them based on input filename
        md_files = sorted(tmpdir.glob("**/*.md"))
        json_files = sorted(tmpdir.glob("**/*.json"))

        # Prefer Markdown as primary text source
        full_text = ""
        if md_files:
            full_text = md_files[0].read_text(encoding="utf-8", errors="replace")
        elif json_files:
            full_text = _extract_text_from_json(json_files[0])

        if not full_text.strip():
            logger.warning("ODL produced empty output for %s", path.name)
            return ParseResult(
                text="",
                pages=[],
                total_pages=0,
                ocr_pages=0,
                parse_status="failed",
                parse_failed_pages=0,
                parse_sources=["opendataloader"],
            )

        # Extract page-level info from JSON if available
        pages, total_pages, ocr_pages = _extract_pages_from_json(json_files, full_text)

        return ParseResult(
            text=full_text,
            pages=pages,
            total_pages=total_pages,
            ocr_pages=ocr_pages,
            parse_status="success",
            parse_failed_pages=0,
            parse_sources=["opendataloader"],
        )

    except Exception as exc:
        error_msg = str(exc)
        if "java" in error_msg.lower() or "jvm" in error_msg.lower():
            logger.error("ODL failed — Java runtime not available: %s", exc)
        else:
            logger.error("ODL parse failed for %s: %s", path.name, exc)
        return ParseResult(
            text="",
            pages=[],
            total_pages=0,
            ocr_pages=0,
            parse_status="failed",
            parse_failed_pages=0,
            parse_sources=["opendataloader"],
        )

    finally:
        if tmpdir and tmpdir.exists():
            try:
                shutil.rmtree(tmpdir)
            except Exception:
                logger.warning("Failed to clean up ODL temp dir: %s", tmpdir)


def _extract_text_from_json(json_path: Path) -> str:
    """Try to extract full text from ODL JSON output."""
    try:
        raw = json.loads(json_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return str(raw.get("text", "") or raw.get("content", ""))
        if isinstance(raw, list):
            return "\n\n".join(
                str(item.get("text", "") if isinstance(item, dict) else item)
                for item in raw
            )
    except (json.JSONDecodeError, KeyError, TypeError):
        pass
    return ""


def _extract_pages_from_json(
    json_files: list[Path],
    full_text: str,
) -> tuple[list[dict], int, int]:
    """Extract page-level structure from ODL JSON output.

    Returns (pages, total_pages, ocr_pages).
    Falls back to single-page from full_text if no JSON page info.
    """
    if json_files:
        try:
            raw = json.loads(json_files[0].read_text(encoding="utf-8"))

            if isinstance(raw, dict):
                page_list = raw.get("pages", [])
                if isinstance(page_list, list) and page_list:
                    pages = []
                    ocr_count = 0
                    for i, page_data in enumerate(page_list):
                        page_text = ""
                        if isinstance(page_data, dict):
                            page_text = str(page_data.get("text", "") or page_data.get("content", ""))
                        elif isinstance(page_data, str):
                            page_text = page_data
                        pages.append({
                            "page_no": i + 1,
                            "text": page_text,
                            "source": "opendataloader",
                        })
                        if page_text.strip():
                            ocr_count += 1
                    return pages, len(page_list), ocr_count

            elif isinstance(raw, list) and raw:
                pages = []
                ocr_count = 0
                for i, item in enumerate(raw):
                    text = str(item.get("text", "")) if isinstance(item, dict) else str(item)
                    pages.append({
                        "page_no": i + 1,
                        "text": text,
                        "source": "opendataloader",
                    })
                    if text.strip():
                        ocr_count += 1
                return pages, len(raw), ocr_count

        except (json.JSONDecodeError, KeyError, TypeError):
            pass

    # Fallback: single-page from markdown content
    total_pages = max(1, full_text.count("\n---\n") + 1)
    return [{"page_no": 1, "text": full_text, "source": "opendataloader"}], total_pages, 1
