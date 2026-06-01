"""V2 declarative pipeline runner: per-case_skill_run driver.

Wraps ``run_compiled_pipeline`` with the registry built by
``build_legacy_graph_step_registry`` and a finding-persistence callback.
Failures in V2 must NOT pollute sibling case_skill_runs and must NOT
auto-fall-back to V1 success — the caller (worker) is expected to catch
``V2RunnerError`` and mark the current case_skill_run as failed.

DB-side isolation: ordinary V2 work runs inside a SAVEPOINT so a mid-pipeline
failure (e.g. ``psycopg.errors.InFailedSqlTransaction``) can be rolled back
without poisoning the worker's outer transaction. Chart-QC is intentionally
different: its OCR / LLM phases are long enough that a whole-pipeline
savepoint would hold an idle transaction for minutes. For that path, the
driver closes completed DB/cache writes before entering long external steps
and relies on the worker's fresh-connection terminal marking plus primary
rollback on hard failure.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Callable

from app.core.config import get_settings
from app.core.database import fetch_one, get_conn
from app.graph.cancellation import ReviewRunCancelled
from app.graph.progress import ProgressCallback
from app.services.llm_registry_service import register_run_resolver_context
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
_CHART_QC_CAPABILITY_TYPE = "chart_qc"
_CHART_QC_EXTERNAL_STEPS_REQUIRING_CLOSED_TX = frozenset({
    "parse_pdf",
    "extract_patient_facts",
    "extract_clinical_facts_v1",
    "run_reasoning_units",
    "llm_reason",
    "retrieve_evidence",
    "assess_findings_with_llm",
    "generate_report",
})


class V2RunnerError(RuntimeError):
    """Raised when the V2 declarative runner ends without status='success'.

    ``derived_status`` distinguishes the two cases the worker must treat
    differently:

      * ``"blocked"`` — V1-equivalent blocked outcome (extract / load /
        retrieve gate raised flags.blocked, or strict-KB blocked the run).
        v2_driver preserved audit_persist / persist_finding / finalize_run
        writes so they are pending in the worker's outer transaction, or
        already committed by chart-QC's short transaction boundaries.
        The worker must COMMIT (not rollback) to preserve those writes,
        matching V1's blocked_*->finalize edges that produce a real blocked
        report + audit row.

      * ``"failed"`` — hard error (state.errors set, savepoint open/release
        failed, or a step handler raised). v2_driver ROLLBACKed the
        savepoint for savepoint-backed paths; chart-QC relies on the worker to
        rollback the primary conn after any short-transaction commits that
        already safely closed cache/probe work. The worker should mark the
        case_skill_run failed on a fresh conn and rollback the primary conn in
        case it was left in an aborted-tx state.
    """

    def __init__(self, message: str, *, derived_status: str = "failed") -> None:
        super().__init__(message)
        self.derived_status = derived_status


def _supports_savepoint(conn: Any) -> bool:
    """Distinguish a real DB connection from test stubs (``object()``)."""
    return conn is not None and hasattr(conn, "execute")


def _supports_cancel_query(conn: Any) -> bool:
    """Return true for real psycopg connections, not light test fakes."""
    return _supports_savepoint(conn) and hasattr(conn, "pgconn")


def _supports_transaction_boundary(conn: Any) -> bool:
    return conn is not None and hasattr(conn, "commit")


def _use_whole_pipeline_savepoint(capability_type: str) -> bool:
    return str(capability_type or "").strip() != _CHART_QC_CAPABILITY_TYPE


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
            f"V2 driver could not establish DB savepoint: {exc}",
            derived_status="failed",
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
        # Writes are in an undefined commit state — treat as a hard failure
        # so the worker rollbacks the primary conn rather than committing
        # potentially-corrupt savepoint contents.
        raise V2RunnerError(
            f"V2 driver could not release DB savepoint: {exc}",
            derived_status="failed",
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


# V1 has exactly four conditional edges that short-circuit on flags.blocked:
#
#   ingest_case             -> check_ingest_blocked
#   extract_clinical_facts_v1 -> check_structured_facts_blocked
#   load_skill_version      -> check_skills_blocked
#   retrieve_evidence       -> check_kb_blocked
#
# When any *upstream* node raises flags.blocked, V1 still continues running
# every node up to the *next* of these four gates, then routes to finalize.
# Other nodes that raise the flag (run_reasoning_units, run_skill_reasoning,
# bind_evidence, assess_findings, postprocess, ...) have *no* downstream
# blocked-edge — V1 just keeps running through reasoning/aggregate/report.
#
# So V2 must NOT short-circuit on the originating step. It must wait until a
# V1 gate step has run while flags.blocked is True; only then are subsequent
# business steps skipped. Recording "the first step that raised the flag" is
# wrong (it skips the section between that step and the next gate, which V1
# still runs).
_V1_BLOCKED_GATE_STEPS = frozenset({
    "ingest_case",
    "extract_clinical_facts_v1",
    "load_skill_version",
    "retrieve_evidence",
})


def _make_blocked_gate_callbacks() -> tuple[
    Callable[[dict[str, Any]], bool],
    Callable[[Any, dict[str, Any]], bool],
]:
    """Return (halt, skip) closures implementing V1-equivalent blocked routing.

    Skip downstream business steps only AFTER a V1-conditional-gate step has
    finished running with flags.blocked already True. This matches V1's graph
    routing: a blocked flag raised by, say, parse_pdf is held until V1 reaches
    the check_structured_facts gate after extract_clinical_facts_v1; everything
    in between (chunk_and_index, extract_patient_facts) still runs in V1, so
    V2 must run it too. Likewise, bind_evidence raising flags.blocked never
    short-circuits in V1 (no gate after it), so V2 keeps assess_findings /
    postprocess / aggregate / generate_report running.
    """
    state_box: dict[str, Any] = {"gate_passed": False}

    def _halt(state: dict[str, Any]) -> bool:
        flags = state.get("flags") or {}
        is_blocked = bool(flags.get("blocked"))
        if is_blocked and not state_box["gate_passed"]:
            # If the step that just ran is one of V1's blocked-edge gates and
            # blocked is set, V1 would have routed to blocked_* / finalize at
            # this point. From here on V2 should skip business steps.
            step_meta = state.get("current_pipeline_step") or {}
            if step_meta.get("step") in _V1_BLOCKED_GATE_STEPS:
                state_box["gate_passed"] = True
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
        return state_box["gate_passed"]

    return _halt, _skip


def _make_cancel_check(conn: Any, review_run_id: str) -> Callable[[], None]:
    can_query = _supports_cancel_query(conn)

    def _check() -> None:
        if not review_run_id or not can_query:
            return
        try:
            with get_conn() as check_conn:
                row = fetch_one(
                    check_conn,
                    "SELECT cancel_requested_at FROM review_runs WHERE run_id = %s",
                    (review_run_id,),
                )
        except Exception:
            logger.exception("V2 cancel check failed for review_run_id=%s", review_run_id)
            return
        if row and str(row.get("cancel_requested_at") or "").strip():
            raise ReviewRunCancelled(review_run_id)

    return _check


def _make_before_step_boundary(
    conn: Any,
    *,
    capability_type: str,
) -> Callable[[Any, dict[str, Any]], None] | None:
    if str(capability_type or "").strip() != _CHART_QC_CAPABILITY_TYPE:
        return None
    if not _supports_transaction_boundary(conn):
        return None

    def _before_step(step: Any, _state: dict[str, Any]) -> None:
        step_name = str(getattr(step, "step", "") or "").strip()
        if step_name not in _CHART_QC_EXTERNAL_STEPS_REQUIRING_CLOSED_TX:
            return
        try:
            conn.commit()
        except Exception as exc:
            logger.exception(
                "V2 chart_qc failed to close DB transaction before external step=%s",
                step_name,
            )
            raise V2RunnerError(
                f"V2 chart_qc could not close DB transaction before external step {step_name}: {exc}",
                derived_status="failed",
            ) from exc

    return _before_step


def _registry_mode_needs_run_config_version(conn: Any) -> bool:
    if not _supports_cancel_query(conn):
        return False
    return getattr(get_settings(), "model_registry_enabled", "false") in {"shadow", "true"}


def execute_v2_declarative(
    conn: Any,
    state: dict[str, Any],
    *,
    decision: V2RouteDecision,
    progress_callback: ProgressCallback | None = None,
) -> dict[str, Any]:
    """Drive a single case_skill_run through the declarative V2 pipeline."""
    if not decision.use_v2 or decision.plan is None:
        raise V2RunnerError(
            "execute_v2_declarative called without a v2 decision",
            derived_status="failed",
        )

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
        raise V2RunnerError(
            "V2 driver requires current_case_skill_run_id on state",
            derived_status="failed",
        )
    if not review_run_id:
        raise V2RunnerError(
            "V2 driver requires run_id on state",
            derived_status="failed",
        )

    context = PipelineExecutionContext(
        conn=conn,
        review_run_id=review_run_id,
        case_skill_run_id=case_skill_run_id,
        skill_id=skill_id,
        capability_type=capability_type,
        progress_callback=progress_callback,
        cancel_check=_make_cancel_check(conn, review_run_id),
        before_step=_make_before_step_boundary(conn, capability_type=capability_type),
    )

    def _persist(state_payload: dict[str, Any]) -> None:
        persist_v2_findings(conn, state_payload)

    registry = build_legacy_graph_step_registry(conn, persist_findings=_persist)

    # Stamp the V2 wall-clock start so finalize_run computes a duration that
    # covers parse / reason / retrieve, not just the finalize step itself.
    initial_state = dict(state or {})
    initial_state.setdefault("_v2_started_at", datetime.now(timezone.utc))
    if _registry_mode_needs_run_config_version(conn):
        resolver_context = register_run_resolver_context(
            conn,
            source_kind="review_run",
            source_id=review_run_id,
            config_version=initial_state.get("llm_config_version"),
        )
        initial_state["llm_config_version"] = resolver_context.config_version

    halt_cb, skip_cb = _make_blocked_gate_callbacks()
    savepoint_active = (
        _open_savepoint(conn)
        if _use_whole_pipeline_savepoint(capability_type)
        else False
    )
    try:
        final_state = run_compiled_pipeline(
            decision.plan,
            initial_state,
            context=context,
            registry=registry,
            halt_after_step=halt_cb,
            skip_step=skip_cb,
        )
    except ReviewRunCancelled:
        if savepoint_active:
            _rollback_savepoint(conn)
        raise
    except Exception as exc:
        if savepoint_active:
            _rollback_savepoint(conn)
        logger.exception(
            "V2 declarative pipeline failed for case_skill_run_id=%s skill_id=%s",
            case_skill_run_id,
            skill_id,
        )
        raise V2RunnerError(
            f"V2 declarative pipeline failed for case_skill_run {case_skill_run_id}: {exc}",
            derived_status="failed",
        ) from exc

    # Honor V1's blocked/error semantics:
    #   * "failed" (errors, no blocked)  -> rollback so partial writes don't
    #     leak; raise V2RunnerError(derived_status="failed") so worker marks
    #     case_skill_run failed on a fresh conn and rollbacks primary conn.
    #   * "blocked" (with or without errors) -> RELEASE the savepoint so
    #     finalize_run / audit_persist writes that already happened in the
    #     pipeline are preserved (matching V1's blocked_kb -> finalize edge);
    #     raise V2RunnerError(derived_status="blocked") so the worker COMMITS
    #     primary conn (preserving those writes) and marks the case_skill_run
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
            f"blocked={(final_state.get('flags') or {}).get('blocked')!r})",
            derived_status=derived_status,
        )

    if savepoint_active:
        _release_savepoint(conn)

    final_state["status"] = "success"
    final_state["execution_path"] = EXECUTION_PATH_V2_DECLARATIVE
    return final_state
