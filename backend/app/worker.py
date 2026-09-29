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
    TERMINAL_CASE_SKILL_RUN_STATUSES,
    ensure_initial_case_skill_runs,
    freeze_catalog_snapshot_for_review,
    mark_active_case_skill_runs_terminal,
    mark_case_skill_run_execution_path,
    mark_case_skill_runs_running,
    mark_case_skill_run_terminal,
    persist_review_aggregate_status,
)
from app.skills_runtime.dispatch import should_use_v2_runner
from app.skills_runtime.v2_driver import V2RunnerError, execute_v2_declarative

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


def _run_sandbox_resource_janitor_once() -> dict[str, Any]:
    from app.services.sandbox_resource_janitor import janitor_cleanup_sandbox_resources

    with get_conn() as conn:
        result = janitor_cleanup_sandbox_resources(conn)
        conn.commit()
        return result


def _skill_event_payload(event_type: str, status: str, row: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": event_type,
        "status": status,
        "case_skill_run_id": row.get("case_skill_run_id"),
        "skill_id": row.get("skill_id"),
        "capability_type": row.get("capability_type"),
        "sequence_no": row.get("sequence_no"),
        "attempt_no": row.get("attempt_no"),
    }


def _frozen_skill_version_id(
    selected_skills: list[dict[str, Any]] | None,
    skill_id: str,
) -> str | None:
    """Return the frozen skill_version_id for ``skill_id`` from selected_skills.

    Reviews freeze the published skill_version at creation time; the V1
    ``load_skill_version`` graph node honors that pin. V2 dispatch must use
    the same frozen version so a publish or retry between attempts does not
    quietly switch which pipeline_plan we route on.
    """
    if not skill_id or not isinstance(selected_skills, list):
        return None
    for item in selected_skills:
        if not isinstance(item, dict):
            continue
        if str(item.get("skill_id") or "").strip() != skill_id:
            continue
        version_id = str(item.get("skill_version_id") or "").strip()
        if version_id:
            return version_id
    return None


def _load_skill_version_for_dispatch(
    conn: Any,
    skill_id: str,
    *,
    selected_skills: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Load the frozen skill_version for V1/V2 dispatch decisions.

    We only need ``skill_config_json`` (for the declarative pipeline_plan); the
    worker still relies on the V1 ``load_skill_version`` graph node for full
    runtime context. Returning ``None`` lets dispatch fall through to V1.

    Prefers the frozen ``skill_version_id`` recorded on selected_skills (mirrors
    V1 load_skill_version behavior). Falls back to the latest published version
    only when no freeze is on file — which is unusual for v1 reviews but safe
    against legacy rows.

    Note: ``capability_type`` lives on the ``skills`` table, not on
    ``skill_versions`` — dispatch already receives capability_type from the
    case_skill_run row, so we don't need to join here.
    """
    if not skill_id:
        return None
    frozen_version_id = _frozen_skill_version_id(selected_skills, skill_id)
    if frozen_version_id:
        row = fetch_one(
            conn,
            """
            SELECT skill_version_id, skill_id, skill_config_json,
                   runtime_mode, runtime_adapter
              FROM skill_versions
             WHERE skill_version_id = %s
            """,
            (frozen_version_id,),
        )
        if row:
            return dict(row)
    row = fetch_one(
        conn,
        """
        SELECT skill_version_id, skill_id, skill_config_json,
               runtime_mode, runtime_adapter
          FROM skill_versions
         WHERE skill_id = %s AND is_published = 1
         ORDER BY created_at DESC, skill_version_id DESC
         LIMIT 1
        """,
        (skill_id,),
    )
    return dict(row) if row else None


def _state_for_case_skill_run(base_state: dict[str, Any], row: dict[str, Any]) -> dict[str, Any]:
    """Build the per-skill workflow state while preserving review-level context."""
    skill_id = str(row.get("skill_id") or "").strip()
    capability_type = str(row.get("capability_type") or "").strip()
    selected_skills = list(base_state.get("selected_skills") or [])
    selected_snapshot = next(
        (
            dict(item)
            for item in selected_skills
            if isinstance(item, dict) and str(item.get("skill_id") or "").strip() == skill_id
        ),
        {},
    )
    review_type = str(selected_snapshot.get("review_type") or "").strip()

    state = dict(base_state)
    state["selected_skills"] = selected_skills
    state["current_case_skill_run"] = dict(row)
    state["current_case_skill_run_id"] = row.get("case_skill_run_id")
    state["current_skill_id"] = skill_id
    state["current_capability_type"] = capability_type
    if review_type:
        state["review_types"] = [review_type]
    runtime_options = dict(base_state.get("runtime_options") or {})
    if skill_id:
        runtime_options["selected_skill_ids"] = [skill_id]
    state["runtime_options"] = runtime_options
    return state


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
        cleaned = _run_review_reaper_once()
        _emit_worker_metric("reaper.convergence_count", cleaned, run_scope="case")
        if cleaned:
            logger.info("review-worker startup cleanup: processed %d stale review runs", cleaned)
        _run_cancelled_broadcast_reconcile_once()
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
    ctx["review_reaper_task"] = asyncio.create_task(_review_reaper_loop(ctx))
    ctx["sandbox_resource_janitor_task"] = asyncio.create_task(_sandbox_resource_janitor_loop(ctx))
    ctx["nl_authoring_ops_task"] = asyncio.create_task(_nl_authoring_ops_loop(ctx))


async def _review_worker_shutdown(ctx: dict[str, Any]) -> None:
    for key in ("review_reaper_task", "sandbox_resource_janitor_task", "nl_authoring_ops_task"):
        task = ctx.get(key)
        if task is None:
            continue
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


def _record_live_progress_event(run_id: str, event: ProgressEvent) -> None:
    """Persist progress outside the long-running workflow transaction."""

    try:
        with get_conn() as event_conn:
            append_review_run_event(
                event_conn,
                run_id,
                event_type=event.status or "progress",
                status=event.status or "progress",
                label=event.label or event.node,
                detail=event.detail,
                payload=event.to_dict(),
            )
            event_conn.commit()
    except Exception:
        logger.exception("Failed to append live review progress event for run_id=%s", run_id)


def _execute_review_workflow_sync(rid: str) -> dict[str, Any]:
    def _callback(event: ProgressEvent) -> None:
        push_event(rid, event)
        _record_live_progress_event(rid, event)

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
        run_purpose = str(claim.get("run_purpose") or "production_review").strip().lower()
        is_authoring_dryrun = run_purpose == "authoring_dryrun"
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
                final_state: dict[str, Any] = {"status": "success", "final_outcome": "normal"}
                for row in case_skill_runs:
                    case_skill_run_id = str(row.get("case_skill_run_id") or "")
                    if not case_skill_run_id:
                        continue
                    if str(row.get("status") or "") in TERMINAL_CASE_SKILL_RUN_STATUSES:
                        continue
                    mark_case_skill_runs_running(conn, [case_skill_run_id])
                    append_review_run_event(
                        conn,
                        rid,
                        event_type="skill_started",
                        status="running",
                        label="技能开始运行",
                        payload=_skill_event_payload("skill_started", "running", row),
                    )
                    conn.commit()

                    skill_state = _state_for_case_skill_run(state, row)
                    skill_version_row = _load_skill_version_for_dispatch(
                        conn,
                        str(row.get("skill_id") or ""),
                        selected_skills=selected_skills,
                    )
                    dispatch_settings = None
                    if is_authoring_dryrun:
                        # NL authoring dryrun forces V2 path: temporarily flip
                        # v2_runner_enabled and add this skill_id to the allowlist
                        # for this single dispatch call. dataclasses.replace yields
                        # a new Settings frozen instance — the worker's process-wide
                        # cached settings are untouched.
                        base = get_settings()
                        sid = str(row.get("skill_id") or "")
                        allow = tuple(set(getattr(base, "v2_runner_skill_allowlist", ()) or ()) | {sid})
                        dispatch_settings = dataclasses.replace(
                            base,
                            v2_runner_enabled=True,
                            v2_runner_skill_allowlist=allow,
                        )
                    decision = should_use_v2_runner(
                        skill_id=str(row.get("skill_id") or ""),
                        capability_type=str(row.get("capability_type") or ""),
                        skill_version=skill_version_row,
                        settings=dispatch_settings,
                    )
                    case_error_text: str | None = None
                    v2_runner_error_seen = False
                    v2_runner_blocked = False
                    if is_authoring_dryrun and not decision.use_v2:
                        # Authoring dryrun MUST run on V2. If dispatch rejects (e.g.
                        # invalid pipeline_plan, missing handler), fail fast and
                        # never fall back to V1 — the whole point of dryrun is to
                        # validate the V2 path the production publish will use.
                        mark_case_skill_run_execution_path(
                            conn, case_skill_run_id, "v2_declarative"
                        )
                        conn.commit()
                        case_error_text = (
                            f"v2_declarative_dispatch_rejected: {decision.reason or 'unknown'}"
                        )
                        workflow_status = "failed"
                        final_state = {
                            "status": "failed",
                            "execution_path": "v2_declarative",
                        }
                        v2_runner_error_seen = True
                        v2_runner_blocked = False
                    else:
                        mark_case_skill_run_execution_path(
                            conn, case_skill_run_id, decision.execution_path
                        )
                        conn.commit()
                        if decision.use_v2:
                            try:
                                v2_capability_type = str(
                                    row.get("capability_type")
                                    or getattr(decision.plan, "capability_type", "")
                                    or ""
                                ).strip()
                                v2_progress_callback = (
                                    _callback if v2_capability_type == "chart_qc" else None
                                )
                                final_state = execute_v2_declarative(
                                    conn,
                                    skill_state,
                                    decision=decision,
                                    progress_callback=v2_progress_callback,
                                )
                                workflow_status = str(final_state.get("status") or "failed")
                            except V2RunnerError as exc:
                                logger.exception(
                                    "V2 declarative runner failed for case_skill_run_id=%s; "
                                    "isolating failure to this skill (no V1 fallback).",
                                    case_skill_run_id,
                                )
                                workflow_status = "failed"
                                case_error_text = f"v2_declarative: {exc}"
                                final_state = {"status": "failed", "execution_path": decision.execution_path}
                                v2_runner_error_seen = True
                                v2_runner_blocked = (
                                    getattr(exc, "derived_status", "failed") == "blocked"
                                )
                        else:
                            final_state = run_engine_workflow(
                                engine_profile, conn, skill_state, progress_callback=_callback
                            )
                            workflow_status = str(final_state.get("status") or "failed")
                    case_status = "succeeded" if workflow_status == "success" else "failed"
                    if v2_runner_error_seen and v2_runner_blocked:
                        # V2 ended in blocked status: v2_driver RELEASEd the
                        # savepoint, so audit_persist / persist_finding /
                        # finalize_run writes are pending in the primary
                        # conn's outer transaction (matching V1's
                        # blocked_*->finalize edges). Mark terminal IN the
                        # same transaction — the existing append_event +
                        # conn.commit() block below makes the V2 writes,
                        # qc_run terminal mark, and review_run_event row
                        # commit atomically. Committing first and then
                        # marking would leave a window where review_runs is
                        # blocked but qc_run is still running on a process
                        # crash, and the run never gets re-claimed
                        # (claim_review_run_for_execution only picks up
                        # queued rows).
                        try:
                            mark_case_skill_run_terminal(
                                conn,
                                case_skill_run_id,
                                status=case_status,
                                error_text=case_error_text or workflow_status,
                            )
                        except Exception:
                            # Mark failed mid-transaction: roll back so V2
                            # writes don't ship without a terminal qc_run
                            # row, then mark on a fresh conn so the
                            # case_skill_run still ends up failed (we lose
                            # the blocked-report artifacts but preserve
                            # consistent state).
                            logger.exception(
                                "V2 blocked-path: mark_case_skill_run_terminal failed mid-tx for "
                                "case_skill_run_id=%s; rolling back V2 writes and falling back to fresh conn",
                                case_skill_run_id,
                            )
                            try:
                                conn.rollback()
                            except Exception:
                                logger.exception(
                                    "V2 blocked-path: rollback after mark failure also raised"
                                )
                            try:
                                with get_conn() as terminal_conn:
                                    mark_case_skill_run_terminal(
                                        terminal_conn,
                                        case_skill_run_id,
                                        status=case_status,
                                        error_text=case_error_text or workflow_status,
                                    )
                                    terminal_conn.commit()
                            except Exception:
                                logger.exception(
                                    "V2 blocked-path: fresh-conn fallback mark also failed for case_skill_run_id=%s",
                                    case_skill_run_id,
                                )
                    elif v2_runner_error_seen:
                        # V2 ended in failed status: v2_driver ROLLBACKed
                        # the savepoint and the primary conn may be in an
                        # aborted-tx state (e.g. SAVEPOINT itself failed
                        # because of an earlier statement). Mark terminal
                        # on a fresh conn so an aborted primary doesn't
                        # bubble out to the outer fresh-conn handler that
                        # would mark ALL active siblings failed — that
                        # would silently break sibling isolation.
                        try:
                            with get_conn() as terminal_conn:
                                mark_case_skill_run_terminal(
                                    terminal_conn,
                                    case_skill_run_id,
                                    status=case_status,
                                    error_text=case_error_text or workflow_status,
                                )
                                terminal_conn.commit()
                        except Exception:
                            logger.exception(
                                "V2 driver fallback: failed to mark case_skill_run_id=%s terminal on fresh conn",
                                case_skill_run_id,
                            )
                        # Clear any aborted-tx state on the primary conn
                        # so subsequent siblings can use it.
                        try:
                            conn.rollback()
                        except Exception:
                            logger.exception(
                                "V2 driver fallback: failed to rollback primary conn after V2RunnerError"
                            )
                    else:
                        mark_case_skill_run_terminal(
                            conn,
                            case_skill_run_id,
                            status=case_status,
                            error_text=(
                                None
                                if case_status == "succeeded"
                                else (case_error_text or workflow_status)
                            ),
                        )
                    append_review_run_event(
                        conn,
                        rid,
                        event_type="skill_succeeded" if case_status == "succeeded" else "skill_failed",
                        status=case_status,
                        label="技能运行完成" if case_status == "succeeded" else "技能运行失败",
                        payload=_skill_event_payload(
                            "skill_succeeded" if case_status == "succeeded" else "skill_failed",
                            case_status,
                            row,
                        ),
                    )
                    conn.commit()
                aggregate_status = persist_review_aggregate_status(conn, rid)
                final_state["status"] = aggregate_status
            else:
                final_state = run_engine_workflow(engine_profile, conn, state, progress_callback=_callback)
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
            with suppress(Exception):
                conn.rollback()
            with get_conn() as cancel_conn:
                if selected_skills:
                    mark_active_case_skill_runs_terminal(
                        cancel_conn,
                        rid,
                        status="cancelled",
                        error_text="review_cancelled",
                    )
                execute(
                    cancel_conn,
                    """
                    UPDATE review_runs
                    SET status = %s,
                        ended_at = %s
                    WHERE run_id = %s
                      AND status NOT IN (%s, %s, %s, %s, %s)
                    """,
                    ("cancelled", cancelled_at, rid, "success", "partial_failed", "failed", "blocked", "cancelled"),
                )
                append_review_run_event(
                    cancel_conn,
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
                record_review_cancelled_broadcast(cancel_conn, rid, created_at=cancelled_at)
                cancel_conn.commit()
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
    """ARQ worker configuration — review workflow + legacy KB drain.

    New KB ingest jobs prefer the dedicated arq:kb_ingest queue (kb_worker.py),
    but upload paths can still fall back to the default queue for deployments
    that only run this worker. Keep the KB handler here for that compatibility
    path and to drain any older default-queue KB jobs.
    """

    functions = [
        run_patient_record_identity,
        run_source_qa_job,
        run_review_workflow,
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
