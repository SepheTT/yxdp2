from __future__ import annotations

import copy
import re
import uuid
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

from app.blueprint.compiler import compile_blueprint
from app.blueprint.mappings import FACT_NAME_MAP, SECTION_NAME_MAP
from app.blueprint.validator import validate_compiled_schema
from app.core.database import dumps_json, execute, fetch_one, loads_json, utc_now_iso
from app.qc_rules.checkers import CHECKER_REGISTRY_VERSION
from app.services.skill_authoring_service import resolve_skill_authoring_bundle
from app.services.skill_config_service import normalize_skill_config
from app.services.skill_service import create_skill

from .chart_qc_catalog_library import load_catalog_metadata, stable_payload_hash
from .hash import compute_method_compile_hash, compute_method_compile_hash_v2
from .intent_parse import parse as parse_intent
from .ir_generator import generate as generate_blueprint_draft
from .ir_generator import to_blueprint_ir, to_blueprint_yaml
from .llm_budget import estimate_llm_budget_for_method
from .metrics import (
    record_compile_failure,
    record_mapping_gap,
    record_preview,
)
from .models import BoundSource, IntentTuple, MappingCoverage, PreviewDict, SourceSpec, WarningItem
from .publish_gate import _validate_nl_publish_context
from .publish_readiness import resolve_publish_readiness
from .preview_renderer import render as render_preview
from .registry import (
    capability_type_for_review_type,
    canonical_method_types,
    get_method_type_entry,
    get_registry_entry,
    is_chart_qc_compatible,
    list_chart_qc_compatibility_entries,
    domain_variant_label,
    method_type_label,
    nl_authoring_supported_review_types,
    readiness_base_for_method_type,
)
from .capability_catalog import (
    recommended_capability_chain_for_method,
    validate_capability_chain_for_method,
)
from .hybrid_contract import (
    get_hybrid_method_contract,
    hybrid_contract_payload_for_method,
    hybrid_gate_readiness_payload_for_method,
    validate_hybrid_method_contract_for_method,
)
from .source_binder import bind as bind_source
from .validator import validate as validate_blueprint_draft

_NL_AUTHORING_SOURCE = "nl_clinical_method_authoring_v1"

# Registry-driven persist allowlist. Phase 5 opens followup_plan as the second
# non-QC publishable type while later candidates remain preview-only.
NL_AUTHORING_SUPPORTED_REVIEW_TYPES: tuple[str, ...] = nl_authoring_supported_review_types()


def _nl_authoring_supports_review_type(review_type: Optional[str]) -> bool:
    return bool(review_type) and review_type in NL_AUTHORING_SUPPORTED_REVIEW_TYPES


# Canonical V2 pipeline shape for an NL-authored case-review skill.
#
# NL drafts persist a reasoning_schema with reasoning_units, so
# load_skill_version sets reasoning_mode='platform_prompt' on the loaded skill.
# In that mode run_skill_reasoning / llm_reason silently skip the review_type,
# while run_reasoning_units is the only node that actually executes the
# authored units. We therefore route NL pipelines through run_reasoning_units
# rather than llm_reason — using llm_reason would let dryruns reach
# generate_report with no authored findings, fall back to a system finding,
# and still come back as success/approvable.
#
# Order satisfies dispatch.py's _HYDRATION_PREREQS:
#   - chunk_documents follows parse_pdf so chunks / retrieval_chunks exist
#     before extract_patient_facts and build_document_sections consume them
#     (both nodes silently degrade on empty chunks);
#   - run_reasoning_units requires extract_patient_facts,
#     extract_clinical_facts_v1, load_skill_version, build_document_sections
#     and pre_retrieve_kb earlier in the pipeline;
#   - bind_evidence follows retrieve_evidence; persist_finding follows
#     bind_evidence; catalog_evaluate is satisfied by run_reasoning_units
#     under dispatch's reasoning-alternative rule.
#
# chart_qc additionally needs extract_chart_sections + populate_chart_assets
# after build_document_sections — both write the chart_document/chart_section
# rows that build_report_inputs and project_compiler_shadow consume, and
# populate_chart_assets writes qc_verifier_context which run_reasoning_units
# uses to attach chart_document_id / chart_section_id onto findings. Skipping
# them lets chart_qc dispatch as v2_eligible while writing no projection /
# shadow qc rows and producing weak chart anchors. Mirror the seed shape in
# bootstrap.py so V2 chart_qc behaves like V1.
#
# _TERMINAL_PIPELINE additionally requires audit_persist + finalize_run as
# the last two steps. chart_qc requires the compiler tail
# (build_report_inputs -> compile_chart_qc_report -> project_compiler_shadow)
# between generate_report and persist_finding so qc_projection_manifest /
# shadow qc_finding writes still happen.
def _nl_case_review_pipeline(capability_type: str) -> list[str]:
    base = [
        "parse_pdf",
        "chunk_documents",
        "extract_patient_facts",
        "extract_clinical_facts_v1",
        "load_skill_version",
        "build_document_sections",
    ]
    if capability_type == "chart_qc":
        base.extend([
            "extract_chart_sections",
            "populate_chart_assets",
        ])
    base.extend([
        "build_extension_facts",
        "derive_skill_views",
        "pre_retrieve_kb",
        "run_reasoning_units",
        "retrieve_evidence",
        "bind_evidence",
        "catalog_evaluate",
        "generate_report",
    ])
    if capability_type == "chart_qc":
        base.extend([
            "build_report_inputs",
            "compile_chart_qc_report",
            "project_compiler_shadow",
        ])
    base.append("persist_finding")
    if capability_type == "hybrid_method":
        base.append("persist_artifact")
    base.extend(["audit_persist", "finalize_run"])
    return base


def _hybrid_artifact_reasoning_units(method_type: Optional[str]) -> list[dict[str, Any]]:
    contract = get_hybrid_method_contract(method_type)
    if contract is None:
        return []
    required_sections = list(contract.artifact_schema.required_sections)
    section_hint = "、".join(required_sections)
    units: list[dict[str, Any]] = []
    for output in contract.artifact_schema.outputs:
        units.append(
            {
                "unit_id": f"{contract.method_type}_{output.kind}",
                "unit_name": output.label,
                "unit_type": "summary",
                "task_template": (
                    f"生成{output.label}。必须基于病例事实和医保政策依据，"
                    f"覆盖{section_hint}。"
                ),
                "completion_policy": {
                    "allow_insufficient_info": True,
                    "missing_evidence_action": "block",
                    "all_checkpoints_required": False,
                    "min_output_sections": 1,
                },
                "output_contract": {
                    "artifact_kind": output.kind,
                    "template_id": "insurance_appeal_v1",
                    "required_sections": required_sections,
                },
            }
        )
    return units


def _runtime_reasoning_schema_for_review_type(
    review_type: Optional[str],
    reasoning_schema: dict[str, Any],
) -> dict[str, Any]:
    schema = copy.deepcopy(reasoning_schema) if isinstance(reasoning_schema, dict) else {}
    units = list(schema.get("reasoning_units") or [])
    existing_ids = {str(unit.get("unit_id") or "") for unit in units if isinstance(unit, dict)}
    for unit in _hybrid_artifact_reasoning_units(review_type):
        if unit["unit_id"] not in existing_ids:
            units.append(unit)
    schema["reasoning_units"] = units
    return schema


@dataclass
class NormalizePreviewResult:
    skill_id: Optional[str]
    draft_id: Optional[str]
    preview: PreviewDict
    method_readiness: dict[str, Any]
    warnings: List[dict[str, Any]]
    mapping_coverage: MappingCoverage
    publishable: bool
    reasoning_schema: dict[str, Any]
    authoring_meta: dict[str, Any]
    clinical_intent: str
    logic_notes: str
    applicable_review_type: Optional[str]
    review_type_source: str
    candidate_review_types: List[str]
    needs_review_type_confirmation: bool
    catalog_selection: dict[str, Any] | None = None
    hash_echo: dict[str, Any] | None = None


@dataclass
class NormalizePublishResult:
    skill_id: str
    skill_version_id: str
    status: str
    reason: Optional[str]


def _slug(value: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", str(value or "").lower())
    return re.sub(r"_+", "_", base).strip("_") or "nl_method"


def _infer_capability_type(review_type: Optional[str]) -> str:
    return capability_type_for_review_type(review_type)


def _recommended_chart_qc_entry(review_type: str):
    entries = [
        entry
        for entry in list_chart_qc_compatibility_entries(include_legacy=False)
        if entry.review_type == review_type and entry.recommended
    ]
    if entries:
        return entries[0]
    candidates = [
        entry
        for entry in list_chart_qc_compatibility_entries(include_legacy=False)
        if entry.review_type == review_type
    ]
    return candidates[0] if candidates else None


def _resolve_chart_qc_selection(
    *,
    review_type: Optional[str],
    catalog_id_hint: Optional[str] = None,
    facts_contract_id_hint: Optional[str] = None,
    report_template_id_hint: Optional[str] = None,
    is_admin: bool = False,
) -> dict[str, Any]:
    if review_type != "chart_qc_case_review":
        return {
            "catalog_id": None,
            "catalog_version": None,
            "catalog_hash": None,
            "facts_contract_id": None,
            "report_template_id": None,
            "selected_catalog_summary": None,
            "contract_version_compat": None,
            "selection_source": "not_chart_qc",
        }

    include_legacy = bool(is_admin and facts_contract_id_hint != "chart_qc_inpatient_v2")
    if catalog_id_hint or facts_contract_id_hint or report_template_id_hint:
        catalog_id = str(catalog_id_hint or "").strip() or None
        facts_contract_id = str(facts_contract_id_hint or "").strip()
        report_template_id = str(report_template_id_hint or "").strip()
        if not facts_contract_id or not report_template_id:
            raise ValueError("chart_qc_contract_selection_incomplete")
        if not is_chart_qc_compatible(
            review_type="chart_qc_case_review",
            catalog_id=catalog_id,
            facts_contract_id=facts_contract_id,
            report_template_id=report_template_id,
            include_legacy=include_legacy,
        ):
            raise ValueError("chart_qc_contract_selection_invalid")
        entry_catalog_id = catalog_id
        selection_source = "author_hint"
    else:
        entry = _recommended_chart_qc_entry("chart_qc_case_review")
        if entry is None:
            raise ValueError("chart_qc_compatibility_missing")
        entry_catalog_id = entry.catalog_id
        facts_contract_id = entry.facts_contract_id
        report_template_id = entry.report_template_id
        selection_source = "registry_recommended"

    catalog_version = None
    catalog_hash = None
    selected_catalog_summary = None
    if entry_catalog_id and not entry_catalog_id.startswith("__"):
        catalog_metadata = load_catalog_metadata(entry_catalog_id)
        catalog_version = catalog_metadata.catalog_version
        catalog_hash = catalog_metadata.catalog_hash
        selected_catalog_summary = catalog_metadata.summary
    visible_entries = [
        entry
        for entry in list_chart_qc_compatibility_entries(include_legacy=include_legacy)
        if entry.review_type == "chart_qc_case_review"
    ]
    contract_version_compat = {
        "selected_contract": facts_contract_id,
        "selected_report_template_id": report_template_id,
        "alternatives": sorted({entry.facts_contract_id for entry in visible_entries}),
    }

    return {
        "catalog_id": entry_catalog_id,
        "catalog_version": catalog_version,
        "catalog_hash": catalog_hash,
        "facts_contract_id": facts_contract_id,
        "report_template_id": report_template_id,
        "selected_catalog_summary": selected_catalog_summary,
        "contract_version_compat": contract_version_compat,
        "selection_source": selection_source,
    }


def _hash_bundle_for_method(
    *,
    facts_contract_id: Optional[str],
    reasoning_schema: dict[str, Any],
    section_schema: Any,
    facts_contract: Any,
    report_template: Any,
    catalog_hash: Optional[str],
) -> str:
    if facts_contract_id == "chart_qc_inpatient_v2":
        return compute_method_compile_hash_v2(
            reasoning_schema,
            section_schema_json=section_schema,
            catalog_hash=str(catalog_hash or ""),
            facts_contract_hash=stable_payload_hash(facts_contract),
            report_template_hash=stable_payload_hash(report_template),
            checker_registry_version=CHECKER_REGISTRY_VERSION,
        )
    return compute_method_compile_hash(
        reasoning_schema,
        section_schema_json=section_schema,
        facts_contract_json=facts_contract,
    )


def _hash_echo_from_draft(draft: dict[str, Any]) -> dict[str, Any]:
    return {
        "catalog_id": draft.get("catalog_id"),
        "catalog_version": draft.get("catalog_version"),
        "catalog_hash": draft.get("catalog_hash"),
        "facts_contract_id": draft.get("facts_contract_id"),
        "report_template_id": draft.get("report_template_id"),
        "method_compile_hash": draft.get("method_compile_hash"),
    }


def validate_hash_echo(
    conn,
    *,
    draft_id: str,
    catalog_hash_at_preview: Optional[str] = None,
    facts_contract_id_at_preview: Optional[str] = None,
    report_template_id_at_preview: Optional[str] = None,
    method_compile_hash_at_preview: Optional[str] = None,
) -> None:
    draft = _load_draft_record(conn, draft_id)
    current = _hash_echo_from_draft(draft)
    echo_values = {
        "catalog_hash": catalog_hash_at_preview,
        "facts_contract_id": facts_contract_id_at_preview,
        "report_template_id": report_template_id_at_preview,
        "method_compile_hash": method_compile_hash_at_preview,
    }
    if str(current.get("facts_contract_id") or "").strip() == "chart_qc_inpatient_v2":
        required_keys = tuple(echo_values.keys())
    else:
        required_keys = tuple(key for key in echo_values if str(current.get(key) or "").strip())
    if not required_keys and not any(echo_values.values()):
        return
    for key in required_keys:
        if not str(echo_values[key] or "").strip():
            raise ValueError(f"preview_hash_echo_missing:{key}")
    expected = {
        "catalog_hash": catalog_hash_at_preview,
        "facts_contract_id": facts_contract_id_at_preview,
        "report_template_id": report_template_id_at_preview,
        "method_compile_hash": method_compile_hash_at_preview,
    }
    for key, value in expected.items():
        normalized = str(value or "").strip()
        if normalized and normalized != str(current.get(key) or "").strip():
            raise ValueError(f"preview_hash_stale:{key}")

_PUBLISHABLE_BLOCKING_WARNING_CODES = {
    "draft_validation_failed",
    "insufficient_mapping_coverage",
    "iterate_required",
    "method_source_doc_id_undetermined",
    "applicable_review_type_undetermined",
    "applicable_review_type_confirmation_required",
    "applicable_review_type_not_supported_by_nl_authoring",
}


def _draft_method_type(draft) -> Optional[str]:
    method_type = str(getattr(draft, "method_type", "") or "").strip()
    if method_type:
        return method_type
    review_type = str(getattr(draft, "applicable_review_type", "") or "").strip()
    if review_type in set(canonical_method_types()):
        return review_type
    return None


def _draft_domain_variant(draft) -> Optional[str]:
    value = str(getattr(draft, "domain_variant", "") or "").strip()
    return value or None


def _is_phase1_medication_analysis_draft(draft) -> bool:
    return _draft_method_type(draft) == "medication_analysis_case_review"


def _collect_intent_text(intent: IntentTuple) -> str:
    parts: List[str] = []
    for item in (
        intent.task_goal,
        intent.applicable_population,
        intent.output_requirements,
        intent.evidence_basis,
    ):
        if item:
            parts.append(item)
    parts.extend(intent.judgment_criteria or [])
    parts.extend(intent.information_sources or [])
    return " ".join(parts)


def _detect_numeric_threshold(intent: IntentTuple) -> bool:
    text = _collect_intent_text(intent)
    return bool(re.search(r"(?:<=|>=|<|>|≤|≥)\s*\d+|\b(?:eGFR|肌酐|INR|CrCl|血糖|血压)\b", text, re.IGNORECASE))


def _detect_iterate_requirement(intent: IntentTuple) -> bool:
    parts: List[str] = []
    for item in (intent.task_goal, intent.applicable_population, intent.evidence_basis):
        if item:
            parts.append(item)
    parts.extend(intent.judgment_criteria or [])
    parts.extend(intent.information_sources or [])
    text = " ".join(parts)
    return any(token in text for token in ("每种", "逐项", "逐一", "每个", "分别检查", "分别评估"))


def _build_mapping_coverage(intent: IntentTuple, draft) -> MappingCoverage:
    mapped_sections: List[str] = []
    mapped_facts: List[str] = []
    for line in draft.clinical_lines:
        for name in list(line.sections_required) + list(line.sections_optional):
            role = SECTION_NAME_MAP.get(name)
            if role and role not in mapped_sections:
                mapped_sections.append(role)
        for name in list(line.facts_required) + list(line.facts_optional):
            path = FACT_NAME_MAP.get(name)
            if path and path not in mapped_facts:
                mapped_facts.append(path)

    missing_sections: List[str] = []
    for item in intent.information_sources or []:
        if item in SECTION_NAME_MAP:
            continue
        if any(known in item for known in SECTION_NAME_MAP):
            continue
        if item not in missing_sections:
            missing_sections.append(item)

    return MappingCoverage(
        section_roles_mapped=mapped_sections,
        fact_paths_mapped=mapped_facts,
        section_roles_missing=missing_sections,
        fact_paths_missing=[],
    )


def _select_method_source(bound_source: BoundSource) -> tuple[Optional[str], List[str], str]:
    if bound_source.type == "clinical_experience":
        return None, [], "clinical_experience_has_no_source_doc"
    if len(bound_source.doc_ids) == 1:
        return bound_source.doc_ids[0], list(bound_source.doc_ids), "single_source_doc"
    if not bound_source.doc_ids:
        return None, [], "no_source_doc"
    return bound_source.doc_ids[0], list(bound_source.doc_ids), "multiple_source_docs_fallback_first_doc"


def _build_warnings(
    *,
    intent: IntentTuple,
    draft,
    mapping_coverage: MappingCoverage,
    validation_issues: List[str],
    primary_doc_id: Optional[str],
    source_doc_ids: List[str],
) -> List[dict[str, Any]]:
    warnings: List[dict[str, Any]] = []
    if validation_issues:
        warnings.append({"code": "draft_validation_failed", "detail": "; ".join(validation_issues)})

    missing_items = list(mapping_coverage.section_roles_missing) + list(mapping_coverage.fact_paths_missing)
    if missing_items:
        warnings.append(
            WarningItem(
                code="insufficient_mapping_coverage",
                detail="NL 中有内容无法映射到当前 v1 白名单",
                missing_items=missing_items,
            ).model_dump()
        )

    if _detect_numeric_threshold(intent):
        warnings.append(
            {
                "code": "numeric_threshold_downgraded",
                "detail": "检测到数值阈值表达，v1 当前仅保留文本级提示。",
                "affected_line_name": draft.clinical_lines[0].name if draft.clinical_lines else None,
            }
        )

    if _detect_iterate_requirement(intent):
        warnings.append(
            {
                "code": "iterate_required",
                "detail": "检测到逐项遍历需求，当前 v1 无法稳定表达。",
                "affected_line_name": draft.clinical_lines[0].name if draft.clinical_lines else None,
            }
        )

    if bound_source_type_requires_doc_warning(draft.review_type_source, primary_doc_id, source_doc_ids):
        warnings.append(
            {
                "code": "method_source_doc_id_undetermined",
                "detail": "存在多份 source doc，当前仅按首份回填主来源，需后续人工确认。",
                "missing_items": source_doc_ids,
            }
        )

    if draft.review_type_source == "undetermined":
        warnings.append({"code": "applicable_review_type_undetermined", "detail": "当前无法自动确定 review_type"})
    elif draft.review_type_source == "candidate_pending_confirmation":
        warnings.append(
            {
                "code": "applicable_review_type_confirmation_required",
                "detail": "当前仅识别出候选 review_type，需作者确认后才能发布。",
                "missing_items": list(draft.candidate_review_types),
            }
        )

    if (
        draft.applicable_review_type
        and not _nl_authoring_supports_review_type(draft.applicable_review_type)
        and not _is_phase1_medication_analysis_draft(draft)
    ):
        warnings.append(
            {
                "code": "applicable_review_type_not_supported_by_nl_authoring",
                "detail": (
                    "当前方法类型缺少 NL 编辑器所需的 section_schema / facts_contract 预设，"
                    "无法稳定执行 dry-run。"
                ),
                "missing_items": [str(draft.applicable_review_type)],
            }
        )
    return warnings


def bound_source_type_requires_doc_warning(
    review_type_source: str,
    primary_doc_id: Optional[str],
    source_doc_ids: List[str],
) -> bool:
    return bool(review_type_source) and bool(primary_doc_id) and len(source_doc_ids) > 1


def _is_publishable(draft, warnings: List[dict[str, Any]]) -> bool:
    if draft.review_type_source in {"undetermined", "candidate_pending_confirmation"}:
        return False
    if draft.applicable_review_type and not _nl_authoring_supports_review_type(draft.applicable_review_type):
        return False
    method_type = _draft_method_type(draft)
    if readiness_base_for_method_type(method_type).get("publish_gate") == "never":
        return False
    return not any((item.get("code") in _PUBLISHABLE_BLOCKING_WARNING_CODES) for item in warnings)


def _capability_chain_for_method(method_type: Optional[str]) -> list[dict[str, Any]]:
    entry = get_method_type_entry(method_type)
    return recommended_capability_chain_for_method(
        method_type,
        capability_type=entry.capability_type if entry else None,
        support_status=entry.support_status if entry else None,
    )


def _evidence_policy_summary_for_method(method_type: Optional[str]) -> str:
    normalized = str(method_type or "").strip()
    if normalized == "medication_analysis_case_review":
        return "用药点评结论需要同时覆盖病例证据和知识证据。"
    if normalized == "followup_plan":
        return "随访计划结论必须覆盖病例证据。"
    if normalized == "insurance_appeal":
        return "医保申诉材料必须同时覆盖病例证据、医保政策依据和输出物完整性。"
    return "非缺信息结论必须有病例证据。"


def _build_method_readiness(
    *,
    draft,
    warnings: list[dict[str, Any]],
    catalog_selection: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    method_type = _draft_method_type(draft)
    domain_variant = _draft_domain_variant(draft)
    legacy_review_type = str(getattr(draft, "legacy_review_type", "") or "").strip() or None

    readiness_base = readiness_base_for_method_type(method_type)
    support_status = str(readiness_base["support_status"])
    publish_gate = str(readiness_base["publish_gate"])
    publish_blocked_reason = readiness_base["publish_blocked_reason"]
    facts_contract_id = readiness_base["facts_contract_id"]
    facts_contract_label = readiness_base["facts_contract_label"]
    next_action = dict(readiness_base["next_action"])

    readiness_warnings: list[dict[str, Any]] = []
    if publish_gate == "never":
        message_by_status = {
            "draft_only": "当前方法类型仅开放草稿预览，可以查看生成结果，但不能进入试跑或发布。",
            "planned": "当前方法类型已列入路线图，但当前版本暂未开放试跑或发布。",
            "planned_hybrid": "当前复合方法已开放试跑判定，但当前版本尚未开放发布。",
            "candidate": "当前方法类型尚未确认或缺少配置，可以继续生成预览，但不能进入试跑或发布。",
        }
        readiness_warnings.append(
            {
                "code": "method_type_not_publishable",
                "severity": "blocking",
                "message": message_by_status.get(
                    support_status,
                    "当前方法类型暂不开放试跑或发布。",
                ),
            }
        )
    if facts_contract_id is None:
        readiness_warnings.append(
            {
                "code": "facts_contract_missing",
                "severity": "blocking",
                "message": "当前方法缺少事实契约，无法稳定抽取病历事实。",
            }
        )
    if method_type == "medication_analysis_case_review" and domain_variant:
        variant_entry = get_registry_entry(domain_variant)
        if variant_entry and variant_entry.nl_authoring_persist_supported:
            readiness_warnings.append(
                {
                    "code": "domain_variant_registry_pilot",
                    "severity": "info",
                    "message": "当前领域变体已作为注册表试点开放，复用用药点评通路和现有专病分支；请重点核验事实抽取与证据绑定。",
                }
            )
        else:
            readiness_warnings.append(
                {
                    "code": "domain_variant_not_optimized",
                    "severity": "info",
                    "message": "当前领域变体先按通用用药点评路径运行，尚未接入专病优化包；请重点查看证据覆盖和缺信息提示。",
                }
            )
    capability_chain = _capability_chain_for_method(method_type)
    capability_issues = validate_capability_chain_for_method(method_type, capability_chain)
    if capability_issues:
        readiness_warnings.append(
            {
                "code": "capability_catalog_mismatch",
                "severity": "blocking",
                "message": "当前能力链引用了未登记或不适用于该方法类型的能力，请先补齐能力目录。",
                "issues": capability_issues,
            }
        )
    hybrid_contract = hybrid_contract_payload_for_method(method_type)
    hybrid_gate_readiness = hybrid_gate_readiness_payload_for_method(method_type)
    hybrid_contract_issues = validate_hybrid_method_contract_for_method(method_type)
    if hybrid_contract_issues:
        readiness_warnings.append(
            {
                "code": "hybrid_contract_mismatch",
                "severity": "blocking",
                "message": "当前复合运行包契约缺少脚本扫描、医保政策依据或输出物约束，请先补齐后再进入试跑。",
                "issues": hybrid_contract_issues,
            }
        )
    if any(item.get("code") == "iterate_required" for item in warnings):
        readiness_warnings.append(
            {
                "code": "weak_model_risk",
                "severity": "warning",
                "message": "当前方法包含逐项遍历诉求，对弱模型负担较高，建议收窄判断点或拆分方法。",
            }
        )

    selected_facts_contract_id = (catalog_selection or {}).get("facts_contract_id") or facts_contract_id
    return {
        "method_type": method_type,
        "method_type_label": method_type_label(method_type),
        "domain_variant": domain_variant,
        "domain_variant_label": domain_variant_label(domain_variant) if domain_variant else None,
        "legacy_review_type": legacy_review_type,
        "support_status": support_status,
        "publish_gate": publish_gate,
        # Preview never authorizes publish by itself. Dry-run/approve/publish
        # gates derive current state from method_run_assertion; existing_gate UIs
        # defer to the legacy chart_qc gate instead of this preview-time value.
        "publish_allowed_now": False,
        "publish_blocked_reason": publish_blocked_reason,
        "facts_contract_id": selected_facts_contract_id,
        "facts_contract_label": facts_contract_label,
        "selected_catalog_summary": (catalog_selection or {}).get("selected_catalog_summary"),
        "contract_version_compat": (catalog_selection or {}).get("contract_version_compat"),
        "selected_facts_contract_id": selected_facts_contract_id,
        "selected_report_template_id": (catalog_selection or {}).get("report_template_id"),
        "catalog_hash_at_preview": (catalog_selection or {}).get("catalog_hash"),
        "hybrid_contract": hybrid_contract,
        "hybrid_gate_readiness": hybrid_gate_readiness,
        "capability_chain": capability_chain,
        "evidence_policy_summary": _evidence_policy_summary_for_method(method_type),
        "weak_model": {
            "status": "warning" if any(item.get("code") == "weak_model_risk" for item in readiness_warnings) else "pass",
            "reasons": [
                item["message"]
                for item in readiness_warnings
                if item.get("code") == "weak_model_risk"
            ],
            "suggested_actions": ["减少审查单元", "缩短任务描述", "拆成两个方法"]
            if any(item.get("code") == "weak_model_risk" for item in readiness_warnings)
            else [],
        },
        "llm_budget_estimate": estimate_llm_budget_for_method(method_type),
        "next_action": next_action,
        "warnings": readiness_warnings,
    }


def _create_draft_skill(
    conn,
    *,
    draft,
    updated_by: str,
    owner_user_id: Optional[str],
    visibility_scope: str,
    department_id: Optional[str],
) -> str:
    review_type = draft.applicable_review_type
    if not review_type:
        raise ValueError("applicable_review_type_not_determined_for_persist")

    skill_name = draft.review_goal[:120]
    capability_type = _infer_capability_type(review_type)
    skill_payload = {
        "skill_name": skill_name,
        "skill_code": f"{_slug(skill_name)[:36]}_{uuid.uuid4().hex[:8]}",
        "skill_category": "record",
        "applicable_review_type": review_type,
        "skill_scope": "case",
        "capability_type": capability_type,
        "execution_profile": "medical_strict",
        "updated_by": updated_by,
        "owner_user_id": owner_user_id or updated_by,
        "visibility_scope": visibility_scope,
        "department_id": department_id,
    }
    return create_skill(conn, skill_payload)


def _persist_draft_version(
    conn,
    *,
    skill_id: str,
    draft,
    compile_result,
    preview: PreviewDict,
    warnings: List[dict[str, Any]],
    mapping_coverage: MappingCoverage,
    nl_description: str,
    intent: IntentTuple,
    bound_source: BoundSource,
    primary_doc_id: Optional[str],
    source_doc_ids: List[str],
    method_source_selection_rationale: str,
    catalog_selection: Optional[dict[str, Any]] = None,
) -> tuple[str, dict[str, Any]]:
    now = utc_now_iso()
    version_id = str(uuid.uuid4())
    catalog_selection = dict(catalog_selection or {})
    capability_type = _infer_capability_type(draft.applicable_review_type)
    preset_refs = None
    if draft.applicable_review_type == "chart_qc_case_review" and catalog_selection.get("facts_contract_id"):
        preset_refs = {
            "section_schema_id": "inpatient_cn_base_v1",
            "facts_contract_id": str(catalog_selection.get("facts_contract_id")),
            "report_template_id": str(catalog_selection.get("report_template_id") or "chart_qc_inpatient_v1"),
        }
    bundle = resolve_skill_authoring_bundle(
        review_type=draft.applicable_review_type or "",
        capability_type=capability_type,
        authoring_meta={"preset_refs": preset_refs} if preset_refs else None,
        fill_missing=True,
    )
    blueprint_yaml = to_blueprint_yaml(draft)
    authoring_meta = dict(bundle.get("authoring_meta") or {})
    authoring_meta.update(
        {
            "nl_input": nl_description,
            "intent": intent.model_dump(),
            "blueprint_yaml": blueprint_yaml,
            "warnings": warnings,
            "mapping_coverage": mapping_coverage.model_dump(),
            "preview": preview.model_dump(),
            "method_source_selection_rationale": method_source_selection_rationale,
            "catalog_selection": catalog_selection,
        }
    )

    validation_messages = [item.get("code") for item in warnings if item.get("code")]
    validation_messages.extend(compile_result.warnings)
    validation_result = "warn" if validation_messages else "pass"
    nl_pipeline = _nl_case_review_pipeline(capability_type)
    runtime_reasoning_schema = _runtime_reasoning_schema_for_review_type(
        draft.applicable_review_type,
        compile_result.reasoning_schema,
    )
    output_object_types = ["finding", "review_artifact"] if capability_type == "hybrid_method" else ["finding"]
    facts_contract_id = str(catalog_selection.get("facts_contract_id") or "").strip() or (
        (bundle.get("facts_contract") or {}).get("contract_id") if isinstance(bundle.get("facts_contract"), dict) else None
    )
    report_template_id = str(catalog_selection.get("report_template_id") or "").strip() or (
        (bundle.get("report_template") or {}).get("template_id") if isinstance(bundle.get("report_template"), dict) else None
    )
    method_hash = _hash_bundle_for_method(
        facts_contract_id=facts_contract_id,
        reasoning_schema=runtime_reasoning_schema,
        section_schema=bundle.get("section_schema"),
        facts_contract=bundle.get("facts_contract"),
        report_template=bundle.get("report_template"),
        catalog_hash=catalog_selection.get("catalog_hash"),
    )
    authoring_meta["method_compile_hash"] = method_hash

    execute(
        conn,
        """
        INSERT INTO skill_versions(
          skill_version_id, skill_id, version_label, clinical_intent, logic_notes,
          input_schema_json, output_schema_json, skill_config_json,
          section_schema_json, facts_contract_json, report_template_json, authoring_meta_json,
          authoring_source, source_type, method_source_doc_id, source_doc_ids_json,
          method_compile_hash, facts_contract_id, catalog_id, catalog_version, catalog_hash,
          report_template_id, preview_json, mapping_coverage_json,
          reasoning_schema_json, rule_templates_json, risk_mapping_rules_json, compiled_dsl_json,
          validation_result, validation_messages_json, is_published,
          runtime_mode, execution_protocol, runtime_adapter, output_object_types_json,
          created_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            version_id,
            skill_id,
            f"draft-{now}",
            compile_result.clinical_intent,
            compile_result.logic_notes,
            dumps_json({"skill_scope": "case", "source_type": bound_source.type}),
            dumps_json({"result_type": "clinical_review_findings"}),
            dumps_json(normalize_skill_config("case", {"pipeline": nl_pipeline})),
            dumps_json(bundle.get("section_schema")) if bundle.get("section_schema") is not None else None,
            dumps_json(bundle.get("facts_contract")) if bundle.get("facts_contract") is not None else None,
            dumps_json(bundle.get("report_template")) if bundle.get("report_template") is not None else None,
            dumps_json(authoring_meta),
            _NL_AUTHORING_SOURCE,
            bound_source.type,
            primary_doc_id,
            dumps_json(source_doc_ids),
            method_hash,
            facts_contract_id,
            catalog_selection.get("catalog_id"),
            catalog_selection.get("catalog_version"),
            catalog_selection.get("catalog_hash"),
            report_template_id,
            dumps_json(preview.model_dump()),
            dumps_json(mapping_coverage.model_dump()),
            dumps_json(runtime_reasoning_schema),
            dumps_json([]),
            dumps_json([]),
            dumps_json({"source": "blueprint_compiler_v1"}),
            validation_result,
            dumps_json(validation_messages),
            0,
            "default",
            "code_block_v1",
            "clinical_case",
            dumps_json(output_object_types),
            now,
        ),
    )
    return version_id, authoring_meta


def preview_draft(
    conn,
    *,
    nl_description: str,
    source: SourceSpec,
    skill_id: Optional[str] = None,
    skill_scope_hint: str = "case",
    applicable_review_type_hint: Optional[str] = None,
    catalog_id_hint: Optional[str] = None,
    facts_contract_id_hint: Optional[str] = None,
    report_template_id_hint: Optional[str] = None,
    updated_by: str = "system",
    owner_user_id: Optional[str] = None,
    visibility_scope: str = "user",
    department_id: Optional[str] = None,
    user_id: str = "system",
    is_admin: bool = True,
    llm_intent_invoke: Optional[Callable[..., Any]] = None,
    llm_ir_invoke: Optional[Callable[..., Any]] = None,
) -> NormalizePreviewResult:
    if skill_scope_hint != "case":
        raise ValueError("skill_scope_hint_not_supported")

    intent = parse_intent(nl_description, llm_invoke=llm_intent_invoke)
    bound_source = bind_source(conn, source, user_id=user_id, is_admin=is_admin)
    try:
        draft = generate_blueprint_draft(
            intent,
            bound_source,
            llm_invoke=llm_ir_invoke,
            applicable_review_type_hint=applicable_review_type_hint,
        )
        validation_issues = validate_blueprint_draft(draft)
        ir = to_blueprint_ir(draft)
        active_contract_ids = [facts_contract_id_hint] if facts_contract_id_hint else None
        compile_result = compile_blueprint(ir, active_contract_ids=active_contract_ids)
        compile_errors = validate_compiled_schema(
            compile_result.reasoning_schema,
            active_contract_ids=active_contract_ids,
        )
        if compile_errors:
            raise ValueError("compiled_schema_invalid: " + "; ".join(compile_errors))
    except Exception as exc:
        record_compile_failure(
            conn,
            skill_version_id=None,
            source_type=source.type,
            failure_kind=str(exc).split(":", 1)[0],
            detail=str(exc),
        )
        raise

    mapping_coverage = _build_mapping_coverage(intent, draft)
    primary_doc_id, source_doc_ids, selection_rationale = _select_method_source(bound_source)
    catalog_selection = _resolve_chart_qc_selection(
        review_type=draft.applicable_review_type,
        catalog_id_hint=catalog_id_hint,
        facts_contract_id_hint=facts_contract_id_hint,
        report_template_id_hint=report_template_id_hint,
        is_admin=is_admin,
    )
    warnings = _build_warnings(
        intent=intent,
        draft=draft,
        mapping_coverage=mapping_coverage,
        validation_issues=validation_issues,
        primary_doc_id=primary_doc_id,
        source_doc_ids=source_doc_ids,
    )
    preview = render_preview(compile_result.reasoning_schema, warnings=warnings)
    publishable = _is_publishable(draft, warnings)
    method_readiness = _build_method_readiness(
        draft=draft,
        warnings=warnings,
        catalog_selection=catalog_selection,
    )

    persisted_skill_id = skill_id
    draft_id: Optional[str] = None
    authoring_meta: dict[str, Any] = {
        "nl_input": nl_description,
        "intent": intent.model_dump(),
        "warnings": warnings,
        "mapping_coverage": mapping_coverage.model_dump(),
        "method_source_selection_rationale": selection_rationale,
    }
    # Skip persistence (and hence dryrun) for review_types we don't yet ship a
    # section_schema / facts_contract preset for — see
    # NL_AUTHORING_SUPPORTED_REVIEW_TYPES. The preview still renders so the
    # author can switch the review_type and retry, but no draft row is created
    # so dryrun_service has nothing to dispatch against an empty schema.
    if draft.applicable_review_type and _nl_authoring_supports_review_type(draft.applicable_review_type):
        if persisted_skill_id is None:
            persisted_skill_id = _create_draft_skill(
                conn,
                draft=draft,
                updated_by=updated_by,
                owner_user_id=owner_user_id,
                visibility_scope=visibility_scope,
                department_id=department_id,
            )
        draft_id, authoring_meta = _persist_draft_version(
            conn,
            skill_id=persisted_skill_id,
            draft=draft,
            compile_result=compile_result,
            preview=preview,
            warnings=warnings,
            mapping_coverage=mapping_coverage,
            nl_description=nl_description,
            intent=intent,
            bound_source=bound_source,
            primary_doc_id=primary_doc_id,
            source_doc_ids=source_doc_ids,
            method_source_selection_rationale=selection_rationale,
            catalog_selection=catalog_selection,
        )
        record_preview(
            conn,
            skill_version_id=draft_id,
            skill_id=persisted_skill_id,
            source_type=bound_source.type,
            publishable=publishable,
            warning_codes=[str(item.get("code") or "") for item in warnings if item.get("code")],
            review_type_source=draft.review_type_source,
        )
        for missing_item in mapping_coverage.section_roles_missing:
            record_mapping_gap(
                conn,
                draft_id=draft_id,
                gap_kind="section_role",
                missing_item=missing_item,
            )
        for missing_item in mapping_coverage.fact_paths_missing:
            record_mapping_gap(
                conn,
                draft_id=draft_id,
                gap_kind="fact_path",
                missing_item=missing_item,
            )

    persisted_hash_echo = _hash_echo_from_draft(_load_draft_record(conn, draft_id)) if draft_id else {}
    return NormalizePreviewResult(
        skill_id=persisted_skill_id,
        draft_id=draft_id,
        preview=preview,
        method_readiness=method_readiness,
        warnings=warnings,
        mapping_coverage=mapping_coverage,
        publishable=publishable,
        reasoning_schema=compile_result.reasoning_schema,
        authoring_meta=authoring_meta,
        clinical_intent=compile_result.clinical_intent,
        logic_notes=compile_result.logic_notes,
        applicable_review_type=draft.applicable_review_type,
        review_type_source=draft.review_type_source,
        candidate_review_types=list(draft.candidate_review_types),
        needs_review_type_confirmation=draft.needs_review_type_confirmation,
        catalog_selection=catalog_selection,
        hash_echo={
            "catalog_id": catalog_selection.get("catalog_id"),
            "catalog_version": catalog_selection.get("catalog_version"),
            "catalog_hash": persisted_hash_echo.get("catalog_hash"),
            "facts_contract_id": persisted_hash_echo.get("facts_contract_id"),
            "report_template_id": persisted_hash_echo.get("report_template_id"),
            "method_compile_hash": persisted_hash_echo.get("method_compile_hash"),
        },
    )


def _load_draft_record(conn, draft_id: str) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """
        SELECT sv.skill_version_id, sv.skill_id, sv.source_type, sv.source_doc_ids_json,
               sv.authoring_source, sv.method_source_doc_id, sv.reasoning_schema_json,
               sv.section_schema_json, sv.facts_contract_json, sv.report_template_json, sv.is_published,
               sv.runtime_adapter, sv.method_version, sv.method_compile_hash,
               sv.facts_contract_id, sv.catalog_id, sv.catalog_version, sv.catalog_hash,
               sv.report_template_id, sv.preview_json, sv.mapping_coverage_json,
               sv.last_dryrun_run_id, sv.dryrun_approved_at,
               s.owner_user_id, s.updated_by, s.visibility_scope, s.department_id,
               s.publish_restricted, s.applicable_review_type
          FROM skill_versions sv
          JOIN skills s ON s.skill_id = sv.skill_id
         WHERE sv.skill_version_id = %s
        """,
        (draft_id,),
    )
    if not row:
        raise ValueError("draft_not_found")
    return dict(row)


def revise_draft(
    conn,
    *,
    draft_id: str,
    revised_nl: str,
    keep_source: bool = True,
    applicable_review_type_hint: Optional[str] = None,
    current_user_id: str,
    is_admin: bool,
) -> NormalizePreviewResult:
    draft = _load_draft_record(conn, draft_id)
    owner = draft.get("owner_user_id") or draft.get("updated_by")
    if not is_admin and owner and owner != current_user_id:
        raise ValueError("draft_not_accessible")

    source_type = str(draft.get("source_type") or "").strip()
    source_doc_ids = loads_json(draft.get("source_doc_ids_json"), [])
    if source_type == "clinical_experience":
        source = SourceSpec(type="clinical_experience", doc_ids=[])
    else:
        source = SourceSpec(type=source_type, doc_ids=source_doc_ids)

    return preview_draft(
        conn,
        nl_description=revised_nl,
        source=source,
        skill_id=draft["skill_id"],
        skill_scope_hint="case",
        applicable_review_type_hint=applicable_review_type_hint,
        catalog_id_hint=draft.get("catalog_id"),
        facts_contract_id_hint=draft.get("facts_contract_id"),
        report_template_id_hint=draft.get("report_template_id"),
        updated_by=current_user_id,
        owner_user_id=owner,
        visibility_scope=str(draft.get("visibility_scope") or "user"),
        department_id=draft.get("department_id"),
        user_id=current_user_id,
        is_admin=is_admin,
    )


def _materialize_reference_bindings(conn, *, skill_id: str, doc_ids: List[str]) -> None:
    now = utc_now_iso()
    for doc_id in doc_ids:
        execute(
            conn,
            """
            INSERT INTO skill_kb_bindings(
              binding_id, skill_id, doc_id, binding_scope, enabled, priority, binding_role, created_at
            ) VALUES (%s, %s, %s, %s, TRUE, %s, %s, %s)
            ON CONFLICT (skill_id, doc_id)
            DO UPDATE SET
              binding_scope = EXCLUDED.binding_scope,
              enabled = TRUE,
              priority = EXCLUDED.priority,
              binding_role = EXCLUDED.binding_role
            """,
            (str(uuid.uuid4()), skill_id, doc_id, "specific_skill", 0, "reference", now),
        )


def publish_draft(
    conn,
    *,
    draft_id: str,
    method_version: str,
    release_note: Optional[str],
    current_user_id: str,
    is_admin: bool,
    approval_token_id: Optional[str] = None,
    catalog_hash_at_preview: Optional[str] = None,
    facts_contract_id_at_preview: Optional[str] = None,
    report_template_id_at_preview: Optional[str] = None,
    method_compile_hash_at_preview: Optional[str] = None,
) -> NormalizePublishResult:
    from app.services.skill_service import publish_version

    draft = _load_draft_record(conn, draft_id)
    owner = draft.get("owner_user_id") or draft.get("updated_by")
    if not is_admin and owner and owner != current_user_id:
        raise ValueError("draft_not_accessible")
    validate_hash_echo(
        conn,
        draft_id=draft_id,
        catalog_hash_at_preview=catalog_hash_at_preview,
        facts_contract_id_at_preview=facts_contract_id_at_preview,
        report_template_id_at_preview=report_template_id_at_preview,
        method_compile_hash_at_preview=method_compile_hash_at_preview,
    )

    # Fail closed before reclassification: this endpoint stamps
    # authoring_source=nl_clinical_method_authoring_v1 + runtime_adapter=
    # clinical_case onto the draft. Without this check, /skill-normalize/publish
    # would let any caller convert a manual / imported draft into an NL-
    # provenance row after the fact (combined with leftover dryrun fields or
    # the dryrun gate gap, that turns into a publish bypass).
    existing_source = str(draft.get("authoring_source") or "").strip()
    if existing_source != _NL_AUTHORING_SOURCE:
        raise ValueError("draft_not_nl_authored")

    skill_id = str(draft["skill_id"])
    source_type = str(draft.get("source_type") or "").strip()
    source_doc_ids = loads_json(draft.get("source_doc_ids_json"), [])
    method_hash = _hash_bundle_for_method(
        facts_contract_id=draft.get("facts_contract_id"),
        reasoning_schema=loads_json(draft.get("reasoning_schema_json"), {}),
        section_schema=loads_json(draft.get("section_schema_json"), None),
        facts_contract=loads_json(draft.get("facts_contract_json"), None),
        report_template=loads_json(draft.get("report_template_json"), None),
        catalog_hash=draft.get("catalog_hash"),
    )

    execute(
        conn,
        """
        UPDATE skills
           SET skill_scope = %s,
               execution_profile = %s,
               domain_engine = %s
         WHERE skill_id = %s
        """,
        ("case", "medical_strict", "clinical", skill_id),
    )
    execute(
        conn,
        """
        UPDATE skill_versions
           SET runtime_adapter = %s,
               runtime_mode = %s,
               method_version = %s,
               method_compile_hash = %s
         WHERE skill_version_id = %s
        """,
        (
            "clinical_case",
            "default",
            str(method_version or "").strip(),
            method_hash,
            draft_id,
        ),
    )

    refreshed = _load_draft_record(conn, draft_id)
    source_doc_ids = loads_json(refreshed.get("source_doc_ids_json"), [])
    skill_stub = {
        "skill_id": skill_id,
        "applicable_review_type": fetch_one(
            conn,
            "SELECT applicable_review_type FROM skills WHERE skill_id = %s",
            (skill_id,),
        ).get("applicable_review_type"),
    }

    if source_type == "clinical_experience":
        _validate_nl_publish_context(
            conn,
            refreshed,
            skill_stub,
            user_id=current_user_id,
            is_admin=is_admin,
            allow_clinical_experience_draft_only=True,
        )
        readiness = resolve_publish_readiness(
            conn,
            skill_id,
            draft_id,
            prefetched_skill={"execution_profile": "medical_strict"},
            prefetched_version=refreshed,
        )
        if not readiness.approved:
            raise ValueError("dryrun_not_approved")
        return NormalizePublishResult(
            skill_id=skill_id,
            skill_version_id=draft_id,
            status="draft_only",
            reason="clinical_experience_draft_only",
        )

    warnings = publish_version(
        conn,
        skill_id,
        draft_id,
        release_note,
        user_id=current_user_id,
        is_admin=is_admin,
        approval_token_id=approval_token_id,
        caller="nl_authoring_publish",
    )
    _materialize_reference_bindings(conn, skill_id=skill_id, doc_ids=source_doc_ids)
    return NormalizePublishResult(
        skill_id=skill_id,
        skill_version_id=draft_id,
        status="published",
        reason=None if not warnings else None,
    )


__all__ = [
    "NormalizePreviewResult",
    "NormalizePublishResult",
    "preview_draft",
    "publish_draft",
    "revise_draft",
    "validate_hash_echo",
]
