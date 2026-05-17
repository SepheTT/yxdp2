from __future__ import annotations

import copy
from typing import Any

from app.skill_runtime.archetypes.linear_artifact import BUILDER_VERSION
from app.skill_runtime.blueprints._common import (
    BLOCK_NARRATIVE,
    BLOCK_RECOMMENDATION_LIST,
    BLOCK_STRUCTURED_FIELDS,
    BLOCK_TABLE,
)


WEIGHTED_SCORING_ARCHETYPE = "weighted_scoring"
WEIGHTED_SCORING_ARTIFACT_KIND = "drug_procurement_evaluation_report"
CENTRALIZED_PROCUREMENT_TEMPLATE_ID = "centralized_procurement_weighted_scoring_v1"


def _centralized_procurement_config() -> dict[str, Any]:
    return {
        "value_sources": [
            {
                "source_id": "consistency_evaluation_passed",
                "label": "是否通过一致性评价",
                "data_path": "drug_profile.consistency_evaluation_passed",
                "availability": "direct",
            },
            {
                "source_id": "guideline_recommendation_level",
                "label": "指南/共识推荐强度",
                "data_path": "guideline.recommendation_level",
                "availability": "requires_text_scan",
            },
            {
                "source_id": "serious_adverse_reaction_signal",
                "label": "严重不良反应风险信号",
                "data_path": "drug_profile.safety.serious_adverse_reaction_signal",
                "availability": "requires_text_scan",
            },
            {
                "source_id": "special_population_risk_level",
                "label": "特殊人群风险说明充分性",
                "data_path": "drug_profile.special_population.risk_level",
                "availability": "requires_text_scan",
            },
            {
                "source_id": "supply_stability_level",
                "label": "供应稳定性等级",
                "data_path": "procurement.supply_stability_level",
                "availability": "direct",
            },
            {
                "source_id": "price_decrease_percent",
                "label": "集采降价幅度",
                "data_path": "price.decrease_percent",
                "availability": "direct",
            },
        ],
        "indicators": [
            {
                "id": "clinical_value",
                "label": "临床价值",
                "children": [
                    {
                        "id": "consistency_evaluation",
                        "label": "通过一致性评价",
                        "weight": 20,
                        "scoring_rule": {
                            "type": "conditional_points",
                            "rules": [
                                {"when": {"field": "consistency_evaluation_passed", "equals": True}, "points": 7},
                                {"when": {"field": "consistency_evaluation_passed", "equals": False}, "points": 1},
                            ],
                            "default_points": 0,
                        },
                    },
                    {
                        "id": "guideline_recommendation",
                        "label": "指南/共识推荐强度",
                        "weight": 20,
                        "scoring_rule": {
                            "type": "rubric",
                            "field": "guideline_recommendation_level",
                            "levels": [
                                {"label": "强推荐或一线选择", "points": 10},
                                {"label": "可选或二线选择", "points": 6},
                                {"label": "不推荐或证据不足", "points": 0},
                            ],
                        },
                    },
                ],
            },
            {
                "id": "safety",
                "label": "安全性",
                "children": [
                    {
                        "id": "serious_adverse_reaction_signal",
                        "label": "严重不良反应信号",
                        "weight": 15,
                        "scoring_rule": {
                            "type": "rubric",
                            "field": "serious_adverse_reaction_signal",
                            "levels": [
                                {"label": "未见明确严重风险信号", "points": 10},
                                {"label": "存在需重点监测风险", "points": 5},
                                {"label": "存在明显禁用或高危风险", "points": 0},
                            ],
                        },
                    },
                    {
                        "id": "special_population_risk",
                        "label": "特殊人群适用性",
                        "weight": 10,
                        "scoring_rule": {
                            "type": "rubric",
                            "field": "special_population_risk_level",
                            "levels": [
                                {"label": "老年/肝肾功能异常/妊娠等人群说明充分", "points": 10},
                                {"label": "说明部分充分", "points": 5},
                                {"label": "说明缺失或风险不可接受", "points": 0},
                            ],
                        },
                    },
                ],
            },
            {
                "id": "supply_and_cost",
                "label": "供应与经济性",
                "children": [
                    {
                        "id": "supply_stability",
                        "label": "供应稳定性",
                        "weight": 15,
                        "scoring_rule": {
                            "type": "rubric",
                            "field": "supply_stability_level",
                            "levels": [
                                {"label": "近 12 月供应稳定", "points": 10},
                                {"label": "偶发短缺但有替代", "points": 5},
                                {"label": "频繁短缺", "points": 0},
                            ],
                        },
                    },
                    {
                        "id": "cost_effectiveness",
                        "label": "成本效益",
                        "weight": 20,
                        "scoring_rule": {
                            "type": "conditional_points",
                            "rules": [
                                {"when": {"field": "price_decrease_percent", "gte": 30}, "points": 10},
                                {"when": {"field": "price_decrease_percent", "gte": 10}, "points": 6},
                                {"when": {"field": "price_decrease_percent", "lt": 10}, "points": 2},
                            ],
                            "default_points": 0,
                        },
                    },
                ],
            },
        ],
        "normalization": {
            "max_score": 100,
            "grade_rules": [
                {"gte": 85, "grade": "优先纳入"},
                {"gte": 70, "grade": "可纳入但需监测"},
                {"lt": 70, "grade": "暂不推荐"},
            ],
        },
    }


def weighted_scoring_template(template_id: str = CENTRALIZED_PROCUREMENT_TEMPLATE_ID) -> dict[str, Any]:
    if template_id != CENTRALIZED_PROCUREMENT_TEMPLATE_ID:
        raise ValueError(f"unsupported_weighted_scoring_template:{template_id}")
    return {
        "template_id": CENTRALIZED_PROCUREMENT_TEMPLATE_ID,
        "title": "集采药品综合评价评分",
        "description": "根据一致性评价、指南推荐、供应保障和经济性指标形成结构化评分报告。",
        "artifact_kind": WEIGHTED_SCORING_ARTIFACT_KIND,
        "archetype_config": _centralized_procurement_config(),
    }


def build_weighted_scoring_authoring_bundle(
    *,
    template_id: str = CENTRALIZED_PROCUREMENT_TEMPLATE_ID,
    name: str | None = None,
    description: str | None = None,
) -> dict[str, Any]:
    template = weighted_scoring_template(template_id)
    title = str(name or template["title"])
    return {
        "builder_version": BUILDER_VERSION,
        "archetype": WEIGHTED_SCORING_ARCHETYPE,
        "archetype_version": 1,
        "artifact_kind": template["artifact_kind"],
        "title": title,
        "description": str(description or template["description"]),
        "input_contract": {
            "required_sources": ["drug_profile_asset", "hospital_procurement_rule_asset"],
            "optional_sources": ["guideline_asset", "price_asset"],
        },
        "archetype_config": copy.deepcopy(template["archetype_config"]),
        "source_template": {
            "template_id": template_id,
            "template_version": 1,
        },
        "local_extensions": [],
        "renderer_hint": {"format": "markdown"},
        "minimum_structure_checks": ["json_valid", "required_sections_present", "scoring_rules_present"],
    }


def is_weighted_scoring_bundle(bundle: Any) -> bool:
    return (
        isinstance(bundle, dict)
        and str(bundle.get("builder_version") or "").strip() == BUILDER_VERSION
        and str(bundle.get("archetype") or "").strip() == WEIGHTED_SCORING_ARCHETYPE
    )


def _validate_weighted_scoring_config(config: Any) -> dict[str, Any]:
    if not isinstance(config, dict):
        raise ValueError("weighted_scoring_config_missing")
    value_sources = config.get("value_sources")
    indicators = config.get("indicators")
    normalization = config.get("normalization")
    if not isinstance(value_sources, list) or not value_sources:
        raise ValueError("weighted_scoring_value_sources_missing")
    if not isinstance(indicators, list) or not indicators:
        raise ValueError("weighted_scoring_indicators_missing")
    if not isinstance(normalization, dict):
        raise ValueError("weighted_scoring_normalization_missing")

    source_ids = {str(item.get("source_id") or "").strip() for item in value_sources if isinstance(item, dict)}
    source_ids.discard("")
    if len(source_ids) != len(value_sources):
        raise ValueError("weighted_scoring_value_source_ids_invalid")

    max_score = normalization.get("max_score")
    if not _is_number(max_score) or float(max_score) <= 0 or not isinstance(normalization.get("grade_rules"), list):
        raise ValueError("weighted_scoring_normalization_invalid")

    indicator_ids: set[str] = set()
    for indicator in _iter_indicators(indicators):
        indicator_id = str(indicator.get("id") or "").strip()
        if not indicator_id or indicator_id in indicator_ids:
            raise ValueError("weighted_scoring_indicator_ids_invalid")
        indicator_ids.add(indicator_id)

    leaf_ids: set[str] = set()
    total_weight = 0.0
    for leaf in _leaf_indicators(indicators):
        indicator_id = str(leaf.get("id") or "").strip()
        if not indicator_id or indicator_id in leaf_ids:
            raise ValueError("weighted_scoring_indicator_ids_invalid")
        leaf_ids.add(indicator_id)
        weight = leaf.get("weight")
        if not _is_number(weight) or float(weight) <= 0:
            raise ValueError(f"weighted_scoring_indicator_weight_invalid:{indicator_id}")
        total_weight += float(weight)
        rule = leaf.get("scoring_rule")
        if not isinstance(rule, dict):
            raise ValueError(f"weighted_scoring_rule_missing:{indicator_id}")
        _validate_scoring_rule(rule, source_ids=source_ids, indicator_id=indicator_id)
    if not leaf_ids:
        raise ValueError("weighted_scoring_leaf_indicators_missing")
    if abs(total_weight - float(max_score)) > 0.001:
        raise ValueError("weighted_scoring_indicator_weights_sum_invalid")
    return config


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _validate_points(value: Any, *, code: str) -> None:
    if not _is_number(value) or float(value) < 0 or float(value) > 10:
        raise ValueError(code)


def _validate_scoring_rule(rule: dict[str, Any], *, source_ids: set[str], indicator_id: str) -> None:
    rule_type = str(rule.get("type") or "").strip()
    if rule_type == "rubric":
        field = str(rule.get("field") or "").strip()
        levels = rule.get("levels")
        if field not in source_ids or not isinstance(levels, list) or not levels:
            raise ValueError(f"weighted_scoring_rubric_invalid:{indicator_id}")
        level_labels: set[str] = set()
        for level in levels:
            if not isinstance(level, dict):
                raise ValueError(f"weighted_scoring_rubric_invalid:{indicator_id}")
            label = str(level.get("label") or "").strip()
            if not label or label in level_labels:
                raise ValueError(f"weighted_scoring_rubric_invalid:{indicator_id}")
            level_labels.add(label)
            _validate_points(
                level.get("points"),
                code=f"weighted_scoring_points_invalid:{indicator_id}",
            )
        return
    if rule_type == "conditional_points":
        rules = rule.get("rules")
        if not isinstance(rules, list) or not rules:
            raise ValueError(f"weighted_scoring_conditional_points_invalid:{indicator_id}")
        if "default_points" in rule:
            _validate_points(
                rule.get("default_points"),
                code=f"weighted_scoring_points_invalid:{indicator_id}",
            )
        for item in rules:
            when = item.get("when") if isinstance(item, dict) else None
            field = str((when or {}).get("field") or "").strip() if isinstance(when, dict) else ""
            if field not in source_ids:
                raise ValueError(f"weighted_scoring_condition_unknown_field:{indicator_id}:{field}")
            if not any(key in when for key in ("equals", "gte", "lt")):
                raise ValueError(f"weighted_scoring_condition_operator_missing:{indicator_id}:{field}")
            if "gte" in when and not _is_number(when.get("gte")):
                raise ValueError(f"weighted_scoring_condition_operator_invalid:{indicator_id}:{field}")
            if "lt" in when and not _is_number(when.get("lt")):
                raise ValueError(f"weighted_scoring_condition_operator_invalid:{indicator_id}:{field}")
            _validate_points(
                item.get("points") if isinstance(item, dict) else None,
                code=f"weighted_scoring_points_invalid:{indicator_id}",
            )
        return
    raise ValueError(f"weighted_scoring_rule_type_unsupported:{indicator_id}:{rule_type}")


def _iter_indicators(indicators: list[Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for indicator in indicators:
        if not isinstance(indicator, dict):
            continue
        items.append(indicator)
        children = indicator.get("children")
        if isinstance(children, list) and children:
            items.extend(_iter_indicators(children))
    return items


def _leaf_indicators(indicators: list[Any]) -> list[dict[str, Any]]:
    leaves: list[dict[str, Any]] = []
    for indicator in indicators:
        if not isinstance(indicator, dict):
            continue
        children = indicator.get("children")
        if isinstance(children, list) and children:
            leaves.extend(_leaf_indicators(children))
        else:
            leaves.append(indicator)
    return leaves


def compile_weighted_scoring_blueprint(bundle: dict[str, Any]) -> dict[str, Any]:
    if not is_weighted_scoring_bundle(bundle):
        raise ValueError("weighted_scoring_bundle_required")
    config = _validate_weighted_scoring_config(bundle.get("archetype_config"))
    source_template = bundle.get("source_template") if isinstance(bundle.get("source_template"), dict) else {}
    artifact_kind = str(bundle.get("artifact_kind") or WEIGHTED_SCORING_ARTIFACT_KIND)
    title = str(bundle.get("title") or "加权评分报告")
    return {
        "blueprint_id": str(source_template.get("template_id") or artifact_kind),
        "blueprint_version": int(bundle.get("archetype_version") or 1),
        "artifact_kind": artifact_kind,
        "title": title,
        "description": str(bundle.get("description") or ""),
        "sections": [
            {
                "section_id": "scoring_summary",
                "title": "评分结论",
                "block_type": BLOCK_STRUCTURED_FIELDS,
                "fields": [
                    {"key": "total_score", "label": "总分"},
                    {"key": "grade", "label": "等级"},
                    {"key": "max_score", "label": "满分"},
                    {"key": "completeness", "label": "数据完整性"},
                ],
                "instructions": "展示加权评分总分、等级和关键数据完整性。",
            },
            {
                "section_id": "indicator_scores",
                "title": "指标评分明细",
                "block_type": BLOCK_TABLE,
                "columns": [
                    {"key": "indicator", "label": "指标"},
                    {"key": "weight", "label": "权重"},
                    {"key": "points", "label": "规则得分"},
                    {"key": "weighted_score", "label": "折算得分"},
                    {"key": "basis", "label": "依据"},
                ],
            },
            {
                "section_id": "value_sources",
                "title": "数据来源",
                "block_type": BLOCK_TABLE,
                "columns": [
                    {"key": "source", "label": "字段"},
                    {"key": "value", "label": "取值"},
                    {"key": "availability", "label": "可得性"},
                    {"key": "basis", "label": "说明"},
                ],
            },
            {
                "section_id": "recommended_actions",
                "title": "建议动作",
                "block_type": BLOCK_RECOMMENDATION_LIST,
                "instructions": "输出药事会或采购管理建议。",
            },
            {
                "section_id": "scoring_notes",
                "title": "评分说明与人工复核",
                "block_type": BLOCK_NARRATIVE,
            },
        ],
        "generation_strategy": "weighted_scoring_deterministic",
        "builder_version": BUILDER_VERSION,
        "archetype": WEIGHTED_SCORING_ARCHETYPE,
        "archetype_version": int(bundle.get("archetype_version") or 1),
        "weighted_scoring_config": copy.deepcopy(config),
        "local_extensions": copy.deepcopy(bundle.get("local_extensions") or [])
        if isinstance(bundle.get("local_extensions"), list)
        else [],
    }


def _get_path(data: Any, path: str) -> Any:
    current = data
    for part in [item for item in path.split(".") if item]:
        if isinstance(current, dict):
            current = current.get(part)
        else:
            return None
    return current


def _fact_value(facts: dict[str, Any], path: str) -> Any:
    direct = _get_path(facts, path)
    if direct is not None:
        return direct
    return _get_path({"patient_facts": facts}, path)


def _text_value(source_id: str, parsed_text: str) -> str:
    compact = (parsed_text or "").replace(" ", "")
    if source_id == "guideline_recommendation_level":
        if "强推荐" in compact or "一线" in compact:
            return "强推荐或一线选择"
        if "二线" in compact or "可选" in compact:
            return "可选或二线选择"
        if "不推荐" in compact or "证据不足" in compact:
            return "不推荐或证据不足"
    if source_id == "serious_adverse_reaction_signal":
        if "未见明确严重" in compact or "未见严重" in compact:
            return "未见明确严重风险信号"
        if "重点监测" in compact:
            return "存在需重点监测风险"
        if "禁用" in compact or "高危风险" in compact:
            return "存在明显禁用或高危风险"
    if source_id == "special_population_risk_level":
        if "说明充分" in compact:
            return "老年/肝肾功能异常/妊娠等人群说明充分"
        if "部分充分" in compact:
            return "说明部分充分"
        if "说明缺失" in compact or "风险不可接受" in compact:
            return "说明缺失或风险不可接受"
    return ""


def _source_values(
    config: dict[str, Any], *, facts: dict[str, Any], parsed_text: str
) -> tuple[dict[str, Any], list[dict[str, Any]], bool]:
    values: dict[str, Any] = {}
    rows: list[dict[str, Any]] = []
    used_text_scan = False
    for source in config.get("value_sources") or []:
        if not isinstance(source, dict):
            continue
        source_id = str(source.get("source_id") or "")
        value = _fact_value(facts, str(source.get("data_path") or ""))
        basis = "结构化输入"
        if value is None:
            text_value = _text_value(source_id, parsed_text)
            value = text_value if text_value else None
            basis = "文本关键词扫描" if text_value else "未提供"
            used_text_scan = used_text_scan or bool(text_value)
        values[source_id] = value
        rows.append(
            {
                "source": str(source.get("label") or source_id),
                "value": _display_value(value),
                "availability": str(source.get("availability") or "unknown"),
                "basis": basis,
            }
        )
    return values, rows, used_text_scan


def _display_value(value: Any) -> str:
    if value is None:
        return "缺失"
    if isinstance(value, bool):
        return "是" if value else "否"
    return str(value)


def _numeric(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _condition_matches(when: dict[str, Any], values: dict[str, Any]) -> bool:
    field = str(when.get("field") or "")
    value = values.get(field)
    if "equals" in when:
        return value == when.get("equals")
    numeric_value = _numeric(value)
    if numeric_value is None:
        return False
    if "gte" in when:
        return numeric_value >= float(when.get("gte") or 0)
    if "lt" in when:
        return numeric_value < float(when.get("lt") or 0)
    return False


def _score_rule(rule: dict[str, Any], values: dict[str, Any]) -> tuple[float, str]:
    rule_type = str(rule.get("type") or "")
    if rule_type == "rubric":
        field = str(rule.get("field") or "")
        value = str(values.get(field) or "")
        for level in rule.get("levels") or []:
            if isinstance(level, dict) and value == str(level.get("label") or ""):
                return float(level.get("points") or 0), value
        return 0.0, value or "未匹配 rubric"
    if rule_type == "conditional_points":
        for item in rule.get("rules") or []:
            if not isinstance(item, dict):
                continue
            when = item.get("when") if isinstance(item.get("when"), dict) else {}
            if _condition_matches(when, values):
                return float(item.get("points") or 0), str(when)
        return float(rule.get("default_points") or 0), "默认得分"
    return 0.0, "不支持的评分规则"


def _grade(total_score: float, normalization: dict[str, Any]) -> str:
    for rule in normalization.get("grade_rules") or []:
        if not isinstance(rule, dict):
            continue
        if "gte" in rule and total_score >= float(rule.get("gte") or 0):
            return str(rule.get("grade") or "")
        if "lt" in rule and total_score < float(rule.get("lt") or 0):
            return str(rule.get("grade") or "")
    return "未分级"


def generate_weighted_scoring_content(*, blueprint: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    config = _validate_weighted_scoring_config(blueprint.get("weighted_scoring_config"))
    facts = state.get("patient_facts") if isinstance(state.get("patient_facts"), dict) else {}
    parsed_text = str(state.get("parsed_text") or "")
    values, source_rows, used_text_scan = _source_values(config, facts=facts, parsed_text=parsed_text)
    missing_count = sum(1 for value in values.values() if value is None)
    leaf_rows: list[dict[str, Any]] = []
    total_score = 0.0
    for indicator in _leaf_indicators(config.get("indicators") or []):
        rule = indicator.get("scoring_rule") if isinstance(indicator.get("scoring_rule"), dict) else {}
        points, basis = _score_rule(rule, values)
        weight = float(indicator.get("weight") or 0)
        weighted_score = points / 10 * weight
        total_score += weighted_score
        leaf_rows.append(
            {
                "indicator_id": str(indicator.get("id") or ""),
                "indicator": str(indicator.get("label") or indicator.get("id") or ""),
                "weight": f"{weight:g}",
                "points": f"{points:g}/10",
                "weighted_score": f"{weighted_score:.1f}",
                "basis": basis,
            }
        )

    max_score = float(config.get("normalization", {}).get("max_score") or 100)
    total_score = max(0.0, min(max_score, total_score))
    grade = _grade(total_score, config.get("normalization") or {})
    completeness = f"{len(values) - missing_count}/{len(values)} 字段可用"
    actions = [
        f"评分等级：{grade}，总分 {total_score:.1f}/{max_score:g}。",
        "请药事会结合真实采购价格、供应记录和指南原文复核后再形成最终目录决策。",
    ]
    warnings: list[dict[str, Any]] = []
    degraded_reason = ""
    ignored_extensions = [
        item
        for item in blueprint.get("local_extensions") or []
        if not (isinstance(item, dict) and item.get("id") == "weighted_scoring_light_edit")
    ]
    if ignored_extensions:
        warnings.append({"code": "weighted_scoring_local_extensions_ignored", "section_id": ""})
    if used_text_scan:
        warnings.append({"code": "weighted_scoring_text_scan_requires_review", "section_id": "value_sources"})
    if missing_count == len(values):
        degraded_reason = "weighted_scoring_no_input_values"
        actions = ["未提供可评分字段，无法形成可靠综合评价；请补充药品资料、价格或院内采购记录后重新运行。"]
        total_score_text = "未评估"
        grade_text = "数据不足"
    elif missing_count > 0:
        warnings.append({"code": "weighted_scoring_partial_input_values", "section_id": "value_sources"})
        total_score_text = f"{total_score:.1f}"
        grade_text = grade
    else:
        total_score_text = f"{total_score:.1f}"
        grade_text = grade

    return {
        "_warnings": warnings,
        "_degraded_reason": degraded_reason,
        "sections": [
            {
                "section_id": "scoring_summary",
                "block_type": BLOCK_STRUCTURED_FIELDS,
                "title": "评分结论",
                "data": {
                    "total_score": total_score_text,
                    "grade": grade_text,
                    "max_score": f"{max_score:g}",
                    "completeness": completeness,
                },
            },
            {
                "section_id": "indicator_scores",
                "block_type": BLOCK_TABLE,
                "title": "指标评分明细",
                "data": {"rows": leaf_rows},
            },
            {
                "section_id": "value_sources",
                "block_type": BLOCK_TABLE,
                "title": "数据来源",
                "data": {"rows": source_rows},
            },
            {
                "section_id": "recommended_actions",
                "block_type": BLOCK_RECOMMENDATION_LIST,
                "title": "建议动作",
                "data": {"items": actions},
            },
            {
                "section_id": "scoring_notes",
                "block_type": BLOCK_NARRATIVE,
                "title": "评分说明与人工复核",
                "data": {
                    "text": "Phase 4a 使用确定性加权评分演示，不自动替代药事会决策；所有文本扫描字段需人工复核来源。"
                },
            },
        ],
    }
