from __future__ import annotations

import logging
import re
from typing import Any

from app.core.config import get_settings
from app.core.database import fetch_one, loads_json
from app.graph.state import GraphState
from app.qc_rules.loader import augment_skill_bundle, load_active_catalog
from app.services.case_runner_resource_service import resolve_case_skill_resources
from app.services.clinical_method_bundle_service import resolve_clinical_runtime_context
from app.services.document_rule_citation_service import load_rule_citation_registry_from_db
from app.services.skill_normalizer.registry import LEGACY_NO_CATALOG, UNKNOWN_LEGACY_CONTRACT, get_review_type_entry
from app.services.skill_version_resolver import resolve_version_for_run
from app.skill_runtime.archetypes import DECISION_TREE_ARCHETYPE, LINEAR_ARTIFACT_ARCHETYPE, WEIGHTED_SCORING_ARCHETYPE
from app.skill_runtime.education_artifacts import (
    EDUCATION_UNIT_TYPE,
    unit_type_for_artifact_kind,
)

logger = logging.getLogger(__name__)

# ── Rule Normalization (Phase 1) ──────────────────────────────────────

# Group defaults: keyword patterns → default metadata for rules
GROUP_DEFAULTS: list[tuple[str, re.Pattern, dict[str, Any]]] = [
    ("input_requirements", re.compile(r"入院|病历|信息|记录|主诉|现病史", re.IGNORECASE), {
        "dedupe_scope": "case",
        "dedupe_template": "{rule_id}",
        "requires_medication": False,
        "required_facts": ["chief_complaint"],
        "target_med_group": None,
        "title_template": "病历信息: {checkpoint}",
        "emits_finding": False,
    }),
    ("antithrombotic", re.compile(r"抗栓|抗凝|抗血小板|华法林|利伐沙班|达比加群|肝素|阿司匹林|氯吡格雷|替格瑞洛|替罗非班", re.IGNORECASE), {
        "dedupe_scope": "medication",
        "dedupe_template": "{target_med_group}_{rule_id}",
        "requires_medication": True,
        "required_facts": ["medication_names"],
        "target_med_group": "antithrombotic",
        "title_template": "抗栓用药: {checkpoint}",
    }),
    ("lipid_lowering", re.compile(r"调脂|他汀|降脂|瑞舒伐|阿托伐|辛伐|普伐|洛伐|氟伐|匹伐|依折麦布", re.IGNORECASE), {
        "dedupe_scope": "medication",
        "dedupe_template": "{target_med_group}_{rule_id}",
        "requires_medication": True,
        "required_facts": ["medication_names"],
        "target_med_group": "lipid_lowering",
        "title_template": "调脂用药: {checkpoint}",
    }),
    ("gastric", re.compile(r"胃|PPI|奥美拉唑|泮托拉唑|埃索美拉唑|雷贝拉唑|兰索拉唑|抑酸|质子泵", re.IGNORECASE), {
        "dedupe_scope": "medication",
        "dedupe_template": "{target_med_group}_{rule_id}",
        "requires_medication": True,
        "required_facts": ["medication_names"],
        "target_med_group": "gastric",
        "title_template": "胃黏膜保护: {checkpoint}",
    }),
    ("infection", re.compile(r"感染|抗菌|抗生素|头孢|青霉素|碳青霉烯|万古霉素|美罗培南|亚胺培南|左氧|莫西", re.IGNORECASE), {
        "dedupe_scope": "medication",
        "dedupe_template": "{target_med_group}_{rule_id}",
        "requires_medication": True,
        "required_facts": ["medication_names"],
        "target_med_group": "infection",
        "title_template": "抗感染用药: {checkpoint}",
    }),
    ("electrolyte", re.compile(r"电解质|钾|钠|钙|镁|磷|补液|输液", re.IGNORECASE), {
        "dedupe_scope": "lab",
        "dedupe_template": "{rule_id}",
        "requires_medication": False,
        "required_facts": ["lab_lines"],
        "target_med_group": "electrolyte",
        "title_template": "电解质: {checkpoint}",
        "emits_finding": False,
    }),
    ("blood_activating", re.compile(r"活血|化瘀|丹参|银杏|三七|血塞通|疏血通|注射用血栓通", re.IGNORECASE), {
        "dedupe_scope": "medication",
        "dedupe_template": "{target_med_group}_{rule_id}",
        "requires_medication": True,
        "required_facts": ["medication_names"],
        "target_med_group": "blood_activating",
        "title_template": "活血化瘀: {checkpoint}",
    }),
]

# Per-rule overrides for fine-tuning specific rules
RULE_OVERRIDES: dict[str, dict[str, Any]] = {
    "skill_rule_22": {
        "requires_medication": True,
        "target_med_group": "antithrombotic",
        "dedupe_scope": "medication",
        "title_template": "双抗治疗时限: {checkpoint}",
    },
}

# Framework checkpoint pattern — rules matching this are informational, not findings
_FRAMEWORK_CHECKPOINT = re.compile(
    r"(年龄|性别|体重|身高|BMI|发病.*时间|入院时间|"
    r"诊断[：:]|NIHSS|既往史|过敏史|"
    r"头颅CT|头颅MRI|CTA[/、]|MRA[/、]|DSA|"
    r"凝血[：:]|INR.*APTT|"
    r"血脂[：:]|LDL-C|"
    r"炎症指标|CRP[/、]PCT|"
    r"出血线索|黑便|潜血|Hb下降|"
    r"基本信息|患者信息|一般情况|入院记录|"
    r"用药清单|用药列表|当前用药|"
    r"文档覆盖|病历完整|信息完备|资料齐全|"
    # Strategy / meta-rules — informational context, not actionable
    r"权衡.*(?:风险|获益|利弊)|个体化.*(?:方案|治疗|策略)|"
    r"多学科.*(?:讨论|会诊|协作)|综合.*(?:评估|判断|考虑)|"
    r"临床决策.*(?:依据|参考)|总体.*(?:原则|策略|思路))",
    re.IGNORECASE,
)

# Local drug name cues — used for compound condition in rule filter.
# Intentionally independent from finding_postprocess._CLINICAL_FACT_KEYWORDS
# to avoid cross-layer coupling.
_DRUG_NAME_CUES = re.compile(
    r"(阿司匹林|氯吡格雷|华法林|利伐沙班|达比加群|替格瑞洛|替罗非班|肝素|"
    r"他汀|瑞舒伐|阿托伐|辛伐|洛伐|"
    r"奥美拉唑|泮托拉唑|埃索美拉唑|雷贝拉唑|兰索拉唑|PPI|"
    r"头孢|青霉素|万古霉素|美罗培南|亚胺培南|左氧|莫西|"
    r"丹参|银杏|三七|血塞通|疏血通|"
    r"mg|ml|mmol|μmol)",
    re.IGNORECASE,
)

# Action keywords — if a checkpoint matches both framework AND action, keep it as a finding
_ACTION_KEYWORDS = re.compile(
    r"(调整|禁忌|用量|剂量|给药|停药|换药|减量|增量|方案|治疗|干预)",
    re.IGNORECASE,
)

# Unknown group fallback
_UNKNOWN_DEFAULTS: dict[str, Any] = {
    "dedupe_scope": "case",
    "dedupe_template": "{rule_id}",
    "requires_medication": False,
    "required_facts": [],
    "target_med_group": None,
    "title_template": "{checkpoint}",
}


# Placeholder checkpoint patterns — these generate retrieval noise
_PLACEHOLDER_CHECKPOINT = re.compile(
    r"^(md_import_rule|rule_\d+|skill_rule_\d+|imported_rule_\d+|check_\d+|"
    r"[a-z_]{1,20})$",
    re.IGNORECASE,
)


def _is_placeholder_checkpoint(text: str) -> bool:
    """Detect placeholder checkpoint values that should not be used for retrieval."""
    text = text.strip()
    if not text:
        return True
    # Pure ASCII short identifiers are likely placeholders
    if _PLACEHOLDER_CHECKPOINT.match(text):
        return True
    # Very short text with no Chinese characters is likely a placeholder
    if len(text) <= 15 and not re.search(r"[\u4e00-\u9fff]", text):
        return True
    return False


def _clean_rule_text(value: Any, *, max_len: int = 220) -> str:
    text = " ".join(str(value or "").split())
    if not text:
        return ""
    return text[:max_len]


def _canonicalize_rule_fields(rule: dict[str, Any], *, idx: int) -> None:
    """Normalize rule field aliases from imported DSLs into a stable shape."""
    if not rule.get("rule_id"):
        legacy_id = _clean_rule_text(rule.get("id"), max_len=80)
        if legacy_id:
            rule["rule_id"] = legacy_id
    if not rule.get("rule_id"):
        rule["rule_id"] = f"rule_{idx + 1}"

    checkpoint = _clean_rule_text(
        rule.get("checkpoint") or rule.get("check") or rule.get("title") or rule.get("rule_id"),
        max_len=160,
    )
    condition = _clean_rule_text(
        rule.get("condition") or rule.get("criteria") or rule.get("description"),
        max_len=220,
    )
    action = _clean_rule_text(
        rule.get("action") or rule.get("recommendation") or rule.get("guidance"),
        max_len=220,
    )

    if condition:
        rule.setdefault("condition", condition)
    if action:
        rule.setdefault("action", action)

    # Placeholder interception: replace placeholder checkpoints with clinical content
    if _is_placeholder_checkpoint(checkpoint):
        # Try condition first, then action
        replacement = condition or action
        if replacement and not _is_placeholder_checkpoint(replacement):
            checkpoint = replacement[:160]
        else:
            # All fields are placeholders — mark as draft, suppress finding
            rule["_draft_reason"] = "placeholder_checkpoint"
            rule["emits_finding"] = False

    # Use assignment (not setdefault) to override placeholder values
    rule["checkpoint"] = checkpoint

    if not rule.get("retrieval_query_template"):
        # Exclude placeholder parts from retrieval query
        query_parts = []
        for part in (checkpoint, condition[:120], action[:100]):
            if part and not _is_placeholder_checkpoint(part):
                query_parts.append(part)
        query_parts.append("指南 推荐 适应证 禁忌证")
        query = " ".join(query_parts).strip()
        if query:
            rule["retrieval_query_template"] = query[:300]


def normalize_rules(rules: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Inject normalization metadata into each rule for downstream processing."""
    stats: dict[str, int] = {}
    for idx, rule in enumerate(rules):
        _canonicalize_rule_fields(rule, idx=idx)
        rule_id = str(rule.get("rule_id") or "")
        checkpoint = str(rule.get("checkpoint") or rule.get("rule_id") or "")
        condition = str(rule.get("condition") or "")
        action = str(rule.get("action") or "")
        description = str(rule.get("description") or "")
        search_text = " ".join(item for item in (checkpoint, condition, action, description) if item)

        # 1. Apply per-rule override if exists (override takes highest priority)
        if rule_id in RULE_OVERRIDES:
            for key, val in RULE_OVERRIDES[rule_id].items():
                rule[key] = val
            stats[rule_id] = stats.get(rule_id, 0) + 1
            continue

        # 2. Match group by keyword
        matched_group = None
        for group_name, pattern, defaults in GROUP_DEFAULTS:
            if search_text and pattern.search(search_text):
                matched_group = group_name
                for key, val in defaults.items():
                    rule.setdefault(key, val)
                break

        # 3. Unknown group fallback
        if not matched_group:
            matched_group = "unknown"
            for key, val in _UNKNOWN_DEFAULTS.items():
                rule.setdefault(key, val)

        stats[matched_group] = stats.get(matched_group, 0) + 1

        # Priority 1: DSL metadata (rule_type=info_check)
        if rule.get("rule_type") == "info_check":
            rule["emits_finding"] = False
            stats["info_check_meta"] = stats.get("info_check_meta", 0) + 1
            continue
        if "emits_finding" in rule:
            continue  # DSL already specified

        # Priority 2: Narrow regex fallback (only for rules without metadata)
        framework_text = " ".join(item for item in (checkpoint, condition) if item)
        action_text = " ".join(item for item in (action, checkpoint) if item)
        if _FRAMEWORK_CHECKPOINT.search(framework_text) and not _ACTION_KEYWORDS.search(action_text):
            rule["emits_finding"] = False
            stats["framework_regex"] = stats.get("framework_regex", 0) + 1
            continue

        # Priority 3: Compound condition — requires_medication but no concrete drug target
        # Only suppress if ALL four conditions are met (avoid false kills):
        #   1) requires_medication=true
        #   2) target_med_group is empty
        #   3) target_medications is empty/missing
        #   4) checkpoint/condition/action contain no drug name cues
        if rule.get("requires_medication"):
            has_group = bool(rule.get("target_med_group"))
            has_meds = bool(rule.get("target_medications"))
            full_text = " ".join(item for item in (checkpoint, condition, action) if item)
            has_drug_cue = bool(_DRUG_NAME_CUES.search(full_text))
            if not has_group and not has_meds and not has_drug_cue:
                rule["emits_finding"] = False
                stats["no_drug_target"] = stats.get("no_drug_target", 0) + 1

    logger.info("normalize_rules: %d rules, groups=%s", len(rules), stats)
    return rules


def _rule_emits_artifact(rule: dict[str, Any]) -> bool:
    if not isinstance(rule, dict):
        return False
    if rule.get("emits_artifact") is True:
        return True
    return str(rule.get("rule_type") or "").strip().lower() == "artifact"


def _skill_emits_artifact(dsl: dict[str, Any], skill_config: dict[str, Any] | None = None) -> bool:
    if not isinstance(dsl, dict):
        return False
    artifact = dsl.get("artifact")
    if isinstance(artifact, dict) and artifact:
        return True
    rules = dsl.get("rules")
    if isinstance(rules, list) and any(_rule_emits_artifact(rule) for rule in rules if isinstance(rule, dict)):
        return True
    config = skill_config or {}
    contract = config.get("artifact_contract") if isinstance(config, dict) else None
    return isinstance(contract, dict) and contract.get("emits_artifact") is True


def _is_review_artifact_output(value: Any) -> bool:
    parsed = value
    if isinstance(value, str):
        parsed = loads_json(value, [])
    if not isinstance(parsed, list):
        return False
    return [str(item).strip() for item in parsed if str(item).strip()] == ["review_artifact"]


def _is_linear_artifact_authoring_bundle(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and str(value.get("builder_version") or "").strip() == "archetype_v1"
        and str(value.get("archetype") or "").strip() == LINEAR_ARTIFACT_ARCHETYPE
    )


def _is_decision_tree_authoring_bundle(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and str(value.get("builder_version") or "").strip() == "archetype_v1"
        and str(value.get("archetype") or "").strip() == DECISION_TREE_ARCHETYPE
    )


def _is_weighted_scoring_authoring_bundle(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and str(value.get("builder_version") or "").strip() == "archetype_v1"
        and str(value.get("archetype") or "").strip() == WEIGHTED_SCORING_ARCHETYPE
    )


def _artifact_reasoning_schema(review_type: str, dsl: dict[str, Any], skill_config: dict[str, Any]) -> dict[str, Any]:
    artifact = dsl.get("artifact") if isinstance(dsl, dict) else None
    artifact = artifact if isinstance(artifact, dict) else {}
    contract = skill_config.get("artifact_contract") if isinstance(skill_config, dict) else None
    contract = contract if isinstance(contract, dict) else {}
    artifact_kind = str(
        artifact.get("artifact_kind")
        or contract.get("artifact_kind")
        or "review_artifact"
    )
    unit_type = unit_type_for_artifact_kind(artifact_kind)
    title = str(
        artifact.get("title")
        or contract.get("title")
        or ("用药教育卡" if unit_type == EDUCATION_UNIT_TYPE else "平台文档输出")
    )
    section_titles = [
        str(item.get("title") or item.get("section_id") or "").strip()
        for item in (artifact.get("sections") or [])
        if isinstance(item, dict) and str(item.get("title") or item.get("section_id") or "").strip()
    ]
    section_hint = "、".join(section_titles[:6])
    task_template = f"生成{title}。"
    if section_hint:
        task_template += f"建议覆盖：{section_hint}。"
    return {
        "source": "artifact_contract_synthesized",
        "execution_mode": "platform_document_output",
        "reasoning_units": [
            {
                "unit_id": f"{review_type}_artifact_output",
                "unit_name": title,
                "unit_type": unit_type,
                "task_template": task_template,
                "completion_policy": {
                    "allow_insufficient_info": True,
                    "missing_evidence_action": "block",
                    "all_checkpoints_required": False,
                    "min_output_sections": 0 if unit_type == EDUCATION_UNIT_TYPE else 1,
                },
                "output_contract": {
                    "artifact_kind": artifact_kind,
                    "template_id": artifact.get("template_id") or contract.get("template_id"),
                    "sections": artifact.get("sections") or [],
                },
            }
        ],
    }


def _normalize_selected_skill_ids(state: GraphState) -> list[str]:
    runtime_options = state.get("runtime_options", {}) or {}
    raw = runtime_options.get("selected_skill_ids", [])
    if not isinstance(raw, list):
        return []

    selected: list[str] = []
    seen: set[str] = set()
    for item in raw:
        skill_id = str(item or "").strip()
        if not skill_id or skill_id in seen:
            continue
        seen.add(skill_id)
        selected.append(skill_id)
    return selected


def _selected_skill_version_by_id(state: GraphState) -> dict[str, str]:
    selected = state.get("selected_skills")
    if not isinstance(selected, list):
        return {}
    versions: dict[str, str] = {}
    for item in selected:
        if not isinstance(item, dict):
            continue
        skill_id = str(item.get("skill_id") or "").strip()
        version_id = str(item.get("skill_version_id") or "").strip()
        if skill_id and version_id:
            versions[skill_id] = version_id
    return versions


def _text_or_none(value: Any) -> str | None:
    normalized = str(value or "").strip()
    return normalized or None


def _json_object(raw: Any) -> dict[str, Any]:
    payload = loads_json(raw, None)
    return payload if isinstance(payload, dict) else {}


def _registry_default_contract(review_type: str) -> str | None:
    entry = get_review_type_entry(review_type)
    contract_id = getattr(entry, "facts_contract_id", None)
    return _text_or_none(contract_id)


def _contract_metadata_from_row(row: dict[str, Any], review_type: str) -> dict[str, str]:
    facts_contract = _json_object(row.get("facts_contract_json"))
    report_template = _json_object(row.get("report_template_json"))
    report_template_id = _text_or_none(row.get("report_template_id")) or _text_or_none(report_template.get("template_id"))
    inferred_legacy_contract = "shandong_chart_qc_v1" if report_template_id == "shandong_chart_qc_v1" else None
    facts_contract_id = (
        _text_or_none(row.get("facts_contract_id"))
        or _text_or_none(facts_contract.get("contract_id"))
        or inferred_legacy_contract
        or _registry_default_contract(review_type)
        or UNKNOWN_LEGACY_CONTRACT
    )
    catalog_id = _text_or_none(row.get("catalog_id")) or LEGACY_NO_CATALOG
    return {
        "facts_contract_id": facts_contract_id,
        "catalog_id": catalog_id,
        "catalog_version": _text_or_none(row.get("catalog_version")) or "",
        "catalog_hash": _text_or_none(row.get("catalog_hash")) or "",
        "report_template_id": report_template_id or "",
        "method_compile_hash": _text_or_none(row.get("method_compile_hash")) or "",
    }


def _find_selected_published_skill(
    conn,
    review_type: str,
    selected_skill_ids: list[str],
    selected_skill_version_by_id: dict[str, str] | None = None,
) -> dict | None:
    if not selected_skill_ids:
        return None
    selected_skill_version_by_id = selected_skill_version_by_id or {}
    pinned_skill_ids = [
        skill_id
        for skill_id in selected_skill_ids
        if str(selected_skill_version_by_id.get(skill_id) or "").strip()
    ]
    if pinned_skill_ids:
        pinned_skill_id = pinned_skill_ids[0]
        pinned_version_id = str(selected_skill_version_by_id[pinned_skill_id]).strip()
        return fetch_one(
            conn,
            """
            SELECT s.skill_id, s.skill_code, s.execution_profile,
                   s.skill_scope, s.capability_type,
                   sv.skill_version_id, sv.version_label,
                   sv.compiled_dsl_json, sv.validation_result, sv.skill_config_json,
                   sv.section_schema_json, sv.facts_contract_json,
                   sv.report_template_json, sv.authoring_meta_json,
                   sv.reasoning_schema_json, sv.runtime_bundle_json, sv.authoring_bundle_json,
                   sv.output_object_types_json,
                   sv.clinical_intent, sv.logic_notes, sv.method_compile_hash,
                   sv.facts_contract_id, sv.catalog_id, sv.catalog_version,
                   sv.catalog_hash, sv.report_template_id, sv.asset_source_mode,
                   COALESCE(kb.bound_doc_count, 0) AS bound_doc_count
            FROM skill_versions sv
            JOIN skills s ON s.skill_id = sv.skill_id
            LEFT JOIN (
              SELECT skill_id, COUNT(1) AS bound_doc_count
              FROM skill_kb_bindings
              WHERE enabled IS TRUE AND (binding_role IS NULL OR binding_role = 'reference')
              GROUP BY skill_id
            ) kb ON kb.skill_id = s.skill_id
            WHERE s.applicable_review_type = %s
              AND s.skill_id = %s
              AND sv.skill_version_id = %s
            LIMIT 1
            """,
            (review_type, pinned_skill_id, pinned_version_id),
        )
    placeholders = ",".join("%s" for _ in selected_skill_ids)
    return fetch_one(
        conn,
        f"""
        SELECT s.skill_id, s.skill_code, s.execution_profile,
               s.skill_scope, s.capability_type,
               sv.skill_version_id, sv.version_label,
               sv.compiled_dsl_json, sv.validation_result, sv.skill_config_json,
               sv.section_schema_json, sv.facts_contract_json,
               sv.report_template_json, sv.authoring_meta_json,
               sv.reasoning_schema_json, sv.runtime_bundle_json, sv.authoring_bundle_json,
               sv.output_object_types_json,
               sv.clinical_intent, sv.logic_notes, sv.method_compile_hash,
               sv.facts_contract_id, sv.catalog_id, sv.catalog_version,
               sv.catalog_hash, sv.report_template_id, sv.asset_source_mode,
               COALESCE(kb.bound_doc_count, 0) AS bound_doc_count
        FROM skill_versions sv
        JOIN skills s ON s.skill_id = sv.skill_id
        LEFT JOIN (
          SELECT skill_id, COUNT(1) AS bound_doc_count
          FROM skill_kb_bindings
          WHERE enabled IS TRUE AND (binding_role IS NULL OR binding_role = 'reference')
          GROUP BY skill_id
        ) kb ON kb.skill_id = s.skill_id
        WHERE s.applicable_review_type = %s AND sv.is_published = 1
          AND s.skill_id IN ({placeholders})
        ORDER BY COALESCE(kb.bound_doc_count, 0) DESC, sv.created_at DESC
        LIMIT 1
        """,
        tuple([review_type, *selected_skill_ids]),
    )


def _find_auto_published_skill(conn, review_type: str) -> dict | None:
    return fetch_one(
        conn,
        """
        SELECT s.skill_id, s.skill_code, s.execution_profile,
               s.skill_scope, s.capability_type,
               sv.skill_version_id, sv.version_label,
               sv.compiled_dsl_json, sv.validation_result, sv.skill_config_json,
               sv.section_schema_json, sv.facts_contract_json,
               sv.report_template_json, sv.authoring_meta_json,
               sv.reasoning_schema_json, sv.runtime_bundle_json, sv.authoring_bundle_json,
               sv.output_object_types_json,
               sv.clinical_intent, sv.logic_notes, sv.method_compile_hash,
               sv.facts_contract_id, sv.catalog_id, sv.catalog_version,
               sv.catalog_hash, sv.report_template_id, sv.asset_source_mode,
               COALESCE(kb.bound_doc_count, 0) AS bound_doc_count
        FROM skill_versions sv
        JOIN skills s ON s.skill_id = sv.skill_id
        LEFT JOIN (
          SELECT skill_id, COUNT(1) AS bound_doc_count
          FROM skill_kb_bindings
          WHERE enabled IS TRUE AND (binding_role IS NULL OR binding_role = 'reference')
          GROUP BY skill_id
        ) kb ON kb.skill_id = s.skill_id
        WHERE s.applicable_review_type = %s AND sv.is_published = 1
          AND (sv.output_object_types_json IS NULL OR sv.output_object_types_json NOT LIKE '%%review_artifact%%')
        ORDER BY COALESCE(kb.bound_doc_count, 0) DESC, sv.created_at DESC
        LIMIT 1
        """,
        (review_type,),
    )


def _resolve_explicit_version_id(state: GraphState) -> str:
    runtime_options = state.get("runtime_options", {}) or {}
    for key in ("draft_version_id", "version_id_for_run"):
        value = str(runtime_options.get(key) or "").strip()
        if value:
            return value
    return ""


def _find_explicit_version_for_run(conn, version_id: str) -> dict | None:
    if not resolve_version_for_run(conn, version_id, include_draft=True):
        return None
    return fetch_one(
        conn,
        """
        SELECT s.skill_id, s.skill_code, s.execution_profile,
               s.skill_scope, s.capability_type, s.applicable_review_type,
               sv.skill_version_id, sv.version_label,
               sv.compiled_dsl_json, sv.validation_result, sv.skill_config_json,
               sv.section_schema_json, sv.facts_contract_json,
               sv.report_template_json, sv.authoring_meta_json,
               sv.reasoning_schema_json, sv.runtime_bundle_json, sv.authoring_bundle_json,
               sv.output_object_types_json,
               sv.clinical_intent, sv.logic_notes, sv.method_compile_hash,
               sv.facts_contract_id, sv.catalog_id, sv.catalog_version,
               sv.catalog_hash, sv.report_template_id, sv.asset_source_mode,
               COALESCE(kb.bound_doc_count, 0) AS bound_doc_count
        FROM skill_versions sv
        JOIN skills s ON s.skill_id = sv.skill_id
        LEFT JOIN (
          SELECT skill_id, COUNT(1) AS bound_doc_count
          FROM skill_kb_bindings
          WHERE enabled IS TRUE AND (binding_role IS NULL OR binding_role = 'reference')
          GROUP BY skill_id
        ) kb ON kb.skill_id = s.skill_id
        WHERE sv.skill_version_id = %s
        LIMIT 1
        """,
        (version_id,),
    )


def _find_bound_doc_fallback_skill(conn, review_type: str) -> dict | None:
    return fetch_one(
        conn,
        """
        SELECT s.skill_id, s.skill_code, s.execution_profile,
               s.skill_scope, s.capability_type,
               sv.skill_version_id, sv.version_label,
               sv.compiled_dsl_json, sv.validation_result, sv.skill_config_json,
               sv.section_schema_json, sv.facts_contract_json,
               sv.report_template_json, sv.authoring_meta_json,
               sv.reasoning_schema_json, sv.runtime_bundle_json, sv.authoring_bundle_json,
               sv.output_object_types_json,
               sv.clinical_intent, sv.logic_notes, sv.method_compile_hash,
               sv.facts_contract_id, sv.catalog_id, sv.catalog_version,
               sv.catalog_hash, sv.report_template_id, sv.asset_source_mode,
               COALESCE(kb.bound_doc_count, 0) AS bound_doc_count
        FROM skill_versions sv
        JOIN skills s ON s.skill_id = sv.skill_id
        JOIN (
          SELECT skill_id, COUNT(1) AS bound_doc_count
          FROM skill_kb_bindings
          WHERE enabled IS TRUE AND (binding_role IS NULL OR binding_role = 'reference')
          GROUP BY skill_id
        ) kb ON kb.skill_id = s.skill_id
        WHERE sv.is_published = 1 AND s.applicable_review_type = %s
          AND (sv.output_object_types_json IS NULL OR sv.output_object_types_json NOT LIKE '%%review_artifact%%')
        ORDER BY kb.bound_doc_count DESC, sv.created_at DESC
        LIMIT 1
        """,
        (review_type,),
    )


def load_skill_version(state: GraphState, conn) -> GraphState:
    versions: list[str] = []
    version_bundle: list[dict[str, Any]] = []
    skill_ids: list[str] = []
    skill_dsl_bundle: dict[str, dict] = {}
    skill_meta_bundle: dict[str, dict] = {}
    skill_config_bundle: dict[str, dict] = {}
    skill_authoring_bundle: dict[str, dict[str, Any]] = {}
    document_sections_bundle: dict[str, dict[str, Any]] = {}
    rule_citation_registry_bundle: dict[str, dict[str, list[dict[str, Any]]]] = {}
    resolved_rule_assets: list[dict[str, Any]] = []
    resolved_rule_assets_bundle: dict[str, list[dict[str, Any]]] = {}
    reference_doc_ids: list[str] = []
    reference_collection_ids: list[str] = []
    reference_scope_bundle: dict[str, dict[str, Any]] = {}
    resolved_data_sources: list[dict[str, Any]] = []
    resolved_data_sources_bundle: dict[str, list[dict[str, Any]]] = {}
    primary_contract_metadata: dict[str, str] | None = None
    selected_skill_ids = _normalize_selected_skill_ids(state)
    selected_skill_version_by_id = _selected_skill_version_by_id(state)
    explicit_version_id = _resolve_explicit_version_id(state)
    explicit_row = _find_explicit_version_for_run(conn, explicit_version_id) if explicit_version_id else None
    if explicit_version_id and not explicit_row:
        state.setdefault("flags", {})["blocked"] = True
        state.setdefault("errors", []).append(
            {"node": "load_skill_version", "message": f"explicit skill version not found: {explicit_version_id}"}
        )
        return state
    case_basic = {
        "case_id": str(state.get("case_id") or ""),
        "case_version": int(state.get("case_version") or 1),
    }

    for review_type in state.get("review_types", []):
        row_source = "auto"
        row = None
        if explicit_row is not None:
            if str(explicit_row.get("applicable_review_type") or "") != str(review_type or ""):
                state.setdefault("flags", {})["blocked"] = True
                state.setdefault("errors", []).append(
                    {
                        "node": "load_skill_version",
                        "message": f"explicit skill version review_type mismatch: {review_type}",
                    }
                )
                continue
            row = explicit_row
            row_source = "explicit"
        else:
            row = _find_selected_published_skill(
                conn,
                review_type,
                selected_skill_ids,
                selected_skill_version_by_id,
            )
            if row:
                row_source = "selected"
        if not row and explicit_row is None:
            row = _find_auto_published_skill(conn, review_type)
        if not row:
            state.setdefault("flags", {})["blocked"] = True
            state.setdefault("errors", []).append(
                {"node": "load_skill_version", "message": f"published skill not found for {review_type}"}
            )
            continue

        row_asset_source_mode = str(row.get("asset_source_mode") or "").strip()
        if (
            row_source not in {"selected", "explicit"}
            and row_asset_source_mode != "asset"
            and int(row.get("bound_doc_count") or 0) <= 0
        ):
            fallback = _find_bound_doc_fallback_skill(conn, review_type)
            if fallback and int(fallback.get("bound_doc_count") or 0) > 0:
                row = fallback

        contract_metadata = _contract_metadata_from_row(row, str(review_type or ""))
        if primary_contract_metadata is None or str(row.get("capability_type") or "") == "chart_qc":
            primary_contract_metadata = contract_metadata

        skill_ids.append(str(row["skill_id"]))
        versions.append(str(row["version_label"]))
        version_bundle.append(
            {
                "review_type": review_type,
                "skill_id": str(row.get("skill_id") or ""),
                "skill_version_id": str(row.get("skill_version_id") or ""),
                "version_label": str(row.get("version_label") or ""),
                "capability_type": str(row.get("capability_type") or "") or None,
                "row_source": row_source,
                **contract_metadata,
            }
        )
        dsl = loads_json(row.get("compiled_dsl_json"), {}) if row.get("compiled_dsl_json") else {}
        # Normalize rules with group defaults and overrides
        if isinstance(dsl.get("rules"), list):
            dsl["rules"] = normalize_rules(dsl["rules"])
        actionable_rule_count = sum(1 for rule in (dsl.get("rules") or []) if rule.get("emits_finding") is not False)
        artifact_rule_count = sum(1 for rule in (dsl.get("rules") or []) if _rule_emits_artifact(rule))
        raw_authoring_bundle = loads_json(row.get("authoring_bundle_json"), None)
        runtime_context = resolve_clinical_runtime_context(
            review_type=review_type,
            capability_type=str(row.get("capability_type") or ""),
            runtime_bundle=loads_json(row.get("runtime_bundle_json"), None),
            authoring_bundle=raw_authoring_bundle,
            section_schema=loads_json(row.get("section_schema_json"), None),
            facts_contract=loads_json(row.get("facts_contract_json"), None),
            report_template=loads_json(row.get("report_template_json"), None),
            authoring_meta=loads_json(row.get("authoring_meta_json"), None),
            reasoning_schema=loads_json(row.get("reasoning_schema_json"), None),
            clinical_intent=str(row.get("clinical_intent") or ""),
            logic_notes=str(row.get("logic_notes") or ""),
            explicit_fields={
                field_name
                for field_name, column_name in (
                    ("section_schema", "section_schema_json"),
                    ("facts_contract", "facts_contract_json"),
                    ("report_template", "report_template_json"),
                    ("authoring_meta", "authoring_meta_json"),
                )
                if row.get(column_name) is not None
            },
        )
        resolved_authoring_bundle = runtime_context.get("authoring_bundle") or {}
        if isinstance(raw_authoring_bundle, dict):
            for key in (
                "artifact_blueprint",
                "blueprint_id",
                "blueprint_version",
                "builder_version",
                "archetype",
                "archetype_version",
                "artifact_kind",
                "title",
                "description",
                "input_contract",
                "archetype_config",
                "source_template",
                "local_extensions",
                "input_asset_roles",
                "renderer_hint",
                "minimum_structure_checks",
                "clinical_dictionaries",
            ):
                if key in raw_authoring_bundle:
                    resolved_authoring_bundle[key] = raw_authoring_bundle[key]
        skill_authoring_bundle[review_type] = resolved_authoring_bundle
        # document_sections_bundle is now built by the dedicated
        # build_document_sections node (PR-A2b), not inline here.
        skill_dsl_bundle[review_type] = dsl
        skill_meta_bundle[review_type] = {
            "skill_id": str(row.get("skill_id")),
            "skill_code": str(row.get("skill_code") or ""),
            "skill_version_id": str(row.get("skill_version_id") or ""),
            "version_label": str(row.get("version_label") or ""),
            "validation_result": str(row.get("validation_result") or ""),
            "bound_doc_count": int(row.get("bound_doc_count") or 0),
            "row_source": row_source,
            "asset_source_mode": str(row.get("asset_source_mode") or "") or None,
            "actionable_rule_count": actionable_rule_count,
            "artifact_rule_count": artifact_rule_count,
            "skill_scope": str(row.get("skill_scope") or ""),
            "capability_type": str(row.get("capability_type") or "") or None,
            "output_object_types": loads_json(row.get("output_object_types_json"), []),
            **contract_metadata,
        }

        resource_bundle = resolve_case_skill_resources(
            conn,
            skill_row=row,
            version_row=row,
            patient_facts=state.get("patient_facts") or {},
            clinical_facts=state.get("clinical_decision_facts") or {},
            runtime_options=state.get("runtime_options") or {},
            case_id=case_basic["case_id"],
            case_version=case_basic["case_version"],
        )
        skill_config = resource_bundle.get("skill_config") or {}
        skill_config_bundle[review_type] = skill_config
        skill_meta_bundle[review_type]["required_case_views"] = (
            skill_config
        ).get("required_case_views", [])
        skill_meta_bundle[review_type]["required_assets"] = (
            skill_config
        ).get("required_assets", [])

        if resource_bundle.get("errors"):
            state.setdefault("flags", {})["blocked"] = True
            state.setdefault("errors", []).extend(resource_bundle.get("errors") or [])
        if resource_bundle.get("warnings"):
            state.setdefault("warnings", []).extend(resource_bundle.get("warnings") or [])

        resolved_rule_assets_bundle[review_type] = resource_bundle.get("resolved_rule_assets") or []
        resolved_rule_assets.extend(resolved_rule_assets_bundle[review_type])
        reference_scope = resource_bundle.get("reference_scope") or {}
        reference_scope_bundle[review_type] = reference_scope
        reference_doc_ids.extend(reference_scope.get("doc_ids") or [])
        reference_collection_ids.extend(reference_scope.get("collection_ids") or [])
        resolved_data_sources_bundle[review_type] = resource_bundle.get("resolved_data_sources") or []
        resolved_data_sources.extend(resolved_data_sources_bundle[review_type])
        resolved_rule_scope = resource_bundle.get("resolved_rule_scope") or {}
        if resolved_rule_scope:
            skill_meta_bundle[review_type]["resolved_rule_scope"] = resolved_rule_scope
        citation_registry = load_rule_citation_registry_from_db(
            conn,
            rule_ids=(resolved_rule_scope.get("resolved_rule_ids") or []) or None,
            collection_ids=(resolved_rule_scope.get("resolved_collection_ids") or []) or None,
            capability_type=str(row.get("capability_type") or "").strip() or None,
        )
        if citation_registry:
            rule_citation_registry_bundle[review_type] = citation_registry
            skill_meta_bundle[review_type]["rule_citation_count"] = len(citation_registry)
        reasoning_schema = runtime_context.get("reasoning_schema")
        has_reasoning_schema = (
            isinstance(reasoning_schema, dict)
            and len(reasoning_schema.get("reasoning_units") or []) > 0
        )
        is_linear_artifact = _is_linear_artifact_authoring_bundle(resolved_authoring_bundle)
        is_decision_tree = _is_decision_tree_authoring_bundle(resolved_authoring_bundle)
        is_weighted_scoring = _is_weighted_scoring_authoring_bundle(resolved_authoring_bundle)
        is_archetype_artifact = is_linear_artifact or is_decision_tree or is_weighted_scoring
        if is_archetype_artifact:
            skill_meta_bundle[review_type]["reasoning_mode"] = "artifact_only"
            skill_meta_bundle[review_type]["emits_artifact"] = True
            skill_meta_bundle[review_type]["clinical_intent"] = str(runtime_context.get("clinical_intent") or "")
            skill_meta_bundle[review_type]["logic_notes"] = str(runtime_context.get("logic_notes") or "")
            skill_meta_bundle[review_type]["runtime_bundle_source"] = (
                "linear_artifact_archetype"
                if is_linear_artifact
                else "decision_tree_archetype"
                if is_decision_tree
                else "weighted_scoring_archetype"
            )
        elif has_reasoning_schema:
            skill_meta_bundle[review_type]["reasoning_mode"] = "platform_prompt"
            skill_meta_bundle[review_type]["reasoning_schema"] = reasoning_schema
            # Store clinical_intent and logic_notes for platform reasoning
            skill_meta_bundle[review_type]["clinical_intent"] = str(runtime_context.get("clinical_intent") or "")
            skill_meta_bundle[review_type]["logic_notes"] = str(runtime_context.get("logic_notes") or "")
            skill_meta_bundle[review_type]["runtime_bundle_source"] = str(runtime_context.get("source") or "")
        else:
            if _skill_emits_artifact(dsl, skill_config):
                skill_meta_bundle[review_type]["reasoning_mode"] = "platform_prompt"
                skill_meta_bundle[review_type]["reasoning_schema"] = _artifact_reasoning_schema(
                    review_type,
                    dsl,
                    skill_config,
                )
                skill_meta_bundle[review_type]["emits_artifact"] = True
                skill_meta_bundle[review_type]["clinical_intent"] = str(runtime_context.get("clinical_intent") or "")
                skill_meta_bundle[review_type]["logic_notes"] = str(runtime_context.get("logic_notes") or "")
                skill_meta_bundle[review_type]["runtime_bundle_source"] = "artifact_contract"
            elif _is_review_artifact_output(row.get("output_object_types_json")):
                skill_meta_bundle[review_type]["reasoning_mode"] = "artifact_only"
                skill_meta_bundle[review_type]["emits_artifact"] = True
                skill_meta_bundle[review_type]["clinical_intent"] = str(runtime_context.get("clinical_intent") or "")
                skill_meta_bundle[review_type]["logic_notes"] = str(runtime_context.get("logic_notes") or "")
                skill_meta_bundle[review_type]["runtime_bundle_source"] = "review_artifact_output"
            elif str(row.get("asset_source_mode") or "").strip() == "asset":
                skill_meta_bundle[review_type]["reasoning_mode"] = "rule_based"
            elif actionable_rule_count > 0:
                skill_meta_bundle[review_type]["reasoning_mode"] = "rule_based"
            else:
                # No rules AND no reasoning_schema — check for fallback options
                runtime_opts = state.get("runtime_options", {}) or {}
                override_reason = str(runtime_opts.get("debug_override_reason") or "").strip()
                override_authorized = bool(runtime_opts.get("debug_override_authorized"))
                if override_reason and override_authorized:
                    skill_meta_bundle[review_type]["reasoning_mode"] = "rule_based"
                    state.setdefault("warnings", []).append(
                        {
                            "node": "load_skill_version",
                            "type": "non_actionable_skill_debug_override",
                            "review_type": review_type,
                            "row_source": row_source,
                            "debug_override_reason": override_reason[:200],
                            "debug_override_actor": str(runtime_opts.get("debug_override_actor") or "")[:120],
                            "debug_override_source": str(runtime_opts.get("debug_override_source") or "")[:120],
                            "debug_override_requested_at": str(runtime_opts.get("debug_override_requested_at") or "")[:64],
                        }
                    )
                elif override_reason and not override_authorized:
                    state.setdefault("flags", {})["blocked"] = True
                    state.setdefault("errors", []).append(
                        {
                            "node": "load_skill_version",
                            "message": (
                                f"skill for {review_type} has 0 actionable rules and debug override is unauthorized"
                            ),
                            "error_type": "debug_override_unauthorized",
                            "row_source": row_source,
                        }
                    )
                else:
                    state.setdefault("flags", {})["blocked"] = True
                    state.setdefault("errors", []).append(
                        {
                            "node": "load_skill_version",
                            "message": (
                                f"skill for {review_type} has 0 actionable rules "
                                "(all emits_finding=False or rules missing)"
                            ),
                            "error_type": "skill_rules_non_actionable",
                            "row_source": row_source,
                        }
                    )

    if get_settings().chart_qc_new_catalog:
        catalog = load_active_catalog(include_inactive=False)
        for review_type, dsl in list(skill_dsl_bundle.items()):
            meta = skill_meta_bundle.get(review_type) or {}
            if meta.get("capability_type") == "chart_qc":
                skill_dsl_bundle[review_type] = augment_skill_bundle(dsl, catalog)

    # Build domain profiles for cross-disease filtering
    from app.graph.domain_profile import build_domain_profile
    domain_profile_bundle: dict[str, dict] = {}
    for review_type, dsl in skill_dsl_bundle.items():
        dp = build_domain_profile(review_type, dsl.get("domain_profile"))
        domain_profile_bundle[review_type] = dp.to_dict()

    state["skill_versions_used"] = versions
    state["skill_version_bundle"] = version_bundle
    if primary_contract_metadata:
        state.update(primary_contract_metadata)
    state["skill_ids_used"] = skill_ids
    state["case_basic"] = case_basic
    state["skill_dsl_bundle"] = skill_dsl_bundle
    state["skill_meta_bundle"] = skill_meta_bundle
    state["skill_config_bundle"] = skill_config_bundle
    state["skill_authoring_bundle"] = skill_authoring_bundle
    state["document_sections_bundle"] = document_sections_bundle
    state["rule_citation_registry_bundle"] = rule_citation_registry_bundle
    state["domain_profile_bundle"] = domain_profile_bundle
    state["resolved_rule_assets"] = _merge_items_by_key(
        resolved_rule_assets,
        key_name="rule_id",
    )
    state["resolved_rule_assets_bundle"] = resolved_rule_assets_bundle
    state["reference_scope"] = {
        "collection_ids": _dedupe_items(reference_collection_ids),
        "doc_ids": _dedupe_items(reference_doc_ids),
        "source": "skill_binding",
    }
    state["reference_scope_bundle"] = reference_scope_bundle
    state["resolved_data_sources"] = _merge_items_by_key(
        resolved_data_sources,
        key_name="table_id",
    )
    state["resolved_data_sources_bundle"] = resolved_data_sources_bundle
    state.setdefault("derived_views", {})
    return state


def _dedupe_items(values: list[str]) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for item in values:
        value = str(item or "").strip()
        if not value or value in seen:
            continue
        seen.add(value)
        merged.append(value)
    return merged


def _merge_items_by_key(items: list[dict[str, Any]], *, key_name: str) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in items:
        key = str((item or {}).get(key_name) or "").strip()
        if not key or key in seen:
            continue
        seen.add(key)
        merged.append(item)
    return merged
