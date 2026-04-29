from __future__ import annotations

from typing import Any, Dict, List, Optional

from .models import DegradedMarker, PreviewDict

_FACT_PATH_TO_NAME = {
    "patient_facts.medications": "用药清单",
    "patient_facts.medication_timeline": "用药时间线",
    "patient_facts.medication_changes": "用药变更记录",
    "patient_facts.diagnoses": "诊断列表",
    "patient_facts.procedures": "手术/操作记录",
    "patient_facts.adverse_events": "不良事件",
    "patient_facts.lab_results": "检验结果",
    "patient_facts.followup_plan": "随访计划",
    "patient_facts.discharge_medications": "出院带药",
    "clinical_facts.clinical_typing.stroke_type": "卒中分型",
    "clinical_facts.clinical_typing.af_present": "房颤状态",
    "clinical_facts.clinical_typing.gi_bleeding_event": "消化道出血事件",
}
_WARNING_MARKERS = {
    "numeric_threshold_downgraded": (
        "red",
        "本规则含数值阈值，当前已退化为字符串匹配，临床使用前需重点复核。",
    ),
    "iterate_required": (
        "red",
        "本规则需要逐项遍历能力，当前 v1 无法稳定表达，需人工改写后再发布。",
    ),
    "multi_output_collapsed": (
        "yellow",
        "本规则的多段输出被折叠为单段摘要，建议发布前再检查表达完整性。",
    ),
}


def _render_precondition(item: dict[str, Any], unit_name: str) -> str:
    fact_name = _FACT_PATH_TO_NAME.get(str(item.get("path") or "").strip(), "相关结构化事实")
    op = str(item.get("operator") or item.get("op") or "").strip()
    value = item.get("value")
    if op == "truthy":
        return f"当病例出现“{fact_name}”相关信号时，触发“{unit_name}”这条判断主线。"
    if op == "equals":
        return f"当“{fact_name}”等于“{value}”时，触发“{unit_name}”这条判断主线。"
    if op == "not_equals":
        return f"当“{fact_name}”不等于“{value}”时，触发“{unit_name}”这条判断主线。"
    if op == "contains":
        return f"当“{fact_name}”包含“{value}”时，触发“{unit_name}”这条判断主线。"
    return f"满足前置触发条件时，进入“{unit_name}”这条判断主线。"


def _render_evidence_requirement(units: List[Dict[str, Any]]) -> str:
    for unit in units:
        completion_policy = unit.get("completion_policy") or {}
        if completion_policy.get("missing_evidence_action") == "downgrade_to_insufficient":
            return "每个判断都需要证据支持；证据不足时，结论会降级为 insufficient。"
    return "每个判断都需要结合病历证据给出结论。"


def _build_degraded_markers(warnings: List[Any]) -> List[DegradedMarker]:
    markers: List[DegradedMarker] = []
    for item in warnings:
        if isinstance(item, dict):
            code = str(item.get("code") or "").strip()
            line_name = str(item.get("affected_line_name") or "").strip() or None
        else:
            code = str(item or "").strip()
            line_name = None
        if code not in _WARNING_MARKERS:
            continue
        severity, message = _WARNING_MARKERS[code]
        markers.append(
            DegradedMarker(
                code=code,
                severity=severity,
                message=message,
                affected_line_name=line_name,
            )
        )
    return markers


def render(reasoning_schema: Dict[str, Any], *, warnings: Optional[List[Any]] = None) -> PreviewDict:
    units = list(reasoning_schema.get("reasoning_units") or [])
    trigger_conditions: List[str] = []
    judgment_points: List[str] = []
    required_sections: List[str] = []

    for unit in units:
        unit_name = str(unit.get("unit_name") or "该临床主线").strip()
        preconditions = unit.get("preconditions") or []
        for item in preconditions:
            if not isinstance(item, dict):
                continue
            text = _render_precondition(item, unit_name)
            if text not in trigger_conditions:
                trigger_conditions.append(text)

        checkpoints = unit.get("checkpoints") or []
        for checkpoint in checkpoints:
            check_text = str((checkpoint or {}).get("check") or "").strip()
            if check_text and check_text not in judgment_points:
                judgment_points.append(check_text)

        selectors = unit.get("section_selectors") or []
        for selector in selectors:
            if not isinstance(selector, dict):
                continue
            display_name = str(selector.get("display_name") or "").strip()
            if display_name and display_name not in required_sections:
                required_sections.append(display_name)

    if not trigger_conditions:
        trigger_conditions.append("默认在满足该方法适用范围的病例上触发。")

    output_format = (
        f"围绕 {len(units) or 1} 条临床判断主线，输出逐项判断、问题说明和建议动作。"
    )
    evidence_requirement = _render_evidence_requirement(units)

    return PreviewDict(
        trigger_conditions=trigger_conditions,
        judgment_points=judgment_points,
        required_sections=required_sections,
        output_format=output_format,
        evidence_requirement=evidence_requirement,
        degraded_markers=_build_degraded_markers(warnings or []),
    )


__all__ = ["render"]
