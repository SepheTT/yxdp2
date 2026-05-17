from __future__ import annotations

import copy
import re
from typing import Any

from app.skill_runtime.archetypes.linear_artifact import BUILDER_VERSION
from app.skill_runtime.blueprints._common import (
    BLOCK_NARRATIVE,
    BLOCK_RECOMMENDATION_LIST,
    BLOCK_STRUCTURED_FIELDS,
    BLOCK_TABLE,
)


DECISION_TREE_ARCHETYPE = "decision_tree"
DECISION_TREE_ARTIFACT_KIND = "clinical_decision_tree_report"
PPI_SUP_TEMPLATE_ID = "ppi_sup_decision_tree_v1"


def _ppi_sup_config() -> dict[str, Any]:
    return {
        "criteria": [
            {
                "id": "active_gi_bleeding",
                "label": "存在活动性消化道出血或疑似出血",
                "data_path": "patient_facts.clinical_flags.active_gi_bleeding",
                "availability": "requires_text_scan",
                "keywords": ["活动性消化道出血", "消化道出血", "呕血", "黑便"],
            },
            {
                "id": "mechanical_ventilation_present",
                "label": "机械通气或预计机械通气超过 48 小时",
                "data_path": "patient_facts.clinical_flags.mechanical_ventilation",
                "availability": "requires_text_scan",
                "resolution_note": "Phase 3a 仅识别文本中是否提及机械通气，具体时长需人工复核。",
                "keywords": ["机械通气", "呼吸机", "有创通气"],
            },
            {
                "id": "coagulopathy",
                "label": "凝血功能异常或血小板明显降低",
                "data_path": "patient_facts.clinical_flags.coagulopathy",
                "availability": "requires_text_scan",
                "keywords": ["凝血异常", "凝血功能异常", "INR", "血小板减少", "凝血酶原时间延长"],
            },
            {
                "id": "history_gi_bleeding",
                "label": "既往消化道出血或消化性溃疡出血史",
                "data_path": "patient_facts.history.gi_bleeding",
                "availability": "requires_text_scan",
                "keywords": ["消化道出血史", "胃溃疡出血", "十二指肠溃疡出血", "既往黑便"],
            },
            {
                "id": "sepsis_or_shock",
                "label": "脓毒症、感染性休克或严重感染",
                "data_path": "patient_facts.clinical_flags.sepsis_or_shock",
                "availability": "requires_text_scan",
                "keywords": ["脓毒症", "感染性休克", "休克", "严重感染"],
            },
            {
                "id": "icu_stay",
                "label": "ICU/重症监护场景",
                "data_path": "patient_facts.clinical_flags.icu_stay",
                "availability": "requires_text_scan",
                "keywords": ["ICU", "重症监护", "重症医学科"],
            },
            {
                "id": "high_dose_glucocorticoid",
                "label": "大剂量糖皮质激素或应激剂量激素",
                "data_path": "patient_facts.medications.glucocorticoid",
                "availability": "requires_text_scan",
                "keywords": ["大剂量激素", "糖皮质激素", "甲泼尼龙", "地塞米松", "氢化可的松"],
            },
        ],
        "evidence_groups": [
            {
                "id": "sup_major_risk_factors",
                "label": "SUP 主要危险因素",
                "criterion_ids": [
                    "mechanical_ventilation_present",
                    "coagulopathy",
                    "history_gi_bleeding",
                ],
                "aggregation": {"operator": "count_true", "threshold": 1},
            },
            {
                "id": "sup_minor_risk_factors",
                "label": "SUP 次要危险因素",
                "criterion_ids": [
                    "sepsis_or_shock",
                    "icu_stay",
                    "high_dose_glucocorticoid",
                ],
                "aggregation": {"operator": "count_true", "threshold": 2},
            },
        ],
        "actions": [
            {
                "id": "active_bleeding_action",
                "rank": "first_choice",
                "label": "按治疗性抑酸和出血病因处理",
                "text": "病历提示消化道出血相关信息，应由医生评估治疗性抑酸、止血和消化专科处理；本 skill 不替代急症处置。",
            },
            {
                "id": "ppi_recommended",
                "rank": "first_choice",
                "label": "建议考虑 PPI/SUP 预防",
                "text": "满足 SUP 高危条件，建议结合出血风险、感染风险和肝肾功能考虑 PPI 预防，并每日复评必要性。",
            },
            {
                "id": "daily_reassessment",
                "rank": "follow_up",
                "label": "每日复评停用条件",
                "text": "若机械通气、休克、凝血异常等高危因素解除，应及时复评停用，避免无指征长期使用。",
            },
            {
                "id": "no_routine_ppi",
                "rank": "alternative",
                "label": "暂不支持常规预防性 PPI",
                "text": "当前文本未识别到足够 SUP 高危因素；若医生掌握病历外高危信息，应人工补充后重新评估。",
            },
        ],
        "branches": [
            {
                "id": "active_bleeding",
                "label": "已出现消化道出血相关信息",
                "condition": {"var": "active_gi_bleeding.value"},
                "outcome": "需要治疗性评估",
                "risk_level": "high",
                "action_ids": ["active_bleeding_action", "daily_reassessment"],
            },
            {
                "id": "ppi_indicated",
                "label": "达到 SUP 高危预防条件",
                "condition": {
                    "or": [
                        {"gte": [{"var": "sup_major_risk_factors.count_true"}, 1]},
                        {"gte": [{"var": "sup_minor_risk_factors.count_true"}, 2]},
                    ]
                },
                "outcome": "建议考虑 PPI/SUP 预防",
                "risk_level": "medium",
                "action_ids": ["ppi_recommended", "daily_reassessment"],
            },
            {
                "id": "ppi_not_routine",
                "label": "未达到常规预防条件",
                "condition": {"literal": True},
                "outcome": "暂不支持常规预防性 PPI",
                "risk_level": "unknown",
                "action_ids": ["no_routine_ppi"],
            },
        ],
        "reassessment": {
            "interval": "daily",
            "instruction": "每日复评 SUP 适应证、出血风险、感染风险和停药条件。",
        },
    }


def decision_tree_template(template_id: str = PPI_SUP_TEMPLATE_ID) -> dict[str, Any]:
    if template_id != PPI_SUP_TEMPLATE_ID:
        raise ValueError(f"unsupported_decision_tree_template:{template_id}")
    return {
        "template_id": PPI_SUP_TEMPLATE_ID,
        "title": "PPI/SUP 决策树",
        "description": "根据病历文本识别 SUP 高危因素，生成 PPI 预防/复评建议的结构化决策报告。",
        "artifact_kind": DECISION_TREE_ARTIFACT_KIND,
        "archetype_config": _ppi_sup_config(),
    }


def build_decision_tree_authoring_bundle(
    *,
    template_id: str = PPI_SUP_TEMPLATE_ID,
    name: str | None = None,
    description: str | None = None,
) -> dict[str, Any]:
    template = decision_tree_template(template_id)
    config = copy.deepcopy(template["archetype_config"])
    title = str(name or template["title"])
    return {
        "builder_version": BUILDER_VERSION,
        "archetype": DECISION_TREE_ARCHETYPE,
        "archetype_version": 1,
        "artifact_kind": template["artifact_kind"],
        "title": title,
        "description": str(description or template["description"]),
        "input_contract": {
            "required_sources": ["case_pdf"],
            "optional_sources": ["input_assets"],
        },
        "archetype_config": config,
        "source_template": {
            "template_id": template_id,
            "template_version": 1,
        },
        "local_extensions": [],
        "renderer_hint": {"format": "markdown"},
        "minimum_structure_checks": ["json_valid", "required_sections_present", "criteria_references_valid"],
    }


def is_decision_tree_bundle(bundle: Any) -> bool:
    return (
        isinstance(bundle, dict)
        and str(bundle.get("builder_version") or "").strip() == BUILDER_VERSION
        and str(bundle.get("archetype") or "").strip() == DECISION_TREE_ARCHETYPE
    )


def _validate_decision_tree_config(config: Any) -> dict[str, Any]:
    if not isinstance(config, dict):
        raise ValueError("decision_tree_config_missing")
    criteria = config.get("criteria")
    groups = config.get("evidence_groups")
    branches = config.get("branches")
    actions = config.get("actions")
    if not isinstance(criteria, list) or not criteria:
        raise ValueError("decision_tree_criteria_missing")
    if not isinstance(groups, list):
        raise ValueError("decision_tree_evidence_groups_must_be_list")
    if not isinstance(branches, list) or not branches:
        raise ValueError("decision_tree_branches_missing")
    if not isinstance(actions, list) or not actions:
        raise ValueError("decision_tree_actions_missing")

    criterion_ids = {str(item.get("id") or "").strip() for item in criteria if isinstance(item, dict)}
    criterion_ids.discard("")
    if len(criterion_ids) != len(criteria):
        raise ValueError("decision_tree_criteria_ids_invalid")
    action_ids = {str(item.get("id") or "").strip() for item in actions if isinstance(item, dict)}
    action_ids.discard("")
    if len(action_ids) != len(actions):
        raise ValueError("decision_tree_action_ids_invalid")
    group_ids = {str(item.get("id") or "").strip() for item in groups if isinstance(item, dict)}
    group_ids.discard("")
    if criterion_ids & group_ids:
        raise ValueError(f"decision_tree_id_collision:{','.join(sorted(criterion_ids & group_ids))}")

    for group in groups:
        if not isinstance(group, dict):
            raise ValueError("decision_tree_evidence_group_invalid")
        missing = [cid for cid in group.get("criterion_ids") or [] if str(cid) not in criterion_ids]
        if missing:
            raise ValueError(f"decision_tree_group_unknown_criterion:{','.join(str(item) for item in missing)}")
    for branch in branches:
        if not isinstance(branch, dict):
            raise ValueError("decision_tree_branch_invalid")
        missing_actions = [aid for aid in branch.get("action_ids") or [] if str(aid) not in action_ids]
        if missing_actions:
            raise ValueError(f"decision_tree_branch_unknown_action:{','.join(str(item) for item in missing_actions)}")
        _validate_expression_refs(branch.get("condition"), criterion_ids=criterion_ids, group_ids=group_ids)
    return config


def _validate_expression_refs(expr: Any, *, criterion_ids: set[str], group_ids: set[str]) -> None:
    if not isinstance(expr, dict):
        raise ValueError("decision_tree_condition_invalid")
    if "literal" in expr:
        return
    if "var" in expr:
        ref = str(expr.get("var") or "")
        base = ref.split(".", 1)[0]
        if base not in criterion_ids and base not in group_ids:
            raise ValueError(f"decision_tree_condition_unknown_ref:{base}")
        return
    for key in ("and", "or"):
        if key in expr:
            items = expr.get(key)
            if not isinstance(items, list) or not items:
                raise ValueError("decision_tree_condition_invalid")
            for item in items:
                _validate_expression_refs(item, criterion_ids=criterion_ids, group_ids=group_ids)
            return
    if "not" in expr:
        _validate_expression_refs(expr.get("not"), criterion_ids=criterion_ids, group_ids=group_ids)
        return
    for key in ("gte", "lte", "gt", "lt", "eq"):
        if key in expr:
            values = expr.get(key)
            if not isinstance(values, list) or len(values) != 2:
                raise ValueError("decision_tree_condition_invalid")
            for value in values:
                if isinstance(value, dict):
                    _validate_expression_refs(value, criterion_ids=criterion_ids, group_ids=group_ids)
            return
    raise ValueError("decision_tree_condition_invalid")


def compile_decision_tree_blueprint(bundle: dict[str, Any]) -> dict[str, Any]:
    if not is_decision_tree_bundle(bundle):
        raise ValueError("decision_tree_bundle_required")
    config = _validate_decision_tree_config(bundle.get("archetype_config"))
    source_template = bundle.get("source_template") if isinstance(bundle.get("source_template"), dict) else {}
    artifact_kind = str(bundle.get("artifact_kind") or DECISION_TREE_ARTIFACT_KIND)
    title = str(bundle.get("title") or "决策树报告")
    return {
        "blueprint_id": str(source_template.get("template_id") or artifact_kind),
        "blueprint_version": int(bundle.get("archetype_version") or 1),
        "artifact_kind": artifact_kind,
        "title": title,
        "description": str(bundle.get("description") or ""),
        "sections": [
            {
                "section_id": "decision_summary",
                "title": "决策结论",
                "block_type": BLOCK_STRUCTURED_FIELDS,
                "fields": [
                    {"key": "outcome", "label": "结论"},
                    {"key": "risk_level", "label": "风险等级"},
                    {"key": "matched_branch", "label": "命中分支"},
                    {"key": "matched_groups", "label": "命中风险组"},
                ],
                "instructions": "展示决策树命中的分支、风险层级与主要依据。",
            },
            {
                "section_id": "criteria_results",
                "title": "条件识别明细",
                "block_type": BLOCK_TABLE,
                "columns": [
                    {"key": "criterion", "label": "条件"},
                    {"key": "result", "label": "结果"},
                    {"key": "availability", "label": "来源/可得性"},
                    {"key": "evidence", "label": "文本依据"},
                ],
                "instructions": "列出每个条件是否在病历文本或结构化事实中命中。",
            },
            {
                "section_id": "risk_groups",
                "title": "风险因素聚合",
                "block_type": BLOCK_TABLE,
                "columns": [
                    {"key": "group", "label": "风险组"},
                    {"key": "count_true", "label": "命中数"},
                    {"key": "threshold", "label": "阈值"},
                    {"key": "met", "label": "是否满足"},
                ],
                "instructions": "聚合主要/次要风险因素，形成分支判断输入。",
            },
            {
                "section_id": "recommended_actions",
                "title": "建议动作",
                "block_type": BLOCK_RECOMMENDATION_LIST,
                "instructions": "输出命中分支对应的建议动作与复评要求。",
            },
            {
                "section_id": "reassessment_plan",
                "title": "复评与人工确认",
                "block_type": BLOCK_NARRATIVE,
                "instructions": "说明该决策树的局限、复评周期和需要人工确认的内容。",
            },
        ],
        "generation_strategy": "decision_tree_deterministic",
        "builder_version": BUILDER_VERSION,
        "archetype": DECISION_TREE_ARCHETYPE,
        "archetype_version": int(bundle.get("archetype_version") or 1),
        "decision_tree_config": copy.deepcopy(config),
    }


def _compact(value: str) -> str:
    return re.sub(r"\s+", "", value or "")


def _sentences_with_any(text: str, keywords: list[str]) -> list[str]:
    sentences = [item.strip() for item in re.split(r"[。；;\n]+", text or "") if item.strip()]
    matches: list[str] = []
    for sentence in sentences:
        compact = _compact(sentence)
        if any(keyword and _keyword_affirmed(compact, keyword) for keyword in keywords):
            matches.append(sentence)
    return matches[:2]


def _keyword_affirmed(compact_sentence: str, keyword: str) -> bool:
    if not keyword or keyword not in compact_sentence:
        return False
    start = 0
    while True:
        index = compact_sentence.find(keyword, start)
        if index < 0:
            return False
        prefix = compact_sentence[max(0, index - 8):index]
        suffix = compact_sentence[index + len(keyword):index + len(keyword) + 4]
        if not _has_negation_prefix(prefix) and not _has_negation_suffix(suffix):
            return True
        start = index + len(keyword)


def _has_negation_prefix(prefix: str) -> bool:
    if "不能排除" in prefix or "不排除" in prefix:
        return False
    return any(
        token in prefix
        for token in ("无明显", "未发现", "未进行", "未见", "否认", "排除", "没有", "未", "无", "阴性")
    )


def _has_negation_suffix(suffix: str) -> bool:
    return any(token in suffix for token in ("阴性", "否认", "未见", "排除"))


def _get_path(data: Any, path: str) -> Any:
    current = data
    for part in [item for item in path.split(".") if item]:
        if isinstance(current, dict):
            current = current.get(part)
        else:
            return None
    return current


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value > 0
    if isinstance(value, str):
        normalized = value.strip().lower()
        if not normalized:
            return False
        if normalized in {"false", "no", "none", "0", "否", "无", "未见", "未提及"}:
            return False
        return True
    if isinstance(value, list):
        return any(_truthy(item) for item in value)
    if isinstance(value, dict):
        return any(_truthy(item) for item in value.values())
    return False


def _evaluate_criterion(criterion: dict[str, Any], *, patient_facts: dict[str, Any], parsed_text: str) -> dict[str, Any]:
    data_path = str(criterion.get("data_path") or "").strip()
    direct_value = _get_path({"patient_facts": patient_facts}, data_path) if data_path else None
    keywords = [str(item).strip() for item in criterion.get("keywords") or [] if str(item).strip()]
    evidence_sentences = _sentences_with_any(parsed_text, keywords)
    value = bool(evidence_sentences) or _truthy(direct_value)
    return {
        "id": str(criterion.get("id") or ""),
        "label": str(criterion.get("label") or criterion.get("id") or ""),
        "value": value,
        "availability": str(criterion.get("availability") or "unknown"),
        "evidence": "；".join(evidence_sentences) if evidence_sentences else "未在病历文本中明确命中",
    }


def _evaluate_expr(expr: Any, context: dict[str, dict[str, Any]]) -> Any:
    if not isinstance(expr, dict):
        return False
    if "literal" in expr:
        return expr.get("literal")
    if "var" in expr:
        ref = str(expr.get("var") or "")
        base, _, attr = ref.partition(".")
        item = context.get(base) or {}
        return item.get(attr or "value")
    if "and" in expr:
        return all(bool(_evaluate_expr(item, context)) for item in expr.get("and") or [])
    if "or" in expr:
        return any(bool(_evaluate_expr(item, context)) for item in expr.get("or") or [])
    if "not" in expr:
        return not bool(_evaluate_expr(expr.get("not"), context))
    for op in ("gte", "lte", "gt", "lt", "eq"):
        if op not in expr:
            continue
        left, right = expr.get(op) or [None, None]
        left_value = _evaluate_expr(left, context) if isinstance(left, dict) else left
        right_value = _evaluate_expr(right, context) if isinstance(right, dict) else right
        try:
            if op == "gte":
                return float(left_value or 0) >= float(right_value or 0)
            if op == "lte":
                return float(left_value or 0) <= float(right_value or 0)
            if op == "gt":
                return float(left_value or 0) > float(right_value or 0)
            if op == "lt":
                return float(left_value or 0) < float(right_value or 0)
            if op == "eq":
                return left_value == right_value
        except (TypeError, ValueError):
            return False
    return False


def generate_decision_tree_content(*, blueprint: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    config = _validate_decision_tree_config(blueprint.get("decision_tree_config"))
    parsed_text = str(state.get("parsed_text") or "")
    if not parsed_text:
        parsed_text = "\n".join(
            str(page.get("text") or page.get("content") or "")
            for page in state.get("parsed_pages") or []
            if isinstance(page, dict)
        )
    patient_facts = state.get("patient_facts") if isinstance(state.get("patient_facts"), dict) else {}
    no_parsed_text = not parsed_text.strip()

    criteria_results = [
        _evaluate_criterion(criterion, patient_facts=patient_facts, parsed_text=parsed_text)
        for criterion in config.get("criteria") or []
        if isinstance(criterion, dict)
    ]
    has_structured_signal = any(
        _truthy(_get_path({"patient_facts": patient_facts}, str(criterion.get("data_path") or "")))
        for criterion in config.get("criteria") or []
        if isinstance(criterion, dict)
    )
    context: dict[str, dict[str, Any]] = {item["id"]: item for item in criteria_results}

    group_rows: list[dict[str, Any]] = []
    for group in config.get("evidence_groups") or []:
        if not isinstance(group, dict):
            continue
        criterion_ids = [str(item) for item in group.get("criterion_ids") or []]
        count_true = sum(1 for cid in criterion_ids if bool((context.get(cid) or {}).get("value")))
        aggregation = group.get("aggregation") if isinstance(group.get("aggregation"), dict) else {}
        threshold = int(aggregation.get("threshold") or 1)
        group_id = str(group.get("id") or "")
        context[group_id] = {
            "count_true": count_true,
            "met": count_true >= threshold,
            "value": count_true >= threshold,
        }
        group_rows.append(
            {
                "group": str(group.get("label") or group_id),
                "count_true": str(count_true),
                "threshold": str(threshold),
                "met": "是" if count_true >= threshold else "否",
            }
        )

    no_evaluable_input = no_parsed_text and not has_structured_signal
    selected_branch = None
    if not no_evaluable_input:
        for branch in config.get("branches") or []:
            if isinstance(branch, dict) and bool(_evaluate_expr(branch.get("condition"), context)):
                selected_branch = branch
                break
    selected_branch = selected_branch or {
        "label": "输入信息不足",
        "outcome": "信息不足，无法判断 PPI/SUP 适应证",
        "risk_level": "unknown",
        "action_ids": [],
    }
    action_ids = [str(item) for item in selected_branch.get("action_ids") or []]
    actions_by_id = {
        str(action.get("id") or ""): action
        for action in config.get("actions") or []
        if isinstance(action, dict)
    }
    action_items = [
        f"{str((actions_by_id.get(action_id) or {}).get('label') or action_id)}：{str((actions_by_id.get(action_id) or {}).get('text') or '').strip()}"
        for action_id in action_ids
        if action_id in actions_by_id
    ] or [
        "未获得可判读病历文本或结构化事实，不能据此判断是否需要 PPI/SUP；请补充病历文本后重新运行。"
        if no_evaluable_input
        else "未命中明确动作，请医生/药师结合原始病历人工判断。"
    ]
    matched_groups = [
        row["group"]
        for row in group_rows
        if row.get("met") == "是"
    ]
    reassessment = config.get("reassessment") if isinstance(config.get("reassessment"), dict) else {}
    warnings = [
        {"code": "decision_tree_keyword_scan_demo", "section_id": ""},
    ]
    degraded_reason = "decision_tree_keyword_scan_demo"
    if no_evaluable_input:
        warnings.insert(0, {"code": "decision_tree_no_parsed_text", "section_id": ""})
        degraded_reason = "decision_tree_no_parsed_text"

    return {
        "_warnings": warnings,
        "_degraded_reason": degraded_reason,
        "sections": [
            {
                "section_id": "decision_summary",
                "block_type": BLOCK_STRUCTURED_FIELDS,
                "title": "决策结论",
                "data": {
                    "outcome": str(selected_branch.get("outcome") or "未命中明确分支"),
                    "risk_level": str(selected_branch.get("risk_level") or "unknown"),
                    "matched_branch": str(selected_branch.get("label") or "未命中明确分支"),
                    "matched_groups": "、".join(matched_groups) if matched_groups else "未达到聚合阈值",
                },
            },
            {
                "section_id": "criteria_results",
                "block_type": BLOCK_TABLE,
                "title": "条件识别明细",
                "data": {
                    "rows": [
                        {
                            "criterion": item["label"],
                            "result": "命中" if item["value"] else "未命中",
                            "availability": item["availability"],
                            "evidence": item["evidence"],
                        }
                        for item in criteria_results
                    ]
                },
            },
            {
                "section_id": "risk_groups",
                "block_type": BLOCK_TABLE,
                "title": "风险因素聚合",
                "data": {"rows": group_rows},
            },
            {
                "section_id": "recommended_actions",
                "block_type": BLOCK_RECOMMENDATION_LIST,
                "title": "建议动作",
                "data": {"items": action_items},
            },
            {
                "section_id": "reassessment_plan",
                "block_type": BLOCK_NARRATIVE,
                "title": "复评与人工确认",
                "data": {
                    "text": str(
                        reassessment.get("instruction")
                        or "请医生/药师复核决策条件、文本依据和建议动作后再用于真实业务。"
                    )
                },
            },
        ]
    }
