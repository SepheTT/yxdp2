from __future__ import annotations

import re
from typing import Any


REVIEW_TYPE_LABELS: dict[str, str] = {
    "stroke_medication_review": "脑卒中用药分析",
    "pneumonia_medication_review": "肺炎用药分析",
    "ppi_medication_review": "PPI 用药分析",
    "antibiotic_medication_review": "抗菌药用药分析",
    "medication_analysis_case_review": "全量用药分析",
    "chart_qc_case_review": "病历质控",
}


REVIEW_TYPE_FOCUS: dict[str, list[str]] = {
    "stroke_medication_review": ["脑卒中", "缺血", "溶栓", "取栓", "抗血小板", "抗凝", "他汀", "血压"],
    "pneumonia_medication_review": ["肺炎", "感染", "抗菌药", "培养", "药敏", "PCT", "CRP", "影像"],
    "ppi_medication_review": ["PPI", "质子泵", "奥美拉唑", "泮托拉唑", "上消化道", "应激", "出血风险"],
    "antibiotic_medication_review": ["抗菌药", "培养", "药敏", "降阶", "疗程", "肾功能", "肝功能", "感染指标"],
    "medication_analysis_case_review": ["用药", "适应证", "禁忌证", "剂量", "疗程", "检验", "风险"],
    "chart_qc_case_review": ["病历", "文书", "主诉", "现病史", "过敏史", "完整性", "规范"],
}

SEVERITY_TO_RISK = {
    "A": "high",
    "B": "medium",
    "C": "low",
    "D": "low",
}

MEDICATION_CANONICAL: list[tuple[str, str]] = [
    ("拜阿司匹林", "阿司匹林"),
    ("阿司匹林肠溶片", "阿司匹林"),
    ("波立维", "氯吡格雷"),
    ("硫酸氢氯吡格雷", "氯吡格雷"),
    ("瑞舒伐他汀钙", "瑞舒伐他汀"),
    ("阿托伐他汀钙", "阿托伐他汀"),
    ("艾司奥美拉唑", "艾司奥美拉唑"),
    ("奥美拉唑肠溶", "奥美拉唑"),
    ("泮托拉唑钠", "泮托拉唑"),
    ("银杏叶提取物注射液", "银杏叶提取物"),
    ("依达拉奉右莰醇", "依达拉奉右莰醇"),
    ("依达拉奉右崁醇", "依达拉奉右莰醇"),
]

CLASS_ANTIPLATELET = {"阿司匹林", "氯吡格雷", "替格瑞洛"}
CLASS_GP2B3A = {"替罗非班", "依替巴肽"}
CLASS_STATIN = {"阿托伐他汀", "瑞舒伐他汀"}
CLASS_PCSK9 = {"依洛尤单抗", "阿利西尤单抗"}
CLASS_PPI = {"奥美拉唑", "泮托拉唑", "艾司奥美拉唑", "兰索拉唑", "雷贝拉唑"}
CLASS_ADJUNCT_BLEED = {"银杏叶提取物", "丹参", "血塞通", "红花"}


def _dedupe(values: list[str]) -> list[str]:
    seen: set[str] = set()
    merged: list[str] = []
    for item in values:
        value = str(item or "").strip()
        if not value:
            continue
        if value in seen:
            continue
        seen.add(value)
        merged.append(value)
    return merged


def _summarize_list(values: list[str], *, limit: int = 4) -> str:
    cleaned = _dedupe([str(item) for item in values])
    clipped: list[str] = []
    for item in cleaned:
        text = " ".join(str(item).split())
        if len(text) > 56:
            text = text[:56] + "..."
        clipped.append(text)
    if not cleaned:
        return ""
    if len(clipped) <= limit:
        return "；".join(clipped)
    return "；".join(clipped[:limit]) + f" 等{len(clipped)}项"


def _normalize_medication_name(value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    text = re.sub(r"^(?:口服|静滴|静注|静脉注射|给予|应用|使用)\s*", "", text)
    text = re.sub(r"(?:注射液|注射剂|片|胶囊|分散片|肠溶片)$", "", text).strip()
    for alias, canonical in MEDICATION_CANONICAL:
        if alias in text:
            return canonical
    return text


def _canonicalize_medications(values: list[str], *, limit: int = 16) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for raw in values:
        name = _normalize_medication_name(raw)
        if not name:
            continue
        if name in seen:
            continue
        seen.add(name)
        merged.append(name)
        if len(merged) >= limit:
            break
    return merged


def _is_no_allergy_text(value: str) -> bool:
    lowered = value.lower()
    return any(token in lowered for token in ["无", "否认", "未见", "阴性", "none"])


def _medication_assessment(
    *,
    medication: str,
    allergy_raw: str,
    strict_mode: bool,
    clinical_flags: dict[str, Any],
    course_summary: str,
) -> tuple[str, str, str, str, float]:
    allergy_hit = bool(allergy_raw and (not _is_no_allergy_text(allergy_raw)) and medication in allergy_raw)
    has_bleed = bool(clinical_flags.get("has_gi_bleed_signal"))
    has_intensity_risk = bool(clinical_flags.get("has_antiplatelet_intensity_risk"))
    has_infection = bool(clinical_flags.get("has_pneumonia_or_infection_signal"))
    has_ppi = bool(clinical_flags.get("has_ppi_therapy"))
    has_pcsk9 = bool(clinical_flags.get("has_pcsk9_therapy"))
    has_low_ldl = bool(clinical_flags.get("has_low_ldl_signal"))
    has_low_k = bool(clinical_flags.get("has_low_potassium_signal"))
    has_low_p = bool(clinical_flags.get("has_low_phosphorus_signal"))

    if allergy_hit:
        return (
            "unreasonable",
            "high",
            f"病历过敏史提示“{allergy_raw}”，当前方案含“{medication}”，存在禁忌冲突风险。",
            f"请立即核对并停用/替代“{medication}”，并依据指南补充过敏与替代用药说明。",
            0.84,
        )

    if medication in CLASS_ANTIPLATELET:
        if has_bleed and has_intensity_risk:
            return (
                "unreasonable",
                "high",
                f"病历提示消化道出血信号，且存在双抗叠加强化抗血小板风险，当前“{medication}”需紧急复核。",
                f"建议先控制出血并评估抗栓重启时机，优先考虑单抗+PPI路径，避免继续高强度叠加。",
                0.8,
            )
        if has_bleed:
            return (
                "to_verify",
                "high",
                f"病历已有出血相关信号，当前“{medication}”需要结合出血稳定情况与复查指标决定是否继续。",
                "请给出出血评估结论、抗栓重启时间窗及监测计划（Hb/凝血/症状变化）。",
                0.72,
            )
        return (
            "reasonable" if not strict_mode else "to_verify",
            "medium",
            f"卒中二级预防场景下已识别“{medication}”用药，方向可接受，但应核验适应证、疗程与强度。",
            "请结合指南明确双抗或单抗策略、疗程边界和停换药触发条件。",
            0.74 if not strict_mode else 0.68,
        )

    if medication in CLASS_GP2B3A:
        if has_bleed or has_intensity_risk:
            return (
                "unreasonable",
                "high",
                f"“{medication}”属于强化抗血小板策略，当前病程存在出血/强度叠加信号，风险偏高。",
                "建议限定强化疗程并补充严格监测依据，必要时尽快降阶并回归更稳妥抗栓方案。",
                0.82,
            )
        return (
            "to_verify",
            "medium",
            f"已识别“{medication}”强化抗血小板治疗，需补充进行性卒中或介入相关适应证证据。",
            "请在病历中明确使用指征、计划疗程及撤药标准。",
            0.7,
        )

    if medication in CLASS_STATIN:
        return (
            "reasonable",
            "medium",
            f"“{medication}”用于卒中二级预防总体方向合理，需结合目标 LDL 与耐受性动态评估。",
            "建议补充发病前血脂与既往降脂史，明确治疗目标并持续监测肝酶/肌酶。",
            0.76,
        )

    if medication in CLASS_PCSK9 or (has_pcsk9 and "依洛尤单抗" in medication):
        if has_low_ldl:
            return (
                "to_verify",
                "medium",
                f"已识别“{medication}”但病历存在 LDL 较低信号，当前指征依据不足。",
                "请补充“最大耐受他汀±依折麦布仍不达标”等阶梯治疗证据，否则应谨慎使用。",
                0.73,
            )
        return (
            "to_verify",
            "medium",
            f"“{medication}”为高成本强化降脂药，需明确阶梯治疗失败证据与目标值。",
            "请在病历中补充既往血脂控制与指征链路，避免无依据升级。",
            0.69,
        )

    if medication in CLASS_PPI:
        if has_bleed:
            return (
                "reasonable",
                "medium",
                f"病历存在出血风险信号时使用“{medication}”进行胃黏膜保护符合临床逻辑。",
                "建议与抗栓重启方案联动，明确PPI疗程与减停时点。",
                0.78,
            )
        return (
            "reasonable",
            "low",
            f"“{medication}”用于胃保护可接受，但应避免无指征长期维持。",
            "请根据出血风险与疗程目标定期复评是否继续。",
            0.7,
        )

    if medication in CLASS_ADJUNCT_BLEED and has_bleed:
        return (
            "unreasonable",
            "high",
            f"病历已出现出血相关信号时继续使用“{medication}”可能进一步增加出血风险。",
            "建议停用或慎用此类辅助药，并把治疗重心放回证据更强的核心二级预防路径。",
            0.8,
        )

    if has_infection and any(token in medication for token in ["头孢", "青霉素", "沙星", "霉素", "哌拉西林", "美罗培南"]):
        return (
            "to_verify" if strict_mode else "reasonable",
            "medium",
            f"“{medication}”用于感染控制有一定合理性，需结合病原学与感染指标动态降阶。",
            "建议补充培养/药敏结果、疗程终点与肝肾功能监测。",
            0.7,
        )

    if has_low_k or has_low_p:
        flag_text = []
        if has_low_k:
            flag_text.append("低钾")
        if has_low_p:
            flag_text.append("低磷")
        return (
            "to_verify",
            "medium",
            f"病历存在{'、'.join(flag_text)}风险，当前“{medication}”需联动评估电解质异常对用药安全性的影响。",
            f"请结合病程（{course_summary}）补充纠正策略与复查计划后再确认方案。",
            0.66,
        )

    return (
        "reasonable" if not strict_mode else "to_verify",
        "medium",
        f"已识别“{medication}”用药记录，需结合当前病情核验适应证、剂量和疗程。",
        f"请引用与“{medication}”直接相关的指南条款，说明合理点、风险点和调整路径。",
        0.72 if not strict_mode else 0.65,
    )


def _profile_coverage(patient_facts: dict[str, Any]) -> dict[str, int]:
    profile = patient_facts.get("document_profile") or {}
    coverage = profile.get("coverage") or {}
    return {
        "domain_hit_count": int(coverage.get("domain_hit_count") or 0),
        "diagnosis_count": int(coverage.get("diagnosis_count") or 0),
        "medication_count": int(coverage.get("medication_count") or 0),
        "lab_line_count": int(coverage.get("lab_line_count") or 0),
        "vital_line_count": int(coverage.get("vital_line_count") or 0),
        "imaging_line_count": int(coverage.get("imaging_line_count") or 0),
        "procedure_line_count": int(coverage.get("procedure_line_count") or 0),
        "course_event_count": int(coverage.get("course_event_count") or 0),
    }


def _coverage_summary(coverage: dict[str, int]) -> str:
    return (
        f"诊断{coverage['diagnosis_count']}条，"
        f"病程事件{coverage['course_event_count']}条，"
        f"用药{coverage['medication_count']}条，"
        f"检验{coverage['lab_line_count']}条，"
        f"生命体征{coverage['vital_line_count']}条，"
        f"影像{coverage['imaging_line_count']}条，"
        f"操作{coverage['procedure_line_count']}条"
    )


def _finding_focus_terms(review_type: str, patient_facts: dict[str, Any]) -> list[str]:
    profile = patient_facts.get("document_profile") or {}
    profile_terms = list(profile.get("focus_terms") or [])
    chief_complaint = str(patient_facts.get("chief_complaint") or "").strip()[:60]
    comorbidities = [str(item) for item in (patient_facts.get("comorbidities") or [])]
    review_terms = REVIEW_TYPE_FOCUS.get(review_type, [])
    return _dedupe(profile_terms + review_terms + comorbidities + ([chief_complaint] if chief_complaint else []))[:20]


def _has_sufficient_context(patient_facts: dict[str, Any]) -> bool:
    manual_notes_user = str(patient_facts.get("manual_notes_user") or "").strip()
    chief_complaint = str(patient_facts.get("chief_complaint") or "").strip()
    known_allergies = str(patient_facts.get("known_allergies") or "").strip()
    comorbidities = patient_facts.get("comorbidities") or []
    text_length = int(patient_facts.get("text_length") or 0)
    signals = patient_facts.get("document_signals") or {}
    meaningful_char_count = int(signals.get("meaningful_char_count") or 0)
    coverage = _profile_coverage(patient_facts)

    has_structured = bool(manual_notes_user or chief_complaint or known_allergies or comorbidities)
    has_text_context = text_length >= 180 or meaningful_char_count >= 120
    has_document_core = (
        coverage["domain_hit_count"] >= 2
        or (coverage["domain_hit_count"] >= 1 and (coverage["diagnosis_count"] + coverage["medication_count"] >= 2))
        or (coverage["diagnosis_count"] > 0 and coverage["course_event_count"] > 0)
    )
    if has_text_context and (has_structured or has_document_core):
        return True

    # Fallback: when operator already provided structured context, allow rule execution.
    if has_structured and has_document_core:
        return True
    if has_structured and (len(manual_notes_user) >= 12 or len(chief_complaint) >= 4):
        return True
    return False


def _extract_rule_terms(rule: dict[str, Any]) -> list[str]:
    fields = [
        str(rule.get("id") or ""),
        str(rule.get("check") or ""),
        str(rule.get("condition") or ""),
        str(rule.get("action") or ""),
        str(rule.get("when") or ""),
    ]
    terms: list[str] = []
    for field in fields:
        text = _clean_rule_text(field, max_len=220)
        if not text:
            continue
        terms.extend(re.findall(r"eGFR|DOAC|CT|MRI|TIA|PPI|LDL|ALT|AST|Scr|CRP|PCT|[A-Za-z]{2,20}|[\u4e00-\u9fff]{2,12}", text))
    # remove noisy generic tokens
    blocked = {
        "skill",
        "rule",
        "check",
        "action",
        "condition",
        "when",
        "用于",
        "提示",
        "建议",
        "检查点",
        "判定标准",
        "证据来源占位",
        "输出建议模板",
        "严重度",
        "问题",
    }
    cleaned = [item for item in terms if item.lower() not in blocked and len(item.strip()) >= 2]
    return _dedupe(cleaned)[:20]


def _clean_rule_text(value: str, *, max_len: int = 180) -> str:
    text = str(value or "")
    text = re.sub(r"`[^`]{0,120}`", " ", text)
    text = re.sub(r"[*_#>\[\]\(\)\{\}\|]", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" ：:-")
    if len(text) > max_len:
        text = text[:max_len]
    return text.strip()


def _is_structural_rule_text(text: str) -> bool:
    lowered = text.lower()
    if not lowered:
        return True
    structural_tokens = ["检查点", "判定标准", "证据来源占位", "输出建议模板", "严重度", "问题", "建议"]
    clinical_tokens = [
        "卒中",
        "抗栓",
        "抗凝",
        "双抗",
        "剂量",
        "疗程",
        "出血",
        "房颤",
        "影像",
        "ct",
        "mri",
        "egfr",
        "肝肾",
        "感染",
        "药敏",
        "培养",
        "ppi",
        "他汀",
        "pcsk9",
    ]
    has_structural = any(token.lower() in lowered for token in structural_tokens)
    has_clinical = any(token.lower() in lowered for token in clinical_tokens)
    if has_structural and not has_clinical:
        return True
    meaningful = re.findall(r"[A-Za-z0-9\u4e00-\u9fff]", text)
    return len(meaningful) < 6


def _rule_related_medications(rule_text: str, medication_names: list[str]) -> list[str]:
    lowered = rule_text.lower()
    related: list[str] = []

    for medication in medication_names:
        med_lower = medication.lower()
        if med_lower in lowered:
            related.append(medication)
            continue
        if any(alias.lower() in lowered and canonical == medication for alias, canonical in MEDICATION_CANONICAL):
            related.append(medication)

    if any(token in lowered for token in ["抗血小板", "双抗", "单抗", "gpiib", "替罗非班"]):
        related.extend([item for item in medication_names if item in CLASS_ANTIPLATELET or item in CLASS_GP2B3A])
    if any(token in lowered for token in ["抗凝", "doac", "华法林", "沙班", "加群", "肝素"]):
        related.extend(
            [
                item
                for item in medication_names
                if any(key in item for key in ["肝素", "华法林", "沙班", "加群", "利伐沙班", "达比加群", "依诺肝素"])
            ]
        )
    if "他汀" in lowered or "调脂" in lowered or "ldl" in lowered:
        related.extend([item for item in medication_names if item in CLASS_STATIN or item in CLASS_PCSK9])
    if "ppi" in lowered or "质子泵" in lowered:
        related.extend([item for item in medication_names if item in CLASS_PPI])
    if any(token in lowered for token in ["抗菌", "感染", "药敏", "培养", "肺炎"]):
        related.extend(
            [
                item
                for item in medication_names
                if any(key in item for key in ["头孢", "青霉素", "沙星", "霉素", "哌拉西林", "碳青霉烯", "万古"])
            ]
        )

    return _dedupe(related)[:6]


def _rule_flag_hit(rule_text: str, clinical_flags: dict[str, Any]) -> bool:
    lowered = rule_text.lower()
    if clinical_flags.get("has_gi_bleed_signal") and any(token in lowered for token in ["出血", "潜血", "溃疡"]):
        return True
    if clinical_flags.get("has_antiplatelet_intensity_risk") and any(
        token in lowered for token in ["抗血小板", "双抗", "替罗非班", "gpiib"]
    ):
        return True
    if clinical_flags.get("has_pneumonia_or_infection_signal") and any(token in lowered for token in ["感染", "肺炎", "抗菌"]):
        return True
    if clinical_flags.get("has_low_ldl_signal") and any(token in lowered for token in ["ldl", "调脂", "他汀", "pcsk9"]):
        return True
    if (clinical_flags.get("has_low_potassium_signal") or clinical_flags.get("has_low_phosphorus_signal")) and any(
        token in lowered for token in ["低钾", "低磷", "电解质"]
    ):
        return True
    return False


def _build_rule_corpus(patient_facts: dict[str, Any]) -> str:
    profile = patient_facts.get("document_profile") or {}
    diagnoses = _patient_diagnoses(patient_facts)
    medication_names = _patient_medication_names(patient_facts)
    course_events = _patient_course_events(patient_facts)
    sections = (
        diagnoses
        + medication_names
        + list(profile.get("medication_lines") or [])
        + list(profile.get("lab_lines") or [])
        + list(profile.get("vital_lines") or [])
        + list(profile.get("imaging_lines") or [])
        + course_events
        + [str(patient_facts.get("chief_complaint") or "")]
        + [str(patient_facts.get("known_allergies") or "")]
        + [str(item) for item in (patient_facts.get("comorbidities") or [])]
    )
    return " ".join(str(item or "") for item in sections).lower()


def _patient_diagnoses(patient_facts: dict[str, Any]) -> list[str]:
    profile = patient_facts.get("document_profile") or {}
    values = patient_facts.get("diagnoses") or profile.get("diagnoses") or []
    return [str(item).strip() for item in values if str(item).strip()]


def _patient_medication_names(patient_facts: dict[str, Any]) -> list[str]:
    profile = patient_facts.get("document_profile") or {}
    values: list[str] = []
    for item in patient_facts.get("medications") or []:
        if isinstance(item, dict):
            name = str(item.get("name") or "").strip()
        else:
            name = str(item or "").strip()
        if name:
            values.append(name)
    values.extend(str(item).strip() for item in (profile.get("medication_names") or []) if str(item).strip())
    return _canonicalize_medications(values)


def _patient_course_events(patient_facts: dict[str, Any]) -> list[str]:
    profile = patient_facts.get("document_profile") or {}
    values: list[str] = []
    for item in patient_facts.get("course_events") or []:
        if isinstance(item, dict):
            time = str(item.get("time") or "").strip()
            event = str(item.get("event") or "").strip()
            merged = " ".join(part for part in [time, event] if part).strip()
        else:
            merged = str(item or "").strip()
        if merged:
            values.append(merged)
    values.extend(str(item).strip() for item in (profile.get("course_events") or []) if str(item).strip())
    return _dedupe(values)


def _run_compiled_skill_rules(
    *,
    review_types: list[str],
    patient_facts: dict[str, Any],
    strict_mode: bool,
    skill_dsl_bundle: dict[str, dict[str, Any]] | None,
    start_index: int,
) -> list[dict[str, Any]]:
    if not skill_dsl_bundle:
        return []

    findings: list[dict[str, Any]] = []
    corpus = _build_rule_corpus(patient_facts)
    clinical_flags = patient_facts.get("clinical_flags") or {}
    coverage = _profile_coverage(patient_facts)
    coverage_summary = _coverage_summary(coverage)
    diagnosis_summary = _summarize_list(_patient_diagnoses(patient_facts), limit=3) or "未识别到明确诊断条目"
    course_summary = _summarize_list(_patient_course_events(patient_facts), limit=3) or "病程时间线信息有限"
    medication_names = _patient_medication_names(patient_facts)
    medication_summary = _summarize_list(medication_names, limit=5) or "未识别到明确药名"
    rule_index = start_index
    seen_rule_ids: set[str] = set()

    for review_type in review_types:
        review_label = REVIEW_TYPE_LABELS.get(review_type, review_type)
        dsl = skill_dsl_bundle.get(review_type) or {}
        rules = dsl.get("rules")
        if not isinstance(rules, list) or not rules:
            continue

        for rule in rules[:24]:
            if not isinstance(rule, dict):
                continue
            rule_id = str(rule.get("id") or f"{review_type}-rule-{rule_index}")
            if rule_id in seen_rule_ids:
                continue
            seen_rule_ids.add(rule_id)

            check = _clean_rule_text(str(rule.get("check") or "rule_check"), max_len=120)
            condition = _clean_rule_text(str(rule.get("condition") or ""), max_len=160)
            action = _clean_rule_text(str(rule.get("action") or ""), max_len=160)
            subject = condition or check or rule_id
            if _is_structural_rule_text(subject):
                continue

            terms = _extract_rule_terms(rule)
            matched_terms = [term for term in terms if term.lower() in corpus][:8]
            related_medications = _rule_related_medications(f"{subject} {action}", medication_names)
            severity = str(rule.get("severity") or "").strip().upper()
            flag_hit = _rule_flag_hit(subject, clinical_flags)

            if not matched_terms and not related_medications and not flag_hit and severity not in {"A", "B"}:
                continue

            risk_level = SEVERITY_TO_RISK.get(severity, "medium")
            finding_type = "to_verify"
            if (not strict_mode) and (len(matched_terms) >= 3 or (len(related_medications) >= 1 and flag_hit)):
                finding_type = "reasonable"

            hit_text = "、".join(matched_terms) if matched_terms else ("病程信号命中" if flag_hit else "未直接命中文本词")
            trigger_conditions = [
                f"{review_label}: skill_rule={rule_id}",
                f"{review_label}: 检查点={subject}",
                f"{review_label}: 规则动作={action or '按指南核验并给出调整建议'}",
                f"{review_label}: 命中词={hit_text}",
                f"{review_label}: 诊断摘要={diagnosis_summary}",
                f"{review_label}: 用药概览={medication_summary}",
                f"{review_label}: 病程摘要={course_summary}",
                f"{review_label}: 文档覆盖={coverage_summary}",
            ]
            if related_medications:
                trigger_conditions.append(f"{review_label}: 关联用药={','.join(related_medications[:4])}")
                if len(related_medications) == 1:
                    trigger_conditions.append(f"{review_label}: 病历用药={related_medications[0]}")

            reasoning = f"依据已发布 Skill 规则「{rule_id}」执行核验：{subject}。"
            recommendation = action or "请依据对应指南条款完成复核并给出可执行调整建议。"
            confidence = 0.55
            confidence += min(0.16, len(matched_terms) * 0.03)
            if related_medications:
                confidence += 0.08
            if flag_hit:
                confidence += 0.06
            if severity == "A":
                confidence += 0.05
            confidence = min(0.9, round(confidence, 2))

            findings.append(
                {
                    "finding_id": f"skill_finding_{rule_index}",
                    "finding_type": finding_type,
                    "risk_level": risk_level,
                    "trigger_conditions": trigger_conditions,
                    "reasoning_path": reasoning,
                    "recommendation": recommendation,
                    "confidence_score": confidence,
                    "focus_terms": _dedupe(terms + REVIEW_TYPE_FOCUS.get(review_type, []))[:24],
                    "target_medication": related_medications[0] if len(related_medications) == 1 else None,
                    "related_medications": related_medications,
                    "finding_subject": subject,
                    "rule_id": rule_id,
                    "review_type": review_type,
                }
            )
            rule_index += 1
            if len(findings) >= 18:
                return findings
    return findings


def run_rules(
    review_types: list[str],
    patient_facts: dict[str, Any],
    strict_mode: bool,
    *,
    skill_dsl_bundle: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    has_context = _has_sufficient_context(patient_facts)
    missing_fields = patient_facts.get("missing_fields") or []
    coverage = _profile_coverage(patient_facts)
    coverage_summary = _coverage_summary(coverage)
    document_profile = patient_facts.get("document_profile") or {}
    clinical_flags = patient_facts.get("clinical_flags") or {}
    diagnosis_summary = _summarize_list(_patient_diagnoses(patient_facts), limit=3) or "未识别到明确诊断条目"
    medication_names = _patient_medication_names(patient_facts)[:12]
    medication_summary = _summarize_list(medication_names, limit=5) or "未识别到明确药名"
    medication_lines = [str(item) for item in (document_profile.get("medication_lines") or [])]
    course_summary = _summarize_list(_patient_course_events(patient_facts), limit=2) or "病程时间线信息有限"
    allergy_raw = str(patient_facts.get("known_allergies") or "").strip()
    allergy_summary = allergy_raw or "未见明确过敏记录"
    comorbidity_summary = _summarize_list([str(item) for item in (patient_facts.get("comorbidities") or [])], limit=4) or "未识别"

    if has_context:
        skill_findings = _run_compiled_skill_rules(
            review_types=review_types,
            patient_facts=patient_facts,
            strict_mode=strict_mode,
            skill_dsl_bundle=skill_dsl_bundle,
            start_index=0,
        )
        if skill_findings:
            return skill_findings

    for idx, review_type in enumerate(review_types):
        review_label = REVIEW_TYPE_LABELS.get(review_type, review_type)
        common_focus_terms = _finding_focus_terms(review_type, patient_facts)

        if not has_context:
            missing_desc = "、".join(str(item) for item in missing_fields[:4]) if missing_fields else "关键病历信息"
            findings.append(
                {
                    "finding_id": f"finding_{idx}",
                    "finding_type": "insufficient_info",
                    "risk_level": "low",
                    "trigger_conditions": [f"{review_label}: 病历上下文不足（缺失：{missing_desc}；{coverage_summary}）"],
                    "reasoning_path": (
                        f"已尝试解析上传病历，但可用结构化信息不足。当前识别：诊断[{diagnosis_summary}]，"
                        f"用药[{medication_summary}]，病程[{course_summary}]。"
                    ),
                    "recommendation": "请上传包含完整病程、诊断、用药医嘱、检验和影像结果的病历后重试。",
                    "confidence_score": 0.45,
                    "focus_terms": common_focus_terms,
                    "review_type": review_type,
                }
            )
            continue

        if not medication_names:
            findings.append(
                {
                    "finding_id": f"finding_{idx}_medication_missing",
                    "finding_type": "insufficient_info",
                    "risk_level": "low",
                    "trigger_conditions": [f"{review_label}: 未识别到可核验的用药名称（{coverage_summary}）"],
                    "reasoning_path": "病历中未提取到稳定的药物名称，无法逐药核验指南依据。",
                    "recommendation": "请上传包含明确医嘱/处方的病历后重试。",
                    "confidence_score": 0.45,
                    "focus_terms": common_focus_terms,
                    "review_type": review_type,
                }
            )
            continue

        for med_idx, medication in enumerate(medication_names[:8]):
            medication_line_hits = [
                line
                for line in medication_lines
                if medication.lower() in line.lower() or any(alias in line for alias, canonical in MEDICATION_CANONICAL if canonical == medication)
            ][:3]
            medication_line_summary = _summarize_list(medication_line_hits, limit=2) or f"病历中出现药物：{medication}"

            trigger_conditions = [
                f"{review_label}: 病历用药={medication}",
                f"{review_label}: 用药记录={medication_line_summary}",
                f"{review_label}: 诊断背景={diagnosis_summary}",
                f"{review_label}: 全文覆盖={coverage_summary}",
                f"{review_label}: 过敏史={allergy_summary}；合并症={comorbidity_summary}",
            ]
            if clinical_flags:
                flag_bits: list[str] = []
                if clinical_flags.get("has_gi_bleed_signal"):
                    flag_bits.append("病程含消化道出血信号")
                if clinical_flags.get("has_antiplatelet_intensity_risk"):
                    flag_bits.append("抗血小板强度叠加")
                if clinical_flags.get("has_pneumonia_or_infection_signal"):
                    flag_bits.append("存在感染/肺炎线索")
                if clinical_flags.get("has_low_potassium_signal") or clinical_flags.get("has_low_phosphorus_signal"):
                    flag_bits.append("电解质异常线索")
                if flag_bits:
                    trigger_conditions.append(f"{review_label}: 病情信号={'；'.join(flag_bits[:3])}")
            chief_complaint = str(patient_facts.get("chief_complaint") or "").strip()
            if chief_complaint:
                trigger_conditions.append(f"主诉: {chief_complaint[:80]}")

            finding_type, risk_level, reasoning_path, recommendation, confidence = _medication_assessment(
                medication=medication,
                allergy_raw=allergy_raw,
                strict_mode=strict_mode,
                clinical_flags=clinical_flags,
                course_summary=course_summary,
            )

            findings.append(
                {
                    "finding_id": f"finding_{idx}_{med_idx}",
                    "finding_type": finding_type,
                    "risk_level": risk_level,
                    "trigger_conditions": trigger_conditions,
                    "reasoning_path": reasoning_path,
                    "recommendation": recommendation,
                    "confidence_score": confidence,
                    "focus_terms": _dedupe(
                        [medication, "指南", "推荐", "适应证", "禁忌证", "剂量", "疗程"] + common_focus_terms
                    )[:24],
                    "target_medication": medication,
                    "review_type": review_type,
                }
            )
    return findings
