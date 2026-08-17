"""OCR adapter parser.

The default public parser first reads every PDF page with PyMuPDF blocks mode
and only sends pages with weak text layers to the OCR adapter layout_parsing
endpoint.  Callers that need source accuracy over speed can set
``force_all_pages=True`` so every page is sent through the OCR adapter.  Forced OCR
still fails closed for skipped pages or broad OCR failure, but tolerates a
single empty OCR page when the rest of the document parsed successfully.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from app.core.config import get_settings
from app.parsing.types import ParseResult

logger = logging.getLogger(__name__)

PAGE_TEXT_THRESHOLD = 50
BATCH_MAX_PAGES = 24
BATCH_MAX_SIZE_MB = 8
_MAX_UPLOAD_BYTES = 50 * 1024 * 1024
_TRACE_CONTEXT_MAX_HEADER_BYTES = 4096
_TRACE_CONTEXT_SENSITIVE_KEY_PARTS = ("token", "key", "password", "secret")
_FORCE_OCR_MAX_TOLERATED_FAILED_PAGES = 1
_API_RETRY_STATUS_CODES = {429, 502, 503, 504}
_API_RETRY_DELAYS_SECONDS = (2.0, 6.0, 12.0)


@dataclass
class _OcrBatchOutput:
    texts: list[str]
    structured_content: dict[str, Any] | None = None


def _positive_int_env(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        logger.warning("vlm_ocr_parser: invalid %s=%r; using default %d", name, raw, default)
        return default
    return max(1, value)


def _batch_max_pages() -> int:
    return _positive_int_env("VLM_OCR_BATCH_MAX_PAGES", BATCH_MAX_PAGES)


def _batch_max_size_mb() -> int:
    return _positive_int_env("VLM_OCR_BATCH_MAX_SIZE_MB", BATCH_MAX_SIZE_MB)


def parse_pdf_with_vlm(
    path: Path,
    *,
    on_page_limit: str = "fail",
    trace_context: dict | None = None,
    force_all_pages: bool = False,
) -> ParseResult:
    """Parse a PDF with selective or forced OCR adapter calls."""
    import fitz

    try:
        doc = fitz.open(str(path))
    except Exception as exc:
        _warn("pdf_open_failed", path, str(exc))
        return _failed_result(total_pages=0)

    total_pages = len(doc)
    page_results: list[dict] = []
    ocr_needed: list[tuple[int, int]] = []
    skipped_pages = 0

    try:
        for idx in range(total_pages):
            page = doc[idx]
            raw = _extract_page_text(page)
            stripped = raw.strip().replace("\n", "").replace(" ", "")
            needs_ocr = force_all_pages or (
                len(stripped) < PAGE_TEXT_THRESHOLD and _needs_selective_ocr(page, raw)
            )
            if not needs_ocr:
                page_results.append({"page_no": idx + 1, "text": raw.strip(), "source": "pymupdf"})
            else:
                page_results.append({"page_no": idx + 1, "text": "", "source": "pending_ocr"})
                rect = page.rect
                estimated_size = int(rect.width * rect.height * 0.5)
                ocr_needed.append((idx, estimated_size))

        logger.info(
            "vlm_ocr_parser %s: %d pages total, %d text, %d need OCR",
            path.name,
            total_pages,
            0 if force_all_pages else total_pages - len(ocr_needed),
            len(ocr_needed),
        )

        ocr_ok = 0
        ocr_fail = 0
        structured_tables: list[dict[str, Any]] = []
        structured_pages: list[dict[str, Any]] = []
        structured_quality_payloads: list[dict[str, Any]] = []
        if ocr_needed:
            s = get_settings()
            if not (s.vlm_ocr_enabled and s.vlm_ocr_internal_token):
                logger.info("vlm_ocr_parser: VLM OCR not configured, skipping %d pages", len(ocr_needed))
                if force_all_pages:
                    _warn("force_ocr_not_configured", path, "VLM OCR is required but not configured")
                    return _failed_result(
                        total_pages=total_pages,
                        parse_failed_pages=len(ocr_needed),
                        parse_sources=["force_vlm_ocr"],
                    )
                ocr_fail = len(ocr_needed)
                for idx, _ in ocr_needed:
                    page_results[idx]["source"] = "ocr_failed"
            else:
                pages_for_ocr = ocr_needed
                if len(ocr_needed) > s.vlm_ocr_max_pages:
                    if on_page_limit == "fail":
                        _warn("page_limit_exceeded", path, f"{len(ocr_needed)} OCR pages > limit {s.vlm_ocr_max_pages}")
                        return _failed_result(
                            total_pages=total_pages,
                            parse_sources=["force_vlm_ocr"] if force_all_pages else None,
                        )
                    pages_for_ocr = ocr_needed[: s.vlm_ocr_max_pages]
                    skipped = ocr_needed[s.vlm_ocr_max_pages :]
                    skipped_pages = len(skipped)
                    for idx, _ in skipped:
                        page_results[idx]["source"] = "ocr_failed"

                for batch_indices in _split_batches(pages_for_ocr):
                    try:
                        batch_output = _ocr_batch(doc, batch_indices, path, trace_context=trace_context)
                    except Exception:
                        logger.warning(
                            "vlm_ocr_parser: OCR batch failed for %s (%d pages)",
                            path.name,
                            len(batch_indices),
                            exc_info=True,
                        )
                        ocr_fail += len(batch_indices)
                        for idx in batch_indices:
                            page_results[idx]["source"] = "ocr_failed"
                        continue
                    if isinstance(batch_output, _OcrBatchOutput):
                        texts = batch_output.texts
                        remapped = _safe_remap_structured_content(
                            batch_output.structured_content,
                            batch_indices,
                        )
                        structured_tables.extend(remapped.get("tables") or [])
                        structured_pages.extend(remapped.get("pages") or [])
                        structured_quality_payloads.append(remapped)
                    else:
                        texts = batch_output
                    texts = _retry_empty_ocr_pages_with_rotations(
                        doc,
                        batch_indices,
                        texts,
                        path,
                        trace_context=trace_context,
                    )
                    for offset, idx in enumerate(batch_indices):
                        text = texts[offset] if offset < len(texts) else ""
                        if text.strip():
                            page_results[idx]["text"] = text
                            page_results[idx]["source"] = "vlm_ocr"
                            ocr_ok += 1
                        else:
                            page_results[idx]["source"] = "ocr_failed"
                            ocr_fail += 1

        full_text = "\n\n".join(page["text"] for page in page_results if page["text"])
        if force_all_pages and skipped_pages > 0:
            _warn(
                "force_ocr_incomplete",
                path,
                f"{ocr_fail} OCR pages failed, {skipped_pages} pages skipped",
            )
            return _failed_result(
                total_pages=total_pages,
                parse_failed_pages=ocr_fail,
                skipped_pages=skipped_pages,
                parse_sources=["force_vlm_ocr"],
            )
        if force_all_pages and ocr_fail > 0:
            if not full_text.strip() or ocr_fail > _FORCE_OCR_MAX_TOLERATED_FAILED_PAGES:
                _warn(
                    "force_ocr_incomplete",
                    path,
                    f"{ocr_fail} OCR pages failed, {skipped_pages} pages skipped",
                )
                return _failed_result(
                    total_pages=total_pages,
                    parse_failed_pages=ocr_fail,
                    skipped_pages=skipped_pages,
                    parse_sources=["force_vlm_ocr"],
                )
            _warn(
                "force_ocr_partial_page_loss",
                path,
                f"{ocr_fail} OCR page failed; continuing with {ocr_ok} parsed OCR pages",
            )

        sources = ["pymupdf"]
        if ocr_ok:
            sources.append("vlm_ocr")
        if force_all_pages:
            sources = ["force_vlm_ocr"]
        structured_content = None
        if structured_tables or structured_pages:
            structured_content = {
                "schema_version": "mineru_structured_content/v1",
                "content_list_version": "merged_batches",
                "pages": sorted(structured_pages, key=lambda value: int(value.get("page_idx") or 0)),
                "tables": sorted(
                    structured_tables,
                    key=lambda value: (int(value.get("page_idx") or 0), int(value.get("order_index") or 0)),
                ),
                "table_count": len(structured_tables),
                **_merged_structured_quality(structured_quality_payloads),
            }
        return ParseResult(
            text=full_text,
            pages=page_results,
            total_pages=total_pages,
            ocr_pages=ocr_ok,
            parse_status="success" if full_text else "failed",
            parse_failed_pages=ocr_fail,
            skipped_pages=skipped_pages,
            parse_sources=sources,
            metadata={"structured_content": structured_content} if structured_content else None,
        )
    finally:
        doc.close()


def _page_has_embedded_raster(page: Any) -> bool:
    """Return whether a weak-text page contains raster content worth OCR'ing.

    Text-layer PDFs commonly contain blank separator pages and short section
    divider pages.  Treating every page below ``PAGE_TEXT_THRESHOLD`` as an
    OCR candidate sends those pages to the remote OCR service, where an empty
    markdown response is both expected and expensive to retry.  Raster pages
    are still sent to OCR; vector-only/text-only pages stay on their native
    text layer and remain auditable as such.
    """
    try:
        images = page.get_images(full=True)
    except Exception:
        return False
    return isinstance(images, (list, tuple)) and bool(images)


def _page_has_vector_content(page: Any) -> bool:
    """Return whether an otherwise empty page has vector graphics."""
    try:
        drawings = page.get_drawings()
    except Exception:
        return False
    return isinstance(drawings, (list, tuple)) and bool(drawings)


def _needs_selective_ocr(page: Any, raw_text: str) -> bool:
    """Choose OCR only for weak pages that can contain visual source content."""
    if _page_has_embedded_raster(page):
        return True
    # A short native text layer is still authoritative when there is no raster
    # behind it (covers, section dividers, and other text-only pages).
    if raw_text.strip():
        return False
    # Empty vector pages may contain a chart/table; keep them eligible.  Truly
    # blank pages should not create remote OCR calls or quality-gate failures.
    return _page_has_vector_content(page)


def _extract_page_text(page) -> str:
    try:
        blocks = page.get_text("blocks") or []
        parts: list[str] = []
        for block in blocks:
            if not isinstance(block, (tuple, list)) or len(block) < 7:
                continue
            if block[6] != 0:
                continue
            text = block[4] if isinstance(block[4], str) else ""
            if text.strip():
                parts.append(text.rstrip())
        return "\n".join(parts).strip()
    except Exception:
        try:
            return (page.get_text() or "").strip()
        except Exception:
            return ""


def _split_batches(ocr_pages: list[tuple[int, int]]) -> list[list[int]]:
    batches: list[list[int]] = []
    current: list[int] = []
    current_size = 0
    max_pages = _batch_max_pages()
    max_bytes = _batch_max_size_mb() * 1024 * 1024

    for page_idx, estimated_size in ocr_pages:
        if current and (len(current) >= max_pages or current_size + estimated_size > max_bytes):
            batches.append(current)
            current = []
            current_size = 0
        current.append(page_idx)
        current_size += estimated_size
    if current:
        batches.append(current)
    return batches


def _ocr_batch(
    doc,
    page_indices: list[int],
    original_path: Path,
    *,
    trace_context: dict | None = None,
) -> _OcrBatchOutput:
    import fitz

    new_doc = fitz.open()
    for idx in page_indices:
        new_doc.insert_pdf(doc, from_page=idx, to_page=idx)

    tmp = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
    try:
        new_doc.save(tmp.name)
        new_doc.close()
        tmp.close()

        file_size = Path(tmp.name).stat().st_size
        max_batch_size_mb = _batch_max_size_mb()
        max_batch_bytes = max_batch_size_mb * 1024 * 1024
        if len(page_indices) > 1 and file_size > max_batch_bytes:
            midpoint = max(1, len(page_indices) // 2)
            logger.info(
                "vlm_ocr_parser: splitting OCR batch for %s: %d pages, %.2fMB > %dMB",
                original_path.name,
                len(page_indices),
                file_size / 1024 / 1024,
                max_batch_size_mb,
            )
            first = _ocr_batch(
                doc,
                page_indices[:midpoint],
                original_path,
                trace_context=trace_context,
            )
            second = _ocr_batch(
                doc,
                page_indices[midpoint:],
                original_path,
                trace_context=trace_context,
            )
            return _OcrBatchOutput(
                texts=[*first.texts, *second.texts],
                structured_content=_merge_batch_structured_content(
                    first.structured_content,
                    second.structured_content,
                    first_page_count=len(first.texts),
                    second_page_count=len(second.texts),
                ),
            )
        if file_size > _MAX_UPLOAD_BYTES:
            raise ValueError(f"Batch PDF too large: {file_size} bytes (limit {_MAX_UPLOAD_BYTES})")

        result = _parse_pdf_batch_with_vlm(
            Path(tmp.name),
            on_page_limit="fail",
            trace_context=trace_context,
        )
        if result.parse_status == "failed":
            raise RuntimeError(f"VLM OCR returned failed for {len(page_indices)} pages")

        texts: list[str] = []
        for idx in range(len(page_indices)):
            if result.pages and idx < len(result.pages):
                texts.append(str(result.pages[idx].get("text") or ""))
            else:
                texts.append(result.text if len(page_indices) == 1 else "")

        logger.info(
            "vlm_ocr_parser: OCR batch OK for %s: %d pages, %d chars",
            original_path.name,
            len(page_indices),
            sum(len(text) for text in texts),
        )
        structured = (result.metadata or {}).get("structured_content") if result.metadata else None
        return _OcrBatchOutput(texts=texts, structured_content=structured if isinstance(structured, dict) else None)
    finally:
        try:
            Path(tmp.name).unlink(missing_ok=True)
        except OSError:
            pass


def _remap_structured_content(
    structured_content: dict[str, Any] | None,
    page_indices: list[int],
) -> dict[str, Any]:
    if not isinstance(structured_content, dict):
        return {"pages": [], "tables": []}

    def remap(item: dict[str, Any]) -> dict[str, Any]:
        updated = dict(item)
        raw_page = item.get("page_idx")
        if isinstance(raw_page, bool) or not isinstance(raw_page, int):
            raise ValueError("structured_page_idx_invalid")
        local_page = int(raw_page)
        if not 0 <= local_page < len(page_indices):
            raise ValueError("structured_page_idx_out_of_range")
        updated["page_idx"] = int(page_indices[local_page])
        updated["page_idx_source"] = "batch_remap"
        return updated

    pages = []
    for page in structured_content.get("pages") or []:
        if not isinstance(page, dict):
            continue
        updated_page = remap(page)
        updated_page["items"] = [remap(item) for item in page.get("items") or [] if isinstance(item, dict)]
        pages.append(updated_page)
    tables = [remap(table) for table in structured_content.get("tables") or [] if isinstance(table, dict)]
    remapped = {"pages": pages, "tables": tables}
    for key in (
        "pagination_mode",
        "pagination_modes",
        "fallback_reason",
        "fallback_reasons",
        "pagination_trusted",
        "content_list_version",
    ):
        if key in structured_content:
            remapped[key] = structured_content.get(key)
    return remapped


def _merged_structured_quality(payloads: list[dict[str, Any]]) -> dict[str, Any]:
    reported_trust = [payload.get("pagination_trusted") for payload in payloads if "pagination_trusted" in payload]
    modes = sorted(
        {
            str(mode)
            for payload in payloads
            for mode in (
                payload.get("pagination_modes")
                if isinstance(payload.get("pagination_modes"), list)
                else [payload.get("pagination_mode")]
            )
            if mode
        }
    )
    reasons = sorted(
        {
            str(reason)
            for payload in payloads
            for reason in (
                payload.get("fallback_reasons")
                if isinstance(payload.get("fallback_reasons"), list)
                else [payload.get("fallback_reason")]
            )
            if reason
        }
    )
    quality: dict[str, Any] = {}
    if reported_trust:
        quality["pagination_trusted"] = all(value is True for value in reported_trust)
    if modes:
        quality["pagination_modes"] = modes
    if reasons:
        quality["fallback_reasons"] = reasons
    return quality


def _safe_remap_structured_content(
    structured_content: dict[str, Any] | None,
    page_indices: list[int],
) -> dict[str, Any]:
    try:
        return _remap_structured_content(structured_content, page_indices)
    except (TypeError, ValueError) as exc:
        logger.warning("vlm_ocr_parser: discarding malformed structured OCR sidecar: %s", exc)
        return {
            "pages": [],
            "tables": [],
            "pagination_trusted": False,
            "fallback_reasons": [str(exc) or "structured_page_idx_invalid"],
        }


def _merge_batch_structured_content(
    first: dict[str, Any] | None,
    second: dict[str, Any] | None,
    *,
    first_page_count: int,
    second_page_count: int,
) -> dict[str, Any] | None:
    if not isinstance(first, dict) and not isinstance(second, dict):
        return None
    first_page_count = max(0, int(first_page_count))
    second_page_count = max(0, int(second_page_count))
    first_remapped = _safe_remap_structured_content(first, list(range(first_page_count)))
    second_remapped = _safe_remap_structured_content(
        second,
        list(range(first_page_count, first_page_count + second_page_count)),
    )
    tables = [*first_remapped["tables"], *second_remapped["tables"]]
    return {
        "schema_version": "mineru_structured_content/v1",
        "content_list_version": "merged_batches",
        "pages": [*first_remapped["pages"], *second_remapped["pages"]],
        "tables": tables,
        "table_count": len(tables),
        **_merged_structured_quality([first_remapped, second_remapped]),
    }


def _retry_empty_ocr_pages_with_rotations(
    doc,
    page_indices: list[int],
    texts: list[str],
    original_path: Path,
    *,
    trace_context: dict | None = None,
) -> list[str]:
    """Retry pages that came back empty after batch OCR with rotated single-page PDFs."""
    if not texts:
        return texts
    resolved = list(texts)
    for offset, page_idx in enumerate(page_indices):
        if offset < len(resolved) and str(resolved[offset] or "").strip():
            continue
        retry_text = _retry_single_page_rotations(
            doc,
            page_idx,
            original_path,
            trace_context=trace_context,
        )
        if retry_text.strip():
            logger.info(
                "vlm_ocr_parser: rotated OCR retry recovered text for %s page %d (%d chars)",
                original_path.name,
                page_idx + 1,
                len(retry_text.strip()),
            )
            while len(resolved) <= offset:
                resolved.append("")
            resolved[offset] = retry_text
    return resolved


def _retry_single_page_rotations(
    doc,
    page_idx: int,
    original_path: Path,
    *,
    trace_context: dict | None = None,
) -> str:
    import fitz

    for rotation in (90, 270, 180):
        tmp = tempfile.NamedTemporaryFile(suffix=f"-rot{rotation}.pdf", delete=False)
        tmp_path = Path(tmp.name)
        tmp.close()
        new_doc = fitz.open()
        try:
            new_doc.insert_pdf(doc, from_page=page_idx, to_page=page_idx)
            page = new_doc[0]
            page.set_rotation((int(page.rotation or 0) + rotation) % 360)
            new_doc.save(str(tmp_path))
        except Exception:
            logger.warning(
                "vlm_ocr_parser: failed to prepare rotated retry for %s page %d rotation %d",
                original_path.name,
                page_idx + 1,
                rotation,
                exc_info=True,
            )
            continue
        finally:
            new_doc.close()

        try:
            result = _parse_pdf_batch_with_vlm(
                tmp_path,
                on_page_limit="fail",
                trace_context=trace_context,
            )
            if result.parse_status == "success" and str(result.text or "").strip():
                return str(result.text or "")
        except Exception:
            logger.warning(
                "vlm_ocr_parser: rotated OCR retry failed for %s page %d rotation %d",
                original_path.name,
                page_idx + 1,
                rotation,
                exc_info=True,
            )
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
    return ""


def _parse_pdf_batch_with_vlm(
    path: Path,
    *,
    on_page_limit: str = "fail",
    trace_context: dict | None = None,
) -> ParseResult:
    """Send a prepared PDF batch to the OCR adapter layout_parsing."""
    s = get_settings()
    try:
        import fitz
        doc = fitz.open(str(path))
    except Exception as exc:
        _warn("pdf_open_failed", path, str(exc))
        return _failed_result(total_pages=0)

    total_pages = len(doc)
    skipped_pages = 0
    tmp_path: Path | None = None

    try:
        if total_pages > s.vlm_ocr_max_pages:
            if on_page_limit == "fail":
                _warn("page_limit_exceeded", path, f"{total_pages} pages > limit {s.vlm_ocr_max_pages}")
                return _failed_result(total_pages=total_pages)
            pages_to_process = s.vlm_ocr_max_pages
            skipped_pages = total_pages - pages_to_process
            try:
                tmp_path = _write_truncated_pdf(doc, pages_to_process)
            except Exception as exc:
                _warn("truncate_write_failed", path, str(exc))
                return _failed_result(total_pages=total_pages)
        else:
            pages_to_process = total_pages

        upload_path = tmp_path if tmp_path is not None else path
        upload_size = upload_path.stat().st_size
        if upload_size > _MAX_UPLOAD_BYTES:
            _warn("pdf_too_large", path, f"upload file {upload_size} bytes > {_MAX_UPLOAD_BYTES}")
            return _failed_result(total_pages=total_pages)

        b64_data = base64.b64encode(upload_path.read_bytes()).decode("ascii")
        api_url = s.vlm_ocr_api_base.rstrip("/") + "/layout_parsing"
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if s.vlm_ocr_internal_token:
            headers["Authorization"] = f"Bearer {s.vlm_ocr_internal_token}"
        trace_header = _trace_context_header(trace_context)
        if trace_header:
            headers["X-Trace-Context"] = trace_header

        payload = {
            "model": s.vlm_ocr_model,
            "file": f"data:application/pdf;base64,{b64_data}",
        }

        started = time.monotonic()
        response = _post_layout_parsing_with_retries(
            api_url=api_url,
            payload=payload,
            headers=headers,
            timeout_seconds=s.vlm_ocr_timeout_seconds,
            retry_local_timeout=s.vlm_ocr_retry_local_timeout,
            path=path,
        )
        if response is None:
            return _failed_result(total_pages=total_pages)

        elapsed_ms = int((time.monotonic() - started) * 1000)
        if 400 <= response.status_code < 500:
            _warn("api_client_error", path, f"HTTP {response.status_code}: {response.text[:200]}")
            return _failed_result(total_pages=total_pages)
        if response.status_code >= 500:
            _warn("api_server_error", path, f"HTTP {response.status_code}: {response.text[:500]}")
            return _failed_result(total_pages=total_pages)

        try:
            data = response.json()
        except ValueError as exc:
            _warn("response_parse_error", path, str(exc))
            return _failed_result(total_pages=total_pages)

        return _build_batch_result(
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


def _post_layout_parsing_with_retries(
    *,
    api_url: str,
    payload: dict,
    headers: dict[str, str],
    timeout_seconds: int,
    retry_local_timeout: bool = True,
    path: Path,
) -> httpx.Response | None:
    attempts = len(_API_RETRY_DELAYS_SECONDS) + 1
    with httpx.Client(timeout=httpx.Timeout(timeout_seconds)) as client:
        for attempt in range(attempts):
            try:
                response = client.post(api_url, json=payload, headers=headers)
            except httpx.TimeoutException:
                if retry_local_timeout and attempt < attempts - 1:
                    _warn("api_timeout_retry", path, f"attempt {attempt + 1}/{attempts} timeout after {timeout_seconds}s")
                    time.sleep(_API_RETRY_DELAYS_SECONDS[attempt])
                    continue
                _warn("api_timeout", path, f"timeout after {timeout_seconds}s")
                return None
            except httpx.HTTPError as exc:
                if attempt < attempts - 1:
                    _warn("api_error_retry", path, f"attempt {attempt + 1}/{attempts}: {exc}")
                    time.sleep(_API_RETRY_DELAYS_SECONDS[attempt])
                    continue
                _warn("api_error", path, str(exc))
                return None

            if response.status_code in _API_RETRY_STATUS_CODES and _response_allows_retry(response) and attempt < attempts - 1:
                delay = _response_retry_delay(response, _API_RETRY_DELAYS_SECONDS[attempt])
                _warn(
                    "api_retryable_status",
                    path,
                    f"attempt {attempt + 1}/{attempts} HTTP {response.status_code}; retrying in {delay:g}s",
                )
                time.sleep(delay)
                continue
            return response
    return None


def _response_allows_retry(response: httpx.Response) -> bool:
    try:
        data = response.json()
    except Exception:
        return True
    if not isinstance(data, dict):
        return True
    error = data.get("error")
    if not isinstance(error, dict):
        return True
    if error.get("retryable") is False:
        return False
    return True


def _response_retry_delay(response: httpx.Response, default_delay: float) -> float:
    raw = ""
    try:
        raw = str((getattr(response, "headers", {}) or {}).get("Retry-After") or "").strip()
    except Exception:
        raw = ""
    if not raw:
        return default_delay
    try:
        delay = float(raw)
    except ValueError:
        return default_delay
    return max(0.0, min(delay, 30.0))


def _trace_context_header(trace_context: dict | None) -> str | None:
    if not trace_context:
        return None
    filtered: dict[str, object] = {}
    for raw_key, value in trace_context.items():
        if value in (None, "", []):
            continue
        key = str(raw_key)
        key_lower = key.lower()
        if any(part in key_lower for part in _TRACE_CONTEXT_SENSITIVE_KEY_PARTS):
            continue
        filtered[key] = value
    if not filtered:
        return None
    try:
        payload = json.dumps(filtered, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        logger.warning("vlm_ocr_parser: dropping non-serializable trace_context")
        return None
    if len(payload.encode("utf-8")) > _TRACE_CONTEXT_MAX_HEADER_BYTES:
        logger.warning(
            "vlm_ocr_parser: dropping oversized trace_context header (%d bytes)",
            len(payload.encode("utf-8")),
        )
        return None
    return payload


def _write_truncated_pdf(doc, num_pages: int) -> Path:
    import fitz

    new_doc = fitz.open()
    new_doc.insert_pdf(doc, from_page=0, to_page=num_pages - 1)
    tmp = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
    try:
        new_doc.save(tmp.name)
    finally:
        new_doc.close()
        tmp.close()
    return Path(tmp.name)


def _build_batch_result(
    *,
    data: dict,
    path: Path,
    total_pages: int,
    processed_pages: int,
    skipped_pages: int,
    elapsed_ms: int,
) -> ParseResult:
    md_results = data.get("md_results")
    if isinstance(md_results, list):
        md_results = "\n\n".join(str(item) for item in md_results)
    if not isinstance(md_results, str) or not md_results.strip():
        _warn("empty_response", path, "md_results is empty or missing")
        return _failed_result(total_pages=total_pages)

    data_info = data.get("data_info") or {}
    api_num_pages = data_info.get("num_pages")
    if api_num_pages is not None and api_num_pages != processed_pages:
        logger.warning(
            "VLM OCR page count mismatch for %s: API reports %s, local expects %d",
            path.name,
            api_num_pages,
            processed_pages,
        )

    layout_details = data.get("layout_details")
    layout_valid = (
        isinstance(layout_details, list)
        and len(layout_details) == processed_pages
        and all(isinstance(page, list) for page in layout_details)
    )

    if layout_valid:
        pages: list[dict] = []
        for idx, page_elements in enumerate(layout_details):
            elements = [
                item
                for item in page_elements
                if isinstance(item, dict) and isinstance(item.get("content"), str) and item["content"].strip()
            ]
            sorted_elements = sorted(elements, key=lambda item: item.get("index", 0))
            page_text = "\n\n".join(item["content"] for item in sorted_elements)
            pages.append({"page_no": idx + 1, "text": page_text, "source": "vlm_ocr"})
        full_text = "\n\n".join(page["text"] for page in pages if page["text"])
    elif processed_pages == 1:
        pages = [{"page_no": 1, "text": md_results, "source": "vlm_ocr"}]
        full_text = md_results
    else:
        detail = (
            f"layout_details is {'missing' if layout_details is None else 'malformed'}"
            if not isinstance(layout_details, list)
            else f"layout_details has {len(layout_details)} pages, expected {processed_pages}"
        )
        _warn("response_page_mismatch", path, detail)
        return _failed_result(total_pages=total_pages)

    logger.info(
        "VLM OCR batch success for %s: request_id=%s elapsed=%dms total=%d processed=%d skipped=%d tokens=%s",
        path.name,
        data.get("request_id", ""),
        elapsed_ms,
        total_pages,
        processed_pages,
        skipped_pages,
        (data.get("usage") or {}).get("total_tokens", "?"),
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
        metadata={
            "ocr_backend_data_info": data_info,
            "structured_content": data.get("structured_content") if isinstance(data.get("structured_content"), dict) else None,
        },
    )


def _failed_result(
    *,
    total_pages: int = 0,
    parse_failed_pages: int = 0,
    skipped_pages: int = 0,
    parse_sources: list[str] | None = None,
) -> ParseResult:
    return ParseResult(
        text="",
        pages=[],
        total_pages=total_pages,
        ocr_pages=0,
        parse_status="failed",
        parse_failed_pages=parse_failed_pages,
        skipped_pages=skipped_pages,
        parse_sources=parse_sources or ["vlm_ocr"],
    )


def _warn(error_type: str, path: Path, detail: str) -> None:
    logger.warning("VLM OCR %s for %s: %s", error_type, path.name, detail)
