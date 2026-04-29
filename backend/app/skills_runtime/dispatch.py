"""V1 / V2 runner dispatch decision.

The V2 declarative pipeline runner is gated behind ``V2_RUNNER_ENABLED`` and
two allowlists (skill_id, capability_type). When the flag is off, or the skill
is not on either allowlist, or the skill version has no valid pipeline_plan,
the worker stays on the V1 LangGraph path.

This module is intentionally side-effect free: it only inspects the inputs
and returns a decision. The worker is responsible for performing the actual
dispatch and recording ``execution_path`` on the case_skill_run row.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from app.core.config import get_settings
from app.core.database import loads_json
from app.skills_runtime.pipeline_plan import (
    CompiledPipelinePlan,
    PipelineStepPlan,
    compile_pipeline_plan,
)


EXECUTION_PATH_V1 = "v1"
EXECUTION_PATH_V2_DECLARATIVE = "v2_declarative"

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class V2RouteDecision:
    """Result of evaluating whether a single case_skill_run should run on V2."""

    use_v2: bool
    execution_path: str
    plan: CompiledPipelinePlan | None = None
    reason: str = ""

    @property
    def reason_summary(self) -> str:
        return self.reason or ("v2_eligible" if self.use_v2 else "v1_default")


def should_use_v2_runner(
    *,
    skill_id: str | None,
    capability_type: str | None,
    skill_version: dict[str, Any] | None,
    settings: Any | None = None,
) -> V2RouteDecision:
    """Decide whether this skill execution should go through V2.

    Routing rules (any failure → V1):
      1. ``V2_RUNNER_ENABLED`` must be true.
      2. ``skill_id`` must be on ``V2_RUNNER_SKILL_ALLOWLIST`` OR
         ``capability_type`` must be on ``V2_RUNNER_CAPABILITY_ALLOWLIST``.
      3. The skill_version must carry a non-empty ``pipeline_plan``.
      4. The compiled pipeline_plan must be valid (no compile errors).
    """

    cfg = settings if settings is not None else get_settings()

    if not getattr(cfg, "v2_runner_enabled", False):
        return V2RouteDecision(
            use_v2=False,
            execution_path=EXECUTION_PATH_V1,
            reason="flag_off",
        )

    sid = (skill_id or "").strip()
    cap = (capability_type or "").strip()
    skill_allow = set(getattr(cfg, "v2_runner_skill_allowlist", ()) or ())
    cap_allow = set(getattr(cfg, "v2_runner_capability_allowlist", ()) or ())
    if not (sid and sid in skill_allow) and not (cap and cap in cap_allow):
        return V2RouteDecision(
            use_v2=False,
            execution_path=EXECUTION_PATH_V1,
            reason="not_in_allowlist",
        )

    plan_payload = _extract_pipeline_plan(skill_version or {})
    if not plan_payload:
        return V2RouteDecision(
            use_v2=False,
            execution_path=EXECUTION_PATH_V1,
            reason="no_pipeline_plan",
        )

    plan = _compile_plan(plan_payload, capability_type=cap)
    if not plan.is_valid:
        logger.warning(
            "v2_runner: plan invalid for skill_id=%s capability=%s errors=%s",
            sid,
            cap,
            list(plan.errors),
        )
        return V2RouteDecision(
            use_v2=False,
            execution_path=EXECUTION_PATH_V1,
            reason="invalid_pipeline_plan",
            plan=plan,
        )

    missing_handlers = _missing_step_handlers(plan)
    if missing_handlers:
        logger.warning(
            "v2_runner: plan references unhandled steps for skill_id=%s capability=%s missing=%s",
            sid,
            cap,
            missing_handlers,
        )
        return V2RouteDecision(
            use_v2=False,
            execution_path=EXECUTION_PATH_V1,
            reason="missing_step_handler",
            plan=plan,
        )

    hydration_issues = _hydration_issues(plan)
    if hydration_issues:
        logger.warning(
            "v2_runner: plan has hydration gaps for skill_id=%s capability=%s issues=%s",
            sid,
            cap,
            hydration_issues,
        )
        return V2RouteDecision(
            use_v2=False,
            execution_path=EXECUTION_PATH_V1,
            reason="incomplete_pipeline",
            plan=plan,
        )

    terminal_issues = _missing_terminal_steps(plan)
    if terminal_issues:
        logger.warning(
            "v2_runner: plan missing terminal steps for skill_id=%s capability=%s issues=%s",
            sid,
            cap,
            terminal_issues,
        )
        return V2RouteDecision(
            use_v2=False,
            execution_path=EXECUTION_PATH_V1,
            reason="missing_terminal_steps",
            plan=plan,
        )

    return V2RouteDecision(
        use_v2=True,
        execution_path=EXECUTION_PATH_V2_DECLARATIVE,
        plan=plan,
        reason="v2_eligible",
    )


# Steps whose V1 graph nodes silently no-op without specific upstream hydration.
# An allowlisted skill that omits these prereqs would otherwise enter V2 and
# return "success" with empty findings — hard to diagnose. Fall back to V1
# instead so the existing path keeps producing real output.
_HYDRATION_PREREQS: dict[str, tuple[str, ...]] = {
    # build_document_sections itself reads skill_authoring_bundle written by
    # load_skill_version, so the section step must come *after* the version
    # is loaded — otherwise the node early-returns and chart asset hydration
    # silently skips.
    "build_document_sections": ("load_skill_version",),
    "llm_reason": (
        "extract_patient_facts",
        "extract_clinical_facts_v1",
        "load_skill_version",
        "pre_retrieve_kb",
    ),
    # run_reasoning_units reads document_sections_bundle (section_files /
    # section_schema) and skill_authoring_bundle to pick which section files
    # each unit consumes. V1 always runs build_document_sections (after
    # load_skill_version) before reasoning; without it run_reasoning_units
    # silently sees empty section_files and produces empty
    # platform_document_outputs — persist_artifact then no-ops and the
    # worker still marks success.
    "run_reasoning_units": (
        "extract_patient_facts",
        "extract_clinical_facts_v1",
        "load_skill_version",
        "build_document_sections",
        "pre_retrieve_kb",
    ),
    # bind_evidence reads from _evidence_candidates which retrieve_evidence
    # writes; without retrieve_evidence the bind step has nothing to anchor.
    "bind_evidence": ("retrieve_evidence",),
    # catalog_evaluate operates on findings — needs at least one reasoning step.
    "catalog_evaluate": ("llm_reason",),
    # persist_finding writes findings + evidence_links; bind_evidence is what
    # attaches anchored evidence onto findings. Without it, persist_finding
    # writes either fully blocked rows or silently drops anchors and diverges
    # from V1 output.
    "persist_finding": ("bind_evidence",),
    # persist_artifact reads platform_document_outputs from state. Only
    # run_reasoning_units populates that key (run_skill_reasoning / llm_reason
    # produce findings only). Without run_reasoning_units, persist_artifact
    # silently no-ops on an empty list and the worker still marks success —
    # education-card / summary artifacts vanish.
    "persist_artifact": ("run_reasoning_units",),
    # populate_chart_assets / extract_chart_sections need build_document_sections
    # output before they can locate chart_document/chart_section anchors.
    "populate_chart_assets": ("build_document_sections",),
    "extract_chart_sections": ("build_document_sections",),
    # chart_qc compiler tail must run as build_report_inputs ->
    # compile_chart_qc_report -> project_compiler_shadow. compile reads the
    # report_inputs that build_report_inputs writes; project_compiler_shadow
    # consumes the compiled_report that compile_chart_qc_report writes back
    # into state.report. project running before compile would silently
    # no-op on the pre-compile state.report and the qc_projection_manifest
    # / qc_finding shadow rows would never land — the V2 run still reports
    # success.
    "compile_chart_qc_report": ("build_report_inputs",),
    "project_compiler_shadow": ("compile_chart_qc_report",),
    # pre_retrieve_kb reads skill_ids_used / skill_kb_binding which
    # load_skill_version writes into state. Running pre_retrieve_kb first
    # would write empty kb_evidence_context / per_rule_evidence and the
    # downstream reasoning step would lose V1's KB pretetch.
    "pre_retrieve_kb": ("load_skill_version",),
}


_PERSIST_STEPS = {"persist_finding", "persist_artifact"}


# Steps allowed to appear after generate_report. generate_report freezes
# state.report, which finalize_run / audit_persist hash and review_runs
# stores. Any business step that mutates state.findings / state.report after
# generate_report would cause review_runs.report (frozen) and the persisted
# findings (mutated) to diverge. Allow only:
#   - chart_qc compiler tail that consumes the report (build_report_inputs,
#     compile_chart_qc_report, project_compiler_shadow);
#   - persistence (persist_finding, persist_artifact);
#   - audit + finalize.
_ALLOWED_AFTER_GENERATE_REPORT = frozenset({
    "build_report_inputs",
    "compile_chart_qc_report",
    "project_compiler_shadow",
    "persist_finding",
    "persist_artifact",
    "audit_persist",
    "finalize_run",
})


# V1's chart_qc graph runs the compiler tail unconditionally:
#   generate_report -> build_report_inputs -> compile_chart_qc_report
#                   -> project_compiler_shadow -> finalize
# The nodes themselves early-return when CHART_QC_COMPILER != "new_shadow",
# but a chart_qc V2 pipeline that omits any of the three would silently
# skip qc_projection_manifest / shadow qc_finding writes when new_shadow IS
# enabled — V2 still claims success while V1 produced shadow rows. Treat
# the entire tail as required for capability_type=chart_qc to keep the
# acceptance contract aligned regardless of compiler mode.
_CHART_QC_REQUIRED_COMPILER_TAIL: tuple[str, ...] = (
    "build_report_inputs",
    "compile_chart_qc_report",
    "project_compiler_shadow",
)


def _step_index(plan: CompiledPipelinePlan, name: str) -> int | None:
    """Return the (first) execution-order index of ``name`` or None."""
    for index, step in enumerate(plan.steps):
        if step.step == name:
            return index
    return None


def _missing_terminal_steps(plan: CompiledPipelinePlan) -> list[str]:
    """Every V2 pipeline must terminate with audit_persist + finalize_run.

    The ordering V1 guarantees and that V2 must mirror:
        ``... -> generate_report -> persist_finding/persist_artifact -> audit_persist -> finalize_run``

    AGENTS.md mandates "审计必须落库" — so audit_persist + finalize_run are
    required even on a no-persist V2 pipeline. Otherwise an allowlisted
    diagnostic / report-only V2 run would update ``review_runs`` without
    ever writing ``audit_runs`` / ``trace_json``.
    """
    finalize_idx = _step_index(plan, "finalize_run")
    generate_idx = _step_index(plan, "generate_report")
    audit_idx = _step_index(plan, "audit_persist")
    persist_indices = [
        index for index, step in enumerate(plan.steps) if step.step in _PERSIST_STEPS
    ]

    issues: list[str] = []

    # Always-required terminal steps.
    if finalize_idx is None:
        issues.append(
            "V2 pipelines must include finalize_run as the last step; otherwise "
            "review_runs.analysis_result_json / overall_summary / trace_json stay stale"
        )
    if audit_idx is None:
        issues.append(
            "V2 pipelines must include audit_persist (AGENTS.md audit invariant); "
            "without it audit_runs would never get the V2 run's trace"
        )

    # audit_persist hashes the produced report+findings into audit_runs. Even
    # on a no-persist V2 pipeline (e.g. a parse->chunk->audit_persist->
    # generate_report->finalize_run plan), audit_persist run *before* the
    # report is generated would commit a hash over stale/empty state. Require
    # generate_report to be present and to run before audit_persist regardless
    # of whether persist_finding/persist_artifact appear.
    if audit_idx is not None and generate_idx is None:
        issues.append(
            "audit_persist requires generate_report earlier in the pipeline; "
            "without it the audit hash would cover stale/empty state.report"
        )
    if audit_idx is not None and generate_idx is not None and audit_idx < generate_idx:
        issues.append(
            "audit_persist must run after generate_report so the audit hash "
            "covers the produced report, not stale state.report"
        )

    # Conditional checks for persist ordering.
    if persist_indices:
        if generate_idx is None:
            issues.append(
                "pipeline writes findings/artifacts but lacks generate_report; "
                "analysis_result_json would be empty"
            )
        if generate_idx is not None and min(persist_indices) < generate_idx:
            issues.append(
                "persist_finding/persist_artifact appears before generate_report; "
                "V1 synthesizes fallback findings into the report, so persistence must "
                "run after generate_report"
            )
        if audit_idx is not None and audit_idx < max(persist_indices):
            issues.append(
                "audit_persist must run after persist_finding/persist_artifact"
            )
        if finalize_idx is not None and finalize_idx < max(persist_indices):
            issues.append("finalize_run must run after persist_finding/persist_artifact")
    if finalize_idx is not None and audit_idx is not None and finalize_idx < audit_idx:
        issues.append("finalize_run must run after audit_persist")
    if finalize_idx is not None and generate_idx is not None and finalize_idx < generate_idx:
        issues.append("finalize_run must run after generate_report")

    # generate_report freezes state.report. Any business step appearing after
    # it (postprocess_findings, chart_qc_rule_gate_v2, aggregate_findings,
    # llm_reason, retrieve_evidence, ...) would mutate state.findings while
    # the already-frozen report is what review_runs.report and audit_runs hash
    # — DB findings and the persisted report would diverge. Only the allow-
    # listed compiler / persistence / audit / finalize tail may follow.
    if generate_idx is not None:
        for trailing in plan.steps[generate_idx + 1 :]:
            if trailing.step not in _ALLOWED_AFTER_GENERATE_REPORT:
                issues.append(
                    f"step '{trailing.step}' must run before generate_report; "
                    "trailing business steps would mutate findings/report after "
                    "state.report has been frozen, causing DB findings and the "
                    "persisted report to diverge"
                )

    # chart_qc V2 must run the same compiler tail V1 always runs (build ->
    # compile -> project). When CHART_QC_COMPILER=new_shadow is enabled the
    # tail produces qc_projection_manifest + shadow qc_finding rows; a
    # chart_qc pipeline that omits any of the three would silently skip
    # those writes while still reporting success. Hydration prereqs already
    # enforce build->compile->project ordering when they appear; this guard
    # covers the "omitted entirely" case.
    if (plan.capability_type or "").strip() == "chart_qc":
        for required in _CHART_QC_REQUIRED_COMPILER_TAIL:
            if _step_index(plan, required) is None:
                issues.append(
                    f"chart_qc V2 pipelines must include {required}; V1's chart_qc "
                    "graph runs the entire build_report_inputs -> compile_chart_qc_report "
                    "-> project_compiler_shadow tail unconditionally, and "
                    "CHART_QC_COMPILER=new_shadow needs the qc_projection_manifest / "
                    "shadow qc_finding rows it writes"
                )

    # finalize_run must be the absolute last step. Any step after finalize_run
    # would mutate state.report / state.findings / state.case_skill_run after
    # review_runs.analysis_result_json, audit_runs.trace_json, and
    # findings.* have already been committed — that's straight schema /
    # audit drift since the persisted rows reflect the pre-trailing-step
    # snapshot. Reject so the worker stays on V1.
    if finalize_idx is not None and finalize_idx != len(plan.steps) - 1:
        trailing = [step.step for step in plan.steps[finalize_idx + 1 :]]
        issues.append(
            "finalize_run must be the last step in the pipeline; trailing steps "
            f"would mutate state after audit/findings already committed: {trailing}"
        )

    return issues


def _hydration_issues(plan: CompiledPipelinePlan) -> list[str]:
    seen: set[str] = set()
    issues: list[str] = []
    for step in plan.steps:
        prereqs = _HYDRATION_PREREQS.get(step.step, ())
        # ``run_reasoning_units`` and ``llm_reason`` are alternatives; if either
        # has run, the other can be skipped and dependents are still satisfied.
        for prereq in prereqs:
            if prereq in seen:
                continue
            if prereq == "llm_reason" and "run_reasoning_units" in seen:
                continue
            issues.append(f"{step.step} requires '{prereq}' earlier in the pipeline")
        seen.add(step.step)
    return issues


def _missing_step_handlers(plan: CompiledPipelinePlan) -> list[str]:
    """Return step names referenced by ``plan`` that the legacy registry can't handle.

    Building the registry needs a real ``conn`` only because some handlers
    close over it; here we just inspect which step names the registry exposes,
    so a stub object is safe.
    """
    from app.skills_runtime.pipeline_runner import build_legacy_graph_step_registry

    registry = build_legacy_graph_step_registry(conn=None, persist_findings=lambda _state: None)
    available = set(registry.steps())
    referenced = {step.step for step in plan.steps if step.step}
    return sorted(referenced - available)


def _extract_pipeline_plan(skill_version: dict[str, Any]) -> Any:
    """Pull the raw pipeline list off a skill_version row.

    Markdown import stores the parsed list under
    ``skill_config_json["pipeline"]``. Some callers may also pre-compile and
    stash a pipeline_plan dict — we accept both.
    """
    skill_config = loads_json(skill_version.get("skill_config_json"), {})
    if not isinstance(skill_config, dict):
        return None

    pipeline = skill_config.get("pipeline")
    if isinstance(pipeline, list) and pipeline:
        return pipeline

    plan_dict = skill_config.get("pipeline_plan")
    if isinstance(plan_dict, dict):
        steps = plan_dict.get("steps")
        if isinstance(steps, list) and steps:
            return [
                {
                    "step": step.get("step"),
                    "sequence_no": step.get("sequence_no"),
                    "config": step.get("config") if isinstance(step.get("config"), dict) else {},
                }
                for step in steps
                if isinstance(step, dict) and step.get("step")
            ]
    return None


def _compile_plan(raw_pipeline: Any, *, capability_type: str) -> CompiledPipelinePlan:
    return compile_pipeline_plan(raw_pipeline, capability_type=capability_type)


def collect_default_v2_steps(plan: CompiledPipelinePlan) -> tuple[PipelineStepPlan, ...]:
    """Return the steps in execution order as the runner will see them."""
    return tuple(plan.steps)
