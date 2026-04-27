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
from datetime import datetime, timezone
from typing import Any, Callable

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
    """Mirror finalize_run's status policy so V2 can't pass off blocked or
    error states as 'success'.

    Note ``flags.blocked`` takes precedence over ``errors`` to match
    finalize_run.py: a blocked outcome is a *legitimate* terminal state with
    a report and audit attached, not a hard runtime failure.
    """
    errors = state.get("errors") or []
    flags = state.get("flags") or {}
    if flags.get("blocked"):
        return "blocked"
    if errors:
        return "failed"
    return "success"


# Steps that V1's blocked-edge routes still allow to run after a blocked flag
# is set. V1 routes blocked_kb / blocked_skills / blocked_structured_facts past
# the *expensive* reasoning nodes but still through the persist + finalize
# tail (so blocked findings produced by bind_evidence and the blocked status
# itself land in DB). V2 mirrors that: skip llm_reason / retrieve_evidence
# etc., but keep persist_finding / persist_artifact / generate_report /
# audit_persist / finalize_run.
_TERMINAL_STEPS_AFTER_BLOCKED = frozenset({
    "generate_report",
    "persist_finding",
    "persist_artifact",
    "audit_persist",
    "finalize_run",
})


# Steps after which V1 has a conditional blocked-edge that routes to finalize.
# Only when *one of these* sets ``flags.blocked`` does V1 actually short-circuit
# downstream business nodes; for nodes after the kb gate (bind_evidence,
# assess_findings, postprocess_findings, ...) V1 has NO blocked edge — the
# finding-level ``blocked=True`` they raise is a per-row tag that V1 still
# routes through reasoning/aggregate/report. Mirror that here so a per-finding
# blocked tag does not erroneously skip the rest of the V2 pipeline.
#
# The set covers every V1 node that runs *before* one of the four blocked
# gates (check_ingest, check_structured_facts, check_skills, check_kb), so the
# next gate would have caught the flag.
_V1_BLOCKED_GATE_STEPS = frozenset({
    "ingest_case",
    "parse_pdf",
    "chunk_documents",
    "extract_patient_facts",
    "extract_clinical_facts_v1",
    "load_skill_version",
    "build_document_sections",
    "populate_chart_assets",
    "extract_chart_sections",
    "build_extension_facts",
    "derive_skill_views",
    "llm_reason",
    "run_reasoning_units",
    "pre_retrieve_kb",
    "retrieve_evidence",
})


def _make_blocked_gate_callbacks() -> tuple[
    Callable[[dict[str, Any]], bool],
    Callable[[Any, dict[str, Any]], bool],
]:
    """Return (halt, skip) closures that track which step set ``flags.blocked``.

    V1 only short-circuits downstream nodes when an *upstream* node (one that
    has a downstream blocked-edge in the graph) raises the blocked flag.
    bind_evidence / assess_findings / postprocess set the flag too (when
    evidence is missing) but V1 has no conditional check after them, so the
    pipeline continues into reasoning / aggregate / report. V2 must mirror
    that: only skip downstream business steps when the originating step is in
    ``_V1_BLOCKED_GATE_STEPS``.
    """
    state_box: dict[str, Any] = {"set_by": None, "last_blocked": False}

    def _record_transition(state: dict[str, Any]) -> bool:
        flags = state.get("flags") or {}
        is_blocked = bool(flags.get("blocked"))
        if is_blocked and not state_box["last_blocked"]:
            step_meta = state.get("current_pipeline_step") or {}
            state_box["set_by"] = step_meta.get("step")
        state_box["last_blocked"] = is_blocked
        return is_blocked

    def _halt(state: dict[str, Any]) -> bool:
        is_blocked = _record_transition(state)
        # Halt only on hard errors. Do NOT halt on flags.blocked alone — V1
        # routes blocked_* edges to finalize_run so the run still produces an
        # analysis_result_json + audit. We let the pipeline continue so
        # finalize_run / audit_persist (when included by the skill author)
        # can write the same blocked artifacts.
        if is_blocked:
            return False
        errors = state.get("errors") or []
        return bool(errors)

    def _skip(step: Any, state: dict[str, Any]) -> bool:
        flags = state.get("flags") or {}
        if not flags.get("blocked"):
            return False
        if step.step in _TERMINAL_STEPS_AFTER_BLOCKED:
            return False
        # Only short-circuit when V1 would have routed the blocked edge —
        # i.e. when an upstream gate step raised the flag. Per-finding
        # blocked tags from bind_evidence/postprocess flip flags.blocked but
        # V1 keeps running, so V2 must too.
        return state_box["set_by"] in _V1_BLOCKED_GATE_STEPS

    return _halt, _skip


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

    # Stamp the V2 wall-clock start so finalize_run computes a duration that
    # covers parse / reason / retrieve, not just the finalize step itself.
    initial_state = dict(state or {})
    initial_state.setdefault("_v2_started_at", datetime.now(timezone.utc))

    halt_cb, skip_cb = _make_blocked_gate_callbacks()
    savepoint_active = _open_savepoint(conn)
    try:
        final_state = run_compiled_pipeline(
            decision.plan,
            initial_state,
            context=context,
            registry=registry,
            halt_after_step=halt_cb,
            skip_step=skip_cb,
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

    # Honor V1's blocked/error semantics:
    #   * "failed" (errors, no blocked)  -> rollback so partial writes don't
    #     leak; raise V2RunnerError so worker marks case_skill_run failed.
    #   * "blocked" (with or without errors) -> RELEASE the savepoint so
    #     finalize_run / audit_persist writes that already happened in the
    #     pipeline are preserved (matching V1's blocked_kb -> finalize edge);
    #     still raise V2RunnerError so the worker marks the case_skill_run
    #     failed (consistent with V1, where finalize_run.status == 'blocked'
    #     also maps to case_status='failed' via the worker).
    derived_status = _v2_status_from_state(final_state)
    if derived_status != "success":
        if derived_status == "blocked":
            if savepoint_active:
                _release_savepoint(conn)
        else:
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
