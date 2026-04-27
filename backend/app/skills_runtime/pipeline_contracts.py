from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class PipelineBlockContract:
    step: str
    scope: str = "per_skill"
    inputs: tuple[str, ...] = ()
    outputs: tuple[str, ...] = ()
    side_effects: tuple[str, ...] = ()
    capabilities: tuple[str, ...] = ()
    version: int = 1
    raises_skill_failure: tuple[str, ...] = ()
    raises_system_failure: tuple[str, ...] = ()
    cancellable: bool = True
    idempotency: str = "orchestrator"
    version_compat: str = "pinned"


_CONTRACTS: dict[str, PipelineBlockContract] = {
    "parse_pdf": PipelineBlockContract(
        step="parse_pdf",
        scope="shared",
        outputs=("parsed_text", "parsed_pages"),
        side_effects=("source_file",),
        capabilities=("*",),
        raises_system_failure=("pdf_parse_failed",),
    ),
    "chunk_documents": PipelineBlockContract(
        step="chunk_documents",
        scope="shared",
        inputs=("parsed_text",),
        outputs=("chunks",),
        side_effects=("retrieval_chunks",),
        capabilities=("*",),
        raises_system_failure=("chunking_failed",),
    ),
    "classify_subtype": PipelineBlockContract(
        step="classify_subtype",
        scope="shared",
        inputs=("document_sections_bundle",),
        outputs=("document_subtype_audit",),
        capabilities=("*",),
        raises_skill_failure=("subtype_classification_failed",),
    ),
    "extract_chart_sections": PipelineBlockContract(
        step="extract_chart_sections",
        scope="shared",
        inputs=("document_sections_bundle",),
        outputs=("chart_document", "chart_section"),
        side_effects=("chart_document", "chart_section"),
        capabilities=("*",),
        raises_skill_failure=("chart_section_extraction_failed",),
        idempotency="self",
    ),
    "populate_chart_assets": PipelineBlockContract(
        step="populate_chart_assets",
        inputs=("document_sections_bundle",),
        outputs=("qc_verifier_context",),
        side_effects=("chart_document", "chart_section", "document_subtype_audit"),
        capabilities=("chart_qc",),
        raises_skill_failure=("chart_assets_failed",),
        idempotency="self",
    ),
    "build_document_sections": PipelineBlockContract(
        step="build_document_sections",
        scope="shared",
        inputs=("parsed_text", "chunks"),
        outputs=("document_sections_bundle",),
        capabilities=("*",),
        raises_skill_failure=("section_extraction_failed",),
    ),
    "extract_patient_facts": PipelineBlockContract(
        step="extract_patient_facts",
        scope="shared",
        inputs=("parsed_text", "chunks"),
        outputs=("patient_facts",),
        capabilities=("*",),
        raises_skill_failure=("patient_facts_failed",),
    ),
    "extract_clinical_facts_v1": PipelineBlockContract(
        step="extract_clinical_facts_v1",
        scope="shared",
        inputs=("patient_facts",),
        outputs=("clinical_decision_facts",),
        capabilities=("*",),
        raises_skill_failure=("clinical_facts_failed",),
    ),
    "build_extension_facts": PipelineBlockContract(
        step="build_extension_facts",
        inputs=("patient_facts", "clinical_decision_facts"),
        outputs=("extension_facts",),
        capabilities=("*",),
        idempotency="self",
    ),
    "derive_skill_views": PipelineBlockContract(
        step="derive_skill_views",
        inputs=("extension_facts",),
        outputs=("derived_views",),
        capabilities=("*",),
        idempotency="self",
    ),
    "load_skill_version": PipelineBlockContract(
        step="load_skill_version",
        inputs=("current_skill_id",),
        outputs=("skill_dsl_bundle", "skill_meta_bundle", "skill_config_bundle"),
        capabilities=("*",),
        raises_skill_failure=("skill_version_load_failed",),
    ),
    "retrieve_evidence": PipelineBlockContract(
        step="retrieve_evidence",
        inputs=("findings", "skill_dsl_bundle"),
        outputs=("_evidence_candidates",),
        capabilities=("*",),
        raises_skill_failure=("evidence_retrieval_failed",),
    ),
    "bind_evidence": PipelineBlockContract(
        step="bind_evidence",
        inputs=("findings", "_evidence_candidates"),
        outputs=("findings",),
        capabilities=("*",),
        raises_skill_failure=("evidence_binding_failed",),
        idempotency="self",
    ),
    "run_reasoning_units": PipelineBlockContract(
        step="run_reasoning_units",
        inputs=("skill_dsl_bundle", "skill_meta_bundle", "patient_facts"),
        outputs=("findings", "platform_document_outputs"),
        capabilities=("*",),
        raises_skill_failure=("reasoning_units_failed",),
        cancellable=False,
    ),
    "aggregate_findings": PipelineBlockContract(
        step="aggregate_findings",
        inputs=("findings",),
        outputs=("aggregated_findings",),
        capabilities=("*",),
        idempotency="self",
    ),
    "assess_findings_with_llm": PipelineBlockContract(
        step="assess_findings_with_llm",
        inputs=("findings",),
        outputs=("findings",),
        capabilities=("*",),
        raises_skill_failure=("guardrails_failed",),
        idempotency="self",
    ),
    "postprocess_findings": PipelineBlockContract(
        step="postprocess_findings",
        inputs=("findings",),
        outputs=("findings",),
        capabilities=("*",),
        raises_skill_failure=("postprocess_failed",),
        idempotency="self",
    ),
    "chart_qc_rule_gate_v2": PipelineBlockContract(
        step="chart_qc_rule_gate_v2",
        inputs=("findings",),
        outputs=("findings",),
        capabilities=("chart_qc",),
        raises_skill_failure=("rule_gate_failed",),
        idempotency="self",
    ),
    "build_report_inputs": PipelineBlockContract(
        step="build_report_inputs",
        inputs=("findings",),
        outputs=("report_inputs",),
        capabilities=("*",),
        raises_skill_failure=("report_inputs_failed",),
    ),
    "compile_chart_qc_report": PipelineBlockContract(
        step="compile_chart_qc_report",
        inputs=("findings", "report_inputs"),
        outputs=("report",),
        capabilities=("chart_qc",),
        raises_skill_failure=("chart_qc_compile_failed",),
    ),
    "project_compiler_shadow": PipelineBlockContract(
        step="project_compiler_shadow",
        inputs=("findings", "report"),
        side_effects=("qc_projection_manifest", "qc_finding"),
        capabilities=("chart_qc",),
        raises_skill_failure=("compiler_shadow_failed",),
        idempotency="self",
    ),
    "generate_report": PipelineBlockContract(
        step="generate_report",
        inputs=("findings",),
        outputs=("report",),
        capabilities=("*",),
        raises_skill_failure=("report_generation_failed",),
    ),
    "finalize_run": PipelineBlockContract(
        step="finalize_run",
        inputs=("findings", "report"),
        side_effects=("review_runs",),
        capabilities=("*",),
        raises_system_failure=("finalize_failed",),
        idempotency="self",
    ),
    "audit_persist": PipelineBlockContract(
        step="audit_persist",
        inputs=("report",),
        side_effects=("audit_runs",),
        capabilities=("*",),
        raises_system_failure=("audit_persist_failed",),
        idempotency="self",
    ),
    "pre_retrieve_kb": PipelineBlockContract(
        step="pre_retrieve_kb",
        inputs=("chunks", "skill_kb_binding"),
        outputs=("per_skill_kb"),
        capabilities=("*",),
        raises_skill_failure=("kb_retrieval_failed",),
    ),
    "llm_reason": PipelineBlockContract(
        step="llm_reason",
        inputs=("current_skill", "per_skill_kb"),
        outputs=("findings", "platform_document_outputs"),
        capabilities=("*",),
        raises_skill_failure=("llm_reasoning_failed",),
        cancellable=False,
    ),
    "catalog_evaluate": PipelineBlockContract(
        step="catalog_evaluate",
        inputs=("findings", "current_capability_type", "catalog_snapshot_hash"),
        outputs=("findings",),
        capabilities=("*",),
        raises_skill_failure=("catalog_evaluation_failed",),
    ),
    "persist_finding": PipelineBlockContract(
        step="persist_finding",
        inputs=("findings", "current_case_skill_run"),
        side_effects=("finding", "evidence_links"),
        capabilities=("*",),
        raises_system_failure=("finding_persist_failed",),
        idempotency="self",
    ),
    "persist_artifact": PipelineBlockContract(
        step="persist_artifact",
        inputs=("platform_document_outputs", "current_case_skill_run"),
        side_effects=("review_artifact", "artifact_block_evidence", "evidence_links"),
        capabilities=("*",),
        raises_system_failure=("artifact_persist_failed",),
        idempotency="self",
    ),
}


def get_pipeline_block_contract(step: str) -> PipelineBlockContract | None:
    return _CONTRACTS.get(str(step or "").strip())


def validate_pipeline_for_capability(
    pipeline: list[dict[str, Any]],
    *,
    capability_type: str,
) -> list[str]:
    warnings: list[str] = []
    capability = str(capability_type or "").strip()
    for item in pipeline:
        step = str((item or {}).get("step") or "").strip()
        contract = get_pipeline_block_contract(step)
        if contract is None:
            warnings.append(f"unknown pipeline step: {step}")
            continue
        if "*" not in contract.capabilities and capability not in contract.capabilities:
            warnings.append(f"{step} is only supported for: {', '.join(contract.capabilities)}")
    return warnings
