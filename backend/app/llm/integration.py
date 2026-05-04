from __future__ import annotations

from typing import Any, Dict, List, Tuple

from app.llm.client import get_llm_client
from app.llm.model_router import resolve_task_model
from app.llm.structured_output import (
    EvidenceRerankResult,
    ExtractPatientFactsResult,
    ExtractSegmentFactsResult,
    FindingAssessmentResult,
    ReportGenerationResult,
    SkillCompileResult,
    SkillReasoningResult,
    StrategyReviewResult,
)

_CHART_QC_INPATIENT_V2 = "chart_qc_inpatient_v2"


def _deterministic_for_context(context: Dict[str, Any]) -> bool:
    """Use deterministic LLM controls for chart_qc v2 runtime calls."""
    candidates = [context]
    runtime_context = context.get("runtime_context")
    if isinstance(runtime_context, dict):
        candidates.append(runtime_context)
    for candidate in candidates:
        if candidate.get("facts_contract_id") == _CHART_QC_INPATIENT_V2:
            return True
        facts_contract = candidate.get("facts_contract")
        if isinstance(facts_contract, dict) and facts_contract.get("contract_id") == _CHART_QC_INPATIENT_V2:
            return True
        authoring_bundle = candidate.get("authoring_bundle")
        if isinstance(authoring_bundle, dict):
            bundled_contract = authoring_bundle.get("facts_contract")
            if isinstance(bundled_contract, dict) and bundled_contract.get("contract_id") == _CHART_QC_INPATIENT_V2:
                return True
        method_bundle = candidate.get("method_bundle")
        if isinstance(method_bundle, dict) and method_bundle.get("facts_contract_id") == _CHART_QC_INPATIENT_V2:
            return True
    return False


def llm_extract_patient_facts(context: Dict[str, Any]) -> Tuple[dict, dict]:
    return get_llm_client().call_structured(
        task_name="extract_patient_facts",
        context=context,
        output_model=ExtractPatientFactsResult,
        allowed_tools=["search_chunks", "get_chunk"],
        model_override=resolve_task_model("extract_patient_facts"),
        deterministic=_deterministic_for_context(context),
    )


def llm_extract_segment_facts(context: Dict[str, Any]) -> Tuple[dict, dict]:
    """Extract structured clinical facts from a single document segment."""
    return get_llm_client().call_structured(
        task_name="extract_segment_facts",
        context=context,
        output_model=ExtractSegmentFactsResult,
        allowed_tools=["search_chunks", "get_chunk"],
        model_override=resolve_task_model("extract_segment_facts"),
        deterministic=_deterministic_for_context(context),
    )


def llm_rerank_evidence(context: Dict[str, Any]) -> Tuple[dict, dict]:
    return get_llm_client().call_structured(
        task_name="rerank_evidence",
        context=context,
        output_model=EvidenceRerankResult,
        allowed_tools=["search_chunks", "get_chunk"],
        model_override=resolve_task_model("rerank_evidence"),
        deterministic=_deterministic_for_context(context),
    )


def llm_generate_report(context: Dict[str, Any]) -> Tuple[dict, dict]:
    return get_llm_client().call_structured(
        task_name="generate_report",
        context=context,
        output_model=ReportGenerationResult,
        allowed_tools=["bind_evidence"],
        model_override=resolve_task_model("generate_report"),
        deterministic=_deterministic_for_context(context),
    )


def llm_assess_medication_finding(context: Dict[str, Any]) -> Tuple[dict, dict]:
    return get_llm_client().call_structured(
        task_name="assess_medication_finding",
        context=context,
        output_model=FindingAssessmentResult,
        allowed_tools=["search_chunks", "bind_evidence"],
        model_override=resolve_task_model("assess_medication_finding"),
        deterministic=_deterministic_for_context(context),
    )


def llm_skill_reasoning(context: Dict[str, Any]) -> Tuple[dict, dict]:
    """Run Skill-driven LLM reasoning: evaluate patient facts against Skill rules."""
    return get_llm_client().call_structured(
        task_name="skill_reasoning",
        context=context,
        output_model=SkillReasoningResult,
        allowed_tools=["search_chunks", "get_chunk"],
        model_override=resolve_task_model("skill_reasoning"),
        deterministic=_deterministic_for_context(context),
    )


def llm_compile_skill(context: Dict[str, Any]) -> Tuple[dict, dict]:
    return get_llm_client().call_structured(
        task_name="compile_skill",
        context=context,
        output_model=SkillCompileResult,
        allowed_tools=["validate_skill_dsl"],
        model_override=resolve_task_model("compile_skill"),
        deterministic=_deterministic_for_context(context),
    )


def llm_strategy_review(context: Dict[str, Any]) -> Tuple[dict, dict]:
    return get_llm_client().call_structured(
        task_name="strategy_review",
        context=context,
        output_model=StrategyReviewResult,
        allowed_tools=["bind_evidence"],
        model_override=resolve_task_model("strategy_review"),
        deterministic=_deterministic_for_context(context),
    )
