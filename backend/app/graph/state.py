from __future__ import annotations

from typing import Any, Literal, TypedDict

RunStatus = Literal["enqueueing", "queued", "running", "success", "failed", "blocked", "cancelled", "partial_failed"]
FinalOutcome = Literal["normal", "insufficient_info", "blocked", "issue", "review_needed", "ok"]


class GraphFlags(TypedDict, total=False):
    insufficient_info: bool
    blocked: bool


class GraphState(TypedDict, total=False):
    run_id: str
    llm_config_version: int
    case_id: str
    case_version: int
    user_id: str
    review_types: list[str]
    selected_skills: list[dict[str, Any]]
    product_id: str
    runtime_adapter: str
    launch_contract: dict[str, Any]
    preloaded_skill_config: dict[str, Any]
    current_case_skill_run: dict[str, Any]
    current_case_skill_run_id: str
    current_skill_id: str
    current_capability_type: str
    runtime_options: dict[str, Any]
    patient_context: dict[str, Any]
    files: list[dict[str, Any]]
    case_basic: dict[str, Any]

    parsed_text: str
    parsed_pages: list[dict[str, Any]]
    chunks: list[dict[str, Any]]
    patient_facts: dict[str, Any]
    structured_facts_status: str
    structured_facts_error_text: str
    findings: list[dict[str, Any]]
    retrieval_trace: list[dict[str, Any]]
    report: dict[str, Any]
    llm_events: list[dict[str, Any]]

    clinical_decision_facts: dict[str, Any]
    gated_rules: list[dict[str, Any]]
    gating_missing_info: list[str]
    per_rule_evidence: dict[str, list[dict[str, Any]]]
    per_rule_parent_contexts: dict[str, list[dict[str, Any]]]

    skill_versions_used: list[str]
    skill_version_bundle: list[dict[str, Any]]
    facts_contract_id: str
    catalog_id: str
    catalog_version: str
    catalog_hash: str
    report_template_id: str
    method_compile_hash: str
    skill_ids_used: list[str]
    skill_dsl_bundle: dict[str, dict[str, Any]]
    skill_meta_bundle: dict[str, dict[str, Any]]
    skill_config_bundle: dict[str, dict[str, Any]]
    skill_authoring_bundle: dict[str, dict[str, Any]]
    document_sections_bundle: dict[str, dict[str, Any]]
    qc_verifier_context: dict[str, Any]
    chart_assets: dict[str, Any]
    catalog_shadow: dict[str, Any]
    report_inputs: dict[str, Any]
    compiled_report: dict[str, Any]
    compiler_shadow: dict[str, Any]
    artifact_blueprint: dict[str, Any]
    rule_citation_registry_bundle: dict[str, dict[str, list[dict[str, Any]]]]
    domain_profile_bundle: dict[str, dict[str, Any]]
    resolved_rule_assets: list[dict[str, Any]]
    resolved_rule_assets_bundle: dict[str, list[dict[str, Any]]]
    reference_scope: dict[str, Any]
    reference_scope_bundle: dict[str, dict[str, Any]]
    resolved_data_sources: list[dict[str, Any]]
    resolved_data_sources_bundle: dict[str, list[dict[str, Any]]]
    expanded_table_sheet: dict[str, Any]
    terminology_ref: dict[str, Any] | None
    terminology_identity: dict[str, Any] | None
    table_patient_facts: list[dict[str, Any]]
    per_patient_summary: dict[str, Any]
    table_batch_report: dict[str, Any]
    extension_facts: dict[str, Any]
    extension_facts_status: str
    derived_views: dict[str, Any]
    derived_views_status: str
    report_sections: dict[str, Any]
    platform_document_outputs: list[dict[str, Any]]
    platform_reasoning_executed: bool
    unit_outcomes: list[dict[str, Any]]
    outcome_summary: dict[str, Any]
    chart_qc_0603_result: dict[str, Any]
    chart_qc_0603_medical_record_map: dict[str, Any]
    result_schema_version: str
    aggregator_version: str
    missing_facts: list[str]
    missing_facts_raw: dict[str, list[str]]
    checked_facts: dict[str, str]
    aggregated_findings: list[dict[str, Any]]
    status: RunStatus
    final_outcome: FinalOutcome
    errors: list[dict[str, Any]]
    warnings: list[dict[str, Any]]
    metrics: dict[str, Any]
    flags: GraphFlags
