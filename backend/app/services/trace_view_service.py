from __future__ import annotations

from typing import Any

from app.core.database import loads_json
from app.services.material_blocks.supplements import PRIVATE_KEY, has_supplement_windows, public_projection


PHASE1_TRACE_VERSION = "phase1_v2"


def build_general_run_trace_payload(
    *,
    runtime_mode: str,
    agent_trace: Any = None,
    workflow_trace: Any = None,
    warnings: list[Any] | None = None,
    error_stage: str | None = None,
    convergence_trace: Any = None,
    knowledge_grounding: Any = None,
    result: dict[str, Any] | None = None,
    version: dict[str, Any] | None = None,
    status: str | None = None,
    run_id: str | None = None,
) -> dict[str, Any] | None:
    payload: dict[str, Any] = {
        "trace_version": PHASE1_TRACE_VERSION,
        "run_type": "general",
        "runtime_mode": runtime_mode,
    }
    if isinstance(agent_trace, dict) and PRIVATE_KEY in agent_trace:
        payload[PRIVATE_KEY] = agent_trace[PRIVATE_KEY]
        snapshot = agent_trace.get('document_delivery_snapshot')
        if has_supplement_windows(snapshot):
            # Sealed item reports reauthorize their sources from the private copy.
            payload[PRIVATE_KEY] = {**payload[PRIVATE_KEY], 'document_delivery_snapshot': snapshot}
    agent_trace = public_projection(agent_trace)
    if agent_trace is not None:
        payload["agent_trace"] = agent_trace
    if isinstance(agent_trace, dict) and agent_trace.get("patient_record_report") is not None:
        payload["patient_record_report"] = agent_trace["patient_record_report"]
    if isinstance(agent_trace, dict) and isinstance(agent_trace.get('decision_trial'), dict):
        payload['decision_trial'] = agent_trace['decision_trial']
    if workflow_trace is not None:
        payload["workflow_trace"] = workflow_trace
    if warnings:
        payload["warnings"] = warnings
    if error_stage:
        payload["error_stage"] = error_stage
    # A4b: ECL convergence summary (gate/verifier counts). None for non-ECL runs.
    if convergence_trace is not None:
        payload["evidence_convergence"] = convergence_trace
    # Adopted-source display projection. It is a run result in its own right, so a
    # payload carrying only grounding must survive the emptiness check below (the
    # three base keys stay at 3; grounding makes 4).
    if knowledge_grounding is not None:
        payload["knowledge_grounding"] = knowledge_grounding
    if result is not None or status is not None:
        from app.services.runtime_limit_visibility import safe_trace_visibility
        payload.update(safe_trace_visibility(payload, result=result, status=status, version=version, run_id=run_id))
    if len(payload) <= 3:
        return None
    return payload


def parse_general_run_trace_view(
    row: dict[str, Any],
) -> tuple[Any, Any, str | None, Any, Any]:
    """Returns (agent_trace, workflow_trace, trace_version, evidence_convergence,
    knowledge_grounding).

    A4d (P1-2/P2-2): the 4th element surfaces trace_json.evidence_convergence so the
    detail API can show the ECL gate/verifier summary. It is None for non-ECL runs
    (legacy column fallback also yields None) so callers can omit the field entirely.

    The 5th element surfaces trace_json.knowledge_grounding — the adopted-source
    projection. It is None for runs that never accessed knowledge, and for legacy
    rows that predate the field, so callers omit the field entirely.
    """
    payload = public_projection(loads_json(row.get("trace_json"), None))
    if isinstance(payload, dict):
        return (
            payload.get("agent_trace"),
            payload.get("workflow_trace"),
            str(payload.get("trace_version") or row.get("trace_version") or PHASE1_TRACE_VERSION),
            payload.get("evidence_convergence"),
            payload.get("knowledge_grounding"),
        )

    agent_trace = public_projection(loads_json(row.get("agent_trace_json"), None))
    workflow_trace = public_projection(loads_json(row.get("workflow_trace_json"), None))
    if agent_trace is None and workflow_trace is None:
        return None, None, row.get("trace_version"), None, None
    return (
        agent_trace,
        workflow_trace,
        str(row.get("trace_version") or PHASE1_TRACE_VERSION),
        None,
        None,
    )


def build_review_run_trace_payload(
    *,
    retrieval_trace: Any = None,
    llm_events: Any = None,
    warnings: list[Any] | None = None,
    errors: list[Any] | None = None,
    flags: dict[str, Any] | None = None,
    skill_versions_used: list[Any] | None = None,
    error_stage: str | None = None,
    unit_outcomes: list[dict[str, Any]] | None = None,
    outcome_summary: dict[str, Any] | None = None,
    runtime_diagnostics: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    payload: dict[str, Any] = {
        "trace_version": PHASE1_TRACE_VERSION,
        "run_type": "review",
    }
    if retrieval_trace is not None:
        payload["retrieval_trace"] = retrieval_trace
    if llm_events:
        payload["llm_events"] = llm_events
    if warnings:
        payload["warnings"] = warnings
    if errors:
        payload["errors"] = errors
    if flags:
        payload["flags"] = flags
    if skill_versions_used:
        payload["skill_versions_used"] = skill_versions_used
    if error_stage:
        payload["error_stage"] = error_stage
    if unit_outcomes:
        payload["unit_outcomes"] = unit_outcomes
    if outcome_summary:
        payload["outcome_summary"] = outcome_summary
    if runtime_diagnostics:
        payload["runtime_diagnostics"] = runtime_diagnostics
    if len(payload) <= 2:
        return None
    return payload


def parse_review_run_trace_view(
    run_row: dict[str, Any],
    *,
    audit_row: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    payload = loads_json(run_row.get("trace_json"), None)
    if isinstance(payload, dict):
        return payload, str(payload.get("trace_version") or run_row.get("trace_version") or PHASE1_TRACE_VERSION)

    retrieval_trace = None
    if audit_row:
        retrieval_trace = loads_json(audit_row.get("retrieval_trace_json"), None)
    if retrieval_trace is None:
        return None, run_row.get("trace_version")

    fallback_payload = build_review_run_trace_payload(retrieval_trace=retrieval_trace)
    if fallback_payload is None:
        return None, run_row.get("trace_version")
    return fallback_payload, PHASE1_TRACE_VERSION
