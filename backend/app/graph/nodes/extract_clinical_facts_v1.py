from __future__ import annotations

import re
from typing import Any

from app.graph.state import GraphState

EXCLUSION_TEXT_PATTERN = re.compile(r"(?:可排除|已排除|排除|除外|不考虑|未见|阴性)")


def _normalize_list(values: list[str]) -> list[str]:
    seen: set[str] = set()
    normalized: list[str] = []
    for item in values:
        value = " ".join(str(item or "").split())
        if not value:
            continue
        key = value.lower()
        if key in seen:
            continue
        seen.add(key)
        normalized.append(value)
    return normalized


def _normalize_missing_item(item: dict[str, str]) -> dict[str, str]:
    return {
        "code": " ".join(str(item.get("code") or "").split()),
        "label": " ".join(str(item.get("label") or "").split()),
        "why_it_matters": " ".join(str(item.get("why_it_matters") or "").split()),
        "severity": str(item.get("severity") or "medium").strip().lower() or "medium",
    }


def _stringify_course_event(item: Any) -> str:
    if isinstance(item, dict):
        return " ".join(
            part
            for part in [
                " ".join(str(item.get("time") or "").split()),
                " ".join(str(item.get("event") or "").split()),
            ]
            if part
        )
    return " ".join(str(item or "").split())


def _stringify_medication(item: Any) -> str:
    if isinstance(item, dict):
        return " ".join(
            part
            for part in [
                " ".join(str(item.get("name") or "").split()),
                " ".join(str(item.get("dose") or "").split()),
                " ".join(str(item.get("frequency") or "").split()),
                " ".join(str(item.get("route") or "").split()),
            ]
            if part
        )
    return " ".join(str(item or "").split())


def _stringify_observation(item: Any) -> str:
    if isinstance(item, dict):
        return " ".join(
            part
            for part in [
                " ".join(str(item.get("item") or "").split()),
                " ".join(str(item.get("value") or "").split()),
                " ".join(str(item.get("unit") or "").split()),
                " ".join(str(item.get("time") or "").split()),
            ]
            if part
        )
    return " ".join(str(item or "").split())


def _all_case_text(patient_facts: dict[str, Any]) -> list[str]:
    profile = patient_facts.get("document_profile") or {}
    combined = (
        [patient_facts.get("chief_complaint"), patient_facts.get("known_allergies"), patient_facts.get("allergies")]
        + list(patient_facts.get("diagnoses") or [])
        + list(patient_facts.get("comorbidities") or [])
        + list(patient_facts.get("procedures") or [])
        + [_stringify_medication(item) for item in (patient_facts.get("medications") or [])]
        + [_stringify_observation(item) for item in (patient_facts.get("lab_results") or [])]
        + [_stringify_observation(item) for item in (patient_facts.get("vitals") or [])]
        + [_stringify_course_event(item) for item in (patient_facts.get("course_events") or [])]
        + list(profile.get("medication_names") or [])
        + list(profile.get("medication_lines") or [])
        + list(profile.get("lab_lines") or [])
        + list(profile.get("vital_lines") or [])
        + list(profile.get("procedure_lines") or [])
        + list(profile.get("course_events") or [])
        + list(profile.get("focus_terms") or [])
    )
    return _normalize_list([str(item or "") for item in combined])


def _contains_any(text: str, keywords: list[str]) -> bool:
    lowered = text.lower()
    return any(keyword.lower() in lowered for keyword in keywords)


def _has_exclusion_marker(text: str) -> bool:
    return bool(EXCLUSION_TEXT_PATTERN.search(str(text or "")))


def _contains_any_positive(lines: list[str], keywords: list[str]) -> bool:
    lowered_keywords = [keyword.lower() for keyword in keywords]
    excluded_lines: list[str] = []

    for line in lines:
        lowered_line = str(line or "").lower()
        if not lowered_line:
            continue
        if _has_exclusion_marker(lowered_line) and any(keyword in lowered_line for keyword in lowered_keywords):
            excluded_lines.append(lowered_line)

    for line in lines:
        lowered_line = str(line or "").lower()
        if not lowered_line:
            continue
        if not any(keyword in lowered_line for keyword in lowered_keywords):
            continue
        if _has_exclusion_marker(lowered_line):
            continue
        if any(lowered_line and lowered_line in excluded_line for excluded_line in excluded_lines):
            continue
        return True
    return False


def _medication_names(patient_facts: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for item in (patient_facts.get("medications") or []):
        if isinstance(item, dict):
            value = str(item.get("name") or "").strip()
        else:
            value = str(item or "").strip()
        if value:
            names.append(value)
    profile = patient_facts.get("document_profile") or {}
    names.extend(str(item or "") for item in (profile.get("medication_names") or []))
    return _normalize_list(names)


def _lab_text(patient_facts: dict[str, Any]) -> str:
    profile = patient_facts.get("document_profile") or {}
    parts = [_stringify_observation(item) for item in (patient_facts.get("lab_results") or [])]
    parts.extend(str(item or "") for item in (profile.get("lab_lines") or []))
    return " ".join(parts).lower()


def _build_clinical_typing(patient_facts: dict[str, Any]) -> dict[str, Any]:
    flags = patient_facts.get("clinical_flags") or {}
    full_text_lines = _all_case_text(patient_facts)
    full_text = " ".join(full_text_lines)
    medication_text = " ".join(_medication_names(patient_facts))

    primary_problem_tags: list[str] = []
    acute_flags: list[str] = []
    therapy_context: list[str] = []

    stroke_type = "unclear"
    if _contains_any_positive(full_text_lines, ["脑出血", "出血性脑卒中", "脑实质出血", "脑内出血", "hemorrh"]):
        stroke_type = "hemorrhagic"
        primary_problem_tags.append("hemorrhagic_stroke")
    elif _contains_any_positive(full_text_lines, ["tia", "短暂性脑缺血", "短暂性脑缺血发作"]):
        stroke_type = "tia"
        primary_problem_tags.append("transient_ischemic_attack")
    elif _contains_any_positive(full_text_lines, ["脑梗", "缺血性脑卒中", "急性缺血性卒中", "急性脑梗死", "ischemic"]):
        stroke_type = "ischemic"
        primary_problem_tags.append("ischemic_stroke")

    af_present = "yes" if _contains_any(full_text, ["房颤", "atrial fibrillation", "心房颤动", "af"]) else "unknown"
    if af_present == "yes":
        primary_problem_tags.append("atrial_fibrillation")

    if _contains_any(full_text, ["高血压"]):
        primary_problem_tags.append("hypertension")
    if _contains_any(full_text, ["糖尿病"]):
        primary_problem_tags.append("diabetes")
    if _contains_any(full_text, ["冠心病", "冠状动脉粥样硬化", "冠脉"]):
        primary_problem_tags.append("coronary_artery_disease")
    if _contains_any(full_text, ["慢性肾病", "肾功能不全", "肾病", "肾损伤"]):
        primary_problem_tags.append("renal_impairment")

    gi_bleeding_event = "yes" if bool(flags.get("has_gi_bleed_signal")) else "unknown"
    infection_event = "yes" if bool(flags.get("has_pneumonia_or_infection_signal")) else "unknown"
    worsening_event = "yes" if bool(flags.get("has_worsening_neuro_signal")) else "unknown"

    if gi_bleeding_event == "yes":
        acute_flags.append("possible_gi_bleeding")
    if infection_event == "yes":
        acute_flags.append("possible_infection")
    if worsening_event == "yes":
        acute_flags.append("possible_neurologic_worsening")
    if bool(flags.get("has_low_potassium_signal")):
        acute_flags.append("possible_hypokalemia")
    if bool(flags.get("has_low_phosphorus_signal")):
        acute_flags.append("possible_hypophosphatemia")
    if bool(flags.get("has_low_ldl_signal")):
        acute_flags.append("low_ldl_observed")

    if _contains_any(medication_text, ["阿司匹林", "氯吡格雷", "替格瑞洛", "替罗非班", "利伐沙班", "达比加群", "阿哌沙班", "华法林", "肝素"]):
        therapy_context.append("antithrombotic_management")
    if _contains_any(medication_text, ["阿托伐他汀", "瑞舒伐他汀", "辛伐他汀", "依洛尤单抗", "阿利西尤单抗"]):
        therapy_context.append("lipid_lowering_management")
    if _contains_any(medication_text, ["奥美拉唑", "泮托拉唑", "艾司奥美拉唑", "兰索拉唑", "ppi"]):
        therapy_context.append("gastroprotection_in_use")
    if _contains_any(medication_text, ["缬沙坦", "硝苯地平", "氨氯地平", "厄贝沙坦", "贝那普利", "美托洛尔"]):
        therapy_context.append("blood_pressure_management")
    if _contains_any(medication_text, ["头孢", "哌拉西林", "左氧氟沙星", "美罗培南", "阿奇霉素"]):
        therapy_context.append("infection_management")

    return {
        "primary_problem_tags": _normalize_list(primary_problem_tags),
        "acute_flags": _normalize_list(acute_flags),
        "therapy_context": _normalize_list(therapy_context),
        # Compatibility keys for the existing gating shape.
        "stroke_type": stroke_type,
        "af_present": af_present,
        "gi_bleeding_event": gi_bleeding_event,
        "infection_event": infection_event,
    }


def _build_missing_critical_info(
    patient_facts: dict[str, Any],
    clinical_typing: dict[str, Any],
) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    all_text = " ".join(_all_case_text(patient_facts)).lower()
    therapy_context = list(clinical_typing.get("therapy_context") or [])
    stroke_type = str(clinical_typing.get("stroke_type") or "unclear")
    lab_text = _lab_text(patient_facts)
    medications = _medication_names(patient_facts)

    has_renal_assessment = _contains_any(lab_text, ["egfr", "scr", "creatinine", "肌酐", "肾功能", "尿素"])
    has_nihss = _contains_any(all_text, ["nihss"])
    has_swallow_assessment = _contains_any(all_text, ["吞咽", "饮水试验", "洼田", "误吸"])
    has_allergy_history = bool(str(patient_facts.get("known_allergies") or "").strip() or str(patient_facts.get("allergies") or "").strip())

    if medications and (therapy_context or stroke_type != "unclear") and not has_renal_assessment:
        items.append(
            {
                "code": "missing_renal_function_assessment",
                "label": "缺少肾功能评估",
                "why_it_matters": "影响部分抗栓、调脂和抗感染方案的安全性判断。",
                "severity": "high",
            }
        )

    if stroke_type in {"ischemic", "tia", "unclear"} and _contains_any(all_text, ["脑梗", "卒中", "缺血"]) and not has_nihss:
        items.append(
            {
                "code": "missing_nihss_score",
                "label": "缺少 NIHSS 评分",
                "why_it_matters": "影响脑卒中严重程度和部分治疗策略的分层判断。",
                "severity": "medium",
            }
        )

    if stroke_type in {"ischemic", "tia"} and not has_swallow_assessment:
        items.append(
            {
                "code": "missing_swallow_assessment",
                "label": "缺少吞咽功能评估",
                "why_it_matters": "影响卒中患者给药途径与误吸风险判断。",
                "severity": "medium",
            }
        )

    if medications and not has_allergy_history:
        items.append(
            {
                "code": "missing_allergy_history",
                "label": "缺少过敏史信息",
                "why_it_matters": "影响新增药物或抗感染方案的安全性判断。",
                "severity": "medium",
            }
        )

    return [_normalize_missing_item(item) for item in items]


def extract_clinical_facts_v1(state: GraphState) -> GraphState:
    patient_facts = state.get("patient_facts") or {}
    if not isinstance(patient_facts, dict) or not patient_facts:
        state["clinical_decision_facts"] = {"clinical_typing": {}, "missing_critical_info": []}
        state["structured_facts_status"] = "failed"
        state["structured_facts_error_text"] = "patient_facts_missing"
        state.setdefault("errors", []).append(
            {
                "node": "extract_clinical_facts_v1",
                "message": "patient_facts_missing",
            }
        )
        state.setdefault("flags", {})["blocked"] = True
        return state

    try:
        clinical_typing = _build_clinical_typing(patient_facts)
        missing_critical_info = _build_missing_critical_info(patient_facts, clinical_typing)
        state["clinical_decision_facts"] = {
            "clinical_typing": clinical_typing,
            "missing_critical_info": missing_critical_info,
        }
        state["structured_facts_status"] = "ready"
        state["structured_facts_error_text"] = ""
        return state
    except Exception as exc:  # noqa: BLE001
        state["clinical_decision_facts"] = {"clinical_typing": {}, "missing_critical_info": []}
        state["structured_facts_status"] = "partial"
        state["structured_facts_error_text"] = f"{type(exc).__name__}: {str(exc)[:200]}"
        state.setdefault("flags", {})["blocked"] = True
        state.setdefault("errors", []).append(
            {
                "node": "extract_clinical_facts_v1",
                "message": state["structured_facts_error_text"],
            }
        )
        state.setdefault("warnings", []).append(
            {
                "node": "extract_clinical_facts_v1",
                "type": "clinical_facts_partial",
                "message": state["structured_facts_error_text"],
            }
        )
        return state
