from __future__ import annotations

from typing import Any, Literal, TypedDict

RunStatus = Literal["queued", "running", "success", "failed", "blocked"]
FinalOutcome = Literal["normal", "insufficient_info"]


class GraphFlags(TypedDict, total=False):
    insufficient_info: bool
    blocked: bool


class GraphState(TypedDict, total=False):
    run_id: str
    case_id: str
    user_id: str
    review_types: list[str]
    runtime_options: dict[str, Any]
    patient_context: dict[str, Any]
    files: list[dict[str, Any]]

    parsed_text: str
    parsed_pages: list[dict[str, Any]]
    chunks: list[dict[str, Any]]
    patient_facts: dict[str, Any]
    findings: list[dict[str, Any]]
    retrieval_trace: list[dict[str, Any]]
    report: dict[str, Any]
    llm_events: list[dict[str, Any]]

    clinical_decision_facts: dict[str, Any]
    gated_rules: list[dict[str, Any]]
    gating_missing_info: list[str]
    per_rule_evidence: dict[str, list[dict[str, Any]]]

    skill_versions_used: list[str]
    skill_ids_used: list[str]
    skill_dsl_bundle: dict[str, dict[str, Any]]
    skill_meta_bundle: dict[str, dict[str, Any]]
    domain_profile_bundle: dict[str, dict[str, Any]]
    report_sections: dict[str, Any]
    aggregator_version: str
    missing_facts: list[str]
    missing_facts_raw: dict[str, list[str]]
    checked_facts: dict[str, str]
    aggregated_findings: list[dict[str, Any]]
    status: RunStatus
    final_outcome: FinalOutcome
    errors: list[dict[str, Any]]
    warnings: list[dict[str, Any]]
    flags: GraphFlags
