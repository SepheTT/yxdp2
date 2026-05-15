from __future__ import annotations

from dataclasses import dataclass
import logging
import time
from typing import Any, Callable, Optional

from app.graph.cancellation import ReviewRunCancelled
from app.graph.progress import ProgressEvent
from app.skills_runtime.pipeline_plan import CompiledPipelinePlan, PipelineStepPlan

logger = logging.getLogger(__name__)
_MISSING = object()


@dataclass(frozen=True)
class PipelineExecutionContext:
    conn: Any | None = None
    review_run_id: str = ""
    case_skill_run_id: str = ""
    skill_id: str = ""
    capability_type: str = ""
    progress_callback: Callable[[ProgressEvent], None] | None = None
    cancel_check: Callable[[], None] | None = None
    before_step: Callable[[PipelineStepPlan, dict[str, Any]], None] | None = None


StepHandler = Callable[[dict[str, Any], PipelineStepPlan, PipelineExecutionContext], Optional[dict[str, Any]]]


class PipelineRunnerError(RuntimeError):
    pass


class MissingPipelineStepHandler(PipelineRunnerError):
    pass


class InvalidPipelinePlan(PipelineRunnerError):
    pass


_PIPELINE_STEP_LABELS: dict[str, str] = {
    "parse_pdf": "解析 PDF 文档",
    "chunk_documents": "分段索引",
    "build_document_sections": "识别病历文书",
    "extract_patient_facts": "提取患者信息",
    "extract_clinical_facts_v1": "提取临床事实",
    "build_extension_facts": "补充结构化事实",
    "derive_skill_views": "准备质控视图",
    "load_skill_version": "加载 Skill 版本",
    "populate_chart_assets": "写入病历文书索引",
    "pre_retrieve_kb": "预取知识库证据",
    "retrieve_evidence": "检索证据",
    "run_reasoning_units": "执行病历质控推理",
    "llm_reason": "执行 Skill 推理",
    "bind_evidence": "绑定证据",
    "assess_findings_with_llm": "AI 评估结果",
    "postprocess_findings": "结果后处理",
    "chart_qc_rule_gate_v2": "应用病历质控门禁",
    "catalog_evaluate": "目录规则影子评估",
    "aggregate_findings": "汇总结论",
    "build_report_inputs": "准备报告输入",
    "compile_chart_qc_report": "生成质控报告",
    "generate_report": "生成报告",
    "finalize_run": "完成任务",
    "audit_persist": "写入审计",
    "persist_finding": "保存质控结果",
    "persist_artifact": "保存产物",
}


def _pipeline_step_label(step_name: str) -> str:
    return _PIPELINE_STEP_LABELS.get(step_name, step_name.replace("_", " "))


def _pipeline_step_phase(step_name: str) -> int:
    if step_name in {"parse_pdf", "chunk_documents"}:
        return 1
    if step_name in {
        "build_document_sections",
        "extract_patient_facts",
        "extract_clinical_facts_v1",
        "build_extension_facts",
        "derive_skill_views",
        "load_skill_version",
        "populate_chart_assets",
    }:
        return 2
    if step_name in {
        "pre_retrieve_kb",
        "retrieve_evidence",
        "run_reasoning_units",
        "llm_reason",
        "bind_evidence",
        "assess_findings_with_llm",
        "postprocess_findings",
        "chart_qc_rule_gate_v2",
        "catalog_evaluate",
        "aggregate_findings",
    }:
        return 3
    if step_name in {"build_report_inputs", "compile_chart_qc_report", "generate_report", "finalize_run", "audit_persist", "persist_finding", "persist_artifact"}:
        return 4
    return 0


def _emit_pipeline_progress(
    context: PipelineExecutionContext,
    step: PipelineStepPlan,
    *,
    status: str,
    step_index: int,
    total_steps: int,
    detail: str = "",
    elapsed_s: float = 0.0,
) -> None:
    callback = context.progress_callback
    if callback is None:
        return
    try:
        callback(
            ProgressEvent(
                node=step.step,
                status=status,
                label=_pipeline_step_label(step.step),
                detail=detail,
                elapsed_s=elapsed_s,
                step_index=step_index,
                total_steps=total_steps,
                phase=_pipeline_step_phase(step.step),
            )
        )
    except Exception:
        logger.exception("V2 pipeline progress callback failed for step=%s status=%s", step.step, status)


def _raise_if_cancel_requested(context: PipelineExecutionContext) -> None:
    if context.cancel_check is None:
        return
    context.cancel_check()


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
    skip_step: Callable[[PipelineStepPlan, dict[str, Any]], bool] | None = None,
) -> dict[str, Any]:
    """Execute a compiled declarative pipeline through an explicit registry.

    ``halt_after_step`` is called with the current state after each handler
    runs. Returning True stops the pipeline immediately so callers can
    replicate V1's hard-error edges.

    ``skip_step`` is called with each upcoming step + the current state. It
    lets callers skip individual steps without halting the rest of the
    pipeline — V1 short-circuits on flags.blocked by routing past business
    nodes directly to finalize, and we mirror that here so callers can
    bypass reasoning/persistence while still running terminal steps.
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

    executable_steps = [step for step in plan.steps if step.scope in allowed_scopes]
    skipped: list[str] = []
    for step_index, step in enumerate(executable_steps):
        if step.scope not in allowed_scopes:
            continue
        _raise_if_cancel_requested(context)
        if skip_step is not None and skip_step(step, current_state):
            skipped.append(step.step)
            _emit_pipeline_progress(
                context,
                step,
                status="skip",
                step_index=step_index,
                total_steps=len(executable_steps),
                detail="上游状态已阻断，跳过该步骤",
            )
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
        _emit_pipeline_progress(
            context,
            step,
            status="start",
            step_index=step_index,
            total_steps=len(executable_steps),
        )
        t0 = time.monotonic()
        try:
            if context.before_step is not None:
                context.before_step(step, current_state)
            updated = handler(current_state, step, context)
            if updated is not None:
                current_state = updated
            _emit_pipeline_progress(
                context,
                step,
                status="done",
                step_index=step_index,
                total_steps=len(executable_steps),
                elapsed_s=time.monotonic() - t0,
            )
        except Exception as exc:
            status = "cancelled" if isinstance(exc, ReviewRunCancelled) else "error"
            _emit_pipeline_progress(
                context,
                step,
                status=status,
                step_index=step_index,
                total_steps=len(executable_steps),
                detail=str(exc)[:200],
                elapsed_s=time.monotonic() - t0,
            )
            raise
        _raise_if_cancel_requested(context)
        if halt_after_step is not None and halt_after_step(current_state):
            current_state["pipeline_halted_at"] = step.step
            break

    if skipped:
        current_state["pipeline_skipped_steps"] = skipped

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
    from app.graph.nodes.build_extension_facts import build_extension_facts
    from app.graph.nodes.build_report_inputs import build_report_inputs
    from app.graph.nodes.chunk_and_index import chunk_and_index
    from app.graph.nodes.compile_chart_qc_report import compile_chart_qc_report
    from app.graph.nodes.derive_skill_views import derive_skill_views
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
    from app.graph.nodes.project_compiler_shadow import project_compiler_shadow
    from app.graph.nodes.retrieve_evidence import retrieve_evidence
    from app.graph.nodes.run_reasoning_units import run_reasoning_units
    from app.graph.nodes.run_skill_reasoning import run_skill_reasoning
    from app.services.case_structured_facts_service import persist_case_structured_facts_snapshot
    from app.skill_runtime.artifacts import persist_platform_document_outputs

    def _state_only(fn: Callable[[dict[str, Any]], dict[str, Any]]) -> StepHandler:
        def _handler(state: dict[str, Any], _step: PipelineStepPlan, _context: PipelineExecutionContext) -> dict[str, Any]:
            if _context.progress_callback is None and _context.cancel_check is None:
                return fn(state)
            previous = state.get("_progress_callback", _MISSING)
            previous_cancel = state.get("_cancel_check", _MISSING)
            if _context.progress_callback is not None:
                state["_progress_callback"] = _context.progress_callback
            if _context.cancel_check is not None:
                state["_cancel_check"] = _context.cancel_check
            try:
                result = fn(state)
            finally:
                if previous is _MISSING:
                    state.pop("_progress_callback", None)
                else:
                    state["_progress_callback"] = previous
                if previous_cancel is _MISSING:
                    state.pop("_cancel_check", None)
                else:
                    state["_cancel_check"] = previous_cancel
            if result is None:
                return state
            if result is not state:
                if previous is _MISSING:
                    result.pop("_progress_callback", None)
                else:
                    result["_progress_callback"] = previous
                if previous_cancel is _MISSING:
                    result.pop("_cancel_check", None)
                else:
                    result["_cancel_check"] = previous_cancel
            return result
        return _handler

    def _with_conn(fn: Callable[[dict[str, Any], Any], dict[str, Any]]) -> StepHandler:
        def _handler(state: dict[str, Any], _step: PipelineStepPlan, _context: PipelineExecutionContext) -> dict[str, Any]:
            return fn(state, conn)
        return _handler

    registry.register("parse_pdf", _state_only(parse_pdf))
    registry.register("chunk_documents", _state_only(chunk_and_index))
    registry.register("build_document_sections", _with_conn(build_document_sections))
    registry.register("build_extension_facts", _state_only(build_extension_facts))
    registry.register("derive_skill_views", _state_only(derive_skill_views))
    registry.register("extract_patient_facts", _state_only(extract_patient_facts))

    def _extract_clinical_facts_handler(state, _step, _ctx):
        # Mirror workflow.py:node_extract_clinical_facts so V2 also writes the
        # structured-facts snapshot used by audit / cache services.
        next_state = extract_clinical_facts_v1(state)
        case_id = str(next_state.get("case_id") or "").strip()
        if case_id and conn is not None:
            try:
                persist_case_structured_facts_snapshot(
                    conn,
                    case_id=case_id,
                    case_version=int(next_state.get("case_version") or 1),
                    run_id=next_state.get("run_id"),
                    patient_facts=next_state.get("patient_facts") or {},
                    clinical_facts=next_state.get("clinical_decision_facts") or {},
                    structured_status=next_state.get("structured_facts_status") or "pending",
                    error_text=next_state.get("structured_facts_error_text"),
                )
            except Exception:
                # snapshot is a side audit; do not fail the pipeline if it can't write
                import logging as _logging
                _logging.getLogger(__name__).exception(
                    "V2 clinical facts snapshot persistence failed (case_id=%s)", case_id
                )
        return next_state

    registry.register("extract_clinical_facts_v1", _extract_clinical_facts_handler)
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
    registry.register("build_report_inputs", _state_only(build_report_inputs))
    registry.register("compile_chart_qc_report", _state_only(compile_chart_qc_report))
    registry.register("project_compiler_shadow", _with_conn(project_compiler_shadow))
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
