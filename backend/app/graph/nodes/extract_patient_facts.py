from __future__ import annotations

import re
from typing import Optional

from app.graph.state import GraphState
from app.llm.integration import llm_extract_patient_facts
from app.tools.get_chunk import get_chunk
from app.tools.search_chunks import search_chunks

MEDICATION_KEYWORDS = [
    "PPI",
    "ppi",
    "质子泵抑制剂",
    "阿司匹林",
    "氯吡格雷",
    "替格瑞洛",
    "替罗非班",
    "依替巴肽",
    "阿托伐他汀",
    "瑞舒伐他汀",
    "依洛尤单抗",
    "阿利西尤单抗",
    "华法林",
    "利伐沙班",
    "达比加群",
    "依诺肝素",
    "肝素",
    "泮托拉唑",
    "奥美拉唑",
    "兰索拉唑",
    "艾司奥美拉唑",
    "丁苯酞",
    "依达拉奉右莰醇",
    "依达拉奉右崁醇",
    "银杏叶提取物",
    "银杏注射液",
    "尤瑞克林",
    "头孢",
    "左氧氟沙星",
    "哌拉西林",
    "甲硝唑",
    "阿奇霉素",
    "万古霉素",
    "胰岛素",
    "二甲双胍",
    "氨氯地平",
    "厄贝沙坦",
    "缬沙坦",
    "美托洛尔",
    "硝酸甘油",
    "阿托品",
    "溶栓",
    "rt-pa",
]

LAB_KEYWORDS = [
    "wbc",
    "hgb",
    "hb",
    "plt",
    "crp",
    "pct",
    "inr",
    "pt",
    "aptt",
    "d-二聚体",
    "肌酐",
    "尿素",
    "egfr",
    "alt",
    "ast",
    "tbil",
    "alb",
    "na+",
    "k+",
    "血糖",
    "糖化",
    "ldl",
    "tc",
    "tg",
    "肌钙蛋白",
    "bnp",
]

VITAL_KEYWORDS = [
    "血压",
    "bp",
    "心率",
    "hr",
    "体温",
    "呼吸",
    "spo2",
    "氧饱和度",
    "脉搏",
]

IMAGING_KEYWORDS = [
    "ct",
    "mri",
    "mra",
    "cta",
    "dwi",
    "影像",
    "超声",
    "胸片",
    "头颅",
    "造影",
]

PROCEDURE_KEYWORDS = [
    "手术",
    "介入",
    "溶栓",
    "取栓",
    "机械通气",
    "透析",
    "穿刺",
    "置管",
    "支架",
    "插管",
]

COURSE_KEYWORDS = [
    "病程",
    "病情",
    "复查",
    "随访",
    "转归",
    "入院",
    "出院",
    "治疗",
    "调整",
    "医嘱",
]

DATE_PATTERN = re.compile(r"(?:19|20)\d{2}[年./-]\d{1,2}[月./-]\d{1,2}日?")
DOSE_PATTERN = re.compile(r"(?:\d+(?:\.\d+)?\s?(?:mg|g|ml|μg|ug|iu|单位|片|粒|支|次|qd|bid|tid|q\d+h))", re.IGNORECASE)


def _compact_text(value: Optional[str]) -> str:
    raw = str(value or "")
    # Remove XML/HTML-like fragments leaked from some DOCX/RTF conversions.
    raw = re.sub(r"<[^>\n]{1,300}>", " ", raw)
    raw = re.sub(r"<w:[^\s]{0,80}", " ", raw)
    raw = re.sub(r"\b[a-zA-Z]:[^\s]{1,80}", " ", raw)
    raw = raw.replace("<", " ").replace(">", " ")
    raw = raw.replace("|", " ")
    raw = re.sub(r"\|\s*-{2,}\s*\|", " ", raw)
    raw = re.sub(r"\{\\[^}]+\}", " ", raw)
    return re.sub(r"\s+", " ", raw).strip()


def _dedupe_items(values: list[str]) -> list[str]:
    seen: set[str] = set()
    merged: list[str] = []
    for item in values:
        value = _compact_text(item)
        if not value:
            continue
        if value in seen:
            continue
        seen.add(value)
        merged.append(value)
    return merged


def _meaningful_char_count(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9\u4e00-\u9fff]", text or ""))


def _split_lines(parsed_text: str, chunks: list[dict]) -> list[str]:
    merged: list[str] = []

    def _push(raw: Optional[str]) -> None:
        value = _compact_text(raw)
        if len(value) < 2:
            return
        if len(value) > 320:
            value = value[:320]
        merged.append(value)

    for line in re.split(r"[\r\n]+", parsed_text or ""):
        _push(line)

    for chunk in chunks:
        for sentence in re.split(r"(?<=[。！？；.!?;])\s*", str(chunk.get("text") or "")):
            _push(sentence)

    return _dedupe_items(merged)


def _collect_lines_by_keywords(lines: list[str], keywords: list[str], *, limit: int = 12) -> list[str]:
    lowered_keywords = [item.lower() for item in keywords]
    hits: list[str] = []
    for line in lines:
        lowered = line.lower()
        if any(keyword in lowered for keyword in lowered_keywords):
            hits.append(line[:260])
            if len(hits) >= limit:
                break
    return hits


def _extract_diagnoses(parsed_text: str, lines: list[str]) -> list[str]:
    items: list[str] = []
    for pattern in [
        r"(?:出院诊断|入院诊断|临床诊断|初步诊断|诊断)\s*[:：]\s*([^\n]{2,260})",
        r"(?:诊断为)\s*([^\n]{2,200})",
    ]:
        for match in re.finditer(pattern, parsed_text, flags=re.IGNORECASE):
            segment = _compact_text(match.group(1))
            if not segment:
                continue
            for unit in re.split(r"[；;。,\n、]+|(?=\d+[.)、])", segment):
                value = _compact_text(re.sub(r"^\d+[.)、]\s*", "", unit))
                if len(value) >= 2:
                    if len(value) > 80:
                        continue
                    if re.search(r"(病案信息|基本信息|项目|内容)", value):
                        continue
                    if re.search(r"\bw:", value, flags=re.IGNORECASE):
                        continue
                    items.append(value[:80])

    if not items:
        for line in lines:
            if "诊断" in line:
                compact = _compact_text(line)
                if re.search(r"\bw:", compact, flags=re.IGNORECASE):
                    continue
                if 2 <= len(compact) <= 80:
                    items.append(compact[:80])
                if len(items) >= 8:
                    break
    return _dedupe_items(items)[:12]


def _extract_medication_lines(lines: list[str]) -> list[str]:
    hits: list[str] = []
    lowered_keywords = [item.lower() for item in MEDICATION_KEYWORDS]
    for line in lines:
        lowered = line.lower()
        if any(keyword in lowered for keyword in lowered_keywords):
            compact = _compact_text(line)
            if len(compact) > 140:
                compact = compact[:140]
            hits.append(compact)
            if len(hits) >= 16:
                break
        elif "用药" in line or "医嘱" in line or "给药" in line or DOSE_PATTERN.search(line):
            compact = _compact_text(line)
            if len(compact) > 140:
                compact = compact[:140]
            hits.append(compact)
            if len(hits) >= 16:
                break
    return _dedupe_items(hits)


def _extract_medication_names(medication_lines: list[str]) -> list[str]:
    names: list[str] = []
    for line in medication_lines:
        lowered = line.lower()
        for item in MEDICATION_KEYWORDS:
            if item.lower() in lowered:
                names.append(item)
        names.extend(_guess_medication_candidates(line))
    return _dedupe_items(names)[:20]


def _guess_medication_candidates(line: str) -> list[str]:
    text = _compact_text(line)
    if not text:
        return []

    candidates: list[str] = []
    # Typical Chinese medicine token pattern with dosage/form nearby.
    for match in re.finditer(
        r"([\u4e00-\u9fffA-Za-z]{2,24}?)(?:片|胶囊|注射液|注射剂|分散片|缓释片|肠溶片|滴丸|颗粒|口服液|粉针|针|滴眼液)",
        text,
    ):
        token = _compact_text(match.group(1))
        if 2 <= len(token) <= 18:
            candidates.append(token)

    suffix_pattern = (
        r"([\u4e00-\u9fffA-Za-z]{2,16}"
        r"(?:他汀|沙坦|洛尔|普利|地平|拉唑|霉素|头孢|青霉素|替格瑞洛|吡格雷|阿司匹林|肝素|华法林|沙班|加群))"
    )
    for match in re.finditer(suffix_pattern, text):
        token = _compact_text(match.group(1))
        if 2 <= len(token) <= 18:
            candidates.append(token)

    # Line contains explicit dose/frequency; keep nearby leading token as fallback drug name.
    if DOSE_PATTERN.search(text):
        for match in re.finditer(r"([\u4e00-\u9fffA-Za-z]{2,18})\s*\d+(?:\.\d+)?\s?(?:mg|g|ml|μg|ug|iu|单位)", text, flags=re.IGNORECASE):
            token = _compact_text(match.group(1))
            if 2 <= len(token) <= 18:
                candidates.append(token)

    noisy_tokens = {"患者", "病历", "治疗", "给药", "医嘱", "方案", "诊断", "入院", "出院", "复查"}
    return [item for item in _dedupe_items(candidates) if item not in noisy_tokens]


def _extract_course_events(lines: list[str]) -> list[str]:
    events: list[str] = []
    for line in lines:
        if DATE_PATTERN.search(line):
            compact = _compact_text(line)
            if 2 <= len(compact) <= 120:
                events.append(compact[:120])
            if len(events) >= 14:
                break
            continue
        if any(keyword in line for keyword in COURSE_KEYWORDS):
            compact = _compact_text(line)
            if 2 <= len(compact) <= 120:
                events.append(compact[:120])
            if len(events) >= 14:
                break
    return _dedupe_items(events)


def _extract_document_profile(parsed_text: str, chunks: list[dict]) -> dict:
    lines = _split_lines(parsed_text, chunks)
    diagnoses = _extract_diagnoses(parsed_text, lines)
    medication_lines = _extract_medication_lines(lines)
    medication_names = _extract_medication_names(medication_lines)
    lab_lines = _collect_lines_by_keywords(lines, LAB_KEYWORDS, limit=12)
    vital_lines = _collect_lines_by_keywords(lines, VITAL_KEYWORDS, limit=10)
    imaging_lines = _collect_lines_by_keywords(lines, IMAGING_KEYWORDS, limit=10)
    procedure_lines = _collect_lines_by_keywords(lines, PROCEDURE_KEYWORDS, limit=10)
    course_events = _extract_course_events(lines)

    coverage = {
        "diagnosis_count": len(diagnoses),
        "medication_count": len(medication_names),
        "lab_line_count": len(lab_lines),
        "vital_line_count": len(vital_lines),
        "imaging_line_count": len(imaging_lines),
        "procedure_line_count": len(procedure_lines),
        "course_event_count": len(course_events),
        "line_count": len(lines),
    }
    coverage["domain_hit_count"] = sum(
        1
        for key in [
            "diagnosis_count",
            "medication_count",
            "lab_line_count",
            "vital_line_count",
            "imaging_line_count",
            "procedure_line_count",
            "course_event_count",
        ]
        if int(coverage.get(key) or 0) > 0
    )

    focus_terms = _dedupe_items(
        medication_names[:8]
        + diagnoses[:6]
        + [item for item in ["病程", "用药", "检验", "生命体征", "影像", "诊断"] if item]
    )[:20]

    return {
        "diagnoses": diagnoses,
        "medication_names": medication_names,
        "medication_lines": medication_lines[:12],
        "lab_lines": lab_lines[:10],
        "vital_lines": vital_lines[:10],
        "imaging_lines": imaging_lines[:8],
        "procedure_lines": procedure_lines[:8],
        "course_events": course_events[:12],
        "focus_terms": focus_terms,
        "coverage": coverage,
    }


def _contains_any(text: str, keywords: list[str]) -> bool:
    lowered = text.lower()
    return any(str(token or "").lower() in lowered for token in keywords)


def _extract_numeric_values(lines: list[str], pattern: re.Pattern[str]) -> list[float]:
    values: list[float] = []
    for line in lines:
        for match in pattern.finditer(line):
            try:
                values.append(float(match.group(1)))
            except Exception:
                continue
    return values


def _extract_clinical_flags(parsed_text: str, document_profile: dict) -> dict:
    diagnoses = [str(item) for item in (document_profile.get("diagnoses") or [])]
    medication_names = [str(item) for item in (document_profile.get("medication_names") or [])]
    medication_lines = [str(item) for item in (document_profile.get("medication_lines") or [])]
    lab_lines = [str(item) for item in (document_profile.get("lab_lines") or [])]
    course_events = [str(item) for item in (document_profile.get("course_events") or [])]

    merged_text = " ".join(
        [parsed_text[:4000], " ".join(diagnoses), " ".join(medication_lines), " ".join(lab_lines), " ".join(course_events)]
    )

    gi_bleed_keywords = [
        "消化道出血",
        "胃出血",
        "咖啡渣",
        "黑便",
        "呕血",
        "潜血阳性",
        "胃液潜血",
    ]
    infection_keywords = [
        "肺炎",
        "感染",
        "发热",
        "高热",
        "白细胞",
        "wbc",
        "crp",
        "pct",
        "痰培养",
    ]
    worsening_keywords = [
        "病情加重",
        "症状加重",
        "进行性",
        "恶化",
        "波动",
        "神经功能恶化",
        "复发",
    ]

    antiplatelet_keywords = ["阿司匹林", "氯吡格雷", "替格瑞洛"]
    gp2b3a_keywords = ["替罗非班", "依替巴肽", "GPIIb", "gpiib"]
    ppi_keywords = ["奥美拉唑", "泮托拉唑", "艾司奥美拉唑", "兰索拉唑", "ppi", "质子泵"]
    pcsk9_keywords = ["依洛尤单抗", "阿利西尤单抗", "pcsk9"]

    meds_merged = " ".join(medication_names + medication_lines)
    antiplatelet_hits = [token for token in antiplatelet_keywords if token.lower() in meds_merged.lower()]
    has_dual_antiplatelet_signal = len(_dedupe_items(antiplatelet_hits)) >= 2
    has_gpiib_signal = _contains_any(meds_merged, gp2b3a_keywords)

    ldl_values = _extract_numeric_values(
        lab_lines,
        re.compile(r"(?:ldl(?:-c)?|低密度脂蛋白)[^0-9]{0,8}(\d+(?:\.\d+)?)", flags=re.IGNORECASE),
    )
    potassium_values = _extract_numeric_values(
        lab_lines,
        re.compile(r"(?:\bk\b|钾|血钾)[^0-9]{0,8}(\d+(?:\.\d+)?)", flags=re.IGNORECASE),
    )
    phosphorus_values = _extract_numeric_values(
        lab_lines,
        re.compile(r"(?:磷|血磷)[^0-9]{0,8}(\d+(?:\.\d+)?)", flags=re.IGNORECASE),
    )

    lowest_ldl = min(ldl_values) if ldl_values else None
    lowest_k = min(potassium_values) if potassium_values else None
    lowest_p = min(phosphorus_values) if phosphorus_values else None

    return {
        "has_gi_bleed_signal": _contains_any(merged_text, gi_bleed_keywords),
        "has_pneumonia_or_infection_signal": _contains_any(merged_text, infection_keywords),
        "has_worsening_neuro_signal": _contains_any(merged_text, worsening_keywords),
        "has_dual_antiplatelet_signal": has_dual_antiplatelet_signal,
        "has_gpiib_signal": has_gpiib_signal,
        "has_antiplatelet_intensity_risk": bool(has_dual_antiplatelet_signal and has_gpiib_signal),
        "has_ppi_therapy": _contains_any(meds_merged, ppi_keywords),
        "has_pcsk9_therapy": _contains_any(meds_merged, pcsk9_keywords),
        "has_low_ldl_signal": bool(lowest_ldl is not None and lowest_ldl <= 1.4),
        "has_low_potassium_signal": bool(lowest_k is not None and lowest_k < 3.5),
        "has_low_phosphorus_signal": bool(lowest_p is not None and lowest_p < 0.8),
        "lowest_ldl": lowest_ldl,
        "lowest_potassium": lowest_k,
        "lowest_phosphorus": lowest_p,
        "ldl_values": ldl_values[:6],
    }


def _extract_chief_complaint(parsed_text: str) -> str:
    patterns = [
        r"(?:主诉|现病史主诉)\s*[:：]\s*([^\n。]{4,120})",
        r"(?:入院记录|门诊记录)[\s\S]{0,80}(?:主诉)\s*[:：]\s*([^\n。]{4,120})",
    ]
    for pattern in patterns:
        match = re.search(pattern, parsed_text, re.IGNORECASE)
        if not match:
            continue
        value = _compact_text(match.group(1))
        if value:
            return value
    return ""


def _extract_known_allergies(parsed_text: str) -> str:
    patterns = [
        r"(?:过敏史|药物过敏史|药物过敏)\s*[:：]\s*([^\n。；]{1,120})",
        r"(?:过敏)\s*(?:为|:|：)\s*([^\n。；]{1,120})",
    ]
    for pattern in patterns:
        match = re.search(pattern, parsed_text, re.IGNORECASE)
        if not match:
            continue
        value = _compact_text(match.group(1))
        if not value:
            continue
        if re.search(r"(无|否认|未见|阴性)", value):
            return "无"
        return value
    return ""


def _extract_comorbidities(parsed_text: str) -> list[str]:
    keyword_map: list[tuple[str, str]] = [
        ("高血压", "高血压"),
        ("糖尿病", "糖尿病"),
        ("冠心病", "冠心病"),
        ("房颤", "房颤"),
        ("慢阻肺", "慢阻肺"),
        ("慢性肾病", "慢性肾病"),
        ("肾功能不全", "肾功能不全"),
        ("脑梗", "脑卒中"),
        ("卒中", "脑卒中"),
        ("高脂血症", "高脂血症"),
        ("心力衰竭", "心力衰竭"),
    ]
    found: list[str] = []
    for keyword, label in keyword_map:
        if keyword in parsed_text:
            found.append(label)
    return _dedupe_items(found)


def _extract_document_facts(parsed_text: str) -> dict:
    return {
        "chief_complaint": _extract_chief_complaint(parsed_text),
        "known_allergies": _extract_known_allergies(parsed_text),
        "comorbidities": _extract_comorbidities(parsed_text),
        "meaningful_char_count": _meaningful_char_count(parsed_text),
    }


def extract_patient_facts(state: GraphState) -> GraphState:
    ctx = state.get("patient_context", {})
    parsed_text = state.get("parsed_text", "")
    chunks = state.get("chunks", [])

    tool_hits = search_chunks(query="主诉 过敏 合并症 用药", chunks=chunks, filters=None)
    first_hit = get_chunk(tool_hits[0]["chunk_id"], chunks) if tool_hits else None

    llm_input = {
        "patient_context": ctx,
        "parsed_text": parsed_text[:4000],
        "tool_results": {
            "search_chunk_ids": [item.get("chunk_id") for item in tool_hits[:5]],
            "first_chunk_preview": (first_hit or {}).get("text", "")[:200],
        },
    }

    llm_facts, llm_meta = llm_extract_patient_facts(llm_input)
    state.setdefault("llm_events", []).append(llm_meta)

    doc_facts = _extract_document_facts(parsed_text)
    document_profile = _extract_document_profile(parsed_text, chunks)
    clinical_flags = _extract_clinical_flags(parsed_text, document_profile)
    coverage = document_profile.get("coverage", {})
    manual_notes_user = _compact_text(ctx.get("manual_notes"))
    manual_notes = _compact_text(manual_notes_user or llm_facts.get("manual_notes"))
    chief_complaint = _compact_text(
        doc_facts.get("chief_complaint") or llm_facts.get("chief_complaint") or ctx.get("chief_complaint")
    )
    known_allergies = _compact_text(
        doc_facts.get("known_allergies") or llm_facts.get("known_allergies") or ctx.get("known_allergies")
    )
    comorbidities = _dedupe_items(
        list(doc_facts.get("comorbidities") or [])
        + list(llm_facts.get("comorbidities") or [])
        + list(ctx.get("comorbidities") or [])
    )
    text_length = max(int(llm_facts.get("text_length") or 0), len(parsed_text))
    meaningful_char_count = int(doc_facts.get("meaningful_char_count") or 0)
    domain_hit_count = int(coverage.get("domain_hit_count") or 0)

    missing_fields: list[str] = []
    if not chief_complaint:
        missing_fields.append("chief_complaint")
    if meaningful_char_count < 120:
        missing_fields.append("document_text")
    if domain_hit_count < 2:
        missing_fields.append("domain_coverage")

    document_profile["focus_terms"] = _dedupe_items(
        list(document_profile.get("focus_terms") or [])
        + comorbidities[:6]
        + ([chief_complaint] if chief_complaint else [])
    )[:24]

    patient_facts = {
        "manual_notes": manual_notes,
        "manual_notes_user": manual_notes_user,
        "chief_complaint": chief_complaint,
        "known_allergies": known_allergies,
        "comorbidities": comorbidities,
        "text_length": text_length,
        "document_profile": document_profile,
        "clinical_flags": clinical_flags,
        "document_signals": {
            "meaningful_char_count": meaningful_char_count,
            "chief_from_document": bool(doc_facts.get("chief_complaint")),
            "allergy_from_document": bool(doc_facts.get("known_allergies")),
            "comorbidity_count_from_document": len(doc_facts.get("comorbidities") or []),
            "domain_hit_count": domain_hit_count,
        },
    }

    has_structured_context = bool(manual_notes_user or chief_complaint or known_allergies or comorbidities)
    has_document_coverage = domain_hit_count >= 2

    patient_facts["missing_fields"] = missing_fields
    # Core rule: insufficient only when uploaded-document content itself is weak.
    if (not has_structured_context) and (not has_document_coverage) and meaningful_char_count < 120:
        state.setdefault("flags", {})["insufficient_info"] = True

    state["patient_facts"] = patient_facts
    return state
