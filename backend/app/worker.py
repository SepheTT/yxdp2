"""ARQ worker for asynchronous review processing.

Usage:
    arq app.worker.WorkerSettings
"""
from __future__ import annotations

import asyncio
from contextlib import suppress
import logging
from typing import Any

from arq.constants import default_queue_name

try:  # Optional metrics backend with log fallback.
    from prometheus_client import Counter, Histogram, start_http_server
except Exception:  # pragma: no cover - metrics fallback
    Counter = None  # type: ignore[assignment]
    Histogram = None  # type: ignore[assignment]
    start_http_server = None  # type: ignore[assignment]

from app.core.config import get_settings
from app.core.database import execute, get_conn, utc_now_iso
from app.graph.cancellation import ReviewRunCancelled
from app.graph.profile_router import run_engine_workflow
from app.graph.progress import ProgressEvent, push_complete, push_error, push_event
from app.services.review_run_event_service import (
    append_review_run_event,
    list_runs_missing_cancelled_broadcast,
    record_review_cancelled_broadcast,
)
from app.services.review_service import (
    _build_workflow_state,
    claim_review_run_for_execution,
    janitor_cleanup_stale_review_runs,
)
from app.services.sandbox_arq_utils import get_arq_redis_settings
from app.skill_runtime.orchestrator import (
    ensure_initial_case_skill_runs,
    freeze_catalog_snapshot_for_review,
    mark_active_case_skill_runs_terminal,
    mark_case_skill_runs_running,
)

logger = logging.getLogger(__name__)

_WORKER_METRIC_COUNTER = (
    Counter(
        "pharmacy_review_worker_metric_total",
        "Worker metric counter by logical metric name and run scope.",
        ["metric_name", "run_scope"],
    )
    if Counter is not None
    else None
)

_REAPER_CONVERGENCE_HISTOGRAM = (
    Histogram(
        "pharmacy_review_reaper_convergence_runs",
        "Number of stale runs cleaned per reaper loop.",
        ["run_scope"],
        buckets=(0, 1, 2, 5, 10, float("inf")),
    )
    if Histogram is not None
    else None
)

_WORKER_METRICS_SERVER_STARTED = False


def _emit_worker_metric(metric_name: str, count: int, **labels: Any) -> None:
    run_scope = str(labels.get("run_scope") or "unknown")
    metrics_backed = False
    if metric_name == "reaper.convergence_count" and _REAPER_CONVERGENCE_HISTOGRAM is not None:
        _REAPER_CONVERGENCE_HISTOGRAM.labels(run_scope=run_scope).observe(count)
        metrics_backed = True
    elif count > 0 and _WORKER_METRIC_COUNTER is not None:
        _WORKER_METRIC_COUNTER.labels(metric_name=metric_name, run_scope=run_scope).inc(count)
        metrics_backed = True
    label_text = " ".join(f"{key}={value}" for key, value in sorted(labels.items()))
    log = logger.debug if metrics_backed else logger.info
    if label_text:
        log("metric=%s count=%s %s", metric_name, count, label_text)
    else:
        log("metric=%s count=%s", metric_name, count)


def _run_review_reaper_once() -> int:
    settings = get_settings()
    return janitor_cleanup_stale_review_runs(
        max_age_minutes=settings.review_run_stale_running_minutes,
        max_enqueue_minutes=settings.review_run_stale_enqueue_minutes,
    )


def _run_cancelled_broadcast_reconcile_once() -> int:
    with get_conn() as conn:
        missing = list_runs_missing_cancelled_broadcast(conn)
        for row in missing:
            append_review_run_event(
                conn,
                row["run_id"],
                event_type="cancelled_broadcast_loss_acked",
                status="cancelled",
                label="取消广播缺失已对账",
                payload={
                    "type": "cancelled_broadcast_loss_acked",
                    "status": "cancelled",
                    "node": "__broadcast_loss_acked__",
                },
                created_at=row.get("ended_at"),
            )
        if missing:
            conn.commit()

    for row in missing:
        _emit_worker_metric("sse.loss.incident", 1, run_scope="case")
        logger.warning(
            "review-worker reconcile: missing cancelled_broadcast marker for run_id=%s ended_at=%s",
            row.get("run_id"),
            row.get("ended_at"),
        )
    return len(missing)


async def _review_reaper_loop(ctx: dict[str, Any]) -> None:
    settings = get_settings()
    interval = max(5, int(settings.review_run_reaper_interval_seconds))
    while True:
        await asyncio.sleep(interval)
        try:
            loop = asyncio.get_running_loop()
            cleaned = await loop.run_in_executor(None, _run_review_reaper_once)
            _emit_worker_metric("reaper.convergence_count", cleaned, run_scope="case")
            if cleaned:
                logger.info("review-worker reaper: processed %d stale review runs", cleaned)
            await loop.run_in_executor(None, _run_cancelled_broadcast_reconcile_once)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("review-worker reaper loop failed")


async def _review_worker_startup(ctx: dict[str, Any]) -> None:
    global _WORKER_METRICS_SERVER_STARTED
    settings = get_settings()
    if (
        not _WORKER_METRICS_SERVER_STARTED
        and start_http_server is not None
        and int(settings.worker_metrics_port) > 0
    ):
        try:
            start_http_server(int(settings.worker_metrics_port))
            _WORKER_METRICS_SERVER_STARTED = True
            logger.info("review-worker metrics server listening on port %s", settings.worker_metrics_port)
        except OSError:
            logger.exception(
                "failed to start review-worker metrics server on port %s; "
                "if multiple review-worker processes share one network namespace, "
                "assign distinct WORKER_METRICS_PORT values or disable extra replicas with WORKER_METRICS_PORT=0",
                settings.worker_metrics_port,
            )
        except Exception:
            logger.exception("failed to start review-worker metrics server on port %s", settings.worker_metrics_port)
    try:
        cleaned = _run_review_reaper_once()
        _emit_worker_metric("reaper.convergence_count", cleaned, run_scope="case")
        if cleaned:
            logger.info("review-worker startup cleanup: processed %d stale review runs", cleaned)
        _run_cancelled_broadcast_reconcile_once()
    except Exception:
        logger.exception("review-worker startup cleanup failed")
    ctx["review_reaper_task"] = asyncio.create_task(_review_reaper_loop(ctx))


async def _review_worker_shutdown(ctx: dict[str, Any]) -> None:
    task = ctx.get("review_reaper_task")
    if task is None:
        return
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


def _execute_review_workflow_sync(rid: str) -> dict[str, Any]:
    def _callback(event: ProgressEvent) -> None:
        push_event(rid, event)
        append_review_run_event(
            conn,
            rid,
            event_type=event.status or "progress",
            status=event.status or "progress",
            label=event.label or event.node,
            detail=event.detail,
            payload=event.to_dict(),
        )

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
        selected_skills = state.get("selected_skills") or []
        case_skill_runs: list[dict[str, Any]] = []
        try:
            if selected_skills:
                catalog_hash = freeze_catalog_snapshot_for_review(conn, rid)
                case_skill_runs = ensure_initial_case_skill_runs(
                    conn,
                    rid,
                    selected_skills,
                    catalog_hash=catalog_hash,
                )
                case_skill_run_ids = [
                    str(row.get("case_skill_run_id") or "")
                    for row in case_skill_runs
                    if row.get("case_skill_run_id")
                ]
                if case_skill_run_ids:
                    mark_case_skill_runs_running(conn, case_skill_run_ids)
                    for row in case_skill_runs:
                        append_review_run_event(
                            conn,
                            rid,
                            event_type="skill_started",
                            status="running",
                            label="技能开始运行",
                            payload={
                                "type": "skill_started",
                                "status": "running",
                                "case_skill_run_id": row.get("case_skill_run_id"),
                                "skill_id": row.get("skill_id"),
                                "capability_type": row.get("capability_type"),
                                "sequence_no": row.get("sequence_no"),
                                "attempt_no": row.get("attempt_no"),
                            },
                        )
                    conn.commit()
            final_state = run_engine_workflow(engine_profile, conn, state, progress_callback=_callback)
            if selected_skills:
                workflow_status = str(final_state.get("status") or "failed")
                case_status = "succeeded" if workflow_status == "success" else "failed"
                mark_active_case_skill_runs_terminal(
                    conn,
                    rid,
                    status=case_status,
                    error_text=None if case_status == "succeeded" else workflow_status,
                )
                for row in case_skill_runs:
                    append_review_run_event(
                        conn,
                        rid,
                        event_type="skill_succeeded" if case_status == "succeeded" else "skill_failed",
                        status=case_status,
                        label="技能运行完成" if case_status == "succeeded" else "技能运行失败",
                        payload={
                            "type": "skill_succeeded" if case_status == "succeeded" else "skill_failed",
                            "status": case_status,
                            "case_skill_run_id": row.get("case_skill_run_id"),
                            "skill_id": row.get("skill_id"),
                            "capability_type": row.get("capability_type"),
                            "sequence_no": row.get("sequence_no"),
                            "attempt_no": row.get("attempt_no"),
                        },
                    )
            append_review_run_event(
                conn,
                rid,
                event_type="complete",
                status=str(final_state.get("status") or "success"),
                label="已完成",
                payload={
                    "type": "complete",
                    "status": str(final_state.get("status") or "success"),
                    "node": "__complete__",
                },
            )
            conn.commit()
            result = {
                "run_id": rid,
                "status": final_state.get("status", "failed"),
                "final_outcome": final_state.get("final_outcome", "normal"),
            }
            push_complete(rid, result["status"])
            return result
        except ReviewRunCancelled:
            cancelled_at = utc_now_iso()
            if selected_skills:
                mark_active_case_skill_runs_terminal(
                    conn,
                    rid,
                    status="cancelled",
                    error_text="review_cancelled",
                )
            execute(
                conn,
                """
                UPDATE review_runs
                SET status = %s,
                    ended_at = %s
                WHERE run_id = %s
                  AND status NOT IN (%s, %s, %s, %s)
                """,
                ("cancelled", cancelled_at, rid, "success", "failed", "blocked", "cancelled"),
            )
            append_review_run_event(
                conn,
                rid,
                event_type="cancelled",
                status="cancelled",
                label="已取消",
                payload={
                    "type": "complete",
                    "status": "cancelled",
                    "node": "__complete__",
                },
            )
            record_review_cancelled_broadcast(conn, rid, created_at=cancelled_at)
            conn.commit()
            push_complete(rid, "cancelled")
            return {"run_id": rid, "status": "cancelled", "reason": "cancel_requested"}
        except Exception as exc:
            try:
                # Use a fresh connection here because workflow DB errors can leave
                # the primary transaction aborted until rollback.
                with get_conn() as err_conn:
                    if selected_skills:
                        mark_active_case_skill_runs_terminal(
                            err_conn,
                            rid,
                            status="failed",
                            error_text=str(exc)[:500],
                        )
                    execute(
                        err_conn,
                        "UPDATE review_runs SET status = %s, error_text = %s WHERE run_id = %s",
                        ("failed", str(exc)[:500], rid),
                    )
                    append_review_run_event(
                        err_conn,
                        rid,
                        event_type="error",
                        status="failed",
                        label="运行失败",
                        detail=str(exc)[:500],
                        payload={
                            "type": "error",
                            "status": "error",
                            "node": "__error__",
                            "detail": str(exc)[:500],
                        },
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
    # Use the shared parser so prod Redis URLs with passwords / DB index / TLS
    # are handled exactly the same way as other ARQ workers.
    redis_settings = get_arq_redis_settings()
    max_jobs = 4
    # Keep the health key fresh enough that ingest fallback can treat it as
    # near-real-time worker liveness instead of a stale hourly heartbeat.
    health_check_interval = 10
    job_timeout = 1800  # 30 minutes max per review
    retry_jobs = False  # Don't auto-retry failed reviews
    queue_name = default_queue_name
    allow_abort_jobs = True
    on_startup = _review_worker_startup
    on_shutdown = _review_worker_shutdown
