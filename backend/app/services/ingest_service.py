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
from urllib.parse import urlparse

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
    from app.services.kb_service import _generate_job_id, _sync_enqueue, IngestEnqueueError

    job_id = _generate_job_id(doc_id, "lib-ingest")
    # Keep index_status='pending' (not 'queued') — existing library UI only recognizes
    # pending/running as in-flight states. The worker will set 'running' when it starts.
    execute(
        conn,
        """UPDATE kb_documents SET active_job_id = %s,
           status_updated_at = NOW() WHERE doc_id = %s AND index_status = 'pending'""",
        (job_id, doc_id),
    )
    conn.commit()

    try:
        _sync_enqueue("index_kb_document", doc_id, _job_id=job_id, _queue_name="arq:kb_ingest")
        return "pending"
    except Exception as exc:
        logger.error("ARQ enqueue failed for doc %s, marking as failed: %s", doc_id, exc)
        execute(
            conn,
            """UPDATE kb_documents SET parse_status = 'failed', index_status = 'failed',
               active_job_id = NULL, last_parse_error_text = %s, status_updated_at = NOW()
               WHERE doc_id = %s""",
            ("任务队列不可用", doc_id),
        )
        conn.commit()
        raise IngestEnqueueError(doc_id, str(exc)) from exc


def _is_worker_alive() -> bool:
    """Check if an ARQ worker is actively consuming jobs.

    ARQ workers set a health-check key with a TTL. If the key exists,
    a worker registered recently and is presumably still running.
    """
    import redis as redis_lib

    try:
        settings = get_settings()
        parsed_url = urlparse(settings.redis_url)
        r = redis_lib.Redis(
            host=parsed_url.hostname or "127.0.0.1",
            port=parsed_url.port or 6379,
            socket_connect_timeout=1,
        )
        return r.exists("arq:queue:health-check") > 0
    except Exception:
        return False


# ─── Fast-path inline context ────────────────────────────────────────

# Max chars to extract for inline context (budget per file)
INLINE_CONTEXT_MAX_CHARS = 16000

# Per-page text threshold: pages with fewer non-whitespace chars are
# considered "image pages" and need OCR.
_PAGE_TEXT_THRESHOLD = 50


def _extract_pdf_adaptive(p: Path) -> str:
    """Per-page adaptive PDF text extraction.

    For each page:
      - Extract text with pymupdf.
      - If a page yields fewer than _PAGE_TEXT_THRESHOLD meaningful chars,
        mark it as an image/scanned page.
    Then batch-OCR only the image pages via VLM OCR (GLM-OCR) and merge
    the results back in page order.
    """
    import fitz  # pymupdf

    try:
        doc = fitz.open(str(p))
    except Exception:
        logger.warning("_extract_pdf_adaptive: cannot open %s", p.name, exc_info=True)
        return ""

    total_pages = len(doc)
    page_texts: list[str] = [""] * total_pages  # final text per page
    ocr_page_indices: list[int] = []  # 0-based indices needing OCR

    # Pass 1: pymupdf text extraction per page
    for i in range(total_pages):
        try:
            raw = doc[i].get_text() or ""
        except Exception:
            raw = ""
        stripped = raw.strip().replace("\n", "").replace(" ", "")
        if len(stripped) >= _PAGE_TEXT_THRESHOLD:
            page_texts[i] = raw.strip()
        else:
            ocr_page_indices.append(i)

    logger.info(
        "_extract_pdf_adaptive %s: %d pages, %d text, %d need OCR",
        p.name, total_pages, total_pages - len(ocr_page_indices), len(ocr_page_indices),
    )

    # Pass 2: VLM OCR for image pages (if any)
    if ocr_page_indices:
        try:
            from app.core.config import get_settings
            s = get_settings()
            if s.vlm_ocr_enabled and s.vlm_ocr_api_key:
                ocr_texts = _ocr_selected_pages(doc, ocr_page_indices, p)
                for idx, ocr_text in zip(ocr_page_indices, ocr_texts):
                    page_texts[idx] = ocr_text
            else:
                logger.info("VLM OCR not configured, skipping OCR for %d pages", len(ocr_page_indices))
        except Exception:
            logger.warning("_extract_pdf_adaptive: OCR failed for %s", p.name, exc_info=True)

    doc.close()
    return "\n\n".join(t for t in page_texts if t)


def _ocr_selected_pages(doc, page_indices: list[int], original_path: Path) -> list[str]:
    """Extract specific pages into a temp PDF, send to GLM-OCR, return per-page text."""
    import fitz
    import tempfile

    from app.core.config import get_settings
    s = get_settings()

    # Respect max pages limit
    max_pages = s.vlm_ocr_max_pages
    if len(page_indices) > max_pages:
        logger.info("OCR page count %d exceeds limit %d, truncating", len(page_indices), max_pages)
        page_indices = page_indices[:max_pages]

    # Build a temp PDF with only the selected pages
    new_doc = fitz.open()
    for idx in page_indices:
        new_doc.insert_pdf(doc, from_page=idx, to_page=idx)

    tmp = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
    try:
        new_doc.save(tmp.name)
        new_doc.close()
        tmp.close()

        from app.parsing.vlm_ocr import parse_pdf_with_vlm
        result = parse_pdf_with_vlm(Path(tmp.name), on_page_limit="truncate")

        if not result.pages:
            # No per-page data, split full text evenly
            full = result.text or ""
            return [full] if len(page_indices) == 1 else [full]

        # Map OCR result pages back (OCR page i → original page_indices[i])
        ocr_texts: list[str] = []
        for i in range(len(page_indices)):
            if i < len(result.pages):
                ocr_texts.append(result.pages[i].get("text", ""))
            else:
                ocr_texts.append("")

        logger.info(
            "VLM OCR completed for %s: %d pages, total %d chars",
            original_path.name, len(page_indices),
            sum(len(t) for t in ocr_texts),
        )
        return ocr_texts

    finally:
        try:
            Path(tmp.name).unlink(missing_ok=True)
        except OSError:
            pass


def extract_inline_context(
    file_ref: str | Path | Mapping[str, Any],
    *,
    max_chars: int = INLINE_CONTEXT_MAX_CHARS,
    pdf_mode: str = "legacy",
) -> str:
    """Extract text from a file for immediate inline context.

    Args:
        file_ref: Resolved local Path, file row, or legacy path string.
            In strict resolver mode, bare legacy path strings are rejected;
            callers should pass a Path or full file row instead.
        max_chars: Truncation limit.
        pdf_mode: PDF extraction strategy.
            "legacy" (default) — full adaptive extraction with VLM OCR fallback
                (used by Library uploads).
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
                text = "\n".join(pages)
            except Exception:
                text = ""
        else:
            # Library / default: full adaptive extraction (may be slow for scanned PDFs)
            text = _extract_pdf_adaptive(p)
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
