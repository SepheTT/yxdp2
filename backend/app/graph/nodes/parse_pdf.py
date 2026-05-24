from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.core.database import fetch_all, get_conn
from app.parsing.pdf_router import parse_pdf_routed
from app.core.storage import require_local_path
from app.graph.state import GraphState

logger = logging.getLogger(__name__)


def _file_name(file_item: dict[str, Any], path: Path | None = None) -> str:
    return str(file_item.get("original_name") or (path.name if path is not None else "") or "").strip()


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _allow_missing_source_cache_fallback(state: GraphState) -> bool:
    options = state.get("runtime_options", {}) or {}
    override = options.get("_allow_missing_source_cache_fallback")
    if override is not None:
        return _truthy(override)
    return bool(get_settings().allow_missing_source_cache_fallback)


def _cached_page_text(row: dict[str, Any]) -> str:
    raw_text = str(row.get("raw_text") or "")
    if raw_text.strip():
        return raw_text
    return str(row.get("ocr_text") or "")


def _load_cached_pages_for_file(
    file_item: dict[str, Any],
    *,
    file_index: int,
    page_offset: int,
) -> list[dict[str, Any]]:
    storage_file_id = str(file_item.get("file_id") or file_item.get("source_file_id") or "").strip()
    if not storage_file_id:
        return []
    try:
        with get_conn() as conn:
            rows = fetch_all(
                conn,
                """
                SELECT sf.source_file_id,
                       pp.page_number,
                       pp.raw_text,
                       pp.ocr_text,
                       pp.text_source
                FROM source_file sf
                JOIN pdf_page pp ON pp.source_file_id = sf.source_file_id
                WHERE sf.storage_file_id = %s
                ORDER BY pp.page_number
                """,
                (storage_file_id,),
            )
    except Exception:
        logger.warning("Failed to load cached parsed PDF pages for file_id=%s", storage_file_id, exc_info=True)
        return []

    pages: list[dict[str, Any]] = []
    for row in rows:
        try:
            page_no = int(row.get("page_number") or 0)
        except (TypeError, ValueError):
            continue
        text = _cached_page_text(row)
        if page_no <= 0 or not text.strip():
            continue
        text_source = str(row.get("text_source") or "pdf_page").strip()
        pages.append(
            {
                "file_id": storage_file_id,
                "file_order": file_item.get("file_order") or file_index,
                "page_no": page_no,
                "global_page_no": page_offset + page_no,
                "text": text,
                "source": f"cached_{text_source}",
                "file_name": file_item.get("original_name"),
            }
        )
    return pages


def _append_cached_pages(
    *,
    cached_pages: list[dict[str, Any]],
    file_texts: list[str],
    pages: list[dict[str, Any]],
) -> int:
    if not cached_pages:
        return 0
    file_texts.append("\n".join(str(page.get("text") or "") for page in cached_pages if page.get("text")).strip())
    pages.extend(cached_pages)
    return max(int(page.get("page_no") or 0) for page in cached_pages)


def parse_pdf(state: GraphState) -> GraphState:
    if state.get("runtime_adapter") == "clinical_table_batch":
        return state

    strategy = str(state.get("runtime_options", {}).get("_parse_strategy") or "force_vlm_ocr").strip().lower()
    files = state.get("files", [])
    file_texts: list[str] = []
    pages: list[dict] = []
    total_skipped = 0
    total_real_failed = 0
    total_pages_all = 0
    failed_file_names: list[str] = []
    missing_file_names: list[str] = []
    cached_fallback_file_names: list[str] = []
    skipped_table_file_names: list[str] = []
    page_offset = 0
    allow_missing_source_cache_fallback = _allow_missing_source_cache_fallback(state)

    for file_index, file_item in enumerate(files, start=1):
        path = require_local_path(file_item)
        has_storage_file_id = bool(str(file_item.get("file_id") or file_item.get("source_file_id") or "").strip())
        has_storage_metadata = bool(str(file_item.get("storage_key") or file_item.get("storage_status") or "").strip())
        if path.suffix.lower() == ".pdf" and not path.exists() and has_storage_file_id and has_storage_metadata:
            if allow_missing_source_cache_fallback:
                cached_pages = _load_cached_pages_for_file(
                    file_item,
                    file_index=file_index,
                    page_offset=page_offset,
                )
                cached_page_count = _append_cached_pages(
                    cached_pages=cached_pages,
                    file_texts=file_texts,
                    pages=pages,
                )
                if cached_page_count:
                    cached_fallback_file_names.append(_file_name(file_item, path))
                    total_pages_all += cached_page_count
                    page_offset += max(1, cached_page_count)
                    continue
            missing_file_names.append(_file_name(file_item, path))
            page_offset += 1
            continue
        if path.suffix.lower() in {".xlsx", ".xls", ".csv"}:
            skipped_table_file_names.append(file_item.get("original_name") or path.name)
            continue
        if path.suffix.lower() in {".txt", ".md"}:
            text = path.read_text(encoding="utf-8").strip()
            if text:
                file_texts.append(text)
                pages.append(
                    {
                        "file_id": file_item.get("file_id"),
                        "file_order": file_item.get("file_order") or file_index,
                        "page_no": 1,
                        "global_page_no": page_offset + 1,
                        "text": text,
                        "source": "text_file",
                        "file_name": file_item.get("original_name"),
                    }
                )
            page_offset += 1
            total_pages_all += 1
            continue
        runtime_options = state.get("runtime_options", {}) or {}
        parsed = parse_pdf_routed(
            path,
            parse_strategy=strategy,
            vlm_page_limit_mode="truncate",
            trace_context={
                "run_id": state.get("run_id"),
                "user_id": state.get("user_id"),
                "selected_skill_ids": runtime_options.get("selected_skill_ids"),
            },
        )
        if parsed.text:
            file_texts.append(parsed.text)
        elif strategy != "force_vlm_ocr":
            cached_pages = _load_cached_pages_for_file(
                file_item,
                file_index=file_index,
                page_offset=page_offset,
            )
            cached_page_count = _append_cached_pages(
                cached_pages=cached_pages,
                file_texts=file_texts,
                pages=pages,
            )
            if cached_page_count:
                cached_fallback_file_names.append(_file_name(file_item, path))
                total_pages_all += cached_page_count
                page_offset += max(1, cached_page_count)
                continue
            if len(files) > 1:
                # Track individual file failures in multi-file reviews
                failed_file_names.append(file_item.get("original_name") or path.name)
        elif len(files) > 1:
            # force_vlm_ocr must fail closed. Do not use historical pdf_page
            # cache here, because it may contain older text-layer output.
            failed_file_names.append(file_item.get("original_name") or path.name)
            total_real_failed += parsed.parse_failed_pages
            total_skipped += parsed.skipped_pages
            total_pages_all += parsed.total_pages
            page_offset += max(1, parsed.total_pages)
            continue
        for page in parsed.pages:
            page_no = int(page.get("page_no") or 0)
            if page_no <= 0:
                continue
            pages.append(
                {
                    "file_id": file_item.get("file_id"),
                    "file_order": file_item.get("file_order") or file_index,
                    "page_no": page_no,
                    "global_page_no": page_offset + page_no,
                    "text": page.get("text", ""),
                    "source": page.get("source", "text_layer"),
                    "file_name": file_item.get("original_name"),
                }
            )
        total_real_failed += parsed.parse_failed_pages
        total_skipped += parsed.skipped_pages
        total_pages_all += parsed.total_pages
        page_offset += max(1, parsed.total_pages)

    # manual_notes (existing behavior, tracked separately)
    all_texts = list(file_texts)
    context = state.get("patient_context", {})
    manual_notes = context.get("manual_notes") or ""
    if manual_notes.strip():
        all_texts.append(f"manual_notes: {manual_notes.strip()}")

    state["parsed_text"] = "\n".join(all_texts)
    state["parsed_pages"] = pages

    # Parse result alerts
    # Key constraint: finalize_run.py:16 — "errors non-empty → status=failed"
    # Fatal → errors (run fails); non-fatal → warnings (run succeeds)
    file_text_joined = "\n".join(file_texts)

    if missing_file_names:
        missing_reason = (
            "原始 PDF 文件缺失且没有可用解析缓存"
            if allow_missing_source_cache_fallback
            else "原始 PDF 文件缺失，已停止分析（不会使用历史解析缓存继续生产分析）"
        )
        state.setdefault("errors", []).append({
            "node": "parse_pdf",
            "message": f"PDF 解析失败：{missing_reason}：{', '.join(missing_file_names)}。请重新上传或先恢复 storage 源文件。",
        })
    elif not file_text_joined.strip():
        state.setdefault("errors", []).append({
            "node": "parse_pdf",
            "message": "PDF 解析失败：未能从上传文件中提取任何文本内容",
        })

    if cached_fallback_file_names:
        state.setdefault("warnings", []).append({
            "node": "parse_pdf",
            "message": f"原始 PDF 文件不可读，已使用已入库的页面解析缓存继续分析：{', '.join(cached_fallback_file_names)}",
            "severity": "low",
        })

    if failed_file_names:
        state.setdefault("warnings", []).append({
            "node": "parse_pdf",
            "message": f"以下文件解析失败，未纳入分析：{', '.join(failed_file_names)}",
        })

    if skipped_table_file_names:
        state.setdefault("warnings", []).append({
            "node": "parse_pdf",
            "message": f"以下表格文件不属于当前 PDF 病例流程，未纳入分析：{', '.join(skipped_table_file_names)}",
            "severity": "medium",
            "skipped_table_files": skipped_table_file_names,
        })

    if total_skipped > 0:
        state.setdefault("warnings", []).append({
            "node": "parse_pdf",
            "message": f"PDF 共 {total_pages_all} 页，仅解析前 {total_pages_all - total_skipped} 页（超出解析引擎页数上限），后续页面未被分析",
        })

    if total_real_failed > 0:
        state.setdefault("warnings", []).append({
            "node": "parse_pdf",
            "message": f"PDF 解析过程中 {total_real_failed} 页 OCR 失败，相关内容可能缺失",
        })

    return state
