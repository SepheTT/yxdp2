from __future__ import annotations

from pathlib import Path

from app.parsing.pdf_router import parse_pdf_routed
from app.core.storage import require_local_path
from app.graph.state import GraphState


def parse_pdf(state: GraphState) -> GraphState:
    if state.get("runtime_adapter") == "clinical_table_batch":
        return state

    strategy = state.get("runtime_options", {}).get("_parse_strategy", "legacy")
    files = state.get("files", [])
    file_texts: list[str] = []
    pages: list[dict] = []
    total_skipped = 0
    total_real_failed = 0
    total_pages_all = 0
    failed_file_names: list[str] = []
    skipped_table_file_names: list[str] = []
    page_offset = 0

    for file_index, file_item in enumerate(files, start=1):
        path = require_local_path(file_item)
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
        parsed = parse_pdf_routed(path, parse_strategy=strategy, vlm_page_limit_mode="truncate")
        if parsed.text:
            file_texts.append(parsed.text)
        elif len(files) > 1:
            # Track individual file failures in multi-file reviews
            failed_file_names.append(file_item.get("original_name") or path.name)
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

    if not file_text_joined.strip():
        state.setdefault("errors", []).append({
            "node": "parse_pdf",
            "message": "PDF 解析失败：未能从上传文件中提取任何文本内容",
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
