"""Library ingest pipeline — enqueue async parse+index for uploaded files.

Triggered after library upload creates a placeholder kb_document (PR3).
Enqueues ARQ job to run the full parse→chunk→index→trigraph pipeline.
Falls back to synchronous indexing if ARQ is unavailable.

Also provides fast-path inline context extraction for immediate Chat use.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Mapping

from app.core.config import get_settings
from app.core.database import execute

logger = logging.getLogger(__name__)

# Minimum chunk count required for trigraph building
TRIGRAPH_MIN_CHUNKS = 3

# doc_types eligible for trigraph building
TRIGRAPH_ELIGIBLE_DOC_TYPES = {"guideline", "paper", "consensus"}

# User-initiated KB uploads should build trigraphs by default, even when the
# uploaded file is still tagged as a generic "other" document.
TRIGRAPH_ACTIVE_UPLOAD_CHANNELS = frozenset({"library_upload", "kb_upload", "kb_submission"})


def enqueue_library_ingest(
    conn,
    *,
    doc_id: str,
) -> str:
    """Enqueue async ingest for a placeholder kb_document.

    Commit-then-enqueue: updates status, commits, then enqueues to arq:kb_ingest.
    No sync fallback — if ARQ fails, marks doc as failed.

    Returns index_status: 'pending' (kept as-is for existing UI compatibility).
    Raises IngestEnqueueError if enqueue fails.
    """
    from app.services import document_ingest_contract as contract
    from app.services.kb_service import IngestEnqueueError, enqueue_canonical_ingest

    try:
        result = enqueue_canonical_ingest(
            conn,
            doc_id=doc_id,
            operation_kind=contract.OPERATION_ENSURE,
            created_by="library_upload",
            job_action="lib-ingest",
        )
    except IngestEnqueueError:
        # The request row already carries failed(queue_unavailable); the document
        # keeps its own state so the UI can offer a retry.
        execute(
            conn,
            """UPDATE kb_documents SET parse_status = 'failed', index_status = 'failed',
               availability_state = 'failed',
               active_job_id = NULL, last_parse_error_text = %s, status_updated_at = NOW()
               WHERE doc_id = %s""",
            ("任务队列不可用", doc_id),
        )
        conn.commit()
        raise
    if result.get("status") == "deferred":
        return "ingest_deferred"
    return "pending"


def _is_worker_alive() -> bool:
    """Use the same queue health and Redis URL as KB enqueue routing."""
    from app.services.kb_service import KB_INGEST_QUEUE_NAME, _has_live_arq_worker, default_queue_name

    return _has_live_arq_worker(KB_INGEST_QUEUE_NAME) or _has_live_arq_worker(default_queue_name)


# ─── Fast-path inline context ────────────────────────────────────────

# Max chars to extract for inline context (budget per file)
INLINE_CONTEXT_MAX_CHARS = 16000

def extract_inline_context(
    file_ref: str | Path | Mapping[str, Any],
    *,
    max_chars: int = INLINE_CONTEXT_MAX_CHARS,
    pdf_mode: str = "legacy",
    delivery: dict[str, Any] | None = None,
) -> str:
    """Extract text from a file for immediate inline context.

    Args:
        file_ref: Resolved local Path, file row, or legacy path string.
            In strict resolver mode, bare legacy path strings are rejected;
            callers should pass a Path or full file row instead.
        max_chars: Truncation limit.
        pdf_mode: PDF extraction strategy.
            "legacy" (default) — full-page VLM OCR extraction
                (force_all_pages=True; used by Library uploads).
            "text_layer_only" — pymupdf text layer only, no OCR, sub-second
                (used by Chat uploads; KB worker handles OCR asynchronously).
    """
    from app.core.storage import resolve_file_reference_path

    p = file_ref if isinstance(file_ref, Path) else resolve_file_reference_path(file_ref)
    if not p.exists():
        return ""
    suffix = p.suffix.lower()
    text = ""
    if suffix == ".pdf":
        if pdf_mode == "text_layer_only":
            # Chat PDF fast-path: pymupdf text layer only, never OCR
            try:
                import fitz
                doc = fitz.open(str(p))
                pages = [page.get_text() for page in doc]
                doc.close()
                # Page markers let a reader cite the physical PDF page; a PDF with
                # no text layer stays empty so it is still reported unreadable.
                if any(page.strip() for page in pages):
                    text = "\n".join(f"【第{number}页】\n{page}" for number, page in enumerate(pages, 1))
            except Exception:
                text = ""
        else:
            from app.parsing.vlm_ocr_parser import parse_pdf_with_vlm

            trace_context = None
            if isinstance(file_ref, Mapping):
                trace_context = {
                    "file_id": file_ref.get("file_id") or file_ref.get("source_file_id"),
                    "user_id": file_ref.get("owner_user_id"),
                }
            parsed = parse_pdf_with_vlm(
                p,
                on_page_limit="truncate",
                trace_context=trace_context,
                force_all_pages=True,
            )
            text = parsed.text
            if not text.strip():
                text = "[PDF 内容提取失败]"
    elif suffix == ".xlsx":
        try:
            import openpyxl
            wb = openpyxl.load_workbook(str(p), read_only=True, data_only=True)
            parts: list[str] = []
            for ws in wb.worksheets:
                parts.append(f"# {ws.title}")
                for row in ws.iter_rows(values_only=True):
                    cells = [str(c) if c is not None else "" for c in row]
                    if any(cells):
                        parts.append("\t".join(cells))
            wb.close()
            text = "\n".join(parts)
        except Exception:
            text = ""
    elif suffix == ".xls":
        try:
            import xlrd
            wb = xlrd.open_workbook(str(p))
            parts_xls: list[str] = []
            for sheet in wb.sheets():
                parts_xls.append(f"# {sheet.name}")
                for rx in range(sheet.nrows):
                    cells = [str(sheet.cell_value(rx, cx)) for cx in range(sheet.ncols)]
                    if any(cells):
                        parts_xls.append("\t".join(cells))
            text = "\n".join(parts_xls)
        except Exception:
            text = ""
    elif suffix == ".docx":
        try:
            import docx
            doc = docx.Document(str(p))
            text = "\n".join(para.text for para in doc.paragraphs if para.text.strip())
        except Exception:
            text = ""
    elif suffix in {".csv", ".tsv"}:
        import csv as csv_mod
        try:
            raw = p.read_text(encoding="utf-8", errors="replace")
            delimiter = "\t" if suffix == ".tsv" else ","
            reader = csv_mod.reader(raw.splitlines(), delimiter=delimiter)
            text = "\n".join("\t".join(row) for row in reader if any(row))
        except Exception:
            text = ""
    else:
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            text = ""
    if delivery is not None:
        delivery.update(original_chars=len(text), delivered_chars=min(len(text), max_chars),
            truncated=len(text) > max_chars)
    if len(text) > max_chars:
        text = text[:max_chars] + "\n...[内容已截断]"
    return text


def store_inline_context(conn, *, file_id: str, inline_context: str) -> None:
    """Persist inline_context to the files table for fast Chat retrieval."""
    execute(
        conn,
        "UPDATE files SET inline_context = %s WHERE file_id = %s",
        (inline_context, file_id),
    )


# ─── Trigraph eligibility ────────────────────────────────────────────


def should_build_trigraph(
    *,
    doc_type: str,
    chunk_count: int,
    is_skill_bound: bool = False,
    source_channel: str | None = None,
) -> bool:
    """Determine whether a document qualifies for tri-graph building.

    Conditions (all must be true):
    1. doc_type is in TRIGRAPH_ELIGIBLE_DOC_TYPES, OR file is bound to a skill,
       OR file came from a user-initiated KB upload channel
       (when FEATURE_LINEARRAG_GENERAL is enabled, any doc_type is eligible)
    2. chunk_count >= TRIGRAPH_MIN_CHUNKS
    """
    if get_settings().feature_linearrag_general_enabled:
        # General mode: any doc_type qualifies (as long as chunk count is sufficient)
        type_eligible = True
    else:
        type_eligible = (doc_type or "").lower() in TRIGRAPH_ELIGIBLE_DOC_TYPES
    active_upload = (source_channel or "").lower() in TRIGRAPH_ACTIVE_UPLOAD_CHANNELS
    if not (type_eligible or is_skill_bound or active_upload):
        return False
    if chunk_count < TRIGRAPH_MIN_CHUNKS:
        return False
    return True
