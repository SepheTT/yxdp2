"""ARQ worker for KB document parsing and indexing.

Runs on a dedicated queue (arq:kb_ingest) separate from the review workflow
worker, so long-running VLM OCR jobs don't block review tasks.

Usage:
    arq app.kb_worker.KBWorkerSettings
"""
from __future__ import annotations

import asyncio
import threading
import json
import logging
from datetime import datetime, timezone
from typing import Any

from arq.connections import RedisSettings

from app.core.config import get_settings
from app.core.database import execute, fetch_all, fetch_one, get_conn
from app.core.storage import require_local_path

logger = logging.getLogger(__name__)


def _utc_now():
    return datetime.now(timezone.utc)


# ─── Job: index_kb_document ──────────────────────────────────────────


async def index_kb_document(
    ctx: dict[str, Any],
    doc_id: str,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Canonical document ingest for one persisted ingest request.

    The payload is `doc_id + request_id` (D2). A doc-only payload can only come
    from an older single-argument enqueue still sitting in the queue, and it is
    rejected rather than adopted: minting the request here would let a job that
    never passed the request + migration-allowlist audit boundary re-ingest a
    document, which is exactly what that boundary exists to prevent. The
    document keeps its current version and must be re-submitted through an
    entry point that creates and commits a request first.
    """
    effective_request_id = str(request_id or "").strip()
    if not effective_request_id:
        logger.error(
            "Rejecting KB ingest job for doc_id=%s: no request_id. Doc-only ingest jobs are "
            "not adopted; re-submit through an entry point that creates an ingest request.",
            doc_id,
        )
        return {"doc_id": doc_id, "status": "rejected_missing_request_id"}

    logger.info("KB canonical ingest starting doc_id=%s request_id=%s", doc_id, effective_request_id)

    cancel_event = threading.Event()

    def _execute_canonical(did: str, rid: str) -> dict[str, Any]:
        from app.services.canonical_ingest_service import run_canonical_ingest

        with get_conn() as conn:
            return {"doc_id": did, **run_canonical_ingest(conn, request_id=rid, cancel_event=cancel_event)}

    loop = asyncio.get_event_loop()
    try:
        return await loop.run_in_executor(None, _execute_canonical, doc_id, effective_request_id)
    except asyncio.CancelledError:
        cancel_event.set()
        raise


async def legacy_index_kb_document(ctx: dict[str, Any], doc_id: str) -> dict[str, Any]:
    """Pre-convergence parse+index path.

    Retained only so the historical behaviour stays inspectable and testable
    during the migration window; nothing enqueues it. It writes doc-scoped
    chunks with no parse run and must never run against a canonical document.
    """
    logger.info("KB index starting for doc_id=%s", doc_id)

    def _execute_sync(did: str) -> dict[str, Any]:
        from app.parsing.kb_pdf_parser import parse_kb_document
        from app.services.kb_service import _build_document_chunks, _replace_kb_chunk_rows

        with get_conn() as conn:
            # Fetch doc metadata
            row = fetch_one(conn, """
                SELECT d.doc_id, d.doc_title, d.parse_strategy,
                       COALESCE(d.version_label, 'uploaded') AS doc_version,
                       d.visibility_scope, d.owner_user_id, d.source_file_id,
                       d.source_channel,
                       d.doc_type, f.storage_backend, f.storage_key, f.stored_path, f.folder_id,
                       f.file_sha256
                FROM kb_documents d
                JOIN files f ON f.file_id = d.source_file_id
                WHERE d.doc_id = %s
            """, (did,))
            if not row:
                raise ValueError(f"doc_id {did} not found")

            file_path = require_local_path(row)
            parse_strategy = row.get("parse_strategy")

            # ── Phase 1: Parse ──
            execute(conn, """UPDATE kb_documents SET parse_status = 'running',
                status_updated_at = NOW() WHERE doc_id = %s""", (did,))
            conn.commit()

            try:
                parsed = parse_kb_document(
                    file_path,
                    parse_strategy=parse_strategy,
                    trace_context={
                        "doc_id": did,
                        "owner_user_id": row.get("owner_user_id"),
                    },
                )
            except Exception as exc:
                # Parse raised: clear queued index_status for new uploads so the doc
                # isn't stuck as locked; for reparses index_status was never changed
                # so writing 'failed' when it was 'queued' is correct either way.
                execute(conn, """UPDATE kb_documents SET parse_status = 'failed',
                    index_status = CASE WHEN index_status IN ('queued', 'pending') THEN 'failed' ELSE index_status END,
                    active_job_id = NULL, last_parse_error_text = %s,
                    status_updated_at = NOW() WHERE doc_id = %s""",
                    (str(exc)[:500], did))
                conn.commit()
                logger.error("KB parse failed for doc_id=%s: %s", did, exc)
                return {"doc_id": did, "status": "parse_failed"}

            # Check for non-raising failure (e.g. VLM all pages failed)
            if parsed.parse_status == "failed":
                execute(conn, """UPDATE kb_documents SET parse_status = 'failed',
                    index_status = CASE WHEN index_status IN ('queued', 'pending') THEN 'failed' ELSE index_status END,
                    active_job_id = NULL, last_parse_error_text = %s,
                    status_updated_at = NOW() WHERE doc_id = %s""",
                    ("解析引擎返回失败（无可用文本）", did))
                conn.commit()
                logger.warning("KB parse returned failed for doc_id=%s (strategy=%s)", did, parse_strategy)
                return {"doc_id": did, "status": "parse_failed"}

            # Chunk building used to sit outside every try/except. It now also runs the
            # table projection, which can raise, and an escape here would leave the doc
            # stuck at parse_status='running' with active_job_id set.
            try:
                chunks = _build_document_chunks(
                    did,
                    parsed,
                    file_sha256=str(row.get("file_sha256") or ""),
                    parse_strategy=parse_strategy,
                    source_title=str(row.get("doc_title") or ""),
                    file_id=str(row.get("source_file_id") or ""),
                )
            except Exception as exc:
                # A document whose tables could not be projected must fail loudly.
                # Falling back to body-only chunks would drop the tables silently,
                # which is the very defect this projection was added to fix.
                #
                # It is recorded as a *parse* failure on purpose. The local chunks
                # were never replaced, so the previous version is still in kb_chunks,
                # and every index-only path keys on parse_status='success' AND
                # index_status='failed' — the manual retry (kb_service retry_kb_index),
                # the batch path, and the automatic startup repair. Leaving that
                # combination behind would let a reindex replay the stale chunks and
                # report success, so the document would silently keep serving content
                # without its tables. Only a full re-parse can produce correct chunks.
                # is_searchable is deliberately left alone, matching the parse-failure
                # branch above. It gates both chat attachment readiness (chat.py:929)
                # and the readable-doc resolution that fronts KB retrieval
                # (library_access_service.py:109) — but the rows already written to
                # retrieval_chunks are not covered by it, so clearing it cannot
                # reliably take the stale remote copy out of service. All it would
                # reliably do is drop a document that was serving fine out of both
                # entry points because a re-parse failed. The previous version stays
                # available until a successful re-parse replaces it, which is the
                # existing contract for every other failure on this path.
                execute(conn, """UPDATE kb_documents SET parse_status = 'failed',
                    index_status = CASE WHEN index_status IN ('queued', 'pending')
                                        THEN 'failed' ELSE index_status END,
                    active_job_id = NULL, last_parse_error_text = %s,
                    status_updated_at = NOW() WHERE doc_id = %s""",
                    (f"分块构建失败（表格结构投影未完成），需重新解析: {str(exc)[:300]}", did))
                conn.commit()
                logger.error("KB chunk build failed for doc_id=%s: %s", did, exc, exc_info=True)
                return {"doc_id": did, "status": "chunk_build_failed"}

            if not chunks:
                # Fallback placeholder so the doc has at least one chunk
                chunks = [{
                    "chunk_id": f"{did}::kb::fallback",
                    "page_no": 1,
                    "paragraph_id": "p1_1_1",
                    "text": "[document-content-unavailable]",
                }]

            # ── Phase 2: Local chunk replacement (savepoint protected) ──
            try:
                execute(conn, "SAVEPOINT kb_chunk_replace", ())
                _replace_kb_chunk_rows(
                    conn,
                    doc_id=did,
                    doc_title=row["doc_title"],
                    doc_version=row["doc_version"],
                    chunks=chunks,
                    visibility_scope=row.get("visibility_scope") or "user",
                    owner_user_id=row.get("owner_user_id"),
                    file_id=row.get("source_file_id"),
                    folder_id=row.get("folder_id"),
                    skip_remote_index=True,  # Phase 3-4 handles remote write separately
                )
                execute(conn, "RELEASE SAVEPOINT kb_chunk_replace", ())
            except Exception as exc:
                execute(conn, "ROLLBACK TO SAVEPOINT kb_chunk_replace", ())
                execute(conn, """UPDATE kb_documents SET parse_status = 'failed',
                    index_status = CASE WHEN index_status IN ('queued', 'pending') THEN 'failed' ELSE index_status END,
                    active_job_id = NULL, last_parse_error_text = %s,
                    status_updated_at = NOW() WHERE doc_id = %s""",
                    (f"chunk replacement failed: {str(exc)[:400]}", did))
                conn.commit()
                logger.error("KB chunk replacement failed for doc_id=%s: %s", did, exc)
                return {"doc_id": did, "status": "chunk_replace_failed"}

            # ── Phase 3-4: Remote index refresh ──
            # Persist parse metadata NOW so it survives even if remote refresh fails.
            # Mark entering remote refresh: is_searchable=false (old remote data about to be deleted)
            # Some parsers return parse_sources=None but encode provenance in a
            # compound parse_status. Extract it for stored metadata.
            parse_sources = parsed.parse_sources
            if not parse_sources and parsed.parse_status and parsed.parse_status != "success":
                from app.core.parse_status_util import decompose_parse_status
                _, parse_sources = decompose_parse_status(parsed.parse_status)
            parse_sources = parse_sources or []
            execute(conn, """UPDATE kb_documents SET parse_status = 'success',
                index_status = 'running', is_searchable = FALSE,
                parse_sources_json = %s, total_pages = %s, ocr_pages = %s,
                parse_failed_pages = %s,
                status_updated_at = NOW() WHERE doc_id = %s""",
                (json.dumps(parse_sources), parsed.total_pages, parsed.ocr_pages,
                 parsed.parse_failed_pages, did))
            conn.commit()

            try:
                from app.retrieval.pg_qdrant_stack import index_kb_chunks
                from app.retrieval.pg_fts import delete_retrieval_chunks_by_doc
                try:
                    from app.retrieval.vector_qdrant import delete_qdrant_by_doc
                except ImportError:
                    delete_qdrant_by_doc = None

                # Step 3: Delete old remote chunks
                delete_retrieval_chunks_by_doc(did)
                if delete_qdrant_by_doc:
                    delete_qdrant_by_doc(did)

                # Step 4: Write new remote chunks (re-index)
                external_payload = _build_external_payload(
                    did, row["doc_title"], row["doc_version"], chunks,
                    row.get("visibility_scope") or "user",
                    row.get("owner_user_id"),
                    row.get("source_file_id"),
                    row.get("folder_id"),
                )
                if external_payload:
                    index_kb_chunks(external_payload)
            except Exception as exc:
                # Index failure: parse succeeded, local chunks updated, but remote broken
                execute(conn, """UPDATE kb_documents SET index_status = 'failed',
                    is_searchable = FALSE, active_job_id = NULL,
                    last_index_error_text = %s,
                    status_updated_at = NOW() WHERE doc_id = %s""",
                    (str(exc)[:500], did))
                conn.commit()
                logger.error("KB remote index failed for doc_id=%s: %s", did, exc)
                return {"doc_id": did, "status": "index_failed", "chunk_count": len(chunks)}

            # ── Tri-Graph (optional, savepoint-isolated) ──
            from app.services.trigraph_orchestrator import maybe_build_trigraph
            doc_type = str(row.get("doc_type") or "unknown")
            bound_row = fetch_one(conn,
                "SELECT 1 AS ok FROM skill_kb_bindings WHERE doc_id = %s"
                " AND (binding_role IS NULL OR binding_role = 'reference') LIMIT 1", (did,))
            maybe_build_trigraph(
                conn,
                doc_id=did,
                doc_type=doc_type,
                chunk_count=len(chunks),
                is_skill_bound=bool(bound_row),
                source_channel=row.get("source_channel"),
            )

            # ── All success (or partial success) ──
            # parse metadata (sources, pages) was already persisted in Phase 3-4 entry
            # Note: graph_status/domain/entity_count are already persisted by maybe_build_trigraph
            _failed_pg = getattr(parsed, "parse_failed_pages", 0) or 0
            _err_text = (
                f"selective OCR: {_failed_pg} pages failed"
                if _failed_pg > 0 else None
            )
            execute(conn, """UPDATE kb_documents SET
                index_status = 'success', is_searchable = TRUE,
                active_job_id = NULL,
                parse_failed_pages = %s,
                last_parse_error_text = %s, last_index_error_text = NULL,
                status_updated_at = NOW()
                WHERE doc_id = %s""",
                (_failed_pg, _err_text, did))

            # Clear fast-path inline context
            if row.get("source_file_id"):
                execute(conn, "UPDATE files SET inline_context = NULL WHERE file_id = %s",
                        (row["source_file_id"],))

            conn.commit()
            logger.info("KB index completed for doc_id=%s chunks=%d", did, len(chunks))
            return {"doc_id": did, "status": "success", "chunk_count": len(chunks)}

    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, _execute_sync, doc_id)


# ─── Job: reindex_kb_document ────────────────────────────────────────


async def reindex_kb_document(
    ctx: dict[str, Any],
    doc_id: str,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Projection repair for one pinned parse run (D2 `projection_repair`).

    Never re-parses and never moves the active pointer: it rebuilds the missing
    remote projection of the run the request names, reading that run's IR only.
    """
    effective_request_id = str(request_id or "").strip()
    if not effective_request_id:
        logger.error(
            "Rejecting KB projection-repair job for doc_id=%s: no request_id. "
            "Doc-only jobs must not mint their own ingest request.",
            doc_id,
        )
        return {"doc_id": doc_id, "status": "rejected_missing_request_id"}

    logger.info("KB projection repair starting doc_id=%s request_id=%s", doc_id, effective_request_id)

    def _execute_repair(did: str, rid: str) -> dict[str, Any]:
        from app.services.canonical_ingest_service import run_canonical_ingest

        with get_conn() as conn:
            return {"doc_id": did, **run_canonical_ingest(conn, request_id=rid)}

    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, _execute_repair, doc_id, effective_request_id)


async def legacy_reindex_kb_document(ctx: dict[str, Any], doc_id: str) -> dict[str, Any]:
    """Pre-convergence index-only retry. Retained for migration inspection only."""
    logger.info("KB reindex starting for doc_id=%s", doc_id)

    def _execute_sync(did: str) -> dict[str, Any]:
        with get_conn() as conn:
            # Mark starting
            execute(conn, """UPDATE kb_documents SET index_status = 'running',
                is_searchable = FALSE, status_updated_at = NOW()
                WHERE doc_id = %s""", (did,))
            conn.commit()

            # Read local chunks
            chunks = fetch_all(conn, """
                SELECT kb_chunk_id, doc_id, chunk_order, page_no, paragraph_id, chunk_text
                FROM kb_chunks WHERE doc_id = %s AND parse_run_id IS NULL ORDER BY chunk_order
            """, (did,))

            if not chunks:
                execute(conn, """UPDATE kb_documents SET index_status = 'failed',
                    is_searchable = FALSE, active_job_id = NULL,
                    last_index_error_text = 'No local chunks found for reindex',
                    status_updated_at = NOW() WHERE doc_id = %s""", (did,))
                conn.commit()
                return {"doc_id": did, "status": "no_chunks"}

            # Fetch doc metadata for external payload
            doc_row = fetch_one(conn, """
                SELECT doc_title, COALESCE(version_label, 'uploaded') AS doc_version,
                       visibility_scope, owner_user_id, source_file_id
                FROM kb_documents WHERE doc_id = %s
            """, (did,))
            folder_id = None
            if doc_row and doc_row.get("source_file_id"):
                file_row = fetch_one(conn, "SELECT folder_id FROM files WHERE file_id = %s",
                                     (doc_row["source_file_id"],))
                folder_id = (file_row or {}).get("folder_id")

            try:
                from app.retrieval.pg_qdrant_stack import index_kb_chunks
                from app.retrieval.pg_fts import delete_retrieval_chunks_by_doc
                try:
                    from app.retrieval.vector_qdrant import delete_qdrant_by_doc
                except ImportError:
                    delete_qdrant_by_doc = None

                # Delete old remote
                delete_retrieval_chunks_by_doc(did)
                if delete_qdrant_by_doc:
                    delete_qdrant_by_doc(did)

                # Write new remote
                external_payload = []
                for chunk in chunks:
                    text = str(chunk.get("chunk_text") or "")
                    chunk_id = str(chunk.get("kb_chunk_id") or "")
                    if not text or not chunk_id:
                        continue
                    external_payload.append({
                        "chunk_id": chunk_id,
                        "source_scope": "kb",
                        "run_id": None,
                        "doc_id": did,
                        "doc_title": (doc_row or {}).get("doc_title") or "unknown",
                        "doc_version": (doc_row or {}).get("doc_version") or "uploaded",
                        "page_no": chunk.get("page_no"),
                        "paragraph_id": chunk.get("paragraph_id"),
                        "text": text,
                        "visibility_scope": (doc_row or {}).get("visibility_scope") or "user",
                        "owner_user_id": (doc_row or {}).get("owner_user_id"),
                        "file_id": (doc_row or {}).get("source_file_id"),
                        "folder_id": folder_id,
                        "lifecycle_status": "active",
                        "is_searchable": True,
                    })
                if external_payload:
                    index_kb_chunks(external_payload)
            except Exception as exc:
                execute(conn, """UPDATE kb_documents SET index_status = 'failed',
                    is_searchable = FALSE, active_job_id = NULL,
                    last_index_error_text = %s,
                    status_updated_at = NOW() WHERE doc_id = %s""",
                    (str(exc)[:500], did))
                conn.commit()
                logger.error("KB reindex failed for doc_id=%s: %s", did, exc)
                return {"doc_id": did, "status": "reindex_failed"}

            # Success
            execute(conn, """UPDATE kb_documents SET index_status = 'success',
                is_searchable = TRUE, active_job_id = NULL,
                last_index_error_text = NULL,
                status_updated_at = NOW() WHERE doc_id = %s""", (did,))
            conn.commit()
            logger.info("KB reindex completed for doc_id=%s chunks=%d", did, len(chunks))
            return {"doc_id": did, "status": "success", "chunk_count": len(chunks)}

    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, _execute_sync, doc_id)


# ─── Helper: build external payload for remote index ─────────────────


def _build_external_payload(
    doc_id, doc_title, doc_version, chunks,
    visibility_scope, owner_user_id, file_id, folder_id,
) -> list[dict]:
    """Build the payload list for index_kb_chunks() from local chunks."""
    payload = []
    for idx, chunk in enumerate(chunks):
        text = str(chunk.get("text", ""))
        # Must match what _replace_kb_chunk_rows wrote locally, or a retrieval hit
        # cannot be resolved back to its kb_chunks row and evidence preview fails
        # closed. The chunk's own id is already doc-scoped (both the chunker prefix
        # and the table projection embed doc_id), so the ordinal is only a fallback
        # for chunks that carry no id at all.
        chunk_id = str(chunk.get("chunk_id") or f"{doc_id}::kb::{idx}")
        if not text:
            continue
        payload.append({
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
        })
    return payload


# ─── Worker Settings ─────────────────────────────────────────────────


async def _kb_worker_startup(ctx: dict) -> None:
    """Run dependency health checks before accepting KB ingest jobs.

    Backend startup is the single automatic owner of KB repair.  Running the
    same repair here races bootstrap and can enqueue duplicate work before seed
    and virtual document rows are stable.
    """
    logger.info("kb-worker starting: running health checks")

    # Check Qdrant availability before accepting jobs
    try:
        import httpx
        s = get_settings()
        qdrant_url = getattr(s, "qdrant_url", "http://127.0.0.1:6333")
        resp = httpx.get(f"{qdrant_url}/healthz", timeout=5)
        if resp.status_code == 200:
            logger.info("kb-worker: Qdrant is healthy at %s", qdrant_url)
        else:
            logger.warning("kb-worker: Qdrant returned status %d at %s — indexing may fail", resp.status_code, qdrant_url)
    except Exception as exc:
        logger.warning("kb-worker: Qdrant not reachable at %s — indexing will fail until Qdrant is available: %s",
                       getattr(get_settings(), "qdrant_url", "unknown"), exc)

class KBWorkerSettings:
    """ARQ worker configuration for KB ingest queue."""

    functions = [index_kb_document, reindex_kb_document]
    # legacy_* are intentionally not registered: nothing may enqueue the
    # pre-convergence unversioned path.
    queue_name = "arq:kb_ingest"
    max_jobs = 2
    job_timeout = 1800  # 30 minutes (VLM worst case ~17 min)
    retry_jobs = False
    health_check_interval = 30
    on_startup = _kb_worker_startup

    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
