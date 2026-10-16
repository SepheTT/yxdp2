"""ARQ worker for asynchronous review processing.

Usage:
    arq app.worker.WorkerSettings
"""
from __future__ import annotations

import asyncio
from contextlib import suppress
import dataclasses
import logging
import time
from typing import Any

from arq import cron
from arq.constants import default_queue_name

try:  # Optional metrics backend with log fallback.
    from prometheus_client import Counter, Histogram, start_http_server
except Exception:  # pragma: no cover - metrics fallback
    Counter = None  # type: ignore[assignment]
    Histogram = None  # type: ignore[assignment]
    start_http_server = None  # type: ignore[assignment]

from app.services.patient_record_identity import (
    run_patient_record_identity, dispatch_patient_record_identities,
)
from app.core.config import get_settings
from app.core.database import execute, fetch_all, fetch_one, get_conn, utc_now_iso
from app.services.sandbox_arq_utils import get_arq_redis_settings

logger = logging.getLogger(__name__)


async def reconcile_content_deployment_job(
    ctx: dict[str, Any], deployment_id: str, generation: int
) -> dict[str, Any]:
    """Poll KB ingest receipts without letting stale generations overwrite state."""
    from app.services.content_deployment_service import reconcile_content_deployment

    with get_conn() as conn:
        result = reconcile_content_deployment(
            conn,
            deployment_id,
            generation=int(generation),
            owner_token=str(ctx.get("job_id") or "") or None,
        )
        conn.commit()
    return result


async def reconcile_pending_content_deployments_job(ctx: dict[str, Any]) -> dict[str, Any]:
    """Lease-based recovery for installing/indexing deployments on the existing worker."""
    del ctx
    from app.services.content_deployment_service import (
        reconcile_content_deployment,
        recover_stale_installing_content_deployment,
    )

    processed: list[dict[str, Any]] = []
    with get_conn() as conn:
        rows = fetch_all(
            conn,
            """SELECT import_id,status,job_generation,job_id
               FROM skill_asset_imports
               WHERE status IN ('installing','indexing')
                 AND (lease_until IS NULL OR lease_until < NOW())
               ORDER BY updated_at LIMIT 20""",
        )
        for row in rows:
            if row.get("status") == "installing":
                result = recover_stale_installing_content_deployment(
                    conn,
                    str(row["import_id"]),
                    generation=int(row.get("job_generation") or 0),
                    owner_token=str(row.get("job_id") or ""),
                )
            else:
                result = reconcile_content_deployment(
                    conn,
                    str(row["import_id"]),
                    generation=int(row.get("job_generation") or 0),
                    owner_token=str(row.get("job_id") or "") or None,
                )
            processed.append({"deployment_id": row["import_id"], "status": result.get("status")})
            conn.commit()
    return {"processed": processed, "count": len(processed)}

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






def _run_sandbox_resource_janitor_once() -> dict[str, Any]:
    from app.services.sandbox_resource_janitor import janitor_cleanup_sandbox_resources

    with get_conn() as conn:
        result = janitor_cleanup_sandbox_resources(conn)
        conn.commit()
        return result












async def _sandbox_resource_janitor_loop(ctx: dict[str, Any]) -> None:
    interval = 300
    while True:
        await asyncio.sleep(interval)
        try:
            loop = asyncio.get_running_loop()
            result = await loop.run_in_executor(None, _run_sandbox_resource_janitor_once)
            if not result.get("docker_available", True):
                logger.warning("sandbox-resource-janitor skipped: %s", result.get("error"))
            elif result.get("removed") or result.get("failed") or result.get("reported"):
                logger.warning(
                    "sandbox-resource-janitor scanned=%s removed=%s failed=%s reported=%s",
                    result.get("scanned"),
                    result.get("removed"),
                    result.get("failed"),
                    result.get("reported"),
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("sandbox resource janitor loop failed")


def _run_nl_authoring_ops_scan_once() -> dict[str, Any]:
    from app.services.skill_normalizer.ops_scan import run_nl_authoring_ops_scan

    return run_nl_authoring_ops_scan()


async def _nl_authoring_ops_loop(ctx: dict[str, Any]) -> None:
    settings = get_settings()
    interval = max(300, int(settings.nl_authoring_alert_scan_interval_seconds))
    while True:
        await asyncio.sleep(interval)
        try:
            loop = asyncio.get_running_loop()
            result = await loop.run_in_executor(None, _run_nl_authoring_ops_scan_once)
            if not result.get("skipped"):
                logger.info(
                    "nl-authoring ops scan: created=%s reminders=%s",
                    result.get("total_created", 0),
                    result.get("total_reminders", 0),
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("nl-authoring ops scan loop failed")


async def _warm_review_worker_reranker(ctx: dict[str, Any], settings: Any) -> None:
    """Warm and score-probe the reranker in the process that executes Agent jobs."""

    reranker_started = time.monotonic()
    try:
        from app.retrieval.reranker import assert_reranker_ready, get_reranker_status

        reranker_status = get_reranker_status(load_model=False)
        if reranker_status.get("enabled"):
            reranker_status = await asyncio.wait_for(
                asyncio.to_thread(assert_reranker_ready, load_model=True),
                timeout=90.0,
            )
        ctx["reranker_readiness"] = {
            "enabled": bool(reranker_status.get("enabled")),
            "loaded": bool(reranker_status.get("loaded")),
            "scoring_ready": bool(reranker_status.get("scoring_ready")),
            "elapsed_ms": round((time.monotonic() - reranker_started) * 1000, 1),
        }
        logger.info("review-worker reranker readiness: %s", ctx["reranker_readiness"])
    except Exception as exc:
        ctx["reranker_readiness"] = {
            "enabled": bool(getattr(settings, "reranker_enabled", False)),
            "loaded": False,
            "scoring_ready": False,
            "elapsed_ms": round((time.monotonic() - reranker_started) * 1000, 1),
            "error": type(exc).__name__,
        }
        logger.exception("review-worker reranker warmup failed; interactive retrieval will degrade")


async def _review_worker_startup(ctx: dict[str, Any]) -> None:
    global _WORKER_METRICS_SERVER_STARTED
    settings = get_settings()
    await _warm_review_worker_reranker(ctx, settings)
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
        sandbox_result = _run_sandbox_resource_janitor_once()
        if not sandbox_result.get("docker_available", True):
            logger.warning("sandbox-resource-janitor startup skipped: %s", sandbox_result.get("error"))
        elif sandbox_result.get("removed") or sandbox_result.get("failed"):
            logger.warning(
                "sandbox-resource-janitor startup scanned=%s removed=%s failed=%s",
                sandbox_result.get("scanned"),
                sandbox_result.get("removed"),
                sandbox_result.get("failed"),
            )
        ops_result = _run_nl_authoring_ops_scan_once()
        if not ops_result.get("skipped"):
            logger.info(
                "nl-authoring startup ops scan: created=%s reminders=%s",
                ops_result.get("total_created", 0),
                ops_result.get("total_reminders", 0),
            )
    except Exception:
        logger.exception("review-worker startup cleanup failed")
    ctx["sandbox_resource_janitor_task"] = asyncio.create_task(_sandbox_resource_janitor_loop(ctx))
    ctx["nl_authoring_ops_task"] = asyncio.create_task(_nl_authoring_ops_loop(ctx))


async def _review_worker_shutdown(ctx: dict[str, Any]) -> None:
    for key in ("sandbox_resource_janitor_task", "nl_authoring_ops_task"):
        task = ctx.get(key)
        if task is None:
            continue
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task








async def index_kb_document(
    ctx: dict[str, Any],
    doc_id: str,
    stored_path: str = "",
    storage_key: str = "",
    request_id: str | None = None,
) -> dict[str, Any]:
    """Canonical KB fallback handler for installs without a dedicated worker.

    The canonical enqueue contract is ``doc_id + request_id``.  Forward both
    values unchanged so the dedicated and fallback queues enforce the same
    persisted-request safety boundary.  A historical path-shaped second
    argument is deliberately rejected by ``kb_worker`` as an unknown request;
    it must be resubmitted through a current ingest entry point.
    """
    del storage_key
    from app.kb_worker import index_kb_document as _new_index

    canonical_request_id = str(request_id or "").strip()
    positional_candidate = str(stored_path or "").strip()
    if not canonical_request_id and positional_candidate.startswith("dir_"):
        canonical_request_id = positional_candidate
    if canonical_request_id:
        return await _new_index(ctx, doc_id, canonical_request_id)
    return await _new_index(ctx, doc_id)


async def run_llm_capability_health(ctx: dict[str, Any]) -> dict[str, Any]:
    from app.services.llm_health_service import run_daily_capability_health

    with get_conn() as conn:
        result = run_daily_capability_health(conn)
        conn.commit()
        return result


async def purge_llm_call_audit_retention_job(ctx: dict[str, Any]) -> dict[str, int]:
    from app.services.llm_registry_service import purge_llm_call_audit_retention

    with get_conn() as conn:
        result = purge_llm_call_audit_retention(conn)
        conn.commit()
        return result


async def run_agent_runtime_tool_job(ctx: dict[str, Any], invocation_id: str) -> dict[str, Any]:
    """Execute an already-authorized Postgres-owned Agent tool job.

    Registration is unconditional: worker-local ``AGENT_RUNTIME_ENABLED=false``
    disables product routing, not a job that the enabled backend already
    accepted and persisted.
    """

    from app.services.agent_default_tool_executor_service import execute_agent_runtime_tool_job

    return await execute_agent_runtime_tool_job(ctx, invocation_id)


from app.services.source_qa_service import run_source_qa_job, reconcile_source_qa_turns


class WorkerSettings:
    """ARQ worker configuration for current background jobs.

    New KB ingest jobs prefer the dedicated arq:kb_ingest queue (kb_worker.py),
    but upload paths can still fall back to the default queue for deployments
    that only run this worker. Keep the KB handler here for that compatibility
    path and to drain any older default-queue KB jobs.
    """

    functions = [
        run_patient_record_identity,
        run_source_qa_job,
        index_kb_document,
        run_llm_capability_health,
        purge_llm_call_audit_retention_job,
        reconcile_content_deployment_job,
        run_agent_runtime_tool_job,
    ]
    cron_jobs = [
        cron(dispatch_patient_record_identities, second={0, 15, 30, 45}, run_at_startup=True, unique=True),
        cron(reconcile_source_qa_turns, second={0, 15, 30, 45}, unique=True),
        cron(run_llm_capability_health, hour=2, minute=15),
        cron(purge_llm_call_audit_retention_job, hour=3, minute=5),
        cron(
            reconcile_pending_content_deployments_job,
            second={0, 15, 30, 45},
            run_at_startup=True,
            unique=True,
        ),
    ]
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
