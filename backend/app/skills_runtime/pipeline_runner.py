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
) -> dict[str, Any]:
    """Execute a compiled declarative pipeline through an explicit registry."""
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

    from app.graph.nodes.aggregate_findings import aggregate_findings
    from app.graph.nodes.bind_evidence import bind_evidence_node
    from app.graph.nodes.chunk_and_index import chunk_and_index
    from app.graph.nodes.evaluate_catalog_shadow import evaluate_catalog_shadow
    from app.graph.nodes.extract_clinical_facts_v1 import extract_clinical_facts_v1
    from app.graph.nodes.extract_patient_facts import extract_patient_facts
    from app.graph.nodes.load_skill_version import load_skill_version
    from app.graph.nodes.parse_pdf import parse_pdf
    from app.graph.nodes.populate_chart_assets import populate_chart_assets
    from app.graph.nodes.pre_retrieve_kb import pre_retrieve_kb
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
    registry.register("extract_patient_facts", _state_only(extract_patient_facts))
    registry.register("extract_clinical_facts_v1", _state_only(extract_clinical_facts_v1))
    registry.register("load_skill_version", _with_conn(load_skill_version))
    registry.register("extract_chart_sections", _with_conn(populate_chart_assets))
    registry.register("populate_chart_assets", _with_conn(populate_chart_assets))
    registry.register("pre_retrieve_kb", _with_conn(pre_retrieve_kb))
    registry.register("llm_reason", _state_only(run_skill_reasoning))
    registry.register("bind_evidence", _state_only(bind_evidence_node))
    registry.register("catalog_evaluate", _state_only(evaluate_catalog_shadow))
    registry.register("aggregate_findings", _state_only(aggregate_findings))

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
