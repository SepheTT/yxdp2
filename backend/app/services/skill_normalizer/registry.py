from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

import yaml

LEGACY_NO_CATALOG = "__legacy_no_catalog__"
UNKNOWN_LEGACY_CONTRACT = "__unknown_legacy_contract__"
_COMPATIBILITY_PATH = Path(__file__).with_name("chart_qc_compatibility.yaml")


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

    def payload(self, *, include_legacy_options: bool = False) -> dict[str, Any]:
        facts_contract_id = self.facts_contract_id
        if self.review_type == "chart_qc_case_review":
            facts_contract_id = default_facts_contract_for_review_type(self.review_type)
        return {
            "review_type": self.review_type,
            "label": self.label,
            "method_type": self.method_type,
            "method_type_label": self.method_type_label,
            "domain_variant": self.domain_variant,
            "domain_variant_label": self.domain_variant_label,
            "support_status": self.support_status,
            "publish_gate": self.publish_gate,
            "publish_blocked_reason": self.publish_blocked_reason,
            "next_action": {
                "code": self.next_action_code,
                "label": self.next_action_label,
            },
            "capability_type": self.capability_type,
            "facts_contract_id": facts_contract_id,
            "facts_contract_label": self.facts_contract_label,
            "available_catalogs": list(
                available_catalogs_for_review_type(self.review_type, include_legacy=include_legacy_options)
            ),
            "available_facts_contracts": list(
                available_facts_contracts_for_review_type(self.review_type, include_legacy=include_legacy_options)
            ),
            "default_facts_contract": default_facts_contract_for_review_type(self.review_type),
            "authoring_hint_allowed": self.authoring_hint_allowed,
            "nl_authoring_persist_supported": self.nl_authoring_persist_supported,
            "method_run_assertion_required": self.method_run_assertion_required,
            "knowledge_evidence_required": self.knowledge_evidence_required,
            "phase": self.phase,
        }


@dataclass(frozen=True)
class ChartQcCompatibilityEntry:
    review_type: str
    catalog_id: str
    facts_contract_id: str
    report_template_id: str
    recommended: bool = False
    legacy: bool = False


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
        review_type="medication_order_safety_review",
        label="用药医嘱安全检查",
        method_type="medication_analysis_case_review",
        method_type_label="用药点评",
        domain_variant="medication_order_safety_review",
        domain_variant_label="用药医嘱安全检查",
        support_status="v2_mvp_supported",
        publish_gate="after_dryrun",
        publish_blocked_reason="awaiting_dryrun",
        facts_contract_id="pharmacy_l1_core_v0_contract",
        facts_contract_label="药学 L1 核心事实契约 V0",
        next_action_code="run_dryrun",
        next_action_label="完成预览后进入试跑检查",
        capability_type="medication_analysis",
        authoring_hint_allowed=True,
        nl_authoring_persist_supported=False,
        method_run_assertion_required=True,
        knowledge_evidence_required=True,
        phase="Pharmacy L1 v0",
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


def _load_yaml_mapping(path: Path) -> dict[str, Any]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"{path.name} must contain a YAML mapping")
    return raw


def _normalize_compatibility_entry(raw: dict[str, Any], *, index: int) -> ChartQcCompatibilityEntry:
    required = ("review_type", "catalog_id", "facts_contract_id", "report_template_id")
    for field in required:
        if field not in raw:
            raise ValueError(f"chart_qc_compatibility[{index}] missing {field}")
    catalog_id = str(raw.get("catalog_id") or "").strip()
    facts_contract_id = str(raw.get("facts_contract_id") or "").strip()
    if not catalog_id:
        raise ValueError(f"chart_qc_compatibility[{index}] catalog_id cannot be null")
    if facts_contract_id == UNKNOWN_LEGACY_CONTRACT:
        raise ValueError(f"chart_qc_compatibility[{index}] cannot include {UNKNOWN_LEGACY_CONTRACT}")
    return ChartQcCompatibilityEntry(
        review_type=str(raw.get("review_type") or "").strip(),
        catalog_id=catalog_id,
        facts_contract_id=facts_contract_id,
        report_template_id=str(raw.get("report_template_id") or "").strip(),
        recommended=bool(raw.get("recommended")),
        legacy=bool(raw.get("legacy")),
    )


@lru_cache(maxsize=1)
def _chart_qc_compatibility_entries() -> tuple[ChartQcCompatibilityEntry, ...]:
    raw = _load_yaml_mapping(_COMPATIBILITY_PATH)
    raw_entries = raw.get("chart_qc_compatibility")
    if not isinstance(raw_entries, list):
        raise ValueError("chart_qc_compatibility.yaml requires chart_qc_compatibility list")
    entries = tuple(
        _normalize_compatibility_entry(item, index=index)
        for index, item in enumerate(raw_entries)
        if isinstance(item, dict)
    )
    recommended_by_review_type: dict[str, int] = {}
    for entry in entries:
        if not entry.review_type or not entry.facts_contract_id or not entry.report_template_id:
            raise ValueError("chart_qc_compatibility entries cannot contain blank ids")
        if entry.recommended:
            recommended_by_review_type[entry.review_type] = recommended_by_review_type.get(entry.review_type, 0) + 1
    duplicates = [review_type for review_type, count in recommended_by_review_type.items() if count > 1]
    if duplicates:
        raise ValueError(f"multiple recommended chart_qc compatibility entries for {duplicates[0]}")
    return entries


def list_method_type_registry_entries() -> tuple[MethodTypeRegistryEntry, ...]:
    return _REGISTRY_ENTRIES


def list_chart_qc_compatibility_entries(*, include_legacy: bool = False) -> tuple[ChartQcCompatibilityEntry, ...]:
    entries = _chart_qc_compatibility_entries()
    if include_legacy:
        return entries
    return tuple(
        entry
        for entry in entries
        if entry.catalog_id != LEGACY_NO_CATALOG and not entry.legacy
    )


def normalize_catalog_id(skill_versions_row: dict[str, Any]) -> str:
    facts_contract_id = str((skill_versions_row or {}).get("facts_contract_id") or "").strip()
    if facts_contract_id == UNKNOWN_LEGACY_CONTRACT:
        raise ValueError("unknown_legacy_contract")
    catalog_id = str((skill_versions_row or {}).get("catalog_id") or "").strip()
    return catalog_id or LEGACY_NO_CATALOG


def available_catalogs_for_review_type(review_type: str, *, include_legacy: bool = False) -> tuple[str, ...]:
    return tuple(
        sorted(
            {
                entry.catalog_id
                for entry in list_chart_qc_compatibility_entries(include_legacy=include_legacy)
                if entry.review_type == review_type
            }
        )
    )


def available_facts_contracts_for_review_type(review_type: str, *, include_legacy: bool = False) -> tuple[str, ...]:
    contracts = tuple(
        sorted(
            {
                entry.facts_contract_id
                for entry in list_chart_qc_compatibility_entries(include_legacy=include_legacy)
                if entry.review_type == review_type
            }
        )
    )
    if contracts:
        return contracts
    entry = get_review_type_entry(review_type)
    if entry and entry.facts_contract_id:
        return (entry.facts_contract_id,)
    return ()


def default_facts_contract_for_review_type(review_type: str) -> str | None:
    recommended = [
        entry
        for entry in list_chart_qc_compatibility_entries(include_legacy=False)
        if entry.review_type == review_type and entry.recommended
    ]
    if recommended:
        return recommended[0].facts_contract_id
    entry = get_review_type_entry(review_type)
    return entry.facts_contract_id if entry else None


def is_chart_qc_compatible(
    *,
    review_type: str,
    catalog_id: str | None,
    facts_contract_id: str,
    report_template_id: str,
    include_legacy: bool = False,
) -> bool:
    normalized_catalog_id = catalog_id or LEGACY_NO_CATALOG
    return any(
        entry.review_type == review_type
        and entry.catalog_id == normalized_catalog_id
        and entry.facts_contract_id == facts_contract_id
        and entry.report_template_id == report_template_id
        for entry in list_chart_qc_compatibility_entries(include_legacy=include_legacy)
    )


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

    facts_contract_id = entry.facts_contract_id
    if entry.review_type == "chart_qc_case_review":
        facts_contract_id = default_facts_contract_for_review_type(entry.review_type)
    return {
        "support_status": entry.support_status,
        "publish_gate": entry.publish_gate,
        "publish_blocked_reason": entry.publish_blocked_reason,
        "facts_contract_id": facts_contract_id,
        "facts_contract_label": entry.facts_contract_label,
        "next_action": {"code": entry.next_action_code, "label": entry.next_action_label},
    }


__all__ = [
    "ChartQcCompatibilityEntry",
    "LEGACY_NO_CATALOG",
    "MethodTypeRegistryEntry",
    "UNKNOWN_LEGACY_CONTRACT",
    "available_catalogs_for_review_type",
    "available_facts_contracts_for_review_type",
    "authoring_hint_review_types",
    "canonical_method_types",
    "capability_type_for_review_type",
    "default_facts_contract_for_review_type",
    "domain_variant_label",
    "domain_variant_review_types",
    "get_method_type_entry",
    "get_registry_entry",
    "get_review_type_entry",
    "is_canonical_method_type",
    "is_chart_qc_compatible",
    "is_domain_variant",
    "knowledge_evidence_required_review_types",
    "list_chart_qc_compatibility_entries",
    "list_method_type_registry_entries",
    "method_run_assertion_review_types",
    "method_type_label",
    "nl_authoring_supported_review_types",
    "normalize_catalog_id",
    "readiness_base_for_method_type",
]
