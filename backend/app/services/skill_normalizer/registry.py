from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

LEGACY_NO_CATALOG = "__legacy_no_catalog__"
UNKNOWN_LEGACY_CONTRACT = "__unknown_legacy_contract__"


@dataclass(frozen=True)
class MethodTypeRegistryEntry:
    review_type: str
    label: str
    support_status: str
    publish_gate: str
    publish_blocked_reason: Optional[str]
    next_action_code: str
    next_action_label: str
    capability_type: str
    method_type: Optional[str] = None
    method_type_label: Optional[str] = None
    domain_variant: Optional[str] = None
    domain_variant_label: Optional[str] = None
    facts_contract_id: Optional[str] = None
    facts_contract_label: Optional[str] = None
    hybrid_contract_id: Optional[str] = None
    authoring_hint_allowed: bool = False
    nl_authoring_persist_supported: bool = False
    method_run_assertion_required: bool = False
    knowledge_evidence_required: bool = False
    phase: str = "Phase 2"


_REGISTRY_ENTRIES: tuple[MethodTypeRegistryEntry, ...] = (
    MethodTypeRegistryEntry(
        review_type="chart_qc_case_review",
        label="病历质控",
        method_type="chart_qc_case_review",
        method_type_label="病历质控",
        support_status="existing_supported",
        publish_gate="existing_gate",
        publish_blocked_reason=None,
        facts_contract_id="chart_qc_inpatient_v1",
        facts_contract_label="病历质控事实 v1",
        next_action_code="run_existing_gate",
        next_action_label="按现有病历质控流程继续",
        capability_type="chart_qc",
        authoring_hint_allowed=True,
        nl_authoring_persist_supported=True,
        phase="Phase 1",
    ),
    MethodTypeRegistryEntry(
        review_type="medication_analysis_case_review",
        label="用药点评",
        method_type="medication_analysis_case_review",
        method_type_label="用药点评",
        support_status="v2_mvp_supported",
        publish_gate="after_dryrun",
        publish_blocked_reason="awaiting_dryrun",
        facts_contract_id="generic_clinical_facts_contract_v1",
        facts_contract_label="通用临床事实 v1",
        next_action_code="run_dryrun",
        next_action_label="完成预览后进入试跑检查",
        capability_type="medication_analysis",
        authoring_hint_allowed=True,
        nl_authoring_persist_supported=True,
        method_run_assertion_required=True,
        knowledge_evidence_required=True,
        phase="Phase 1",
    ),
    MethodTypeRegistryEntry(
        review_type="stroke_medication_review",
        label="脑卒中用药点评",
        method_type="medication_analysis_case_review",
        method_type_label="用药点评",
        domain_variant="stroke_medication_review",
        domain_variant_label="脑卒中用药点评",
        support_status="v2_mvp_supported",
        publish_gate="after_dryrun",
        publish_blocked_reason="awaiting_dryrun",
        facts_contract_id="generic_clinical_facts_contract_v1",
        facts_contract_label="通用临床事实 v1",
        next_action_code="run_dryrun",
        next_action_label="完成预览后进入试跑检查",
        capability_type="medication_analysis",
        authoring_hint_allowed=True,
        nl_authoring_persist_supported=True,
        method_run_assertion_required=True,
        knowledge_evidence_required=True,
        phase="Phase 8",
    ),
    MethodTypeRegistryEntry(
        review_type="pneumonia_medication_review",
        label="肺炎用药点评",
        method_type="medication_analysis_case_review",
        method_type_label="用药点评",
        domain_variant="pneumonia_medication_review",
        domain_variant_label="肺炎用药点评",
        support_status="v2_mvp_supported",
        publish_gate="after_dryrun",
        publish_blocked_reason="awaiting_dryrun",
        facts_contract_id="generic_clinical_facts_contract_v1",
        facts_contract_label="通用临床事实 v1",
        next_action_code="run_dryrun",
        next_action_label="完成预览后进入试跑检查",
        capability_type="medication_analysis",
        authoring_hint_allowed=True,
        nl_authoring_persist_supported=False,
        phase="Phase 1",
    ),
    MethodTypeRegistryEntry(
        review_type="ppi_medication_review",
        label="PPI 用药点评",
        method_type="medication_analysis_case_review",
        method_type_label="用药点评",
        domain_variant="ppi_medication_review",
        domain_variant_label="PPI 用药点评",
        support_status="v2_mvp_supported",
        publish_gate="after_dryrun",
        publish_blocked_reason="awaiting_dryrun",
        facts_contract_id="generic_clinical_facts_contract_v1",
        facts_contract_label="通用临床事实 v1",
        next_action_code="run_dryrun",
        next_action_label="完成预览后进入试跑检查",
        capability_type="medication_analysis",
        authoring_hint_allowed=True,
        nl_authoring_persist_supported=False,
        phase="Phase 1",
    ),
    MethodTypeRegistryEntry(
        review_type="antibiotic_medication_review",
        label="抗菌药用药点评",
        method_type="medication_analysis_case_review",
        method_type_label="用药点评",
        domain_variant="antibiotic_medication_review",
        domain_variant_label="抗菌药用药点评",
        support_status="v2_mvp_supported",
        publish_gate="after_dryrun",
        publish_blocked_reason="awaiting_dryrun",
        facts_contract_id="generic_clinical_facts_contract_v1",
        facts_contract_label="通用临床事实 v1",
        next_action_code="run_dryrun",
        next_action_label="完成预览后进入试跑检查",
        capability_type="medication_analysis",
        authoring_hint_allowed=True,
        nl_authoring_persist_supported=False,
        phase="Phase 1",
    ),
    MethodTypeRegistryEntry(
        review_type="followup_plan",
        label="随访计划",
        method_type="followup_plan",
        method_type_label="随访计划",
        support_status="v2_mvp_supported",
        publish_gate="after_dryrun",
        publish_blocked_reason="awaiting_dryrun",
        facts_contract_id="generic_clinical_facts_contract_v1",
        facts_contract_label="通用临床事实 v1",
        next_action_code="run_dryrun",
        next_action_label="完成预览后进入试跑检查",
        capability_type="clinical_method",
        authoring_hint_allowed=True,
        nl_authoring_persist_supported=True,
        method_run_assertion_required=True,
        phase="Phase 5",
    ),
    MethodTypeRegistryEntry(
        review_type="personalized_medication_plan",
        label="个体化用药方案",
        method_type="personalized_medication_plan",
        method_type_label="个体化用药方案",
        support_status="draft_only",
        publish_gate="never",
        publish_blocked_reason="type_not_publishable",
        next_action_code="draft_preview_only",
        next_action_label="当前仅开放草稿预览",
        capability_type="medication_plan",
        authoring_hint_allowed=True,
    ),
    MethodTypeRegistryEntry(
        review_type="insurance_audit",
        label="医保审核",
        method_type="insurance_audit",
        method_type_label="医保审核",
        support_status="planned",
        publish_gate="never",
        publish_blocked_reason="type_not_publishable",
        next_action_code="planned_type",
        next_action_label="等待后续版本开放",
        capability_type="insurance_audit",
        authoring_hint_allowed=True,
    ),
    MethodTypeRegistryEntry(
        review_type="insurance_appeal",
        label="医保申诉",
        method_type="insurance_appeal",
        method_type_label="医保申诉",
        support_status="planned_hybrid",
        publish_gate="never",
        publish_blocked_reason="type_not_publishable",
        facts_contract_id="generic_clinical_facts_contract_v1",
        facts_contract_label="通用临床事实 v1",
        next_action_code="run_hybrid_dryrun",
        next_action_label="完成预览后进入复合方法试跑检查",
        capability_type="hybrid_method",
        hybrid_contract_id="insurance_appeal_hybrid_v1",
        authoring_hint_allowed=True,
        nl_authoring_persist_supported=True,
        method_run_assertion_required=True,
        phase="Phase 6",
    ),
    MethodTypeRegistryEntry(
        review_type="clinical_pathway_review",
        label="临床路径审查",
        method_type="clinical_pathway_review",
        method_type_label="临床路径审查",
        support_status="planned",
        publish_gate="never",
        publish_blocked_reason="type_not_publishable",
        next_action_code="planned_type",
        next_action_label="等待后续版本开放",
        capability_type="clinical_pathway",
        authoring_hint_allowed=True,
    ),
    MethodTypeRegistryEntry(
        review_type="custom_clinical_method",
        label="自定义临床方法",
        method_type="custom_clinical_method",
        method_type_label="自定义临床方法",
        support_status="candidate",
        publish_gate="never",
        publish_blocked_reason="method_type_not_confirmed",
        next_action_code="confirm_type",
        next_action_label="已识别为自定义方法，请补充更具体描述",
        capability_type="clinical_method",
        authoring_hint_allowed=True,
    ),
)

_REGISTRY_BY_REVIEW_TYPE = {entry.review_type: entry for entry in _REGISTRY_ENTRIES}
_REGISTRY_BY_METHOD_TYPE = {
    entry.method_type: entry
    for entry in _REGISTRY_ENTRIES
    if entry.method_type and entry.review_type == entry.method_type
}


def list_method_type_registry_entries() -> tuple[MethodTypeRegistryEntry, ...]:
    return _REGISTRY_ENTRIES


def get_registry_entry(review_type: Optional[str]) -> Optional[MethodTypeRegistryEntry]:
    return _REGISTRY_BY_REVIEW_TYPE.get(str(review_type or "").strip())


def get_review_type_entry(review_type: Optional[str]) -> Optional[MethodTypeRegistryEntry]:
    return get_registry_entry(review_type)


def get_method_type_entry(method_type: Optional[str]) -> Optional[MethodTypeRegistryEntry]:
    return _REGISTRY_BY_METHOD_TYPE.get(str(method_type or "").strip())


def authoring_hint_review_types() -> tuple[str, ...]:
    return tuple(entry.review_type for entry in _REGISTRY_ENTRIES if entry.authoring_hint_allowed)


def canonical_method_types() -> tuple[str, ...]:
    return tuple(
        entry.method_type
        for entry in _REGISTRY_ENTRIES
        if entry.authoring_hint_allowed and entry.method_type and entry.review_type == entry.method_type
    )


def domain_variant_review_types() -> tuple[str, ...]:
    return tuple(entry.domain_variant for entry in _REGISTRY_ENTRIES if entry.domain_variant)


def nl_authoring_supported_review_types() -> tuple[str, ...]:
    return tuple(entry.review_type for entry in _REGISTRY_ENTRIES if entry.nl_authoring_persist_supported)


def method_run_assertion_review_types() -> tuple[str, ...]:
    return tuple(
        entry.review_type
        for entry in _REGISTRY_ENTRIES
        if entry.nl_authoring_persist_supported and entry.method_run_assertion_required
    )


def knowledge_evidence_required_review_types() -> tuple[str, ...]:
    return tuple(
        entry.review_type
        for entry in _REGISTRY_ENTRIES
        if entry.nl_authoring_persist_supported and entry.knowledge_evidence_required
    )


def is_canonical_method_type(value: Optional[str]) -> bool:
    return str(value or "").strip() in set(canonical_method_types())


def is_domain_variant(value: Optional[str]) -> bool:
    return str(value or "").strip() in set(domain_variant_review_types())


def method_type_label(method_type: Optional[str]) -> str:
    entry = get_method_type_entry(method_type)
    return entry.method_type_label if entry and entry.method_type_label else "待确认"


def domain_variant_label(domain_variant: Optional[str]) -> Optional[str]:
    entry = get_registry_entry(domain_variant)
    return entry.domain_variant_label if entry else None


def capability_type_for_review_type(review_type: Optional[str]) -> str:
    entry = get_registry_entry(review_type)
    if entry:
        return entry.capability_type
    if review_type:
        return "medication_review"
    return "chart_qc"


def readiness_base_for_method_type(method_type: Optional[str]) -> dict[str, object]:
    entry = get_method_type_entry(method_type)
    if entry is None:
        return {
            "support_status": "candidate",
            "publish_gate": "never",
            "publish_blocked_reason": "method_type_not_confirmed",
            "facts_contract_id": None,
            "facts_contract_label": None,
            "next_action": {"code": "confirm_type", "label": "先确认方法类型"},
        }

    return {
        "support_status": entry.support_status,
        "publish_gate": entry.publish_gate,
        "publish_blocked_reason": entry.publish_blocked_reason,
        "facts_contract_id": entry.facts_contract_id,
        "facts_contract_label": entry.facts_contract_label,
        "next_action": {"code": entry.next_action_code, "label": entry.next_action_label},
    }


__all__ = [
    "LEGACY_NO_CATALOG",
    "MethodTypeRegistryEntry",
    "UNKNOWN_LEGACY_CONTRACT",
    "authoring_hint_review_types",
    "canonical_method_types",
    "capability_type_for_review_type",
    "domain_variant_label",
    "domain_variant_review_types",
    "get_method_type_entry",
    "get_registry_entry",
    "get_review_type_entry",
    "is_canonical_method_type",
    "is_domain_variant",
    "knowledge_evidence_required_review_types",
    "list_method_type_registry_entries",
    "method_run_assertion_review_types",
    "method_type_label",
    "nl_authoring_supported_review_types",
    "readiness_base_for_method_type",
]
