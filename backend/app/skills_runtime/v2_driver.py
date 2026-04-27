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
    if not _supports_savepoint(conn):
        return False
    try:
        conn.execute(f"SAVEPOINT {_V2_SAVEPOINT_NAME}")
        return True
    except Exception:
        logger.exception("V2 driver failed to open SAVEPOINT %s", _V2_SAVEPOINT_NAME)
        return False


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
    if not _supports_savepoint(conn):
        return
    try:
        conn.execute(f"RELEASE SAVEPOINT {_V2_SAVEPOINT_NAME}")
    except Exception:
        logger.exception("V2 driver failed to RELEASE SAVEPOINT %s after success", _V2_SAVEPOINT_NAME)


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

    if savepoint_active:
        _release_savepoint(conn)

    final_state.setdefault("status", "success")
    final_state["execution_path"] = EXECUTION_PATH_V2_DECLARATIVE
    return final_state
