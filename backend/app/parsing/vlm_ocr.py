"""VLM OCR parser — GLM-OCR layout_parsing integration.

Sends the entire PDF (or a truncated subset) as a single request to the
GLM-OCR ``layout_parsing`` endpoint and assembles the per-page Markdown
into a ParseResult.

Replaces the previous per-page Vision API implementation while keeping
the same function signature and ParseResult contract.
"""
from __future__ import annotations

import base64
import logging
import tempfile
import time
from pathlib import Path

import httpx

from app.core.config import get_settings
from app.parsing.docling_parser import ParseResult

logger = logging.getLogger(__name__)

# Maximum upload size accepted by GLM-OCR (API-enforced).
_MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB


def parse_pdf_with_vlm(path: Path, *, on_page_limit: str = "fail") -> ParseResult:
    """Parse a PDF via the GLM-OCR layout_parsing endpoint.

    Args:
        path: Path to the PDF file.
        on_page_limit: Behavior when the PDF exceeds ``vlm_ocr_max_pages``.
            ``"fail"`` (default, KB behavior): return a failed ParseResult.
            ``"truncate"`` (review behavior): extract the first N pages into
            a temporary PDF and send only that.
    """
    s = get_settings()

    # ------------------------------------------------------------------
    # 1. Open PDF with pymupdf → get total_pages
    # ------------------------------------------------------------------
    try:
        import fitz  # pymupdf
        doc = fitz.open(str(path))
    except Exception as exc:
        _warn("pdf_open_failed", path, str(exc))
        return _failed_result(total_pages=0)

    total_pages = len(doc)
    skipped_pages = 0
    tmp_path: Path | None = None

    try:
        # ------------------------------------------------------------------
        # 2. Page-limit check
        # ------------------------------------------------------------------
        if total_pages > s.vlm_ocr_max_pages:
            if on_page_limit == "fail":
                _warn("page_limit_exceeded", path,
                      f"{total_pages} pages > limit {s.vlm_ocr_max_pages}")
                return _failed_result(total_pages=total_pages)

            # truncate mode: extract first N pages to a temp PDF
            pages_to_process = s.vlm_ocr_max_pages
            skipped_pages = total_pages - pages_to_process
            logger.info(
                "PDF has %d pages, limit is %d — truncating to first %d pages",
                total_pages, s.vlm_ocr_max_pages, pages_to_process,
            )
            try:
                tmp_path = _write_truncated_pdf(doc, pages_to_process)
            except Exception as exc:
                _warn("truncate_write_failed", path, str(exc))
                return _failed_result(total_pages=total_pages)
        else:
            pages_to_process = total_pages

        # ------------------------------------------------------------------
        # 3. Determine the file to upload
        # ------------------------------------------------------------------
        upload_path = tmp_path if tmp_path is not None else path

        # ------------------------------------------------------------------
        # 4. File-size check (on the actual upload file)
        # ------------------------------------------------------------------
        upload_size = upload_path.stat().st_size
        if upload_size > _MAX_UPLOAD_BYTES:
            _warn("pdf_too_large", path,
                  f"upload file {upload_size} bytes > {_MAX_UPLOAD_BYTES}")
            return _failed_result(total_pages=total_pages)

        # ------------------------------------------------------------------
        # 5. Base64-encode
        # ------------------------------------------------------------------
        b64_data = base64.b64encode(upload_path.read_bytes()).decode("ascii")

        # ------------------------------------------------------------------
        # 6. POST to layout_parsing
        # ------------------------------------------------------------------
        api_url = s.vlm_ocr_api_base.rstrip("/") + "/layout_parsing"
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if s.vlm_ocr_api_key:
            headers["Authorization"] = f"Bearer {s.vlm_ocr_api_key}"

        payload = {
            "model": s.vlm_ocr_model,
            "file": f"data:application/pdf;base64,{b64_data}",
        }

        t0 = time.monotonic()
        try:
            with httpx.Client(timeout=httpx.Timeout(s.vlm_ocr_timeout_seconds)) as client:
                resp = client.post(api_url, json=payload, headers=headers)
        except httpx.TimeoutException:
            _warn("api_timeout", path,
                  f"timeout after {s.vlm_ocr_timeout_seconds}s")
            return _failed_result(total_pages=total_pages)
        except httpx.HTTPError as exc:
            _warn("api_timeout", path, str(exc))
            return _failed_result(total_pages=total_pages)

        elapsed_ms = int((time.monotonic() - t0) * 1000)

        if 400 <= resp.status_code < 500:
            _warn("api_client_error", path,
                  f"HTTP {resp.status_code}: {resp.text[:200]}")
            return _failed_result(total_pages=total_pages)
        if resp.status_code >= 500:
            _warn("api_server_error", path, f"HTTP {resp.status_code}")
            return _failed_result(total_pages=total_pages)

        # ------------------------------------------------------------------
        # 7. Parse response → ParseResult
        # ------------------------------------------------------------------
        try:
            data = resp.json()
        except ValueError as exc:
            _warn("response_parse_error", path, str(exc))
            return _failed_result(total_pages=total_pages)

        return _build_result(
            data=data,
            path=path,
            total_pages=total_pages,
            processed_pages=pages_to_process,
            skipped_pages=skipped_pages,
            elapsed_ms=elapsed_ms,
        )

    finally:
        doc.close()
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _write_truncated_pdf(doc, num_pages: int) -> Path:
    """Extract the first *num_pages* from *doc* into a temporary PDF file."""
    import fitz  # pymupdf

    new_doc = fitz.open()
    new_doc.insert_pdf(doc, from_page=0, to_page=num_pages - 1)
    fd = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
    try:
        new_doc.save(fd.name)
    finally:
        new_doc.close()
        fd.close()
    return Path(fd.name)


def _build_result(
    *,
    data: dict,
    path: Path,
    total_pages: int,
    processed_pages: int,
    skipped_pages: int,
    elapsed_ms: int,
) -> ParseResult:
    """Convert a layout_parsing JSON response into a ParseResult."""

    # --- md_results ---
    md_results = data.get("md_results")
    if isinstance(md_results, list):
        md_results = "\n\n".join(str(s) for s in md_results)
    if not isinstance(md_results, str) or not md_results.strip():
        _warn("empty_response", path, "md_results is empty or missing")
        return _failed_result(total_pages=total_pages)

    # --- data_info.num_pages (advisory only) ---
    data_info = data.get("data_info") or {}
    api_num_pages = data_info.get("num_pages")
    if api_num_pages is not None and api_num_pages != processed_pages:
        logger.warning(
            "VLM OCR page count mismatch for %s: API reports %d, local expects %d",
            path.name, api_num_pages, processed_pages,
        )

    # --- layout_details → per-page text ---
    layout_details = data.get("layout_details")
    layout_valid = (
        isinstance(layout_details, list)
        and len(layout_details) == processed_pages
        and all(isinstance(page, list) for page in layout_details)
    )

    if layout_valid:
        pages: list[dict] = []
        for i, page_elements in enumerate(layout_details):
            # Filter to dicts with non-empty string content
            valid_elements = [
                e for e in page_elements
                if isinstance(e, dict) and isinstance(e.get("content"), str) and e["content"].strip()
            ]
            sorted_elements = sorted(valid_elements, key=lambda e: e.get("index", 0))
            page_text = "\n\n".join(e["content"] for e in sorted_elements)
            pages.append({
                "page_no": i + 1,
                "text": page_text,
                "source": "vlm_ocr",
            })
        # text built from pages to guarantee consistency
        full_text = "\n\n".join(p["text"] for p in pages if p["text"])

    elif processed_pages == 1:
        # Single-page fallback: use md_results as the sole page
        pages = [{"page_no": 1, "text": md_results, "source": "vlm_ocr"}]
        full_text = md_results

    else:
        # Multi-page with missing/malformed layout_details → fail
        detail = (
            f"layout_details is {'missing' if layout_details is None else 'malformed'}"
            if not isinstance(layout_details, list)
            else f"layout_details has {len(layout_details)} pages, expected {processed_pages}"
        )
        _warn("response_page_mismatch", path, detail)
        return _failed_result(total_pages=total_pages)

    # --- Success logging ---
    usage = data.get("usage") or {}
    request_id = data.get("request_id", "")
    logger.info(
        "VLM OCR success for %s: request_id=%s elapsed=%dms "
        "total_pages=%d processed=%d skipped=%d tokens=%s",
        path.name, request_id, elapsed_ms,
        total_pages, processed_pages, skipped_pages,
        usage.get("total_tokens", "?"),
    )

    return ParseResult(
        text=full_text,
        pages=pages,
        total_pages=total_pages,
        ocr_pages=processed_pages,
        parse_status="success",
        parse_failed_pages=0,
        skipped_pages=skipped_pages,
        parse_sources=["vlm_ocr"],
    )


def _failed_result(*, total_pages: int = 0) -> ParseResult:
    """Construct a standardized failed ParseResult."""
    return ParseResult(
        text="",
        pages=[],
        total_pages=total_pages,
        ocr_pages=0,
        parse_status="failed",
        parse_failed_pages=0,
        skipped_pages=0,
        parse_sources=["vlm_ocr"],
    )


def _warn(error_type: str, path: Path, detail: str) -> None:
    """Unified warning log for VLM OCR failures."""
    logger.warning("VLM OCR %s for %s: %s", error_type, path.name, detail)
