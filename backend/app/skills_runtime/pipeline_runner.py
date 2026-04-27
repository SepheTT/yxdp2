from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional

from app.skills_runtime.pipeline_plan import CompiledPipelinePlan, PipelineStepPlan


@dataclass(frozen=True)
class PipelineExecutionContext:
    conn: Any | None = None
    review_run_id: str = ""
    case_skill_run_id: str = ""
    skill_id: str = ""
    capability_type: str = ""


StepHandler = Callable[[dict[str, Any], PipelineStepPlan, PipelineExecutionContext], Optional[dict[str, Any]]]


class PipelineRunnerError(RuntimeError):
    pass


class MissingPipelineStepHandler(PipelineRunnerError):
    pass


class InvalidPipelinePlan(PipelineRunnerError):
    pass


class PipelineStepRegistry:
    def __init__(self) -> None:
        self._handlers: dict[str, StepHandler] = {}

    def register(self, step: str, handler: StepHandler) -> None:
        step_name = str(step or "").strip()
        if not step_name:
            raise ValueError("step name is required")
        self._handlers[step_name] = handler

    def get(self, step: str) -> StepHandler | None:
        return self._handlers.get(str(step or "").strip())

    def steps(self) -> tuple[str, ...]:
        return tuple(sorted(self._handlers))


def run_compiled_pipeline(
    plan: CompiledPipelinePlan,
    state: dict[str, Any],
    *,
    context: PipelineExecutionContext,
    registry: PipelineStepRegistry,
    scopes: set[str] | None = None,
    halt_after_step: Callable[[dict[str, Any]], bool] | None = None,
) -> dict[str, Any]:
    """Execute a compiled declarative pipeline through an explicit registry.

    ``halt_after_step`` is called with the current state after each handler
    runs. Returning True stops the pipeline early (no more steps execute) so
    callers can replicate V1's blocked/error short-circuit edges. The state
    is still returned to the caller, who can decide success / failed / blocked.
    """
    if not plan.is_valid:
        raise InvalidPipelinePlan("; ".join(plan.errors) or "invalid pipeline plan")

    allowed_scopes = set(scopes or {"shared", "per_skill"})
    current_state = dict(state or {})
    current_state["current_capability_type"] = context.capability_type or plan.capability_type
    if context.case_skill_run_id:
        current_state.setdefault(
            "current_case_skill_run",
            {
                "case_skill_run_id": context.case_skill_run_id,
                "skill_id": context.skill_id,
                "capability_type": context.capability_type or plan.capability_type,
            },
        )

    for step in plan.steps:
        if step.scope not in allowed_scopes:
            continue
        handler = registry.get(step.step)
        if handler is None:
            raise MissingPipelineStepHandler(f"missing handler for pipeline step: {step.step}")
        current_state["current_pipeline_step"] = {
            "step": step.step,
            "sequence_no": step.sequence_no,
            "scope": step.scope,
            "config": step.config,
        }
        updated = handler(current_state, step, context)
        if updated is not None:
            current_state = updated
        if halt_after_step is not None and halt_after_step(current_state):
            current_state["pipeline_halted_at"] = step.step
            break

    return current_state


def build_legacy_graph_step_registry(
    conn: Any,
    *,
    persist_findings: Callable[[dict[str, Any]], None] | None = None,
) -> PipelineStepRegistry:
    """Map declarative V2 step names to reusable V1 graph node functions.

    The registry is intentionally injectable and does not run by itself. PRs can
    use it for A/B tests first, then later pass a persistence callback from the
    owning workflow/orchestrator when V2 is allowed to write production rows.
    """
    registry = PipelineStepRegistry()

    from datetime import datetime, timezone

    from app.core.config import get_settings
    from app.graph.nodes.aggregate_findings import aggregate_findings
    from app.graph.nodes.assess_findings_with_llm import assess_findings_with_llm
    from app.graph.nodes.audit_persist import audit_persist
    from app.graph.nodes.bind_evidence import bind_evidence_node
    from app.graph.nodes.build_document_sections import build_document_sections
    from app.graph.nodes.chunk_and_index import chunk_and_index
    from app.graph.nodes.evaluate_catalog_shadow import evaluate_catalog_shadow
    from app.graph.nodes.extract_clinical_facts_v1 import extract_clinical_facts_v1
    from app.graph.nodes.extract_patient_facts import extract_patient_facts
    from app.graph.nodes.finalize_run import finalize_run
    from app.graph.nodes.finding_postprocess import (
        apply_chart_qc_rule_gate_v2_to_findings,
        postprocess_findings,
    )
    from app.graph.nodes.generate_report import generate_report
    from app.graph.nodes.load_skill_version import load_skill_version
    from app.graph.nodes.parse_pdf import parse_pdf
    from app.graph.nodes.populate_chart_assets import populate_chart_assets
    from app.graph.nodes.pre_retrieve_kb import pre_retrieve_kb
    from app.graph.nodes.retrieve_evidence import retrieve_evidence
    from app.graph.nodes.run_reasoning_units import run_reasoning_units
    from app.graph.nodes.run_skill_reasoning import run_skill_reasoning
    from app.skill_runtime.artifacts import persist_platform_document_outputs

    def _state_only(fn: Callable[[dict[str, Any]], dict[str, Any]]) -> StepHandler:
        def _handler(state: dict[str, Any], _step: PipelineStepPlan, _context: PipelineExecutionContext) -> dict[str, Any]:
            return fn(state)
        return _handler

    def _with_conn(fn: Callable[[dict[str, Any], Any], dict[str, Any]]) -> StepHandler:
        def _handler(state: dict[str, Any], _step: PipelineStepPlan, _context: PipelineExecutionContext) -> dict[str, Any]:
            return fn(state, conn)
        return _handler

    registry.register("parse_pdf", _state_only(parse_pdf))
    registry.register("chunk_documents", _state_only(chunk_and_index))
    registry.register("build_document_sections", _with_conn(build_document_sections))
    registry.register("extract_patient_facts", _state_only(extract_patient_facts))
    registry.register("extract_clinical_facts_v1", _state_only(extract_clinical_facts_v1))
    registry.register("load_skill_version", _with_conn(load_skill_version))
    registry.register("extract_chart_sections", _with_conn(populate_chart_assets))
    registry.register("populate_chart_assets", _with_conn(populate_chart_assets))
    registry.register("pre_retrieve_kb", _with_conn(pre_retrieve_kb))
    registry.register("retrieve_evidence", _with_conn(retrieve_evidence))
    registry.register("llm_reason", _state_only(run_skill_reasoning))
    registry.register("run_reasoning_units", _state_only(run_reasoning_units))
    registry.register("bind_evidence", _state_only(bind_evidence_node))
    registry.register("assess_findings_with_llm", _state_only(assess_findings_with_llm))

    def _postprocess_findings_handler(state, _step, _ctx):
        findings = list(state.get("findings") or [])
        state["findings"] = postprocess_findings(findings)
        return state

    registry.register("postprocess_findings", _postprocess_findings_handler)

    def _chart_qc_rule_gate_handler(state, _step, _ctx):
        settings = get_settings()
        warnings = state.setdefault("warnings", [])
        findings = list(state.get("findings") or [])
        state["findings"] = apply_chart_qc_rule_gate_v2_to_findings(
            findings,
            enabled=bool(getattr(settings, "chart_qc_rule_gate_v2", False)),
            qc_verifier_context=state.get("qc_verifier_context"),
            warnings=warnings,
        )
        return state

    registry.register("chart_qc_rule_gate_v2", _chart_qc_rule_gate_handler)
    registry.register("catalog_evaluate", _state_only(evaluate_catalog_shadow))
    registry.register("aggregate_findings", _state_only(aggregate_findings))
    registry.register("generate_report", _state_only(generate_report))

    def _finalize_run_handler(state, _step, ctx):
        started_at = state.get("_v2_started_at") or datetime.now(timezone.utc)
        return finalize_run(state, conn, started_at)

    registry.register("finalize_run", _finalize_run_handler)
    registry.register("audit_persist", _with_conn(audit_persist))

    def _persist_artifact(state: dict[str, Any], _step: PipelineStepPlan, _context: PipelineExecutionContext) -> dict[str, Any]:
        persist_platform_document_outputs(conn, state)
        return state

    registry.register("persist_artifact", _persist_artifact)

    if persist_findings is not None:
        def _persist_finding(
            state: dict[str, Any],
            _step: PipelineStepPlan,
            _context: PipelineExecutionContext,
        ) -> dict[str, Any]:
            persist_findings(state)
            return state

        registry.register("persist_finding", _persist_finding)

    return registry
