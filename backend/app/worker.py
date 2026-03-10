"""ARQ worker for asynchronous review processing.

Usage:
    arq app.worker.WorkerSettings
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any
from urllib.parse import urlparse

from arq.connections import RedisSettings

from app.core.config import get_settings
from app.core.database import execute, fetch_one, get_conn
from app.graph.profile_router import run_engine_workflow
from app.graph.progress import ProgressCallback, ProgressEvent, push_complete, push_error, push_event
from app.services.review_service import _build_workflow_state

logger = logging.getLogger(__name__)


async def run_review_workflow(ctx: dict[str, Any], run_id: str) -> dict[str, Any]:
    """Execute the full review workflow asynchronously.

    This runs in the ARQ worker process, outside the HTTP request lifecycle.
    """
    logger.info("Starting review workflow for run_id=%s", run_id)

    def _execute_sync(rid: str) -> dict[str, Any]:
        def _callback(event: ProgressEvent) -> None:
            push_event(rid, event)

        with get_conn() as conn:
            run_row = fetch_one(conn, "SELECT engine_profile FROM review_runs WHERE run_id = %s", (rid,))
            engine_profile = (run_row or {}).get("engine_profile") or "medical_strict"
            state = _build_workflow_state(conn, rid)
            try:
                final_state = run_engine_workflow(engine_profile, conn, state, progress_callback=_callback)
                conn.commit()
                result = {
                    "run_id": rid,
                    "status": final_state.get("status", "failed"),
                    "final_outcome": final_state.get("final_outcome", "normal"),
                }
                push_complete(rid, result["status"])
                return result
            except Exception as exc:
                try:
                    execute(
                        conn,
                        "UPDATE review_runs SET status = %s, error_text = %s WHERE run_id = %s",
                        ("failed", str(exc)[:500], rid),
                    )
                    conn.commit()
                except Exception:
                    logger.exception("Failed to mark run_id=%s as failed in DB", rid)
                push_error(rid, str(exc)[:500])
                raise

    # Run the synchronous workflow in a thread to not block the event loop
    loop = asyncio.get_event_loop()
    result = await loop.run_in_executor(None, _execute_sync, run_id)

    logger.info(
        "Completed review workflow for run_id=%s status=%s",
        run_id,
        result.get("status"),
    )
    return result


async def index_kb_document(ctx: dict[str, Any], doc_id: str, stored_path: str) -> dict[str, Any]:
    """Index a KB document asynchronously via ARQ."""
    logger.info("Starting KB indexing for doc_id=%s", doc_id)

    def _execute_sync(did: str, path: str) -> dict[str, Any]:
        from app.core.config import normalize_stored_path
        from app.services.kb_service import _index_document_chunks
        resolved_path = normalize_stored_path(path)
        with get_conn() as conn:
            chunk_count = _index_document_chunks(conn, doc_id=did, stored_path=resolved_path)
            conn.commit()
            return {"doc_id": did, "chunk_count": chunk_count, "index_status": "success"}

    loop = asyncio.get_event_loop()
    result = await loop.run_in_executor(None, _execute_sync, doc_id, stored_path)
    logger.info("Completed KB indexing for doc_id=%s chunks=%s", doc_id, result.get("chunk_count"))
    return result


class WorkerSettings:
    """ARQ worker configuration."""

    functions = [run_review_workflow, index_kb_document]
    _parsed_url = urlparse(get_settings().redis_url)
    redis_settings = RedisSettings(
        host=_parsed_url.hostname or "127.0.0.1",
        port=_parsed_url.port or 6379,
    )
    max_jobs = 4
    # Keep the health key fresh enough that ingest fallback can treat it as
    # near-real-time worker liveness instead of a stale hourly heartbeat.
    health_check_interval = 10
    job_timeout = 600  # 10 minutes max per review
    retry_jobs = False  # Don't auto-retry failed reviews
