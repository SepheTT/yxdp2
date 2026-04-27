"""V2 declarative pipeline runner: per-case_skill_run driver.

Wraps ``run_compiled_pipeline`` with the registry built by
``build_legacy_graph_step_registry`` and a finding-persistence callback.
Failures in V2 must NOT pollute sibling case_skill_runs and must NOT
auto-fall-back to V1 success — the caller (worker) is expected to catch
``V2RunnerError`` and mark the current case_skill_run as failed.

DB-side isolation: V2 work runs inside a SAVEPOINT so a mid-pipeline failure
(e.g. ``psycopg.errors.InFailedSqlTransaction``) can be rolled back without
poisoning the worker's outer transaction. After V2RunnerError the caller can
still call ``mark_case_skill_run_terminal`` on the same connection.
"""

from __future__ import annotations

import logging
from typing import Any

from app.skills_runtime.dispatch import (
    EXECUTION_PATH_V2_DECLARATIVE,
    V2RouteDecision,
)
from app.skills_runtime.pipeline_runner import (
    PipelineExecutionContext,
    build_legacy_graph_step_registry,
    run_compiled_pipeline,
)
from app.skills_runtime.v2_persistence import persist_v2_findings


logger = logging.getLogger(__name__)

_V2_SAVEPOINT_NAME = "v2_run_savepoint"


class V2RunnerError(RuntimeError):
    """Raised when the V2 declarative runner fails for one case_skill_run."""


def _supports_savepoint(conn: Any) -> bool:
    """Distinguish a real DB connection from test stubs (``object()``)."""
    return conn is not None and hasattr(conn, "execute")


def _open_savepoint(conn: Any) -> bool:
    """Open the V2 savepoint. Raises V2RunnerError if it fails on a real conn.

    A failure here means the connection is in an unknown state — continuing
    the V2 pipeline would silently drop the sibling-isolation guarantee.
    Fail closed so the caller (worker) can mark this case_skill_run failed
    with a fresh transaction.
    """
    if not _supports_savepoint(conn):
        return False
    try:
        conn.execute(f"SAVEPOINT {_V2_SAVEPOINT_NAME}")
        return True
    except Exception as exc:
        logger.exception("V2 driver failed to open SAVEPOINT %s", _V2_SAVEPOINT_NAME)
        raise V2RunnerError(
            f"V2 driver could not establish DB savepoint: {exc}"
        ) from exc


def _rollback_savepoint(conn: Any) -> None:
    if not _supports_savepoint(conn):
        return
    try:
        conn.execute(f"ROLLBACK TO SAVEPOINT {_V2_SAVEPOINT_NAME}")
    except Exception:
        logger.exception("V2 driver failed to ROLLBACK TO SAVEPOINT %s", _V2_SAVEPOINT_NAME)
    try:
        conn.execute(f"RELEASE SAVEPOINT {_V2_SAVEPOINT_NAME}")
    except Exception:
        logger.exception("V2 driver failed to RELEASE SAVEPOINT %s after rollback", _V2_SAVEPOINT_NAME)


def _release_savepoint(conn: Any) -> None:
    """Release the V2 savepoint after a successful run. Raises V2RunnerError
    if release fails — at that point the V2 writes are in an undefined commit
    state and we should not pretend success."""
    if not _supports_savepoint(conn):
        return
    try:
        conn.execute(f"RELEASE SAVEPOINT {_V2_SAVEPOINT_NAME}")
    except Exception as exc:
        logger.exception("V2 driver failed to RELEASE SAVEPOINT %s after success", _V2_SAVEPOINT_NAME)
        raise V2RunnerError(
            f"V2 driver could not release DB savepoint: {exc}"
        ) from exc


def _v2_status_from_state(state: dict[str, Any]) -> str:
    """Mirror finalize_run's status semantics so V2 can't pass off blocked or
    error states as 'success'."""
    errors = state.get("errors") or []
    flags = state.get("flags") or {}
    if errors:
        return "failed"
    if flags.get("blocked"):
        return "blocked"
    return "success"


def _should_halt(state: dict[str, Any]) -> bool:
    errors = state.get("errors") or []
    flags = state.get("flags") or {}
    return bool(errors) or bool(flags.get("blocked"))


def execute_v2_declarative(
    conn: Any,
    state: dict[str, Any],
    *,
    decision: V2RouteDecision,
) -> dict[str, Any]:
    """Drive a single case_skill_run through the declarative V2 pipeline."""
    if not decision.use_v2 or decision.plan is None:
        raise V2RunnerError("execute_v2_declarative called without a v2 decision")

    case_skill_run = state.get("current_case_skill_run") or {}
    review_run_id = str(state.get("run_id") or "")
    case_skill_run_id = str(
        case_skill_run.get("case_skill_run_id")
        or state.get("current_case_skill_run_id")
        or ""
    )
    skill_id = str(state.get("current_skill_id") or "")
    capability_type = str(
        state.get("current_capability_type") or decision.plan.capability_type or ""
    )

    if not case_skill_run_id:
        raise V2RunnerError("V2 driver requires current_case_skill_run_id on state")
    if not review_run_id:
        raise V2RunnerError("V2 driver requires run_id on state")

    context = PipelineExecutionContext(
        conn=conn,
        review_run_id=review_run_id,
        case_skill_run_id=case_skill_run_id,
        skill_id=skill_id,
        capability_type=capability_type,
    )

    def _persist(state_payload: dict[str, Any]) -> None:
        persist_v2_findings(conn, state_payload)

    registry = build_legacy_graph_step_registry(conn, persist_findings=_persist)

    savepoint_active = _open_savepoint(conn)
    try:
        final_state = run_compiled_pipeline(
            decision.plan,
            state,
            context=context,
            registry=registry,
            halt_after_step=_should_halt,
        )
    except Exception as exc:
        if savepoint_active:
            _rollback_savepoint(conn)
        logger.exception(
            "V2 declarative pipeline failed for case_skill_run_id=%s skill_id=%s",
            case_skill_run_id,
            skill_id,
        )
        raise V2RunnerError(
            f"V2 declarative pipeline failed for case_skill_run {case_skill_run_id}: {exc}"
        ) from exc

    # Honor V1's blocked/error short-circuit semantics. Any flags.blocked or
    # state.errors that survived the pipeline must surface as a non-success
    # status so the worker marks this case_skill_run failed.
    derived_status = _v2_status_from_state(final_state)
    if derived_status != "success":
        if savepoint_active:
            _rollback_savepoint(conn)
        logger.warning(
            "V2 declarative pipeline halted with status=%s for case_skill_run_id=%s",
            derived_status,
            case_skill_run_id,
        )
        raise V2RunnerError(
            f"V2 pipeline halted with status={derived_status} (errors={final_state.get('errors')!r}, "
            f"blocked={(final_state.get('flags') or {}).get('blocked')!r})"
        )

    if savepoint_active:
        _release_savepoint(conn)

    final_state["status"] = "success"
    final_state["execution_path"] = EXECUTION_PATH_V2_DECLARATIVE
    return final_state
