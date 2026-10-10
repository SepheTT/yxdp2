"""OCR adapter parser.

The default public parser first reads every PDF page with PyMuPDF blocks mode
and only sends pages with weak text layers to the OCR adapter layout_parsing
endpoint.  Callers that need source accuracy over speed can set
``force_all_pages=True`` so every nonblank page is sent through the OCR adapter. Forced OCR
still fails closed for skipped pages or broad OCR failure, but tolerates a
single empty OCR page when the rest of the document parsed successfully.
"""
from __future__ import annotations

import base64
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import nullcontext
import threading
import json
import logging
import multiprocessing
import os
import tempfile
import time
import uuid
from datetime import datetime, timezone
from collections import Counter
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable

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
_LAYOUT_HTTP_ATTEMPT_LIMIT = 1 + len(_API_RETRY_DELAYS_SECONDS)
_OCR_CONCURRENCY_DEFAULT = 3
_OCR_CONCURRENCY_MAX = 4
_OCR_TOTAL_TIMEOUT_SECONDS = 1740
_STRUCTURED_REPAIR_CONTRACT = "single_page_table_repair/v1"
_OCR_REQUEST_BUDGET: Any = None


@dataclass
class _OcrBatchOutput:
    texts: list[str]
    structured_content: dict[str, Any] | None = None


class _TableCellProbe(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.cell_count = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in {"td", "th"}:
            self.cell_count += 1


def _table_item_has_cells(item: dict[str, Any]) -> bool:
    content = item.get("content") if isinstance(item.get("content"), dict) else {}
    html = str(content.get("html") or "")
    if html:
        parser = _TableCellProbe()
        try:
            parser.feed(html)
            parser.close()
        except (TypeError, ValueError):
            return False
        if parser.cell_count > 0:
            return True
    markdown = str(content.get("markdown") or content.get("text") or "")
    rows = [
        [part.strip() for part in line.strip().strip("|").split("|")]
        for line in markdown.splitlines()
        if line.strip().count("|") >= 2
    ]

    def is_separator(row: list[str]) -> bool:
        return bool(row) and all(
            len(value.replace(" ", "").strip(":")) >= 3
            and set(value.replace(" ", "").strip(":")) == {"-"}
            for value in row
        )

    return any(is_separator(row) for row in rows) and any(
        not is_separator(row) and len(row) >= 2 for row in rows
    )


def _table_item_content_signature(item: dict[str, Any]) -> str:
    content = item.get("content") if isinstance(item.get("content"), dict) else {}
    return json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _structured_degraded_table_candidate_pages(
    structured_content: dict[str, Any],
) -> set[int]:
    """Return non-table items that retain table-exclusive provider evidence."""
    candidates: set[int] = set()
    for page in structured_content.get("pages") or []:
        if not isinstance(page, dict):
            continue
        page_idx = page.get("page_idx")
        if isinstance(page_idx, bool) or not isinstance(page_idx, int) or page_idx < 0:
            continue
        for item in page.get("items") or []:
            if not isinstance(item, dict):
                continue
            item_type = str(item.get("type") or "").strip().lower()
            if item_type == "table":
                continue
            content = item.get("content") if isinstance(item.get("content"), dict) else {}
            if _table_item_has_cells(item) or str(content.get("table_type") or "").strip():
                candidates.add(page_idx)
    return candidates


def _native_table_candidate_local_pages(doc: Any, page_indices: list[int]) -> set[int]:
    """Map PyMuPDF native table evidence into one provider call's local pages."""
    candidates: set[int] = set()
    for local_page_idx, source_page_idx in enumerate(page_indices):
        try:
            page = doc[source_page_idx]
            finder = getattr(page, "find_tables", None)
            if callable(finder) and list(finder().tables):
                candidates.add(local_page_idx)
        except Exception:
            logger.warning(
                "vlm_ocr_parser: native table candidate probe failed for source page %d",
                source_page_idx + 1,
                exc_info=True,
            )
    return candidates


def _structured_table_contract(structured_content: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(structured_content, dict):
        return {
            "valid": False,
            "suspect_item_count": 1,
            "table_pages": [],
            "page_table_ids": set(),
            "top_level_table_ids": set(),
        }
    page_table_identity_list: list[tuple[int, str]] = []
    top_level_table_identity_list: list[tuple[int, str]] = []
    page_table_items: dict[tuple[int, str], dict[str, Any]] = {}
    top_level_table_items: dict[tuple[int, str], dict[str, Any]] = {}
    invalid_items = 0
    for page in structured_content.get("pages") or []:
        if not isinstance(page, dict):
            invalid_items += 1
            continue
        page_idx = page.get("page_idx")
        if isinstance(page_idx, bool) or not isinstance(page_idx, int) or page_idx < 0:
            invalid_items += 1
            continue
        for item in page.get("items") or []:
            if not isinstance(item, dict) or str(item.get("type") or "").strip().lower() != "table":
                continue
            item_page_idx = item.get("page_idx")
            item_id = str(item.get("item_id") or "")
            if (
                isinstance(item_page_idx, bool)
                or not isinstance(item_page_idx, int)
                or item_page_idx != page_idx
                or not item_id
            ):
                invalid_items += 1
                continue
            identity = (page_idx, item_id)
            page_table_identity_list.append(identity)
            page_table_items.setdefault(identity, item)

    for table in structured_content.get("tables") or []:
        if not isinstance(table, dict):
            invalid_items += 1
            continue
        page_idx = table.get("page_idx")
        item_id = str(table.get("item_id") or "")
        if isinstance(page_idx, bool) or not isinstance(page_idx, int) or page_idx < 0 or not item_id:
            invalid_items += 1
            continue
        identity = (page_idx, item_id)
        top_level_table_identity_list.append(identity)
        top_level_table_items.setdefault(identity, table)

    page_table_ids = set(page_table_identity_list)
    top_level_table_ids = set(top_level_table_identity_list)
    parity_delta = page_table_ids.symmetric_difference(top_level_table_ids)
    duplicate_identity_count = sum(
        count - 1
        for count in (
            *Counter(page_table_identity_list).values(),
            *Counter(top_level_table_identity_list).values(),
        )
        if count > 1
    )
    matrix_invalid_count = 0
    content_mismatch_count = 0
    for identity in page_table_ids & top_level_table_ids:
        page_item = page_table_items[identity]
        top_level_item = top_level_table_items[identity]
        if not _table_item_has_cells(page_item) or not _table_item_has_cells(top_level_item):
            matrix_invalid_count += 1
        elif _table_item_content_signature(page_item) != _table_item_content_signature(top_level_item):
            content_mismatch_count += 1

    raw_candidate_pages = structured_content.get("table_candidate_pages") or []
    candidate_pages = _structured_degraded_table_candidate_pages(structured_content)
    for raw_page_idx in raw_candidate_pages:
        if isinstance(raw_page_idx, bool) or not isinstance(raw_page_idx, int) or raw_page_idx < 0:
            invalid_items += 1
            continue
        candidate_pages.add(raw_page_idx)
    declared_table_pages = {page_idx for page_idx, _item_id in page_table_ids | top_level_table_ids}
    missing_candidate_pages = candidate_pages - declared_table_pages
    suspect_item_count = (
        invalid_items
        + matrix_invalid_count
        + content_mismatch_count
        + len(parity_delta)
        + duplicate_identity_count
        + len(missing_candidate_pages)
    )
    table_pages = sorted(declared_table_pages | candidate_pages)
    return {
        "valid": suspect_item_count == 0,
        "suspect_item_count": suspect_item_count,
        "table_pages": table_pages,
        "page_table_ids": page_table_ids,
        "top_level_table_ids": top_level_table_ids,
        "content_mismatch_count": content_mismatch_count,
        "missing_candidate_pages": sorted(missing_candidate_pages),
    }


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


def _batch_concurrency() -> int:
    return min(_OCR_CONCURRENCY_MAX, _positive_int_env("VLM_OCR_BATCH_CONCURRENCY", _OCR_CONCURRENCY_DEFAULT))


def _init_ocr_worker(settings: Any, temp_dir: str, request_budget: Any = None) -> None:
    # Spawn never inherits DB connections or PyMuPDF objects. Only the already
    # resolved parser settings are transferred; no child loads local config.
    global get_settings, _OCR_REQUEST_BUDGET
    _OCR_REQUEST_BUDGET = request_budget
    get_settings = lambda: settings
    tempfile.tempdir = temp_dir


def _ocr_page_batch(path: Path, indices: list[int], trace_context: dict | None) -> _OcrBatchOutput:
    import fitz

    with fitz.open(str(path)) as doc:
        output = _ocr_batch(doc, indices, path, trace_context=trace_context)
        if not isinstance(output, _OcrBatchOutput):
            output = _OcrBatchOutput(texts=output)
        output.texts = _retry_empty_ocr_pages_with_rotations(
            doc, indices, output.texts, path, trace_context=trace_context,
        )
        return output


def _batch_timing(indices: list[int], slot: int, inflight: int) -> dict[str, Any]:
    return {"event": "ocr_parser_batch", "batch_id": uuid.uuid4().hex,
            "pages": [index + 1 for index in indices], "page_count": len(indices),
            "slot": slot, "inflight_at_submit": inflight,
            "submitted_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "_started": time.monotonic()}


def _finish_batch_timing(receipt: dict[str, Any], status: str, inflight: int) -> None:
    started = receipt.pop("_started")
    receipt.update(status=status, inflight_at_complete=inflight,
                   completed_at=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                   total_seconds=round(time.monotonic() - started, 6))
    logger.info("ocr_timing %s", json.dumps(receipt, separators=(",", ":")))


def _iter_ocr_batches(doc: Any, batches: list[list[int]], path: Path, *,
                      trace_context: dict | None, check_cancelled: Callable[[], None] | None,
                      deadline: float):
    concurrency = min(_batch_concurrency(), len(batches))
    # Preserve the serial path for callers choosing concurrency=1. Canonical
    # ingest uses the cancellable process path even at 1.
    if concurrency == 1 and check_cancelled is None:
        for indices in batches:
            if time.monotonic() >= deadline:
                raise TimeoutError("ocr_parse_total_timeout")
            receipt = _batch_timing(indices, 0, 1)
            batch_trace = {**(trace_context or {}), "ocr_batch_id": receipt["batch_id"], "ocr_call_kind": "batch"}
            try:
                output = _ocr_batch(doc, indices, path, trace_context=batch_trace)
                if not isinstance(output, _OcrBatchOutput):
                    output = _OcrBatchOutput(texts=output)
                output.texts = _retry_empty_ocr_pages_with_rotations(
                    doc, indices, output.texts, path, trace_context=batch_trace,
                )
            except Exception:
                output = None
            _finish_batch_timing(receipt, "success" if output is not None else "error", 0)
            yield indices, output
        return

    # Bound submission as well as execution: at most C PDF batches and C result
    # payloads are retained. Core calls and threaded repairs share one request
    # budget across all children; size splits remain serial inside each slot.
    with tempfile.TemporaryDirectory(prefix="ocr-batches-") as temp_dir:
        context = multiprocessing.get_context("spawn")
        request_budget = context.BoundedSemaphore(_batch_concurrency())
        pool = context.Pool(
            concurrency, initializer=_init_ocr_worker,
            initargs=(get_settings(), temp_dir, request_budget),
        )
        pending = []
        remaining = iter(batches)
        try:
            while True:
                if check_cancelled is not None:
                    check_cancelled()
                if time.monotonic() >= deadline:
                    raise TimeoutError("ocr_parse_total_timeout")
                while len(pending) < concurrency:
                    indices = next(remaining, None)
                    if indices is None:
                        break
                    occupied = {receipt["slot"] for _, _, receipt in pending}
                    slot = next(value for value in range(concurrency) if value not in occupied)
                    receipt = _batch_timing(indices, slot, len(pending) + 1)
                    batch_trace = {**(trace_context or {}), "ocr_batch_id": receipt["batch_id"], "ocr_call_kind": "batch"}
                    pending.append((indices, pool.apply_async(_ocr_page_batch, (path, indices, batch_trace)), receipt))
                if not pending:
                    break
                ready = [(indices, result, receipt) for indices, result, receipt in pending if result.ready()]
                if not ready:
                    time.sleep(0.1)
                    continue
                for indices, result, receipt in ready:
                    pending.remove((indices, result, receipt))
                    try:
                        output = result.get()
                    except Exception:
                        logger.warning("vlm_ocr_parser: OCR batch failed (%d pages)", len(indices))
                        output = None
                    _finish_batch_timing(receipt, "success" if output is not None else "error", len(pending))
                    yield indices, output
        finally:
            # Also kills blocked HTTP/retry sleeps on timeout/cancellation. All
            # temporary files live in the parent-owned directory above.
            pool.terminate()
            pool.join()
            for _, _, receipt in pending:
                _finish_batch_timing(receipt, "aborted", 0)


def parse_pdf_with_vlm(
    path: Path,
    *,
    on_page_limit: str = "fail",
    trace_context: dict | None = None,
    force_all_pages: bool = False,
    progress_callback: Callable[[dict[str, int]], None] | None = None,
    check_cancelled: Callable[[], None] | None = None,
) -> ParseResult:
    """Parse a PDF with selective or forced OCR adapter calls."""
    import fitz

    try:
        doc = fitz.open(str(path))
    except Exception as exc:
        _warn("pdf_open_failed", path, str(exc))
        return _failed_result(total_pages=0)

    deadline = time.monotonic() + _OCR_TOTAL_TIMEOUT_SECONDS
    total_pages = len(doc)
    page_results: list[dict] = []
    ocr_needed: list[tuple[int, int]] = []
    confirmed_blank_pages: list[int] = []
    skipped_pages = 0

    try:
        for idx in range(total_pages):
            if check_cancelled is not None:
                check_cancelled()
            page = doc[idx]
            raw = _extract_page_text(page)
            if force_all_pages and _is_confirmed_blank_page(page, raw):
                confirmed_blank_pages.append(idx)
                page_results.append({"page_no": idx + 1, "text": "", "source": "confirmed_blank"})
                continue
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
        structured_pages: list[dict[str, Any]] = [
            {"page_idx": idx, "items": [], "page_idx_source": "physical_pdf_blank"}
            for idx in confirmed_blank_pages
        ]
        structured_quality_by_batch: dict[int, dict[str, Any]] = {}
        processed_pages = total_pages - len(ocr_needed)
        recognized_pages = processed_pages

        def report_progress() -> None:
            if progress_callback is not None:
                progress_callback({"total_pages": total_pages, "processed_pages": processed_pages,
                                   "recognized_pages": recognized_pages, "failed_pages": ocr_fail})

        report_progress()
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

                batches = _split_batches(pages_for_ocr)
                outputs = _iter_ocr_batches(
                    doc, batches, path, trace_context=trace_context,
                    check_cancelled=check_cancelled, deadline=deadline,
                )
                try:
                    for batch_indices, batch_output in outputs:
                        processed_pages += len(batch_indices)
                        if batch_output is None:
                            ocr_fail += len(batch_indices)
                            for idx in batch_indices:
                                page_results[idx]["source"] = "ocr_failed"
                            report_progress()
                            continue
                        if isinstance(batch_output, _OcrBatchOutput):
                            texts = batch_output.texts
                            remapped = _document_scoped_item_ids(_safe_remap_structured_content(
                                batch_output.structured_content,
                                batch_indices,
                            ))
                            structured_tables.extend(remapped.get("tables") or [])
                            structured_pages.extend(remapped.get("pages") or [])
                            structured_quality_by_batch[batch_indices[0]] = remapped
                        else:
                            texts = batch_output
                        for offset, idx in enumerate(batch_indices):
                            text = texts[offset] if offset < len(texts) else ""
                            if text.strip():
                                page_results[idx]["text"] = text
                                page_results[idx]["source"] = "vlm_ocr"
                                ocr_ok += 1
                                recognized_pages += 1
                            else:
                                page_results[idx]["source"] = "ocr_failed"
                                ocr_fail += 1
                        report_progress()
                finally:
                    outputs.close()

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
                **_merged_structured_quality([structured_quality_by_batch[i] for i in sorted(structured_quality_by_batch)]),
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


def _is_confirmed_blank_page(page: Any, raw_text: str) -> bool:
    """Only exempt source-empty, rendered-white physical pages from forced OCR."""
    if raw_text.strip():
        return False
    try:
        import fitz

        # Text extraction alone cannot distinguish a blank from a scanned page,
        # faint drawing, annotation or failed extraction. Keep those in OCR.
        if page.get_images() or page.get_drawings() or list(page.annots()):
            return False
        pixmap = page.get_pixmap(matrix=fitz.Matrix(1, 1), colorspace=fitz.csGRAY, alpha=False)
        samples = pixmap.samples
        return bool(samples) and min(samples) == 255
    except Exception:
        return False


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


def _structured_repair_event(
    *,
    page_numbers: list[int],
    suspect_item_count: int,
    success: bool,
    reason: str,
) -> dict[str, Any]:
    retry_page_count = len(page_numbers)
    return {
        "contract_version": _STRUCTURED_REPAIR_CONTRACT,
        "reason": reason,
        "page_numbers": list(page_numbers),
        "suspect_item_count": int(suspect_item_count),
        "retry_page_count": retry_page_count,
        "original_call_count": 1,
        "repair_http_attempt_limit": retry_page_count * _LAYOUT_HTTP_ATTEMPT_LIMIT,
        "rotation_page_count": 0,
        "rotation_logical_call_count": 0,
        "rotation_http_attempt_limit": 0,
        "success": bool(success),
    }


def _mark_structured_repair_failed(
    structured_content: dict[str, Any],
    *,
    page_numbers: list[int],
    suspect_item_count: int,
    reason: str = "single_page_table_repair_failed",
) -> dict[str, Any]:
    failed = dict(structured_content)
    # Table repair failure says nothing about the provider's page mapping.
    # Preserve its pagination verdict; the orchestrator validates and isolates
    # locally attributable table failures independently.
    events = [
        dict(event)
        for event in failed.get("structured_repair_events") or []
        if isinstance(event, dict)
    ]
    events.append(
        _structured_repair_event(
            page_numbers=page_numbers,
            suspect_item_count=suspect_item_count,
            success=False,
            reason=reason,
        )
    )
    failed["structured_repair_events"] = events
    return failed


def _rewrite_single_page_structured_content(
    structured_content: dict[str, Any],
    *,
    target_local_page_idx: int,
) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
    contract = _structured_table_contract(structured_content)
    pages = [page for page in structured_content.get("pages") or [] if isinstance(page, dict)]
    if (
        not contract["valid"]
        or contract["table_pages"] != [0]
        or len(pages) != 1
        or int(pages[0].get("page_idx") or 0) != 0
    ):
        return None

    page = dict(pages[0])
    rewritten_items: list[dict[str, Any]] = []
    identity_map: dict[str, str] = {}
    for item in page.get("items") or []:
        if not isinstance(item, dict):
            return None
        original_item_id = str(item.get("item_id") or "")
        if not original_item_id or original_item_id in identity_map:
            return None
        rewritten_item_id = f"single-page:{target_local_page_idx}:{original_item_id}"
        identity_map[original_item_id] = rewritten_item_id
        rewritten_items.append(
            {
                **item,
                "item_id": rewritten_item_id,
                "page_idx": target_local_page_idx,
                "page_idx_source": "single_page_table_repair",
            }
        )
    page["page_idx"] = target_local_page_idx
    page["page_idx_source"] = "single_page_table_repair"
    page["items"] = sorted(
        rewritten_items,
        key=lambda item: (int(item.get("order_index") or 0), str(item.get("item_id") or "")),
    )

    rewritten_tables: list[dict[str, Any]] = []
    for table in structured_content.get("tables") or []:
        if not isinstance(table, dict):
            return None
        original_item_id = str(table.get("item_id") or "")
        rewritten_item_id = identity_map.get(original_item_id)
        if not rewritten_item_id:
            return None
        rewritten_tables.append(
            {
                **table,
                "item_id": rewritten_item_id,
                "page_idx": target_local_page_idx,
                "page_idx_source": "single_page_table_repair",
            }
        )
    return page, sorted(
        rewritten_tables,
        key=lambda table: (int(table.get("order_index") or 0), str(table.get("item_id") or "")),
    )


def _replace_structured_repair_group(
    structured_content: dict[str, Any],
    *,
    texts: list[str],
    replacements: dict[int, tuple[str, dict[str, Any], list[dict[str, Any]]]],
    suspect_item_count: int,
) -> _OcrBatchOutput:
    repaired_pages = sorted(replacements)
    page_by_index = {
        int(page["page_idx"]): dict(page)
        for page in structured_content.get("pages") or []
        if isinstance(page, dict)
        and isinstance(page.get("page_idx"), int)
        and not isinstance(page.get("page_idx"), bool)
    }
    retained_tables = [
        dict(table)
        for table in structured_content.get("tables") or []
        if isinstance(table, dict) and int(table.get("page_idx") or 0) not in replacements
    ]
    repaired_texts = list(texts)
    replacement_tables: list[dict[str, Any]] = []
    for page_idx in repaired_pages:
        replacement_text, page, tables = replacements[page_idx]
        while len(repaired_texts) <= page_idx:
            repaired_texts.append("")
        repaired_texts[page_idx] = replacement_text
        page_by_index[page_idx] = page
        replacement_tables.extend(tables)

    repaired = dict(structured_content)
    repaired["pages"] = [page_by_index[index] for index in sorted(page_by_index)]
    repaired["tables"] = sorted(
        [*retained_tables, *replacement_tables],
        key=lambda table: (
            int(table.get("page_idx") or 0),
            int(table.get("order_index") or 0),
            str(table.get("item_id") or ""),
        ),
    )
    repaired["table_count"] = len(repaired["tables"])
    events = [
        dict(event)
        for event in repaired.get("structured_repair_events") or []
        if isinstance(event, dict)
    ]
    events.append(
        _structured_repair_event(
            page_numbers=repaired_pages,
            suspect_item_count=suspect_item_count,
            success=True,
            reason="empty_table_item_or_parity_mismatch",
        )
    )
    repaired["structured_repair_events"] = events
    return _OcrBatchOutput(texts=repaired_texts, structured_content=repaired)


def _write_ocr_batch_pdf(doc: Any, page_indices: list[int], path: Path) -> None:
    import fitz

    with fitz.open() as new_doc:
        for position, idx in enumerate(page_indices):
            # Keep shared-resource mappings until the final insertion.
            new_doc.insert_pdf(doc, from_page=idx, to_page=idx,
                               final=position == len(page_indices) - 1)
        new_doc.save(str(path))


def _ocr_prepared_batch(path: Path, page_count: int, *, trace_context: dict | None,
                        request_slot_reserved: bool = False) -> _OcrBatchOutput:
    result = _parse_pdf_batch_with_vlm(
        path, on_page_limit="fail", trace_context=trace_context,
        prepared_page_count=page_count, request_slot_reserved=request_slot_reserved,
    )
    if result.parse_status == "failed":
        raise RuntimeError(f"VLM OCR returned failed for {page_count} pages")
    texts = [str(result.pages[idx].get("text") or "")
             if result.pages and idx < len(result.pages)
             else result.text if page_count == 1 else ""
             for idx in range(page_count)]
    structured = (result.metadata or {}).get("structured_content")
    return _OcrBatchOutput(texts=texts,
                          structured_content=structured if isinstance(structured, dict) else None)


def _collect_structured_repairs(doc: Any, page_indices: list[int], repair_pages: list[int],
                                trace_context: dict | None) -> dict[int, Any]:
    """Prepare PDFs serially; only HTTP/response processing runs in threads.

    Reserve the shared process budget before dispatch, so threads never queue
    at the adapter semaphore. Keep at most C PDFs/futures in the local window.
    Canonical cancellation/deadline terminates the enclosing process pool.
    """
    concurrency = min(_batch_concurrency(), len(repair_pages))
    budget = _OCR_REQUEST_BUDGET or threading.BoundedSemaphore(concurrency)
    outputs: dict[int, Any] = {}

    def request(path: Path) -> _OcrBatchOutput:
        try:
            return _ocr_prepared_batch(path, 1, trace_context={
                **(trace_context or {}), "ocr_call_kind": "table_repair",
            }, request_slot_reserved=True)
        finally:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            finally:
                budget.release()

    with tempfile.TemporaryDirectory(prefix="ocr-table-repairs-") as directory:
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            pending = {}
            remaining = iter(repair_pages)
            exhausted = False
            while pending or not exhausted:
                while len(pending) < concurrency and not exhausted:
                    local_page_idx = next(remaining, None)
                    if local_page_idx is None:
                        exhausted = True
                        break
                    if not 0 <= local_page_idx < len(page_indices):
                        outputs[local_page_idx] = None
                        continue
                    budget.acquire()
                    path = Path(directory) / f"{local_page_idx}.pdf"
                    try:
                        _write_ocr_batch_pdf(doc, [page_indices[local_page_idx]], path)
                        pending[pool.submit(request, path)] = local_page_idx
                    except Exception as exc:
                        try:
                            path.unlink(missing_ok=True)
                        except OSError:
                            pass
                        finally:
                            budget.release()
                        outputs[local_page_idx] = exc
                if pending:
                    completed, _ = wait(pending, return_when=FIRST_COMPLETED)
                    for future in completed:
                        local_page_idx = pending.pop(future)
                        try:
                            outputs[local_page_idx] = future.result()
                        except Exception as exc:
                            outputs[local_page_idx] = exc
    return outputs


def _repair_provider_structured_output(
    *,
    doc: Any,
    page_indices: list[int],
    original_path: Path,
    texts: list[str],
    structured_content: dict[str, Any],
    trace_context: dict | None,
) -> _OcrBatchOutput:
    candidate_pages = sorted(
        _structured_degraded_table_candidate_pages(structured_content)
        | _native_table_candidate_local_pages(doc, page_indices)
    )
    annotated_structured_content = {
        **structured_content,
        "table_candidate_pages": candidate_pages,
    }
    contract = _structured_table_contract(annotated_structured_content)
    if contract["valid"]:
        return _OcrBatchOutput(texts=texts, structured_content=annotated_structured_content)
    repair_pages = list(contract["table_pages"])
    if not repair_pages or len(repair_pages) > len(page_indices):
        return _OcrBatchOutput(
            texts=texts,
            structured_content=_mark_structured_repair_failed(
                annotated_structured_content,
                page_numbers=repair_pages,
                suspect_item_count=int(contract["suspect_item_count"]),
            ),
        )

    singles = _collect_structured_repairs(doc, page_indices, repair_pages, trace_context)
    replacements: dict[int, tuple[str, dict[str, Any], list[dict[str, Any]]]] = {}
    for local_page_idx in repair_pages:
        if not 0 <= local_page_idx < len(page_indices):
            return _OcrBatchOutput(
                texts=texts,
                structured_content=_mark_structured_repair_failed(
                    annotated_structured_content,
                    page_numbers=repair_pages,
                    suspect_item_count=int(contract["suspect_item_count"]),
                ),
            )
        single = singles[local_page_idx]
        if isinstance(single, Exception):
            # The primary batch already supplied text and page identities.
            # Failure of an optional table repair must not erase that batch.
            return _OcrBatchOutput(
                texts=texts,
                structured_content=_mark_structured_repair_failed(
                    annotated_structured_content,
                    page_numbers=repair_pages,
                    suspect_item_count=int(contract["suspect_item_count"]),
                    reason="single_page_table_repair_request_failed",
                ),
            )
        single_structured = single.structured_content
        rewritten = (
            _rewrite_single_page_structured_content(
                single_structured,
                target_local_page_idx=local_page_idx,
            )
            if isinstance(single_structured, dict)
            else None
        )
        single_text = str(single.texts[0] if single.texts else "")
        if rewritten is None or not single_text.strip():
            return _OcrBatchOutput(
                texts=texts,
                structured_content=_mark_structured_repair_failed(
                    annotated_structured_content,
                    page_numbers=repair_pages,
                    suspect_item_count=int(contract["suspect_item_count"]),
                ),
            )
        replacements[local_page_idx] = (single_text, rewritten[0], rewritten[1])

    repaired = _replace_structured_repair_group(
        annotated_structured_content,
        texts=texts,
        replacements=replacements,
        suspect_item_count=int(contract["suspect_item_count"]),
    )
    if not _structured_table_contract(repaired.structured_content)["valid"]:
        return _OcrBatchOutput(
            texts=texts,
            structured_content=_mark_structured_repair_failed(
                annotated_structured_content,
                page_numbers=repair_pages,
                suspect_item_count=int(contract["suspect_item_count"]),
            ),
        )
    logger.info(
        "vlm_ocr_parser: repaired structured table pages for %s: provider_pages=%d retry_pages=%d",
        original_path.name,
        len(page_indices),
        len(repair_pages),
    )
    return repaired


def _ocr_batch(
    doc,
    page_indices: list[int],
    original_path: Path,
    *,
    trace_context: dict | None = None,
    allow_structured_repair: bool = True,
) -> _OcrBatchOutput:
    tmp = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
    tmp.close()
    try:
        _write_ocr_batch_pdf(doc, page_indices, Path(tmp.name))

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
                trace_context={**(trace_context or {}), "ocr_call_kind": "size_split"},
                allow_structured_repair=allow_structured_repair,
            )
            second = _ocr_batch(
                doc,
                page_indices[midpoint:],
                original_path,
                trace_context={**(trace_context or {}), "ocr_call_kind": "size_split"},
                allow_structured_repair=allow_structured_repair,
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

        output = _ocr_prepared_batch(Path(tmp.name), len(page_indices), trace_context=trace_context)
        texts, structured = output.texts, output.structured_content
        logger.info(
            "vlm_ocr_parser: OCR batch OK for %s: %d pages, %d chars",
            original_path.name, len(page_indices), sum(len(text) for text in texts),
        )
        if isinstance(structured, dict) and allow_structured_repair:
            return _repair_provider_structured_output(
                doc=doc,
                page_indices=page_indices,
                original_path=original_path,
                texts=texts,
                structured_content=structured,
                trace_context=trace_context,
            )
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
    candidate_pages: list[int] = []
    for raw_page in structured_content.get("table_candidate_pages") or []:
        if isinstance(raw_page, bool) or not isinstance(raw_page, int):
            raise ValueError("structured_table_candidate_page_idx_invalid")
        if not 0 <= raw_page < len(page_indices):
            raise ValueError("structured_table_candidate_page_idx_out_of_range")
        candidate_pages.append(int(page_indices[raw_page]))
    if candidate_pages:
        remapped["table_candidate_pages"] = sorted(set(candidate_pages))
    repair_events: list[dict[str, Any]] = []
    for event in structured_content.get("structured_repair_events") or []:
        if not isinstance(event, dict):
            continue
        updated_event = dict(event)
        remapped_pages: list[int] = []
        for raw_page in event.get("page_numbers") or []:
            if isinstance(raw_page, bool) or not isinstance(raw_page, int):
                raise ValueError("structured_repair_page_idx_invalid")
            if not 0 <= raw_page < len(page_indices):
                raise ValueError("structured_repair_page_idx_out_of_range")
            remapped_pages.append(int(page_indices[raw_page]))
        updated_event["page_numbers"] = remapped_pages
        repair_events.append(updated_event)
    if repair_events:
        remapped["structured_repair_events"] = repair_events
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
    repair_events = [
        dict(event)
        for payload in payloads
        for event in payload.get("structured_repair_events") or []
        if isinstance(event, dict)
    ]
    if repair_events:
        quality["structured_repair_events"] = repair_events
    candidate_pages = sorted(
        {
            int(page_idx)
            for payload in payloads
            for page_idx in payload.get("table_candidate_pages") or []
            if isinstance(page_idx, int) and not isinstance(page_idx, bool) and page_idx >= 0
        }
    )
    if candidate_pages:
        quality["table_candidate_pages"] = candidate_pages
    return quality


def _document_scoped_item_ids(remapped: dict[str, Any]) -> dict[str, Any]:
    """Prefix item ids with their document page so ids are unique document-wide.

    OCR backends number items per submitted PDF, so every batch (and every
    size-split half) restarts at the same ids. Page items and top-level tables
    share the item's page, so their pairing is preserved.
    """
    def scoped(item: dict[str, Any]) -> dict[str, Any]:
        item_id = str(item.get("item_id") or "")
        page_idx = item.get("page_idx")
        if not item_id or isinstance(page_idx, bool) or not isinstance(page_idx, int):
            return item
        return {**item, "item_id": f"p{page_idx + 1}:{item_id}"}

    return {
        **remapped,
        "pages": [
            {**page, "items": [scoped(item) for item in page.get("items") or []]}
            for page in remapped.get("pages") or []
        ],
        "tables": [scoped(table) for table in remapped.get("tables") or []],
    }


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
    preserve_raw_response: bool = False,
    prepared_page_count: int | None = None,
    request_slot_reserved: bool = False,
) -> ParseResult:
    """Send a prepared PDF batch to the OCR adapter layout_parsing."""
    s = get_settings()
    doc = None
    if prepared_page_count is None:
        try:
            import fitz
            doc = fitz.open(str(path))
        except Exception as exc:
            _warn("pdf_open_failed", path, str(exc))
            return _failed_result(total_pages=0)
        total_pages = len(doc)
    else:
        total_pages = prepared_page_count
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
        budget = _OCR_REQUEST_BUDGET if not request_slot_reserved else None
        with budget if budget is not None else nullcontext():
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

        result = _build_batch_result(
            data=data,
            path=path,
            total_pages=total_pages,
            processed_pages=pages_to_process,
            skipped_pages=skipped_pages,
            elapsed_ms=elapsed_ms,
        )
        if preserve_raw_response:
            import hashlib
            result.metadata = dict(result.metadata or {})
            result.metadata.update(raw_response=data,
                raw_response_transport_sha256=hashlib.sha256(response.content).hexdigest())
        return result
    finally:
        if doc is not None:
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
