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


def llm_extract_patient_facts(context: Dict[str, Any]) -> Tuple[dict, dict]:
    return get_llm_client().call_structured(
        task_name="extract_patient_facts",
        context=context,
        output_model=ExtractPatientFactsResult,
        allowed_tools=["search_chunks", "get_chunk"],
        model_override=resolve_task_model("extract_patient_facts"),
    )


def llm_extract_segment_facts(context: Dict[str, Any]) -> Tuple[dict, dict]:
    """Extract structured clinical facts from a single document segment."""
    return get_llm_client().call_structured(
        task_name="extract_segment_facts",
        context=context,
        output_model=ExtractSegmentFactsResult,
        allowed_tools=["search_chunks", "get_chunk"],
        model_override=resolve_task_model("extract_segment_facts"),
    )


def llm_rerank_evidence(context: Dict[str, Any]) -> Tuple[dict, dict]:
    return get_llm_client().call_structured(
        task_name="rerank_evidence",
        context=context,
        output_model=EvidenceRerankResult,
        allowed_tools=["search_chunks", "get_chunk"],
        model_override=resolve_task_model("rerank_evidence"),
    )


def llm_generate_report(context: Dict[str, Any]) -> Tuple[dict, dict]:
    return get_llm_client().call_structured(
        task_name="generate_report",
        context=context,
        output_model=ReportGenerationResult,
        allowed_tools=["bind_evidence"],
        model_override=resolve_task_model("generate_report"),
    )


def llm_assess_medication_finding(context: Dict[str, Any]) -> Tuple[dict, dict]:
    return get_llm_client().call_structured(
        task_name="assess_medication_finding",
        context=context,
        output_model=FindingAssessmentResult,
        allowed_tools=["search_chunks", "bind_evidence"],
        model_override=resolve_task_model("assess_medication_finding"),
    )


def llm_skill_reasoning(context: Dict[str, Any]) -> Tuple[dict, dict]:
    """Run Skill-driven LLM reasoning: evaluate patient facts against Skill rules."""
    return get_llm_client().call_structured(
        task_name="skill_reasoning",
        context=context,
        output_model=SkillReasoningResult,
        allowed_tools=["search_chunks", "get_chunk"],
        model_override=resolve_task_model("skill_reasoning"),
    )


def llm_compile_skill(context: Dict[str, Any]) -> Tuple[dict, dict]:
    return get_llm_client().call_structured(
        task_name="compile_skill",
        context=context,
        output_model=SkillCompileResult,
        allowed_tools=["validate_skill_dsl"],
        model_override=resolve_task_model("compile_skill"),
    )


def llm_strategy_review(context: Dict[str, Any]) -> Tuple[dict, dict]:
    return get_llm_client().call_structured(
        task_name="strategy_review",
        context=context,
        output_model=StrategyReviewResult,
        allowed_tools=["bind_evidence"],
        model_override=resolve_task_model("strategy_review"),
    )
