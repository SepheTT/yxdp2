"""V2 declarative pipeline runner: per-case_skill_run driver.

Wraps ``run_compiled_pipeline`` with the registry built by
``build_legacy_graph_step_registry`` and a finding-persistence callback.
Failures in V2 must NOT pollute sibling case_skill_runs and must NOT
auto-fall-back to V1 success — the caller (worker) is expected to catch
``V2RunnerError`` and mark the current case_skill_run as failed.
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


class V2RunnerError(RuntimeError):
    """Raised when the V2 declarative runner fails for one case_skill_run."""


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

    try:
        final_state = run_compiled_pipeline(
            decision.plan,
            state,
            context=context,
            registry=registry,
        )
    except Exception as exc:
        logger.exception(
            "V2 declarative pipeline failed for case_skill_run_id=%s skill_id=%s",
            case_skill_run_id,
            skill_id,
        )
        raise V2RunnerError(
            f"V2 declarative pipeline failed for case_skill_run {case_skill_run_id}: {exc}"
        ) from exc

    final_state.setdefault("status", "success")
    final_state["execution_path"] = EXECUTION_PATH_V2_DECLARATIVE
    return final_state
