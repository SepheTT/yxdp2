from __future__ import annotations

import bisect
import hashlib
import json
import logging
import re
import uuid
from pathlib import Path
from typing import Any, Optional

try:
    from arq.constants import default_queue_name, health_check_key_suffix
except Exception:  # pragma: no cover - optional worker dependency in local/unit test envs
    default_queue_name = "arq:queue"
    health_check_key_suffix = ":health-check"

from app.core.database import execute, fetch_all, fetch_one, loads_json, utc_now_iso
from app.core.storage import require_local_path, resolve_file_reference_path

logger = logging.getLogger(__name__)
from app.parsing.chunker import chunk_pages, chunk_text
from app.parsing.non_pdf_parser import parse_non_pdf_document
from app.parsing.pdf_router import parse_pdf_routed
from app.parsing.types import ParseResult
from app.retrieval.pg_qdrant_stack import index_kb_chunks
from app.retrieval.pg_fts import count_retrieval_chunks


from app.core.parse_status_util import decompose_parse_status as _decompose_parse_status


class IngestEnqueueError(Exception):
    """Raised when ARQ enqueue fails for KB ingest."""
    def __init__(self, doc_id: str, reason: str):
        self.doc_id = doc_id
        self.reason = reason
        super().__init__(f"Enqueue failed for doc {doc_id}: {reason}")


KB_INGEST_QUEUE_NAME = "arq:kb_ingest"


def _parse_kb_source_document(
    conn,
    path: Path,
    *,
    parse_strategy: str | None = None,
) -> ParseResult:
    if path.suffix.lower() != ".pdf":
        return parse_non_pdf_document(path)
    if not parse_strategy:
        from app.services.system_settings_service import get_kb_default_pdf_parse_strategy
        parse_strategy = get_kb_default_pdf_parse_strategy(conn)
    return parse_pdf_routed(path, parse_strategy=parse_strategy)


def _generate_job_id(doc_id: str, action: str) -> str:
    """Generate a unique job ID for ARQ enqueue + DB active_job_id tracking."""
    return f"kb:{action}:{doc_id}:{uuid.uuid4().hex[:8]}"


def _run_async_blocking(async_factory, *, timeout_seconds: float):
    """Run an async callable from sync code, even if this thread already has a loop.

    The timeout is enforced *inside* the coroutine via asyncio.wait_for so a timeout
    cancels the Redis operation instead of leaving a background thread running.
    """
    import asyncio

    async def _timed():
        return await asyncio.wait_for(async_factory(), timeout=timeout_seconds)

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(_timed())

    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(asyncio.run, _timed()).result()


def _has_live_arq_worker(queue_name: str) -> bool:
    """Return True when Redis reports a fresh ARQ health key for queue_name."""
    import redis as redis_lib
    from app.core.config import get_settings

    client = None
    try:
        client = redis_lib.Redis.from_url(
            get_settings().redis_url,
            socket_connect_timeout=1,
            socket_timeout=1,
        )
        health_key = queue_name + health_check_key_suffix
        return bool(client.exists(health_key))
    except Exception:
        return False
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass


def _resolve_enqueue_queue_name(preferred_queue_name: str) -> str:
    """Choose the safest queue for KB ingest during the worker migration.

    Prefer the dedicated KB queue when a kb-worker is healthy. Otherwise fall
    back to ARQ's default queue so installs still running only WorkerSettings
    continue to process KB jobs instead of leaving them stuck forever.
    """
    if preferred_queue_name != KB_INGEST_QUEUE_NAME:
        return preferred_queue_name
    if _has_live_arq_worker(KB_INGEST_QUEUE_NAME):
        return KB_INGEST_QUEUE_NAME
    if _has_live_arq_worker(default_queue_name):
        logger.info("KB ingest worker not healthy; falling back to %s", default_queue_name)
        return default_queue_name
    return default_queue_name


def _sync_enqueue(func_name: str, *args, _job_id: str, _queue_name: str) -> None:
    """Synchronous wrapper for ARQ enqueue_job (handles sync/async boundary)."""
    from arq import create_pool
    from arq.connections import RedisSettings
    from app.core.config import get_settings

    settings = get_settings()
    # Use from_dsn to preserve password, TLS, and database number from REDIS_URL
    redis_settings = RedisSettings.from_dsn(settings.redis_url)
    effective_queue_name = _resolve_enqueue_queue_name(_queue_name)

    async def _do():
        pool = await create_pool(redis_settings)
        try:
            await pool.enqueue_job(
                func_name,
                *args,
                _job_id=_job_id,
                _queue_name=effective_queue_name,
            )
        finally:
            close_coro = getattr(pool, "aclose", None)
            if close_coro is not None:
                await close_coro()
            else:
                await pool.close()

    _run_async_blocking(_do, timeout_seconds=5)


def _is_arq_job_alive(job_id: str) -> bool:
    """Best-effort check if an ARQ job is still queued or running in Redis.

    Returns True if the job appears alive, False if missing/done/unknown.
    On Redis errors, returns False (let repair proceed).
    """
    try:
        from arq import create_pool
        from arq.connections import RedisSettings
        from arq.jobs import Job
        from app.core.config import get_settings

        redis_settings = RedisSettings.from_dsn(get_settings().redis_url)

        async def _check():
            pool = await create_pool(redis_settings)
            try:
                for queue_name in (KB_INGEST_QUEUE_NAME, default_queue_name):
                    job = Job(job_id, pool, _queue_name=queue_name)
                    status = await job.status()
                    if status.value in ("queued", "deferred", "in_progress"):
                        return True
                return False
            finally:
                close_coro = getattr(pool, "aclose", None)
                if close_coro is not None:
                    await close_coro()
                else:
                    await pool.close()

        return bool(_run_async_blocking(_check, timeout_seconds=3))
    except Exception:
        return False  # Redis error → treat as dead, let repair proceed


def mark_document_ingest_deferred(conn, doc_id: str) -> dict:
    """Paused mode: keep the file/document, create no request (§8.1).

    The four fields below are the frozen deferred contract (D8): a deferred
    document is not queued, is not running, holds no request claim, and is
    excluded from every automatic repair query — only an explicit resume may
    move it.
    """
    execute(
        conn,
        """UPDATE kb_documents
              SET index_status = 'ingest_deferred',
                  availability_state = 'deferred',
                  last_ingest_stage = 'ingest_deferred',
                  parse_status = 'pending',
                  active_job_id = NULL,
                  status_updated_at = NOW()
            WHERE doc_id = %s""",
        (doc_id,),
    )
    conn.commit()
    return {"doc_id": doc_id, "status": "deferred", "index_status": "ingest_deferred"}


def enqueue_canonical_ingest(
    conn,
    *,
    doc_id: str,
    operation_kind: str = "ensure",
    created_by: str = "system",
    target_parse_run_id: str | None = None,
    structure_repair_id: str | None = None,
    job_action: str = "ingest",
    text_supplement_ack: dict | None = None,
    expected_active_pair: dict | None = None,
    reparse_intent: str = "kb_reparse",
) -> dict:
    """Persist an ingest request, then deliver `doc_id + request_id` to the queue.

    Order matters (D9 step 1): the request row is committed before the enqueue,
    so a replayed or recovered delivery always resolves to the same request
    instead of creating a second parse version.
    """
    from app.services import document_ingest_contract as contract
    from app.services import document_ingest_request_service as ingest_requests

    mode = contract.unified_ingest_mode()
    if operation_kind == contract.OPERATION_STRUCTURE_REPAIR and mode != contract.MODE_ACTIVE:
        raise ValueError("structure_repair_activation_disabled")
    if mode == contract.MODE_PAUSED:
        return mark_document_ingest_deferred(conn, doc_id)

    queue_function = (
        "reindex_kb_document"
        if operation_kind == contract.OPERATION_PROJECTION_REPAIR
        else "index_kb_document"
    )
    request = ingest_requests.create_ingest_request(
        conn,
        doc_id=doc_id,
        operation_kind=operation_kind,
        created_by=created_by,
        target_parse_run_id=target_parse_run_id,
        structure_repair_id=structure_repair_id,
        **(
            {
                "text_supplement_ack": text_supplement_ack,
                "expected_active_pair": expected_active_pair,
                "reparse_intent": reparse_intent,
            }
            if text_supplement_ack is not None
            else {}
        ),
    )
    request_id = str(request["request_id"])
    job_id = _generate_job_id(doc_id, job_action)
    ingest_requests.attach_queue_job(conn, request_id=request_id, queue_job_id=job_id)
    execute(
        conn,
        "UPDATE kb_documents SET active_job_id = %s, status_updated_at = NOW() WHERE doc_id = %s",
        (job_id, doc_id),
    )
    conn.commit()

    try:
        _sync_enqueue(
            queue_function,
            doc_id,
            request_id,
            _job_id=job_id,
            _queue_name=KB_INGEST_QUEUE_NAME,
        )
    except Exception as exc:
        ingest_requests.fail_request_enqueue(conn, request_id=request_id, reason=str(exc))
        execute(
            conn,
            "UPDATE kb_documents SET active_job_id = NULL, status_updated_at = NOW() WHERE doc_id = %s",
            (doc_id,),
        )
        conn.commit()
        logger.error("Canonical ingest enqueue failed for doc %s: %s", doc_id, exc)
        raise IngestEnqueueError(doc_id, str(exc)) from exc
    return {
        "doc_id": doc_id,
        "request_id": request_id,
        "operation_kind": operation_kind,
        "status": "queued",
        "job_id": job_id,
    }


def _check_doc_ingest_lock(conn, doc_id: str) -> bool:
    """Return True if doc has an active ingest job (locked).

    A document is locked only when it is actively being processed (running)
    or has a pending job in the queue (pending + active_job_id set).
    A document stuck in pending with no active_job_id is NOT locked —
    its job was likely lost and it should be allowed to reprocess.
    """
    row = fetch_one(conn,
        "SELECT parse_status, index_status, active_job_id FROM kb_documents WHERE doc_id = %s FOR UPDATE",
        (doc_id,))
    if not row:
        return True
    # Running = actively being processed
    if row["parse_status"] == "running" or row["index_status"] == "running":
        return True
    # Pending with active_job_id = job is in the queue, don't re-enqueue
    if row["parse_status"] == "pending" and row.get("active_job_id"):
        return True
    if row["index_status"] in ("queued",) and row.get("active_job_id"):
        return True
    return False


def _fts_query(query: str) -> str:
    normalized = (query or "").strip().lower()
    if not normalized:
        return ""

    latin = re.findall(r"[a-z0-9]+", normalized)
    cjk = re.findall(r"[\u4e00-\u9fff]", normalized)

    terms: list[str] = []
    terms.extend([f"{token}*" for token in latin if token])
    terms.extend(cjk)
    if not terms:
        return ""
    return " OR ".join(terms[:20])


def _replace_kb_chunk_rows(
    conn,
    *,
    doc_id: str,
    doc_title: str,
    doc_version: str,
    chunks: list[dict],
    visibility_scope: str = "user",
    owner_user_id: Optional[str] = None,
    file_id: Optional[str] = None,
    folder_id: Optional[str] = None,
    skip_remote_index: bool = False,
    retrieval_tier: Optional[str] = None,
    lifecycle_identity: Optional[str] = None,
    lifecycle_hash: Optional[str] = None,
) -> None:
    # D7/D14: this is the *legacy, unversioned* writer. It owns only the
    # `parse_run_id IS NULL` rows of a document. A canonical document is written
    # by canonical_ingest_service under an exact (doc_id, parse_run_id, token),
    # so letting this doc-level delete run there would erase the active version.
    canonical = fetch_one(
        conn,
        "SELECT active_parse_run_id, latest_parse_run_id FROM kb_documents WHERE doc_id = %s",
        (doc_id,),
    ) or {}
    if canonical.get("active_parse_run_id") or canonical.get("latest_parse_run_id"):
        raise ValueError(f"canonical_document_requires_versioned_projection:{doc_id}")
    execute(conn, "DELETE FROM kb_chunks WHERE doc_id = %s AND parse_run_id IS NULL", (doc_id,))

    now = utc_now_iso()
    external_payload: list[dict] = []
    for idx, chunk in enumerate(chunks):
        chunk_id = str(chunk.get("chunk_id") or f"{doc_id}::kb::{idx}")
        text = str(chunk.get("text", ""))
        execute(
            conn,
            """
            INSERT INTO kb_chunks(
              kb_chunk_id, doc_id, chunk_order, page_no, paragraph_id, chunk_text, created_at,
              retrieval_tier, lifecycle_identity, lifecycle_hash, evidence_text, evidence_text_hash
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                chunk_id,
                doc_id,
                idx,
                chunk.get("page_no"),
                chunk.get("paragraph_id"),
                text,
                now,
                retrieval_tier,
                lifecycle_identity,
                lifecycle_hash,
                text,
                "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest(),
            ),
        )

        external_payload.append(
            {
                "chunk_id": chunk_id,
                "source_scope": "kb",
                "run_id": None,
                "doc_id": doc_id,
                "doc_title": doc_title,
                "doc_version": doc_version,
                "page_no": chunk.get("page_no"),
                "paragraph_id": chunk.get("paragraph_id"),
                "text": text,
                "visibility_scope": visibility_scope,
                "owner_user_id": owner_user_id,
                "file_id": file_id,
                "folder_id": folder_id,
                "lifecycle_status": "active",
                "is_searchable": True,
                "retrieval_tier": retrieval_tier,
                "lifecycle_identity": lifecycle_identity,
                "lifecycle_hash": lifecycle_hash,
                "evidence_text": text,
                "evidence_text_hash": "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest(),
            }
        )

    if external_payload and not skip_remote_index:
        index_kb_chunks(external_payload)


class TableProjectionError(Exception):
    """Raised when a document has usable table structure that could not be projected.

    Silently degrading to body-only chunks here would recreate the exact defect this
    projection exists to fix — the table would vanish with no signal — so the caller
    must fail the job instead.
    """


def _build_body_chunks(doc_id: str, parsed: ParseResult) -> list[dict]:
    prefix = f"{doc_id}::kb"

    # Try semantic chunking first — better boundary detection
    try:
        from app.retrieval.semantic_chunker import semantic_chunk_pages
        sem_chunks = semantic_chunk_pages(parsed.pages, chunk_prefix=prefix)
        if sem_chunks and len(sem_chunks) >= 3:
            return sem_chunks
    except Exception:
        pass

    # Fallback to paragraph-based chunking (now with short-paragraph merging)
    chunks = chunk_pages(parsed.pages, chunk_size=700, overlap=100, chunk_prefix=prefix)
    if chunks:
        return chunks
    return chunk_text(parsed.text, chunk_size=700, overlap=100)


def _build_table_chunks(
    doc_id: str,
    parsed: ParseResult,
    *,
    file_sha256: str,
    parse_strategy: str | None,
    source_title: str,
    file_id: str,
) -> list[dict]:
    """Project MinerU table structure into header-bound row chunks.

    The OCR adapter flattens tables into plain text for `pages[].text` (its
    `_html_to_text` turns `<tr>` into a newline and `<td>` into a space), and keeps
    the real HTML only in `metadata["structured_content"]`. Body chunking therefore
    never sees a table — the structure is gone before chunking starts.

    Rather than re-deriving cells here, this reuses the same IR projection Document
    Source already runs in production: header paths are deduped by `cell_id`, which
    only the normalizer assigns, so parsing the HTML directly would collapse every
    multi-level header down to its first level.

    Returns [] when the document legitimately has no table structure. Raises
    TableProjectionError when structure exists but could not be projected.
    """
    metadata = getattr(parsed, "metadata", None) or {}
    structured = metadata.get("structured_content")
    if not isinstance(structured, dict):
        return []
    if structured.get("schema_version") != "mineru_structured_content/v1":
        return []
    if not structured.get("tables"):
        return []

    try:
        from app.services.document_distillation_ir_service import build_document_ir
        from app.services.document_source_retrieval_service import build_document_source_chunks

        manifest = {
            "source_file_sha256": file_sha256,
            "parse_strategy": parse_strategy,
            "source_title": source_title,
        }
        document_ir = build_document_ir(manifest=manifest, source_packet={}, parsed=parsed)
        # Only the table projection is wanted. Leaving blocks in would make
        # build_document_source_chunks run _sentence_windows over the whole body
        # just to have every one of those chunks discarded below.
        table_only_ir = {**document_ir, "blocks": []}
        projected = build_document_source_chunks(
            table_only_ir,
            run_id=doc_id,
            document_id=doc_id,
            file_id=file_id,
        )
    except Exception as exc:  # noqa: BLE001 - surfaced as a typed failure below
        raise TableProjectionError(f"table projection failed for {doc_id}: {exc}") from exc

    # Sort keys come from the IR, never from the projection order: the projected list
    # is ordered by hashed table_id, so a page-2 table can precede a page-1 one.
    table_order = {
        str(table.get("table_id") or ""): table.get("order_index")
        for table in document_ir.get("tables") or []
    }
    row_order = {
        str(row.get("row_id") or ""): row.get("row_index")
        for row in document_ir.get("table_rows") or []
    }

    chunks: list[dict] = []
    for chunk in projected:
        paragraph_id = str(chunk.get("paragraph_id") or "")
        if not paragraph_id.startswith("table:"):
            continue
        parts = paragraph_id.split(":")
        table_id = parts[1] if len(parts) > 1 else ""
        row_id = parts[3] if len(parts) > 3 else ""
        chunks.append(
            {
                "chunk_id": chunk.get("chunk_id"),
                # Placement uses the row's own page, not the table's: a table spanning
                # pages carries its first page as `table.page_no`, which would strand
                # every later row on the wrong page.
                "page_no": chunk.get("page_no"),
                "paragraph_id": paragraph_id,
                "text": chunk.get("text"),
                "_table_order": _sort_key(table_order.get(table_id)),
                "_row_index": _sort_key(row_order.get(row_id)),
            }
        )
    if not chunks:
        raise TableProjectionError(
            f"{doc_id} has {len(structured.get('tables') or [])} structured tables but produced no row chunks"
        )
    return chunks


def _sort_key(value: Any) -> int:
    """Normalize a possibly-missing ordinal so sorting never compares None to int."""
    return int(value) if isinstance(value, int) and not isinstance(value, bool) else -1


def _merge_body_and_table_chunks(body: list[dict], tables: list[dict]) -> list[dict]:
    """Interleave table rows into the body by page, preserving body order.

    Body order is never rewritten — body `page_no` comes from the semantic chunker's
    start-character mapping, so a chunk spanning pages is attributed to where it
    begins. Table `page_no` is the real page index. The two are different measures,
    so placement is an approximation by design; exact in-page position cannot be
    recovered from already-flattened body text.
    """
    if not tables:
        return list(body)
    if not body:
        return sorted(tables, key=_table_sort_tuple)

    groups: dict[Any, list[dict]] = {}
    for chunk in tables:
        groups.setdefault(chunk.get("page_no"), []).append(chunk)
    for page_chunks in groups.values():
        page_chunks.sort(key=_table_sort_tuple)

    # Index the body by page once: last_body_index[p] is where page p's last body
    # chunk sits. Scanning the body per table page instead would be quadratic, and
    # picking the *positionally* last smaller page rather than the *numerically*
    # nearest one misplaces the row whenever body pages are not monotonic
    # (e.g. b1, b2, b1 — a page-3 table belongs after b2, not after the trailing b1).
    last_body_index: dict[int, int] = {}
    for index, chunk in enumerate(body):
        page = chunk.get("page_no")
        if isinstance(page, int) and not isinstance(page, bool):
            last_body_index[page] = index
    known_pages = sorted(last_body_index)

    # anchor[i] = table rows to emit *after* body[i]; `head` goes before body[0].
    anchor: dict[int, list[dict]] = {}
    head: list[dict] = []
    tail: list[dict] = []

    for page_no, page_chunks in sorted(groups.items(), key=lambda kv: (kv[0] is None, kv[0])):
        if page_no is None:
            tail.extend(page_chunks)
            continue
        if page_no in last_body_index:
            anchor.setdefault(last_body_index[page_no], []).extend(page_chunks)
            continue
        position = bisect.bisect_left(known_pages, page_no) - 1
        if position >= 0:
            anchor.setdefault(last_body_index[known_pages[position]], []).extend(page_chunks)
        else:
            # Table precedes the first body page (or the body has no usable pages).
            head.extend(page_chunks)

    merged: list[dict] = list(head)
    for idx, chunk in enumerate(body):
        merged.append(chunk)
        merged.extend(anchor.get(idx, []))
    merged.extend(tail)
    return merged


def _table_sort_tuple(chunk: dict) -> tuple:
    return (
        _sort_key(chunk.get("_table_order")),
        _sort_key(chunk.get("_row_index")),
        str(chunk.get("paragraph_id") or ""),
    )


def _build_document_chunks(
    doc_id: str,
    parsed: ParseResult,
    *,
    file_sha256: str = "",
    parse_strategy: str | None = None,
    source_title: str = "",
    file_id: str = "",
) -> list[dict]:
    body = _build_body_chunks(doc_id, parsed)
    tables = _build_table_chunks(
        doc_id,
        parsed,
        file_sha256=file_sha256,
        parse_strategy=parse_strategy,
        source_title=source_title,
        file_id=file_id,
    )
    merged = _merge_body_and_table_chunks(body, tables)
    # Sort keys are merge-time only; they must not reach the row writer or the
    # external index payload.
    for chunk in merged:
        chunk.pop("_table_order", None)
        chunk.pop("_row_index", None)
    return merged


def _index_document_chunks(
    conn,
    *,
    doc_id: str,
    stored_path: str | None = None,
    file_row: Optional[dict[str, Any]] = None,
    parsed: Optional[ParseResult] = None,
) -> int:
    doc_row = fetch_one(
        conn,
        """SELECT doc_title, COALESCE(version_label, 'uploaded') AS doc_version,
                  visibility_scope, owner_user_id, source_file_id, source_channel,
                  doc_type, parse_strategy
           FROM kb_documents WHERE doc_id = %s""",
        (doc_id,),
    )
    doc_title = str((doc_row or {}).get("doc_title") or "unknown")
    doc_version = str((doc_row or {}).get("doc_version") or "uploaded")

    # Resolve ownership for retrieval_chunks metadata
    vis_scope = str((doc_row or {}).get("visibility_scope") or "user")
    owner_uid = (doc_row or {}).get("owner_user_id")
    source_fid = (doc_row or {}).get("source_file_id")
    # Resolve file storage metadata if available.
    # The fetch is keyed on what is *missing*, not on whether a file_row was passed:
    # callers hand in rows selected for other purposes (often without file_sha256),
    # and the table projection needs that column. Trusting a non-empty file_row here
    # is what left the sync path without a SHA.
    resolved_file_row = dict(file_row or {})
    # Keyed on missing *values*, not missing keys: a caller that selected the row for
    # another purpose may well carry `file_sha256` as None, and a key-presence check
    # (or setdefault) would silently accept that and leave the projection without a
    # sha. folder_id is excluded because None is a legitimate value for it.
    _has_path = resolved_file_row.get("storage_key") or resolved_file_row.get("stored_path")
    if source_fid and not (_has_path and resolved_file_row.get("file_sha256")):
        fetched_file_row = fetch_one(
            conn,
            """SELECT folder_id, storage_backend, storage_key, stored_path, file_sha256
                 FROM files WHERE file_id = %s""",
            (source_fid,),
        )
        for key, value in (fetched_file_row or {}).items():
            if not resolved_file_row.get(key):
                resolved_file_row[key] = value
    folder_id = resolved_file_row.get("folder_id")

    if resolved_file_row and (resolved_file_row.get("storage_key") or resolved_file_row.get("stored_path")):
        resolved_path = require_local_path(resolved_file_row)
    elif stored_path:
        resolved_path = resolve_file_reference_path(stored_path)
    else:
        raise ValueError(f"doc_id {doc_id} has no resolvable source file")

    result = parsed or _parse_kb_source_document(
        conn,
        resolved_path,
        parse_strategy=(doc_row or {}).get("parse_strategy"),
    )
    chunks = _build_document_chunks(
        doc_id,
        result,
        file_sha256=str(resolved_file_row.get("file_sha256") or ""),
        parse_strategy=(doc_row or {}).get("parse_strategy"),
        source_title=doc_title,
        file_id=str(source_fid or ""),
    )
    if not chunks:
        # Keep the retrieval chain stable even when parsing is unavailable.
        chunks = [
            {
                "chunk_id": f"{doc_id}::kb::fallback",
                "page_no": 1,
                "paragraph_id": "p1_1_1",
                "text": "[document-content-unavailable]",
            }
        ]

    _replace_kb_chunk_rows(
        conn,
        doc_id=doc_id,
        doc_title=doc_title,
        doc_version=doc_version,
        chunks=chunks,
        visibility_scope=vis_scope,
        owner_user_id=owner_uid,
        file_id=source_fid,
        folder_id=folder_id,
    )

    # PR7: Build Tri-Graph via unified orchestrator
    from app.services.trigraph_orchestrator import maybe_build_trigraph
    doc_type = str((doc_row or {}).get("doc_type") or "unknown")
    bound_row = fetch_one(
        conn,
        "SELECT 1 AS ok FROM skill_kb_bindings WHERE doc_id = %s"
        " AND (binding_role IS NULL OR binding_role = 'reference') LIMIT 1",
        (doc_id,),
    )
    maybe_build_trigraph(
        conn,
        doc_id=doc_id,
        doc_type=doc_type,
        chunk_count=len(chunks),
        is_skill_bound=bool(bound_row),
        source_channel=(doc_row or {}).get("source_channel"),
    )

    index_status = "success"
    # Decompose compound parse_status, if any, into normalized
    # parse_status + parse_sources_json.
    normalized_status, parse_sources = _decompose_parse_status(result.parse_status)
    execute(
        conn,
        """
        UPDATE kb_documents
        SET parse_status = %s,
            parse_sources_json = %s,
            total_pages = %s,
            ocr_pages = %s,
            parse_failed_pages = %s,
            index_status = %s,
            is_searchable = TRUE
        WHERE doc_id = %s
        """,
        (
            normalized_status,
            json.dumps(parse_sources),
            result.total_pages,
            result.ocr_pages,
            0,
            index_status,
            doc_id,
        ),
    )

    # Clear fast-path inline_context now that formal index is ready.
    # inline_context is a temporary fallback for the upload→ingest window only.
    if source_fid:
        execute(
            conn,
            "UPDATE files SET inline_context = NULL WHERE file_id = %s",
            (source_fid,),
        )

    return len(chunks)


def create_kb_document(
    conn,
    *,
    file_id: str,
    doc_title: str,
    doc_type: str,
    version_label: Optional[str],
    effective_date: Optional[str],
) -> str:
    file_row = fetch_one(
        conn,
        """SELECT file_id, original_name, storage_backend, storage_key, stored_path,
                  visibility_scope, owner_user_id, source_channel
           FROM files WHERE file_id = %s""",
        (file_id,),
    )
    if not file_row:
        raise ValueError("file_id not found")

    resolved_path = require_local_path(file_row)
    parse_strategy = None
    if resolved_path.suffix.lower() == ".pdf":
        from app.services.system_settings_service import get_kb_default_pdf_parse_strategy
        parse_strategy = get_kb_default_pdf_parse_strategy(conn)
    parsed = _parse_kb_source_document(conn, resolved_path, parse_strategy=parse_strategy)

    doc_id = str(uuid.uuid4())
    execute(
        conn,
        """
        INSERT INTO kb_documents(
          doc_id, doc_title, doc_type, version_label, effective_date,
          source_file_id, upload_status, parse_status, index_status,
          total_pages, ocr_pages, parse_failed_pages, quality_score, created_at,
          visibility_scope, owner_user_id, source_channel, is_searchable,
          parse_strategy
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            doc_id,
            doc_title,
            doc_type,
            version_label,
            effective_date,
            file_id,
            "uploaded",
            parsed.parse_status,
            "pending",
            parsed.total_pages,
            parsed.ocr_pages,
            0,
            0.9,
            utc_now_iso(),
            file_row.get("visibility_scope") or "user",
            file_row.get("owner_user_id"),
            file_row.get("source_channel") or "legacy",
            False,
            parse_strategy,
        ),
    )
    _index_document_chunks(conn, doc_id=doc_id, file_row=file_row, parsed=parsed)
    return doc_id


def create_kb_document_async(
    conn,
    *,
    file_id: str,
    doc_title: str,
    doc_type: str,
    version_label: Optional[str],
    effective_date: Optional[str],
    kb_tier: Optional[str] = None,
    department_id: Optional[str] = None,
) -> tuple[str, str]:
    """Create a KB document record and enqueue parse+index to ARQ.

    Returns (doc_id, index_status). No sync fallback — if ARQ is unavailable,
    marks the document as failed and raises IngestEnqueueError.
    """
    file_row = fetch_one(
        conn,
        """SELECT file_id, original_name, storage_backend, storage_key, stored_path,
                  visibility_scope, owner_user_id, source_channel
           FROM files WHERE file_id = %s""",
        (file_id,),
    )
    if not file_row:
        raise ValueError("file_id not found")

    # Determine parse_strategy for PDF files
    parse_strategy = None
    storage_ref = str(
        file_row.get("storage_key")
        or file_row.get("stored_path")
        or file_row.get("original_name")
        or ""
    )
    if storage_ref.lower().endswith(".pdf"):
        from app.services.system_settings_service import (
            get_kb_default_pdf_parse_strategy,
            resolve_library_pdf_default_strategy,
        )
        parse_strategy = resolve_library_pdf_default_strategy(
            file_row.get("source_channel")
        ) or get_kb_default_pdf_parse_strategy(conn)

    doc_id = str(uuid.uuid4())
    job_id = _generate_job_id(doc_id, "parse")

    # Phase 1: service-layer kb_tier fallback from visibility_scope
    _vis = file_row.get("visibility_scope") or "user"
    _effective_kb_tier = kb_tier
    if _effective_kb_tier is None:
        _effective_kb_tier = "system" if _vis in ("system", "shared") else "personal"

    execute(
        conn,
        """
        INSERT INTO kb_documents(
          doc_id, doc_title, doc_type, version_label, effective_date,
          source_file_id, upload_status, parse_status, index_status,
          total_pages, ocr_pages, parse_failed_pages, quality_score, created_at,
          visibility_scope, owner_user_id, source_channel, is_searchable,
          parse_strategy, active_job_id, status_updated_at,
          kb_tier, department_id
        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW(),%s,%s)
        """,
        (
            doc_id, doc_title, doc_type, version_label, effective_date,
            file_id, "uploaded", "pending", "queued",
            0, 0, 0, 0.0, utc_now_iso(),
            _vis,
            file_row.get("owner_user_id"),
            file_row.get("source_channel") or "legacy",
            False,
            parse_strategy, job_id,
            _effective_kb_tier, department_id,
        ),
    )
    conn.commit()  # Must commit before enqueue so worker can see the row

    # Enqueue to kb-worker queue (no sync fallback)
    try:
        result = enqueue_canonical_ingest(
            conn,
            doc_id=doc_id,
            operation_kind="ensure",
            created_by="kb_upload",
            job_action="parse",
        )
        return doc_id, ("ingest_deferred" if result.get("status") == "deferred" else "queued")
    except IngestEnqueueError as exc:
        logger.error("ARQ enqueue failed for new doc %s: %s", doc_id, exc)
        # Mark as failed (document row is preserved for manual retry)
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


KB_REPAIR_LOCK_ID = 20260320  # Fixed advisory lock ID for repair
KB_REPAIR_MAX_DOCUMENTS = 20
KB_REPAIR_CANDIDATE_BATCH_SIZE = 200


def ensure_kb_chunk_index(conn, *, force: bool = False) -> int:
    """Lightweight startup repair: discover problematic docs and enqueue fixes.

    Does NOT parse or do remote index refresh — only discovers and enqueues.
    Uses pg_try_advisory_lock for global mutex (only one process runs repair).

    Trigger contract: backend startup is the only automatic caller.  A
    kb-worker-only restart intentionally does not run repair; operators can use
    POST /api/v1/kb/repair when the backend remains long-running.
    """
    # Try to acquire global repair lock
    lock_row = fetch_one(conn, "SELECT pg_try_advisory_lock(%s) AS acquired", (KB_REPAIR_LOCK_ID,))
    if not (lock_row and lock_row.get("acquired")):
        logger.info("KB repair: another process holds the lock, skipping")
        return 0

    try:
        repaired = _do_repair(conn, force=force)
        # Resuming deferred documents is the only sanctioned exit from paused
        # mode, and it runs under the same advisory lock so it cannot race the
        # ordinary repair pass.
        resumed = resume_deferred_ingest(conn)
        if resumed.get("resumed"):
            logger.info("KB repair: resumed %d deferred document(s)", resumed["resumed"])
        return repaired
    finally:
        fetch_one(conn, "SELECT pg_advisory_unlock(%s)", (KB_REPAIR_LOCK_ID,))


def _has_repairable_local_source(conn, doc_id: str) -> bool:
    """Return whether a document can safely run the full parse+index job.

    Seed documents and virtual assets can be searchable without a local source
    file.  Treating their pending parse marker as an interrupted upload causes
    startup repair to enqueue a job that can never succeed.  The worker also
    requires the source file to exist, so validate that invariant before
    mutating document state or creating an ARQ job.
    """
    row = fetch_one(
        conn,
        """
        SELECT f.storage_backend, f.storage_key, f.stored_path
        FROM kb_documents d
        JOIN files f ON f.file_id = d.source_file_id
        WHERE d.doc_id = %s
          AND f.lifecycle_status = 'active'
          AND f.storage_backend = 'local'
        """,
        (doc_id,),
    )
    if not row:
        logger.info("KB repair: skipping doc %s without an active local source", doc_id)
        return False
    try:
        source_path = require_local_path(row)
    except Exception as exc:
        logger.info("KB repair: skipping doc %s with unresolvable source: %s", doc_id, exc)
        return False
    if not source_path.is_file():
        logger.info("KB repair: skipping doc %s because source file is missing", doc_id)
        return False
    return True


def _fetch_no_chunk_repair_candidates(
    conn,
    limit: int,
    *,
    after_created_at: str | None = None,
    after_doc_id: str = "",
) -> list[dict]:
    return fetch_all(conn, """
        SELECT d.doc_id, d.created_at AS candidate_created_at FROM kb_documents d
        JOIN files f ON f.file_id = d.source_file_id
        LEFT JOIN LATERAL (
            SELECT COUNT(1) AS cnt FROM kb_chunks kc
             WHERE kc.doc_id = d.doc_id
               AND ((d.active_parse_run_id IS NOT NULL AND kc.parse_run_id = d.active_parse_run_id)
                    OR (d.active_parse_run_id IS NULL AND kc.parse_run_id IS NULL))
        ) kc ON TRUE
        WHERE f.lifecycle_status = 'active'
          AND f.storage_backend = 'local'
          AND COALESCE(f.storage_status, 'unknown') <> 'missing'
          AND COALESCE(kc.cnt, 0) = 0
          AND d.parse_status NOT IN ('pending', 'running')
          -- Paused deferred documents are a rollback gate, not damage: they are
          -- reported by repair statistics but never re-enqueued here (D14).
          AND d.index_status <> 'ingest_deferred'
          AND (
            %s::text IS NULL
            OR d.created_at > %s
            OR (d.created_at = %s AND d.doc_id > %s)
          )
        ORDER BY d.created_at ASC, d.doc_id ASC LIMIT %s
    """, (after_created_at, after_created_at, after_created_at, after_doc_id, limit))


def _fetch_orphan_repair_candidates(
    conn,
    limit: int,
    *,
    after_created_at: str | None = None,
    after_doc_id: str = "",
) -> list[dict]:
    return fetch_all(conn, """
        SELECT d.doc_id, d.created_at AS candidate_created_at FROM kb_documents d
        JOIN files f ON f.file_id = d.source_file_id
        WHERE f.lifecycle_status = 'active'
          AND f.storage_backend = 'local'
          AND COALESCE(f.storage_status, 'unknown') <> 'missing'
          AND d.parse_status = 'pending'
          AND d.active_job_id IS NULL
          AND d.index_status <> 'ingest_deferred'
          AND (
            %s::text IS NULL
            OR d.created_at > %s
            OR (d.created_at = %s AND d.doc_id > %s)
          )
        ORDER BY d.created_at ASC, d.doc_id ASC LIMIT %s
    """, (after_created_at, after_created_at, after_created_at, after_doc_id, limit))


def _fetch_stale_repair_candidates(
    conn,
    limit: int,
    *,
    after_created_at: str | None = None,
    after_doc_id: str = "",
) -> list[dict]:
    return fetch_all(conn, """
        SELECT d.doc_id, d.parse_status, d.index_status, d.active_job_id,
               d.created_at AS candidate_created_at
        FROM kb_documents d
        WHERE (d.parse_status IN ('pending', 'running') OR d.index_status IN ('queued', 'running'))
          AND d.index_status <> 'ingest_deferred'
          AND (d.status_updated_at IS NULL OR d.status_updated_at < NOW() - INTERVAL '35 minutes')
          AND (
            d.parse_status NOT IN ('pending', 'running')
            OR EXISTS (
                SELECT 1 FROM files f
                WHERE f.file_id = d.source_file_id
                  AND f.lifecycle_status = 'active'
                  AND f.storage_backend = 'local'
                  AND COALESCE(f.storage_status, 'unknown') <> 'missing'
              )
          )
          AND (
            %s::text IS NULL
            OR d.created_at > %s
            OR (d.created_at = %s AND d.doc_id > %s)
          )
        ORDER BY d.created_at ASC, d.doc_id ASC LIMIT %s
    """, (after_created_at, after_created_at, after_created_at, after_doc_id, limit))


def _iter_repair_candidates(conn, fetch_page):
    """Yield every SQL candidate in bounded keyset pages.

    The processing cap is enforced by the caller.  Paging is intentionally
    independent so filesystem-invalid rows cannot starve later valid rows,
    while no query or in-memory list grows without bound.
    """
    after_created_at: str | None = None
    after_doc_id = ""
    while True:
        rows = fetch_page(
            conn,
            KB_REPAIR_CANDIDATE_BATCH_SIZE,
            after_created_at=after_created_at,
            after_doc_id=after_doc_id,
        )
        if not rows:
            return
        for row in rows:
            yield row
        if len(rows) < KB_REPAIR_CANDIDATE_BATCH_SIZE:
            return
        last = rows[-1]
        after_created_at = str(last["candidate_created_at"])
        after_doc_id = str(last["doc_id"])


def _recover_expired_ingest_requests(conn, *, limit: int = KB_REPAIR_MAX_DOCUMENTS) -> int:
    """Re-deliver the *same* request id when a worker died holding its lease.

    §6.3 replay source 2: the request row is durable, so recovery re-uses it and
    resumes from verified stage receipts instead of creating a second version.
    """
    from app.services import document_ingest_contract as contract
    from app.services import document_ingest_request_service as ingest_requests

    if contract.unified_ingest_mode() == contract.MODE_PAUSED:
        return 0
    recovered = 0
    for request in ingest_requests.find_recoverable_requests(conn, limit=limit):
        request_id = str(request["request_id"])
        doc_id = str(request["source_document_id"])
        queue_function = (
            "reindex_kb_document"
            if str(request.get("operation_kind")) == contract.OPERATION_PROJECTION_REPAIR
            else "index_kb_document"
        )
        job_id = _generate_job_id(doc_id, "request-recover")
        try:
            ingest_requests.attach_queue_job(conn, request_id=request_id, queue_job_id=job_id)
            conn.commit()
            _sync_enqueue(
                queue_function, doc_id, request_id, _job_id=job_id, _queue_name=KB_INGEST_QUEUE_NAME
            )
            recovered += 1
        except Exception as exc:  # noqa: BLE001 - keep scanning the rest
            logger.warning("Recovery re-delivery failed for request %s: %s", request_id, exc)
    return recovered


def count_deferred_documents(conn) -> int:
    """Deferred documents are excluded from repair but must stay *visible*."""
    row = fetch_one(
        conn,
        "SELECT COUNT(1) AS n FROM kb_documents WHERE index_status = 'ingest_deferred'",
    )
    return int((row or {}).get("n") or 0)


def resume_deferred_ingest(conn, *, limit: int = KB_REPAIR_MAX_DOCUMENTS) -> dict:
    """The only path out of `deferred` (§8.1).

    Creates exactly one ensure request per deferred document once the mode is no
    longer paused. Ordinary repair never touches these rows, so this cannot
    double-enqueue with it.
    """
    from app.services import document_ingest_contract as contract

    if contract.unified_ingest_mode() == contract.MODE_PAUSED:
        return {"resumed": 0, "skipped_paused": True}
    rows = fetch_all(
        conn,
        """SELECT d.doc_id FROM kb_documents d
             JOIN files f ON f.file_id = d.source_file_id
            WHERE d.index_status = 'ingest_deferred'
              AND d.current_ingest_request_id IS NULL
              AND f.lifecycle_status = 'active'
            ORDER BY d.created_at ASC LIMIT %s""",
        (int(limit),),
    )
    resumed = 0
    errors: list[dict] = []
    for row in rows:
        did = str(row["doc_id"])
        try:
            if _supplement_blocks_automatic_parse(conn, did):
                continue
            execute(
                conn,
                """UPDATE kb_documents SET index_status = 'pending', availability_state = 'processing',
                       last_ingest_stage = NULL, status_updated_at = NOW()
                     WHERE doc_id = %s AND index_status = 'ingest_deferred'""",
                (did,),
            )
            conn.commit()
            enqueue_canonical_ingest(
                conn,
                doc_id=did,
                operation_kind=contract.OPERATION_ENSURE,
                created_by="resume_deferred",
                job_action="resume",
            )
            resumed += 1
        except Exception as exc:  # noqa: BLE001 - one bad doc must not stop the resume
            conn.rollback()
            errors.append({"doc_id": did, "error": str(exc)[:200]})
            logger.warning("Resume of deferred doc %s failed: %s", did, exc)
    return {"resumed": resumed, "candidates": len(rows), "errors": errors[:20]}


def _supplement_blocks_automatic_parse(conn, doc_id: str) -> bool:
    from app.services.text_supplement_service import guard_reparse, SupplementError

    try:
        guard_reparse(conn, doc_id, intent="kb_reparse", ack=None, expected_active_pair=None)
    except SupplementError as exc:
        if exc.code == "text_supplement_reparse_confirmation_required":
            logger.info("Skipped automatic parse of %s: active text supplements require owner confirmation", doc_id)
            return True
        raise
    return False


def _do_repair(conn, *, force: bool = False) -> int:
    """Internal repair logic. Discovers and enqueues, max 20 docs per run."""
    repaired = 0
    max_repair = KB_REPAIR_MAX_DOCUMENTS
    deferred_count = count_deferred_documents(conn)
    if deferred_count:
        logger.info(
            "KB repair: %d document(s) are ingest_deferred (paused mode); "
            "not enqueued here, resume via resume_deferred_ingest()",
            deferred_count,
        )
    from app.services import document_ingest_request_service as ingest_requests

    settled = ingest_requests.settle_unfinished_parse_runs(conn)
    conn.commit()
    if settled:
        logger.info("KB repair: marked %d unfinished parse run(s) of ended requests failed", settled)
    recoverable = _recover_expired_ingest_requests(conn, limit=max_repair)
    if recoverable:
        logger.info("KB repair: re-delivered %d ingest request(s) with expired leases", recoverable)

    # a. Docs with no chunks → enqueue full parse+index
    # Page beyond the processing cap because source existence is a filesystem
    # invariant and cannot be decided by SQL.  Otherwise old unknown/missing
    # paths can permanently hide valid candidates later in created_at order.
    for row in _iter_repair_candidates(conn, _fetch_no_chunk_repair_candidates):
        if repaired >= max_repair:
            break
        did = row["doc_id"]
        if _supplement_blocks_automatic_parse(conn, did):
            continue
        if not _has_repairable_local_source(conn, did):
            continue
        # Save old state for rollback
        old = fetch_one(conn, "SELECT parse_status FROM kb_documents WHERE doc_id = %s", (did,))
        old_parse = (old or {}).get("parse_status", "failed")
        try:
            execute(conn, """UPDATE kb_documents SET parse_status = 'pending',
                status_updated_at = NOW() WHERE doc_id = %s""",
                (did,))
            conn.commit()
            enqueue_canonical_ingest(
                conn, doc_id=did, operation_kind="ensure",
                created_by="startup_repair", job_action="repair",
            )
            repaired += 1
        except Exception as exc:
            # Rollback so the doc isn't stuck in pending with no job
            execute(conn, """UPDATE kb_documents SET parse_status = %s,
                active_job_id = NULL, status_updated_at = NOW() WHERE doc_id = %s""",
                (old_parse, did))
            conn.commit()
            logger.warning("Repair enqueue failed for doc %s: %s", did, exc)

    # a2. Docs stuck in pending with no active job (job was lost) → re-enqueue
    if repaired < max_repair:
        for row in _iter_repair_candidates(conn, _fetch_orphan_repair_candidates):
            if repaired >= max_repair:
                break
            did = row["doc_id"]
            if _supplement_blocks_automatic_parse(conn, did) and not (row.get("latest_parse_run_id") or row.get("active_parse_run_id")):
                continue
            if not _has_repairable_local_source(conn, did):
                continue
            if _supplement_blocks_automatic_parse(conn, did):
                continue
            try:
                enqueue_canonical_ingest(
                    conn, doc_id=did, operation_kind="ensure",
                    created_by="startup_repair_orphan", job_action="repair-orphan",
                )
                repaired += 1
                logger.info("Repair: re-enqueued orphan pending doc %s", did)
            except Exception as exc:
                execute(conn, """UPDATE kb_documents SET
                    active_job_id = NULL, status_updated_at = NOW() WHERE doc_id = %s""",
                    (did,))
                conn.commit()
                logger.warning("Repair: re-enqueue failed for orphan doc %s: %s", did, exc)

    # b. index_status='failed' + parse_status='success' → enqueue reindex
    if repaired < max_repair:
        failed_rows = fetch_all(conn, """
            SELECT doc_id, latest_parse_run_id, active_parse_run_id FROM kb_documents
            WHERE parse_status = 'success' AND index_status = 'failed'
              AND active_job_id IS NULL
              AND index_status <> 'ingest_deferred'
            ORDER BY created_at ASC LIMIT %s
        """, (max_repair - repaired,))
        for row in failed_rows:
            if repaired >= max_repair:
                break
            did = row["doc_id"]
            if _supplement_blocks_automatic_parse(conn, did) and not (row.get("latest_parse_run_id") or row.get("active_parse_run_id")):
                continue
            try:
                target_run = str(row.get("latest_parse_run_id") or row.get("active_parse_run_id") or "").strip()
                execute(conn, """UPDATE kb_documents SET index_status = 'queued',
                    status_updated_at = NOW() WHERE doc_id = %s""", (did,))
                conn.commit()
                enqueue_canonical_ingest(
                    conn, doc_id=did,
                    operation_kind="projection_repair" if target_run else "ensure",
                    created_by="startup_repair_reindex",
                    target_parse_run_id=target_run or None,
                    job_action="repair-reindex",
                )
                repaired += 1
            except Exception as exc:
                # Rollback so the doc isn't stuck in queued with no job
                execute(conn, """UPDATE kb_documents SET index_status = 'failed',
                    active_job_id = NULL, status_updated_at = NOW() WHERE doc_id = %s""",
                    (did,))
                conn.commit()
                logger.warning("Repair reindex enqueue failed for doc %s: %s", did, exc)

    # c. Stale pending/queued/running docs → reset to failed
    #    Threshold is 35 minutes (above job_timeout=30min) so we don't kill
    #    legitimate long-running VLM OCR jobs (~17 min worst case).
    #    For docs with active_job_id, we also check ARQ job state when possible.
    if repaired < max_repair:
        for row in _iter_repair_candidates(conn, _fetch_stale_repair_candidates):
            if repaired >= max_repair:
                break
            did = row["doc_id"]
            if _supplement_blocks_automatic_parse(conn, did) and not (row.get("latest_parse_run_id") or row.get("active_parse_run_id")):
                continue
            job_id = row.get("active_job_id")

            if row["parse_status"] in ("pending", "running") and not _has_repairable_local_source(conn, did):
                continue

            # If doc has a job_id, verify it's truly gone before resetting
            if job_id:
                if _is_arq_job_alive(job_id):
                    logger.debug("Repair: skipping doc %s — ARQ job %s still alive", did, job_id)
                    continue

            # Reset to failed first, then try to re-enqueue immediately
            new_parse = "failed" if row["parse_status"] in ("pending", "running") else row["parse_status"]
            new_index = "failed" if row["index_status"] in ("queued", "running") else row["index_status"]
            execute(conn, """UPDATE kb_documents SET parse_status = %s, index_status = %s,
                active_job_id = NULL,
                last_parse_error_text = CASE WHEN %s = 'failed' AND parse_status != 'failed'
                    THEN '启动修复：任务异常中断' ELSE last_parse_error_text END,
                status_updated_at = NOW() WHERE doc_id = %s""",
                (new_parse, new_index, new_parse, did))
            conn.commit()
            logger.info("Repair: reset stale doc %s from %s/%s to %s/%s",
                did, row["parse_status"], row["index_status"], new_parse, new_index)

            # Try to re-enqueue so work resumes in this repair pass
            try:
                if new_parse == "failed":
                    if _supplement_blocks_automatic_parse(conn, did):
                        continue
                    # Was stuck in parse phase → new ensure request
                    execute(conn, """UPDATE kb_documents SET parse_status = 'pending',
                        status_updated_at = NOW() WHERE doc_id = %s""", (did,))
                    conn.commit()
                    enqueue_canonical_ingest(
                        conn, doc_id=did, operation_kind="ensure",
                        created_by="startup_repair_stale", job_action="repair-stale",
                    )
                elif new_index == "failed":
                    # Was stuck in index phase → projection repair of the pinned run
                    stale_row = fetch_one(
                        conn,
                        "SELECT latest_parse_run_id, active_parse_run_id FROM kb_documents WHERE doc_id = %s",
                        (did,),
                    ) or {}
                    target_run = str(
                        stale_row.get("latest_parse_run_id") or stale_row.get("active_parse_run_id") or ""
                    ).strip()
                    execute(conn, """UPDATE kb_documents SET index_status = 'queued',
                        status_updated_at = NOW() WHERE doc_id = %s""", (did,))
                    conn.commit()
                    enqueue_canonical_ingest(
                        conn, doc_id=did,
                        operation_kind="projection_repair" if target_run else "ensure",
                        created_by="startup_repair_stale",
                        target_parse_run_id=target_run or None,
                        job_action="repair-stale",
                    )
            except Exception as re_exc:
                # Enqueue failed — doc stays in failed state, user can manually retry
                execute(conn, """UPDATE kb_documents SET parse_status = %s, index_status = %s,
                    active_job_id = NULL, status_updated_at = NOW() WHERE doc_id = %s""",
                    (new_parse, new_index, did))
                conn.commit()
                logger.warning("Repair: re-enqueue failed for stale doc %s: %s", did, re_exc)

            repaired += 1

    if repaired:
        logger.info("KB startup repair: processed %d documents", repaired)
    return repaired


def rebuild_remote_index(conn, *, force: bool = False) -> dict:
    """Enqueue reindex jobs for docs that may have lost remote index.

    Replaces sync_external_kb_index(). Only enqueues — actual rebuild done
    by kb-worker reindex_kb_document job.
    Skips active ingest docs. Max 200 per call.

    Args:
        force: If True, re-enqueue all success docs with local chunks regardless
               of retrieval_chunks count. Use when Qdrant was wiped but PG FTS
               is intact (retrieval_chunks count would still match).
    """
    max_enqueue = 200

    # Use schema-aware table name for retrieval_chunks
    from app.retrieval.pg_fts import get_retrieval_chunks_table
    rc_table = get_retrieval_chunks_table()

    if force:
        # Force mode: select all success docs with local chunks
        rows = fetch_all(conn, f"""
            SELECT d.doc_id FROM kb_documents d
            JOIN LATERAL (
                SELECT COUNT(1) AS local_cnt FROM kb_chunks kc
                 WHERE kc.doc_id = d.doc_id
                   AND ((d.active_parse_run_id IS NOT NULL AND kc.parse_run_id = d.active_parse_run_id)
                        OR (d.active_parse_run_id IS NULL AND kc.parse_run_id IS NULL))
            ) kc ON TRUE
            WHERE d.parse_status = 'success'
              AND d.active_job_id IS NULL
              AND d.index_status <> 'ingest_deferred'
              AND kc.local_cnt > 0
              AND {LIVE_SOURCE_FILE_SQL}
            ORDER BY d.created_at ASC LIMIT %s
        """, (max_enqueue + 100,))
    else:
        # Normal mode: only select docs where remote retrieval_chunks are
        # missing or fewer than local — avoids re-queuing healthy documents.
        # Counts are compared per active version; a doc-level total would mix
        # historical versions and hide a missing active projection (D14).
        rows = fetch_all(conn, f"""
            SELECT d.doc_id FROM kb_documents d
            JOIN LATERAL (
                SELECT COUNT(1) AS local_cnt FROM kb_chunks kc
                 WHERE kc.doc_id = d.doc_id
                   AND ((d.active_parse_run_id IS NOT NULL AND kc.parse_run_id = d.active_parse_run_id)
                        OR (d.active_parse_run_id IS NULL AND kc.parse_run_id IS NULL))
            ) kc ON TRUE
            LEFT JOIN LATERAL (
                SELECT COUNT(1) AS remote_cnt FROM {rc_table} rc
                 WHERE rc.doc_id = d.doc_id AND rc.source_scope = 'kb'
                   AND ((d.active_parse_run_id IS NOT NULL AND rc.run_id = d.active_parse_run_id)
                        OR (d.active_parse_run_id IS NULL AND rc.run_id IS NULL))
            ) rc ON TRUE
            WHERE d.parse_status = 'success'
              AND d.active_job_id IS NULL
              AND d.index_status <> 'ingest_deferred'
              AND kc.local_cnt > 0
              AND (rc.remote_cnt IS NULL OR rc.remote_cnt < kc.local_cnt)
              AND {LIVE_SOURCE_FILE_SQL}
            ORDER BY d.created_at ASC LIMIT %s
        """, (max_enqueue + 100,))

    enqueued = 0
    skipped_active = 0
    failed_enqueue = 0
    errors: list[dict] = []

    for row in rows:
        if enqueued >= max_enqueue:
            break
        did = row["doc_id"]
        if _check_doc_ingest_lock(conn, did):
            skipped_active += 1
            continue
        try:
            old_row = fetch_one(
                conn,
                "SELECT index_status, latest_parse_run_id, active_parse_run_id FROM kb_documents WHERE doc_id = %s",
                (did,),
            )
            old_index = (old_row or {}).get("index_status", "success")
            target_run = str(
                (old_row or {}).get("latest_parse_run_id") or (old_row or {}).get("active_parse_run_id") or ""
            ).strip()
            execute(conn, """UPDATE kb_documents SET index_status = 'queued',
                status_updated_at = NOW() WHERE doc_id = %s""", (did,))
            conn.commit()
            enqueue_canonical_ingest(
                conn, doc_id=did,
                operation_kind="projection_repair" if target_run else "ensure",
                created_by="rebuild_remote_index",
                target_parse_run_id=target_run or None,
                job_action="rebuild",
            )
            enqueued += 1
        except Exception as exc:
            # Rollback state on enqueue failure
            try:
                execute(conn, """UPDATE kb_documents SET index_status = %s,
                    active_job_id = NULL, status_updated_at = NOW() WHERE doc_id = %s""",
                    (old_index, did))
                conn.commit()
            except Exception:
                pass
            failed_enqueue += 1
            errors.append({"doc_id": did, "error": str(exc)[:200]})
            logger.warning("rebuild_remote_index enqueue failed for %s: %s", did, exc)

    # has_more = true if we hit the enqueue cap OR the fetch window was full
    # (meaning there may be more candidates beyond this batch)
    has_more = enqueued >= max_enqueue or len(rows) >= max_enqueue + 100
    return {
        "total": len(rows),
        "enqueued": enqueued,
        "skipped_active": skipped_active,
        "failed_enqueue": failed_enqueue,
        "has_more": has_more,
        "errors": errors[:20],
    }


def list_kb_documents(
    conn,
    *,
    user_id: str = "system",
    role: str = "admin",
) -> list[dict]:
    from app.services.visibility_policy import visibility_where

    vis_sql, vis_params = visibility_where(user_id=user_id, role=role, table_alias="d")
    kb_scope_sql = (
        "((d.kb_tier IN ('system', 'department')) "
        "OR (d.kb_tier IS NULL AND d.visibility_scope IN ('system', 'shared')))"
    )
    docs = fetch_all(
        conn,
        f"""SELECT d.*,arp.status AS active_projection_status,
                    arp.stats_json AS active_projection_stats_json
               FROM kb_documents d
               LEFT JOIN document_retrieval_projections arp
                 ON arp.projection_id=d.active_retrieval_projection_id
              WHERE ({vis_sql}) AND {kb_scope_sql} AND {LIVE_SOURCE_FILE_SQL}
              ORDER BY d.created_at DESC""",
        tuple(vis_params),
    )
    bindings = fetch_all(
        conn,
        """
        SELECT skb.doc_id, s.skill_id, s.skill_name, s.skill_code
        FROM skill_kb_bindings skb
        JOIN skills s ON s.skill_id = skb.skill_id
        WHERE (s.visibility_scope IN ('shared', 'system') OR s.owner_user_id = %s OR %s = 'admin')
        ORDER BY skb.created_at DESC
        """,
        (user_id, role),
    )

    bind_map: dict[str, list[dict]] = {}
    for item in bindings:
        bind_map.setdefault(item["doc_id"], []).append(
            {
                "skill_id": item["skill_id"],
                "skill_name": item["skill_name"],
                "skill_code": item["skill_code"],
            }
        )

    from app.services.library_file_service import _attach_latest_ingest_request_fields
    _attach_latest_ingest_request_fields(conn, docs)

    for doc in docs:
        bound = bind_map.get(doc["doc_id"], [])
        doc["bound_skills"] = bound
        doc["bound_skill_count"] = len(bound)
        # Phase 6: expose availability/warning as first-class fields so the KB
        # admin page never has to guess them from `index_status`, whose
        # 'success' still covers `ready_with_warnings` by design (D8).
        warnings = loads_json(doc.get("ingest_warning_codes_json"), []) or []
        doc["ingest_warning_codes"] = [
            str(code) for code in warnings if str(code or "").strip()
        ] if isinstance(warnings, list) else []
        from app.services.document_table_page_safety_service import (
            active_projection_excluded_pages,
        )

        doc["excluded_page_numbers"] = active_projection_excluded_pages(
            projection_status=doc.get("active_projection_status"),
            stats_json=doc.get("active_projection_stats_json"),
            warning_codes=warnings,
        )
        latest = str(doc.get("latest_parse_run_id") or "").strip()
        active = str(doc.get("active_parse_run_id") or "").strip()
        doc["has_newer_attempt"] = bool(latest and latest != active)
    return docs


def list_retrieval_chunks_for_skills(
    conn,
    skill_ids: list[str],
    *,
    query: str = "",
    limit: int = 120,
    include_all_bound: bool = False,
    authorization_context: Any | None = None,
) -> list[dict]:
    """Compatibility wrapper over the authenticated document gateway.

    This historical helper used to combine direct FTS with a recency scan over
    ``kb_chunks``.  It has no production callers, but keeping a gateway-only
    wrapper prevents a future caller from accidentally reviving that bypass.
    """
    if limit <= 0 or not str(query or "").strip():
        return []
    if authorization_context is None:
        raise ValueError("document_retrieval_authorization_required")
    from app.services.document_retrieval_gateway import RequestedScope, search

    bound_doc_ids = list_bound_doc_ids_for_skills(
        conn,
        skill_ids,
        include_all_bound=include_all_bound,
        require_searchable=True,
    )
    if not bound_doc_ids:
        return []
    bundle = search(
        conn,
        query=str(query),
        authorization_context=authorization_context,
        requested_scope=RequestedScope(requested_doc_ids=tuple(bound_doc_ids)),
        candidate_budget=min(max(1, int(limit)), 36),
        context_token_budget=0,
    )
    return [dict(candidate) for candidate in bundle.candidates]


def list_bound_doc_ids_for_skills(
    conn,
    skill_ids: list[str],
    *,
    include_all_bound: bool = False,
    require_searchable: bool = False,
) -> list[str]:
    where_sql, params = _build_binding_scope_filter(
        skill_ids=skill_ids,
        include_all_bound=include_all_bound,
    )

    # PR5: optionally filter to active + searchable docs only
    lifecycle_clause = ""
    if require_searchable:
        lifecycle_clause = " AND d.is_searchable = TRUE"

    rows = fetch_all(
        conn,
        f"""
        SELECT doc_id FROM (
            SELECT skb.doc_id,
                   MAX(skb.priority) AS max_priority,
                   MAX(d.created_at) AS latest_created
            FROM skill_kb_bindings skb
            JOIN kb_documents d ON d.doc_id = skb.doc_id
            WHERE ({where_sql}){lifecycle_clause}
              AND (skb.binding_role IS NULL OR skb.binding_role = 'reference')
            GROUP BY skb.doc_id
        ) t
        ORDER BY max_priority DESC, latest_created DESC
        """,
        tuple(params),
    )
    return [str(row["doc_id"]) for row in rows if row.get("doc_id")]


def _build_binding_scope_filter(*, skill_ids: list[str], include_all_bound: bool) -> tuple[str, list]:
    """Build a SQL filter for selecting bound KB docs.

    Rules:
    - Only enabled reference bindings are considered (sample bindings excluded).
    - include_all_bound=True: return all enabled bound docs (cross-skill fallback).
    - include_all_bound=False and skill_ids provided:
      include selected skills (specific/global) plus globally scoped docs.
    - include_all_bound=False and no skill_ids:
      include globally scoped docs only.
    """
    role_filter = " AND (skb.binding_role IS NULL OR skb.binding_role = 'reference')"
    if include_all_bound:
        return (f"skb.enabled IS TRUE{role_filter}", [])
    if skill_ids:
        placeholders = ",".join("%s" for _ in skill_ids)
        return (f"(skb.binding_scope = 'global' OR skb.skill_id IN ({placeholders})) AND skb.enabled IS TRUE{role_filter}", list(skill_ids))
    return (f"skb.binding_scope = 'global' AND skb.enabled IS TRUE{role_filter}", [])


def _table_exists(conn, table_name: str) -> bool:
    """Best-effort schema probe with a portable SQL fallback."""
    try:
        row = fetch_one(
            conn,
            "SELECT 1 AS ok FROM information_schema.tables WHERE table_name = %s LIMIT 1",
            (table_name,),
        )
        return bool(row)
    except Exception:
        try:
            fetch_one(conn, f"SELECT 1 FROM {table_name} LIMIT 0", ())
            return True
        except Exception:
            return False


def check_kb_readiness(conn, skill_ids: list[str]) -> dict:
    """Run-level KB readiness check with cross-environment fallback.

    Returns diagnostic dict with keys: ready, reason, detail.
    Guaranteed never to raise.
    """
    if not skill_ids:
        return {"ready": False, "reason": "no_skills", "detail": "No skill IDs provided"}

    try:
        placeholders = ",".join("%s" for _ in skill_ids)

        # Check 1: enabled bindings exist?
        row = fetch_one(
            conn,
            f"SELECT COUNT(1) AS cnt FROM skill_kb_bindings WHERE skill_id IN ({placeholders}) AND enabled IS TRUE AND (binding_role IS NULL OR binding_role = 'reference')",
            tuple(skill_ids),
        )
        binding_count = int((row or {}).get("cnt", 0))
        if binding_count == 0:
            return {
                "ready": False,
                "reason": "no_bindings",
                "detail": f"skill_kb_bindings=0 for skills {skill_ids}",
            }

        # Check 2: enabled bound docs indexed?
        row2 = fetch_one(
            conn,
            f"""
            SELECT COUNT(DISTINCT d.doc_id) AS indexed_count
            FROM skill_kb_bindings skb
            JOIN kb_documents d ON d.doc_id = skb.doc_id
            WHERE skb.skill_id IN ({placeholders})
              AND d.index_status = 'success'
              AND skb.enabled IS TRUE
              AND (skb.binding_role IS NULL OR skb.binding_role = 'reference')
            """,
            tuple(skill_ids),
        )
        indexed_count = int((row2 or {}).get("indexed_count", 0))
        if indexed_count == 0:
            return {
                "ready": False,
                "reason": "not_indexed",
                "detail": f"Bindings exist ({binding_count}) but no docs with index_status=success",
            }

        # Check 3: retrieval_chunks have kb data?
        if _table_exists(conn, "retrieval_chunks"):
            row3 = fetch_one(
                conn,
                f"""
                SELECT COUNT(1) AS chunk_count
                FROM retrieval_chunks rc
                JOIN skill_kb_bindings skb ON rc.doc_id = skb.doc_id
                  AND skb.enabled IS TRUE
                  AND (skb.binding_role IS NULL OR skb.binding_role = 'reference')
                JOIN kb_documents d ON d.doc_id = rc.doc_id
                WHERE skb.skill_id IN ({placeholders})
                  AND rc.source_scope = 'kb'
                  -- Readiness counts the *active* version only: staged rows of a
                  -- new version are not evidence that the served version exists.
                  AND ((d.active_parse_run_id IS NOT NULL AND rc.run_id = d.active_parse_run_id)
                       OR (d.active_parse_run_id IS NULL AND rc.run_id IS NULL))
                LIMIT 1
                """,
                tuple(skill_ids),
            )
            chunk_count = int((row3 or {}).get("chunk_count", 0))
            if chunk_count == 0:
                return {
                    "ready": False,
                    "reason": "no_chunks",
                    "detail": f"Docs indexed ({indexed_count}) but no kb chunks in retrieval_chunks",
                }
        else:
            logger.warning("check_kb_readiness: retrieval_chunks table not found, skipping chunk check")
            return {
                "ready": True,
                "reason": "ok_no_chunk_table",
                "detail": f"bindings={binding_count}, indexed_docs={indexed_count}, retrieval_chunks=unavailable",
            }

        return {
            "ready": True,
            "reason": "ok",
            "detail": f"bindings={binding_count}, indexed_docs={indexed_count}, has_chunks=True",
        }

    except Exception as e:
        logger.error("check_kb_readiness unexpected error: %s", e)
        return {
            "ready": False,
            "reason": "unknown",
            "detail": f"Unexpected error: {str(e)[:200]}",
        }


def bind_docs_to_skill(conn, skill_id: str, document_ids: list[str], binding_scope: str) -> int:
    if not fetch_one(conn, "SELECT skill_id FROM skills WHERE skill_id = %s FOR UPDATE", (skill_id,)):
        raise ValueError("skill not found")

    inserted = 0
    for doc_id in document_ids:
        if not fetch_one(conn, "SELECT doc_id FROM kb_documents WHERE doc_id = %s", (doc_id,)):
            raise ValueError(f"doc_id not found: {doc_id}")

        try:
            execute(
                conn,
                """
                INSERT INTO skill_kb_bindings(binding_id, skill_id, doc_id, binding_scope, created_at)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (str(uuid.uuid4()), skill_id, doc_id, binding_scope, utc_now_iso()),
            )
            inserted += 1
        except Exception as exc:
            logger.warning("Failed to bind doc %s to skill %s: %s", doc_id, skill_id, exc)
            continue

    return inserted


def recommend_kb_docs_for_skill(
    conn,
    skill_id: str,
    *,
    user_id: str,
    is_admin: bool = False,
    limit: int = 10,
) -> list[dict]:
    """Recommend KB documents for a skill based on clinical intent and rule keywords."""
    from app.services.skill_service import get_skill_detail, list_skill_versions

    skill = get_skill_detail(conn, skill_id)
    if not skill:
        raise ValueError("skill not found")

    # Get latest version for keywords
    versions = list_skill_versions(conn, skill_id)
    if not versions:
        return []

    latest = versions[0]
    clinical_intent = str(latest.get("clinical_intent") or "").strip()
    rule_templates = latest.get("rule_templates") or []

    # Extract keywords from clinical intent and rules
    keywords: list[str] = []
    if clinical_intent:
        # Take first 200 chars of clinical intent
        keywords.append(clinical_intent[:200])
    for rule in rule_templates[:10]:
        condition = str(rule.get("condition") or "").strip()
        if condition:
            keywords.append(condition[:100])

    if not keywords:
        return []

    query = " ".join(keywords)[:500]

    # Authentication and readable scope are resolved from the persisted user
    # row inside the gateway. ``is_admin`` remains in this compatibility
    # signature, but is deliberately not trusted as an authorization claim.
    from app.services.document_retrieval_gateway import (
        AuthorizationContext,
        RequestedScope,
        search as search_documents,
    )
    bundle = search_documents(
        conn,
        query=query,
        authorization_context=AuthorizationContext(
            kind="user_chat",
            actor_user_id=str(user_id),
        ),
        requested_scope=RequestedScope(all_readable=True),
        candidate_budget=36,
        context_token_budget=0,
    )
    hits = list(bundle.candidates)

    # Aggregate by doc_id
    doc_scores: dict[str, float] = {}
    doc_info: dict[str, dict] = {}
    for hit in hits:
        doc_id = str(hit.get("doc_id") or "").strip()
        if not doc_id:
            continue
        doc_scores[doc_id] = doc_scores.get(doc_id, 0.0) + float(hit.get("_lexical_score", 1.0))
        if doc_id not in doc_info:
            doc_info[doc_id] = {
                "doc_id": doc_id,
                "doc_title": hit.get("doc_title") or "unknown",
            }

    # Get already bound doc_ids
    bound = fetch_all(
        conn,
        "SELECT doc_id FROM skill_kb_bindings WHERE skill_id = %s AND COALESCE(binding_role, 'reference') <> 'asset'",
        (skill_id,),
    )
    bound_ids = {str(row["doc_id"]) for row in bound}

    # Sort by score and return top results
    ranked = sorted(doc_scores.items(), key=lambda x: x[1], reverse=True)
    results: list[dict] = []
    for doc_id, score in ranked[:limit]:
        info = doc_info.get(doc_id, {})
        info["relevance_score"] = round(score, 2)
        info["already_bound"] = doc_id in bound_ids
        info["retrieval_contract_version"] = bundle.trace.get("retrieval_contract_version")
        info["authorization_scope_hash"] = bundle.trace.get("authorization_scope_hash")
        results.append(info)

    return results


def reparse_kb_document(
    conn,
    doc_id: str,
    *,
    current_user_id: str = "system",
    current_user_role: str = "admin",
    text_supplement_ack: dict | None = None,
    expected_active_pair: dict | None = None,
) -> dict:
    row = fetch_one(
        conn,
        """
        SELECT d.doc_id, d.doc_title, d.owner_user_id, d.parse_strategy, f.stored_path
        FROM kb_documents d
        JOIN files f ON f.file_id = d.source_file_id
        WHERE d.doc_id = %s
        """,
        (doc_id,),
    )
    if not row:
        raise ValueError("doc_id not found")
    if current_user_role != "admin" and row.get("owner_user_id") != current_user_id:
        raise ValueError("permission denied: you do not own this document")

    from app.services.text_supplement_service import guard_reparse, SupplementError

    guard_reparse(
        conn,
        doc_id,
        intent="kb_reparse",
        ack=text_supplement_ack,
        expected_active_pair=expected_active_pair,
        actor_user_id=current_user_id,
    )

    # Async enqueue — only change parse_status, preserve index_status/is_searchable
    if _check_doc_ingest_lock(conn, doc_id):
        raise ValueError("该文档正在处理中，请稍后重试")

    old_row = fetch_one(conn, "SELECT parse_status, last_parse_error_text FROM kb_documents WHERE doc_id = %s", (doc_id,))
    old_parse = (old_row or {}).get("parse_status", "success")
    old_error = (old_row or {}).get("last_parse_error_text")

    execute(conn,
        """UPDATE kb_documents SET parse_status = 'pending',
           last_parse_error_text = NULL, status_updated_at = NOW()
           WHERE doc_id = %s""",
        (doc_id,))
    conn.commit()

    from app.services import document_ingest_contract as contract
    from app.services.document_ingest_request_service import IngestRequestConflict

    try:
        # An explicit reparse always produces a new parse version, even when the
        # file and policy are byte-identical (D2), so a fixed parser can produce
        # a rollback-able new version.
        result = enqueue_canonical_ingest(
            conn,
            doc_id=doc_id,
            operation_kind=contract.OPERATION_REPARSE,
            created_by=current_user_id,
            job_action="parse",
            text_supplement_ack=text_supplement_ack,
            expected_active_pair=expected_active_pair,
        )
    except (IngestRequestConflict, SupplementError) as exc:
        conn.rollback()
        execute(conn, """UPDATE kb_documents SET parse_status = %s, last_parse_error_text = %s,
               active_job_id = NULL, status_updated_at = NOW() WHERE doc_id = %s""", (old_parse, old_error, doc_id))
        conn.commit()
        if isinstance(exc, SupplementError):
            raise
        raise ValueError("该文档正在处理中，请稍后重试") from exc
    except IngestEnqueueError as exc:
        # Restore old state on enqueue failure
        execute(conn,
            """UPDATE kb_documents SET parse_status = %s, last_parse_error_text = %s,
               active_job_id = NULL, status_updated_at = NOW() WHERE doc_id = %s""",
            (old_parse, old_error, doc_id))
        conn.commit()
        raise ValueError("任务队列不可用，请稍后重试") from exc

    return {
        "doc_id": doc_id,
        "doc_title": row["doc_title"],
        "parse_status": "pending" if result.get("status") != "deferred" else "pending",
        "index_status": result.get("index_status"),
        "request_id": result.get("request_id"),
        "parse_strategy": row.get("parse_strategy"),
    }


def reindex_kb_document(
    conn,
    doc_id: str,
    *,
    current_user_id: str = "system",
    current_user_role: str = "admin",
) -> dict:
    """Enqueue index-only retry (remote refresh, no re-parse).

    Precondition: parse_status='success' AND index_status='failed'.
    """
    row = fetch_one(
        conn,
        """
        SELECT d.doc_id, d.doc_title, d.owner_user_id, d.parse_status, d.index_status,
               d.latest_parse_run_id, d.active_parse_run_id
        FROM kb_documents d
        WHERE d.doc_id = %s
        """,
        (doc_id,),
    )
    if not row:
        raise ValueError("doc_id not found")
    if current_user_role != "admin" and row.get("owner_user_id") != current_user_id:
        raise ValueError("permission denied: you do not own this document")
    if row.get("parse_status") != "success" or row.get("index_status") != "failed":
        raise ValueError("仅在解析成功且索引失败时可重建索引")

    if _check_doc_ingest_lock(conn, doc_id):
        raise ValueError("该文档正在处理中，请稍后重试")

    old_index = row["index_status"]
    from app.services import document_ingest_contract as contract
    from app.services.document_ingest_request_service import IngestRequestConflict

    # Index-only retry is a `projection_repair` pinned to an existing parse run:
    # it may only read that run's IR/chunks and must not move the pointer (§6.3).
    target_run = str(row.get("latest_parse_run_id") or row.get("active_parse_run_id") or "").strip()
    operation = (
        contract.OPERATION_PROJECTION_REPAIR if target_run else contract.OPERATION_ENSURE
    )
    execute(conn,
        """UPDATE kb_documents SET index_status = 'queued', status_updated_at = NOW()
           WHERE doc_id = %s""",
        (doc_id,))
    conn.commit()

    try:
        result = enqueue_canonical_ingest(
            conn,
            doc_id=doc_id,
            operation_kind=operation,
            created_by=current_user_id,
            target_parse_run_id=target_run or None,
            job_action="reindex",
        )
    except (IngestRequestConflict, SupplementError) as exc:
        conn.rollback()
        execute(conn, """UPDATE kb_documents SET parse_status = %s, last_parse_error_text = %s,
               active_job_id = NULL, status_updated_at = NOW() WHERE doc_id = %s""", (old_parse, old_error, doc_id))
        conn.commit()
        if isinstance(exc, SupplementError):
            raise
        raise ValueError("该文档正在处理中，请稍后重试") from exc
    except IngestEnqueueError as exc:
        execute(conn,
            """UPDATE kb_documents SET index_status = %s,
               active_job_id = NULL, status_updated_at = NOW() WHERE doc_id = %s""",
            (old_index, doc_id))
        conn.commit()
        raise ValueError("任务队列不可用，请稍后重试") from exc

    return {
        "doc_id": doc_id,
        "doc_title": row["doc_title"],
        "index_status": result.get("index_status") or "queued",
        "request_id": result.get("request_id"),
        "operation_kind": operation,
    }


def batch_enqueue_failed_reindex(conn) -> dict:
    """Batch enqueue reindex jobs for all index_status='failed' documents.

    Replaces the old reindex_all_kb_documents() synchronous approach.
    """
    rows = fetch_all(
        conn,
        """
        SELECT d.doc_id, d.latest_parse_run_id, d.active_parse_run_id FROM kb_documents d
        WHERE d.parse_status = 'success' AND d.index_status = 'failed'
          AND d.index_status <> 'ingest_deferred'
        ORDER BY d.created_at ASC
        """,
    )

    enqueued = 0
    errors: list[dict] = []

    for row in rows:
        did = row["doc_id"]
        try:
            target_run = str(row.get("latest_parse_run_id") or row.get("active_parse_run_id") or "").strip()
            execute(conn,
                """UPDATE kb_documents SET index_status = 'queued',
                   status_updated_at = NOW() WHERE doc_id = %s""",
                (did,))
            conn.commit()
            enqueue_canonical_ingest(
                conn, doc_id=did,
                operation_kind="projection_repair" if target_run else "ensure",
                created_by="batch_reindex",
                target_parse_run_id=target_run or None,
                job_action="reindex",
            )
            enqueued += 1
        except Exception as exc:
            # Rollback so the doc isn't stuck in queued with no job
            try:
                execute(conn, """UPDATE kb_documents SET index_status = 'failed',
                    active_job_id = NULL, status_updated_at = NOW() WHERE doc_id = %s""", (did,))
                conn.commit()
            except Exception:
                pass
            logger.error("batch_enqueue_failed_reindex: failed doc_id=%s: %s", did, exc)
            errors.append({"doc_id": did, "error": str(exc)[:200]})

    return {
        "total": len(rows),
        "enqueued": enqueued,
        "errors": errors[:20],
    }


# ─── PR-K: KB Flex Binding Management ────────────────────────────────


# A deleted file keeps its parsed document as an inert record; no list,
# binding or index rebuild may treat it as an available source again.
LIVE_SOURCE_FILE_SQL = "NOT EXISTS (SELECT 1 FROM files deleted_file WHERE deleted_file.file_id = d.source_file_id AND deleted_file.lifecycle_status = 'deleted')"


def get_selectable_kb(conn, skill_id: str) -> list[dict]:
    """Return all indexed KB documents, annotating whether each is already bound to this skill."""
    from app.core.knowledge_reference_policy import reference_document_where
    rows = fetch_all(
        conn,
        f"""
        SELECT d.doc_id, d.doc_title, d.doc_type, d.version_label,
               d.index_status, d.created_at, d.source_channel,
               skb.binding_id
        FROM kb_documents d
        LEFT JOIN files f ON f.file_id = d.source_file_id
        LEFT JOIN skill_kb_bindings skb
          ON skb.doc_id = d.doc_id AND skb.skill_id = %s
        WHERE d.index_status = 'success' AND d.is_searchable = TRUE
          AND COALESCE(f.lifecycle_status, 'active') <> 'deleted'
          AND {reference_document_where()}
        ORDER BY d.created_at DESC
        """,
        (skill_id,),
    )
    for row in rows:
        row["already_bound"] = row.get("binding_id") is not None
    return rows


def list_skill_bindings(conn, skill_id: str) -> list[dict]:
    """Return all bindings for a skill with doc metadata."""
    return fetch_all(
        conn,
        """
        SELECT skb.binding_id, skb.skill_id, skb.doc_id,
               skb.binding_scope, skb.enabled, skb.priority, skb.created_at,
               skb.binding_role,
               d.doc_title, d.doc_type, d.version_label, d.index_status, d.source_file_id,
               f.folder_id, lf.folder_name
        FROM skill_kb_bindings skb
        JOIN kb_documents d ON d.doc_id = skb.doc_id
        LEFT JOIN files f ON f.file_id = d.source_file_id
        LEFT JOIN library_folders lf ON lf.folder_id = f.folder_id
        WHERE skb.skill_id = %s
        ORDER BY skb.priority DESC, skb.created_at DESC
        """,
        (skill_id,),
    )


def bind_existing_doc(
    conn,
    skill_id: str,
    doc_id: str,
    *,
    binding_scope: str = "specific_skill",
    enabled: bool = True,
    priority: int = 0,
    binding_role: str = "reference",
) -> dict:
    """Bind an existing KB document to a skill. DB unique constraint prevents duplicates."""
    if not fetch_one(conn, "SELECT skill_id FROM skills WHERE skill_id = %s FOR UPDATE", (skill_id,)):
        raise ValueError("skill not found")
    if not fetch_one(conn, f"SELECT doc_id FROM kb_documents d WHERE doc_id = %s AND {LIVE_SOURCE_FILE_SQL}", (doc_id,)):
        raise ValueError("doc not found")

    binding_id = str(uuid.uuid4())
    now = utc_now_iso()
    # A caught unique violation leaves PostgreSQL's entire transaction aborted.
    # DO NOTHING keeps earlier batch inserts alive, including concurrent duplicates.
    execute(
        conn,
        """
        INSERT INTO skill_kb_bindings(binding_id, skill_id, doc_id, binding_scope, enabled, priority, binding_role, created_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (skill_id, doc_id) DO NOTHING
        """,
        (binding_id, skill_id, doc_id, binding_scope, enabled, priority, binding_role, now),
    )
    stored = fetch_one(conn, "SELECT * FROM skill_kb_bindings WHERE skill_id = %s AND doc_id = %s",
                       (skill_id, doc_id))
    if not stored:
        raise ValueError("binding_persistence_failed")
    if stored["binding_id"] != binding_id:
        raise ValueError(f"already_bound: doc {doc_id} already bound to skill {skill_id}")

    from app.services.trigraph_orchestrator import _check_graph_domain_drift
    _check_graph_domain_drift(conn, doc_id)

    return {
        "binding_id": binding_id,
        "skill_id": skill_id,
        "doc_id": doc_id,
        "binding_scope": binding_scope,
        "enabled": enabled,
        "priority": priority,
        "binding_role": binding_role,
        "created_at": now,
    }


def commit_and_verify_bindings(conn, skill_id: str, expected: list[dict]) -> None:
    """Do not acknowledge a write until a post-commit read matches all fields."""
    conn.commit()  # Commit errors must reach the API before it sends success.
    for wanted in expected:
        stored = fetch_one(conn, "SELECT * FROM skill_kb_bindings WHERE skill_id = %s AND doc_id = %s",
                           (skill_id, wanted["doc_id"]))
        fields = ("binding_id", "skill_id", "doc_id", "binding_scope", "enabled", "priority", "binding_role")
        if not stored or any(stored.get(key) != wanted.get(key) for key in fields if key in wanted):
            raise ValueError("binding_persistence_failed")


def _assert_binding_not_required_by_published_workflow(
    conn, *, skill_id: str, doc_id: str, action: str
) -> None:
    """Block a change that would empty a published Workflow's knowledge scope.

    A published ``general_workflow_v2`` Version reaches its frozen documents
    through this Skill-level ``binding_role=reference`` row.  Deleting it,
    disabling it or moving it to another role all have the same effect at run
    time, so all three are gated the same way.
    """

    from app.services.general_workflow_v2_service import published_workflow_v2_doc_usage

    usage = published_workflow_v2_doc_usage(conn, skill_id=skill_id, doc_id=str(doc_id))
    if not usage:
        return
    versions = ", ".join(
        sorted({str(item.get("version_label") or item["skill_version_id"]) for item in usage})
    )
    raise ValueError(f"binding_in_use_by_published_workflow: {action}: {versions}")


def update_binding(conn, skill_id: str, binding_id: str, *, enabled=None, priority=None) -> dict:
    """Update a binding's enabled/priority. Validates (binding_id, skill_id) ownership."""
    fetch_one(conn, 'SELECT skill_id FROM skills WHERE skill_id=%s FOR UPDATE', (skill_id,))
    row = fetch_one(
        conn,
        "SELECT * FROM skill_kb_bindings WHERE binding_id = %s AND skill_id = %s",
        (binding_id, skill_id),
    )
    if not row:
        raise ValueError(f"binding {binding_id} not found or does not belong to skill {skill_id}")

    if enabled is not None and not enabled and bool(row.get("enabled")):
        # Disabling is equivalent to deleting for a published Workflow's scope.
        _assert_binding_not_required_by_published_workflow(
            conn, skill_id=skill_id, doc_id=row["doc_id"], action="disable",
        )

    updates, params = [], []
    if enabled is not None:
        updates.append("enabled = %s")
        params.append(enabled)
    if priority is not None:
        updates.append("priority = %s")
        params.append(priority)
    if not updates:
        return dict(row)

    params.append(binding_id)
    execute(
        conn,
        f"UPDATE skill_kb_bindings SET {', '.join(updates)} WHERE binding_id = %s",
        tuple(params),
    )
    from app.services.trigraph_orchestrator import _check_graph_domain_drift
    _check_graph_domain_drift(conn, row["doc_id"])

    result = dict(row)
    if enabled is not None:
        result["enabled"] = enabled
    if priority is not None:
        result["priority"] = priority
    return result


def delete_binding(conn, skill_id: str, binding_id: str) -> dict:
    """Delete a binding. Validates (binding_id, skill_id) ownership."""
    fetch_one(conn, 'SELECT skill_id FROM skills WHERE skill_id=%s FOR UPDATE', (skill_id,))
    row = fetch_one(
        conn,
        "SELECT * FROM skill_kb_bindings WHERE binding_id = %s AND skill_id = %s",
        (binding_id, skill_id),
    )
    if not row:
        raise ValueError(f"binding {binding_id} not found or does not belong to skill {skill_id}")

    _assert_binding_not_required_by_published_workflow(
        conn, skill_id=skill_id, doc_id=row["doc_id"], action="delete",
    )

    execute(conn, "DELETE FROM skill_kb_bindings WHERE binding_id = %s", (binding_id,))

    from app.services.trigraph_orchestrator import _check_graph_domain_drift
    _check_graph_domain_drift(conn, row["doc_id"])

    return dict(row)
