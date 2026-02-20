from __future__ import annotations

from typing import Any, Dict, List, Tuple

from app.llm.client import get_llm_client
from app.llm.structured_output import (
    EvidenceRerankResult,
    ExtractPatientFactsResult,
    FindingAssessmentResult,
    ReportGenerationResult,
    SkillCompileResult,
)


def llm_extract_patient_facts(context: Dict[str, Any]) -> Tuple[dict, dict]:
    return get_llm_client().call_structured(
        task_name="extract_patient_facts",
        context=context,
        output_model=ExtractPatientFactsResult,
        allowed_tools=["search_chunks", "get_chunk"],
    )


def llm_rerank_evidence(context: Dict[str, Any]) -> Tuple[dict, dict]:
    return get_llm_client().call_structured(
        task_name="rerank_evidence",
        context=context,
        output_model=EvidenceRerankResult,
        allowed_tools=["search_chunks", "get_chunk"],
    )


def llm_generate_report(context: Dict[str, Any]) -> Tuple[dict, dict]:
    return get_llm_client().call_structured(
        task_name="generate_report",
        context=context,
        output_model=ReportGenerationResult,
        allowed_tools=["bind_evidence"],
    )


def llm_assess_medication_finding(context: Dict[str, Any]) -> Tuple[dict, dict]:
    return get_llm_client().call_structured(
        task_name="assess_medication_finding",
        context=context,
        output_model=FindingAssessmentResult,
        allowed_tools=["search_chunks", "bind_evidence"],
    )


def llm_compile_skill(context: Dict[str, Any]) -> Tuple[dict, dict]:
    return get_llm_client().call_structured(
        task_name="compile_skill",
        context=context,
        output_model=SkillCompileResult,
        allowed_tools=["validate_skill_dsl"],
    )
