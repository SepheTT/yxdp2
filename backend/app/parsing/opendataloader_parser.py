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
import re
import shutil
import tempfile
from pathlib import Path

from app.core.config import get_settings
from app.parsing.docling_parser import ParseResult

logger = logging.getLogger(__name__)

_ODL_PAGE_MARKER_PREFIX = "ODL_PAGE_BREAK_"
_ODL_PAGE_MARKER_RE = re.compile(rf"{re.escape(_ODL_PAGE_MARKER_PREFIX)}(\d+)")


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

        # Build convert kwargs.
        # ODL v2 has built-in OCR — no need for 'hybrid' mode (which is a separate
        # backend selector, not an OCR toggle). OCR happens automatically for
        # scanned pages when the text layer is missing or sparse.
        convert_kwargs: dict = {
            "input_path": str(path),
            "output_dir": str(tmpdir),
            "format": "markdown,json",
            # Force page markers into markdown so KB chunking can preserve
            # correct page numbers even when ODL JSON schema evolves.
            "markdown_page_separator": f"\n\n{_ODL_PAGE_MARKER_PREFIX}%page-number%\n\n",
        }

        logger.info("ODL converting %s → %s", path.name, tmpdir)
        convert(**convert_kwargs)

        # Read output files — ODL names them based on input filename
        md_files = sorted(tmpdir.glob("**/*.md"))
        json_files = sorted(tmpdir.glob("**/*.json"))

        # Prefer Markdown as primary text source
        full_text = ""
        raw_markdown = ""
        if md_files:
            raw_markdown = md_files[0].read_text(encoding="utf-8", errors="replace")
            full_text = _strip_markdown_page_markers(raw_markdown)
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
        pages, total_pages, ocr_pages = _extract_pages_from_json(json_files, raw_markdown or full_text)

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
            direct = str(raw.get("text", "") or raw.get("content", ""))
            if direct.strip():
                return direct
        pages, _total_pages, _ocr_pages = _extract_pages_from_json_value(raw)
        if pages:
            return "\n\n".join(
                str(page.get("text") or "").strip()
                for page in pages
                if str(page.get("text") or "").strip()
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
    markdown_pages = _extract_pages_from_markdown(full_text)
    if markdown_pages:
        total_pages = len(markdown_pages)
        ocr_pages = sum(1 for page in markdown_pages if str(page.get("text") or "").strip())
        return markdown_pages, total_pages, ocr_pages

    if json_files:
        try:
            raw = json.loads(json_files[0].read_text(encoding="utf-8"))
            json_pages, total_pages, ocr_count = _extract_pages_from_json_value(raw)
            if json_pages:
                return json_pages, total_pages, ocr_count

        except (json.JSONDecodeError, KeyError, TypeError):
            pass

    # Fallback: single-page from markdown content
    total_pages = max(1, full_text.count("\n---\n") + 1)
    return [{"page_no": 1, "text": full_text, "source": "opendataloader"}], total_pages, 1


def _strip_markdown_page_markers(markdown_text: str) -> str:
    """Remove synthetic ODL page markers from markdown before storing text."""
    if not markdown_text:
        return ""
    cleaned = _ODL_PAGE_MARKER_RE.sub("", markdown_text)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _extract_pages_from_markdown(markdown_text: str) -> list[dict]:
    """Split markdown produced with markdown_page_separator into page payloads."""
    if not markdown_text or _ODL_PAGE_MARKER_PREFIX not in markdown_text:
        return []

    matches = list(_ODL_PAGE_MARKER_RE.finditer(markdown_text))
    if not matches:
        return []

    pages: list[dict] = []
    for idx, match in enumerate(matches):
        page_no = int(match.group(1))
        start = match.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(markdown_text)
        page_text = markdown_text[start:end].strip()
        pages.append({
            "page_no": page_no,
            "text": page_text,
            "source": "opendataloader",
        })
    return pages


def _extract_pages_from_json_value(raw: object) -> tuple[list[dict], int, int]:
    """Rebuild per-page text from ODL JSON across legacy and v2 schemas."""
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

    page_buckets: dict[int, list[str]] = {}

    def _walk(node: object) -> None:
        if isinstance(node, dict):
            page_no = _extract_page_number(node)
            text_fragments = _extract_text_fragments(node)
            if page_no is not None and text_fragments:
                bucket = page_buckets.setdefault(page_no, [])
                bucket.extend(text_fragments)
            for value in node.values():
                if isinstance(value, (dict, list)):
                    _walk(value)
            return

        if isinstance(node, list):
            for item in node:
                _walk(item)

    _walk(raw)
    if not page_buckets:
        return [], 0, 0

    total_pages = max(_extract_total_pages_hint(raw), max(page_buckets))
    pages: list[dict] = []
    ocr_count = 0
    for page_no in range(1, total_pages + 1):
        page_text = "\n\n".join(page_buckets.get(page_no, [])).strip()
        pages.append({
            "page_no": page_no,
            "text": page_text,
            "source": "opendataloader",
        })
        if page_text:
            ocr_count += 1
    return pages, total_pages, ocr_count


def _extract_total_pages_hint(raw: object) -> int:
    """Read total page count from top-level ODL JSON metadata when present."""
    if not isinstance(raw, dict):
        return 0

    for key, value in raw.items():
        normalized = _normalize_key(key)
        if normalized in {"numberofpages", "totalpages", "pagecount"}:
            parsed = _coerce_positive_int(value)
            if parsed is not None:
                return parsed
    return 0


def _extract_page_number(node: dict) -> int | None:
    for key, value in node.items():
        normalized = _normalize_key(str(key))
        if normalized in {"pagenumber", "pageno"}:
            return _coerce_positive_int(value)
    return None


def _extract_text_fragments(node: dict) -> list[str]:
    fragments: list[str] = []
    for key, value in node.items():
        normalized = _normalize_key(str(key))
        if normalized in {"content", "text", "description", "caption"} and isinstance(value, str):
            cleaned = value.strip()
            if cleaned:
                fragments.append(cleaned)
    return fragments


def _normalize_key(key: str) -> str:
    return re.sub(r"[^a-z0-9]", "", key.lower())


def _coerce_positive_int(value: object) -> int | None:
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None
