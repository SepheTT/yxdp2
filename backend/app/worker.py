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
from app.core.database import execute, get_conn
from app.graph.profile_router import run_engine_workflow
from app.graph.progress import ProgressEvent, push_complete, push_error, push_event
from app.services.review_service import (
    _build_workflow_state,
    claim_review_run_for_execution,
    janitor_cleanup_stale_review_runs,
)

logger = logging.getLogger(__name__)


async def _review_worker_startup(ctx: dict[str, Any]) -> None:
    del ctx
    try:
        cleaned = janitor_cleanup_stale_review_runs()
        if cleaned:
            logger.info("review-worker startup cleanup: processed %d stale review runs", cleaned)
    except Exception:
        logger.exception("review-worker startup cleanup failed")


def _execute_review_workflow_sync(rid: str) -> dict[str, Any]:
    def _callback(event: ProgressEvent) -> None:
        push_event(rid, event)

    with get_conn() as conn:
        claim = claim_review_run_for_execution(conn, rid)
        if not claim.get("claimed"):
            skip_status = str(claim.get("status") or "missing")
            logger.info(
                "Skipping review workflow for run_id=%s because current status=%s",
                rid,
                skip_status,
            )
            return {
                "run_id": rid,
                "status": "skipped",
                "reason": f"already_{skip_status}",
            }

        engine_profile = str(claim.get("engine_profile") or "medical_strict")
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
                # Use a fresh connection here because workflow DB errors can leave
                # the primary transaction aborted until rollback.
                with get_conn() as err_conn:
                    execute(
                        err_conn,
                        "UPDATE review_runs SET status = %s, error_text = %s WHERE run_id = %s",
                        ("failed", str(exc)[:500], rid),
                    )
                    err_conn.commit()
            except Exception:
                logger.exception("Failed to mark run_id=%s as failed in DB", rid)
            push_error(rid, str(exc)[:500])
            raise


async def run_review_workflow(ctx: dict[str, Any], run_id: str) -> dict[str, Any]:
    """Execute the full review workflow asynchronously.

    This runs in the ARQ worker process, outside the HTTP request lifecycle.
    """
    logger.info("Starting review workflow for run_id=%s", run_id)

    # Run the synchronous workflow in a thread to not block the event loop
    loop = asyncio.get_event_loop()
    result = await loop.run_in_executor(None, _execute_review_workflow_sync, run_id)

    logger.info(
        "Completed review workflow for run_id=%s status=%s",
        run_id,
        result.get("status"),
    )
    return result


async def index_kb_document(
    ctx: dict[str, Any],
    doc_id: str,
    stored_path: str = "",
    storage_key: str = "",
) -> dict[str, Any]:
    """Drain handler for legacy KB index jobs still on the default queue.

    During migration, old jobs may still be queued with legacy payloads
    such as (doc_id, stored_path). This handler delegates to the new kb_worker
    implementation, which only needs doc_id.
    """
    from app.kb_worker import index_kb_document as _new_index
    return await _new_index(ctx, doc_id)


class WorkerSettings:
    """ARQ worker configuration — review workflow + legacy KB drain.

    New KB ingest jobs prefer the dedicated arq:kb_ingest queue (kb_worker.py),
    but upload paths can still fall back to the default queue for deployments
    that only run this worker. Keep the KB handler here for that compatibility
    path and to drain any older default-queue KB jobs.
    """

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
    job_timeout = 1800  # 30 minutes max per review
    retry_jobs = False  # Don't auto-retry failed reviews
    on_startup = _review_worker_startup
