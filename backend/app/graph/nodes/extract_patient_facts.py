from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Optional

from app.graph.cancellation import ReviewRunCancelled
from app.graph.nodes.chart_qc_json_parser import parse_chart_qc_json_output
from app.graph.state import GraphState
from app.llm.integration import llm_extract_patient_facts, llm_extract_segment_facts
from app.llm.model_router import resolve_task_model
from app.tools.get_chunk import get_chunk
from app.tools.search_chunks import search_chunks

from app.constants.medication_constants import (
    COURSE_KEYWORDS,
    IMAGING_KEYWORDS,
    LAB_KEYWORDS,
    MEDICATION_KEYWORDS,
    PROCEDURE_KEYWORDS,
    VITAL_KEYWORDS,
)

DATE_PATTERN = re.compile(r"(?:19|20)\d{2}[年./-]\d{1,2}[月./-]\d{1,2}日?")
DOSE_PATTERN = re.compile(r"(?:\d+(?:\.\d+)?\s?(?:mg|g|ml|μg|ug|iu|单位|片|粒|支|次|qd|bid|tid|q\d+h))", re.IGNORECASE)
DOSE_VALUE_UNIT_PATTERN = re.compile(r"(\d+(?:\.\d+)?)\s*(mg|g|ml|μg|ug|iu|单位|片|粒|支)", re.IGNORECASE)
FREQUENCY_TEXT_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_])(?:qd|qn|bid|tid|qid|qod|q\d+h|st)(?![A-Za-z0-9_])|"
    r"(?:每日|每天|一日|每晚|睡前)?\s*[一二三四五六七八九十0-9]+\s*次(?:/日|每日|每天)?",
    re.IGNORECASE,
)
ROUTE_TEXT_PATTERN = re.compile(
    r"口服|静脉滴注|静滴|静脉注射|静脉|皮下注射|皮下|肌内注射|肌注|外用|\bpo\b|\biv\b",
    re.IGNORECASE,
)
EXCLUSION_TEXT_PATTERN = re.compile(r"(?:可排除|已排除|排除|除外|不考虑|未见|阴性)")
DIAGNOSIS_TOKEN_PATTERN = re.compile(
    r"(?:脑梗|梗死|卒中|高血压|糖尿病|房颤|冠心病|狭窄|感染|肺炎|出血|肾病|缺血|栓塞|硬化|闭塞|损伤|异常|综合征|功能不全|衰竭|肿瘤|癌|炎|病)$",
    re.IGNORECASE,
)
AGE_PATTERN = re.compile(r"(?:年龄|Age)\s*[:：]?\s*(\d{1,3})\s*岁?", re.IGNORECASE)
AGE_SEX_PATTERN = re.compile(r"(\d{1,3})\s*岁\s*[，,、 ]{0,3}(男|女|男性|女性)")
SEX_AGE_PATTERN = re.compile(r"(男|女|男性|女性)\s*[，,、 ]{0,3}(\d{1,3})\s*岁")
SEX_PATTERN = re.compile(r"(?:性别|Sex)\s*[:：]?\s*(男|女|男性|女性|male|female)", re.IGNORECASE)
_WEIGHT_LABEL_RE = r"(?:体重|(?<!身)(?<!干)(?<!胎儿)体质量(?!指数)|\bWeight\b|\bBody\s*Weight\b|\bBW\b|\bWt\b)"
WEIGHT_PATTERN = re.compile(
    rf"{_WEIGHT_LABEL_RE}\s*[:：]?\s*(\d{{1,3}}(?:\.\d+)?)\s*(kg|KG|公斤|千克)",
    re.IGNORECASE,
)
WEIGHT_HEADER_UNIT_PATTERN = re.compile(
    rf"{_WEIGHT_LABEL_RE}\s*[\(（]\s*(kg|KG|公斤|千克)\s*[\)）]\s*[:：]?\s*(\d{{1,3}}(?:\.\d+)?)",
    re.IGNORECASE,
)
ADMISSION_TIME_PATTERN = re.compile(r"(?:入院时间|入院日期|入院于)\s*[:：]?\s*([^\n，,；;。]{4,30})")
DISCHARGE_TIME_PATTERN = re.compile(r"(?:出院时间|出院日期|出院于)\s*[:：]?\s*([^\n，,；;。]{4,30})")
_MAX_PHARMACY_KEY_LABS = 100
_PHARMACY_KEY_LAB_SUBSTRINGS = (
    "肌酐", "血肌酐", "scr", "creatinine", "egfr", "e-gfr", "crcl", "肾小球滤过率",
    "内生肌酐清除率", "尿素", "尿素氮", "bun", "胱抑素", "cystatin", "cysc", "cys-c",
    "谷丙", "谷草", "胆红素", "bilirubin", "tbil", "白蛋白", "albumin", "alp", "ggt",
    "inr", "aptt", "凝血", "血小板", "plt", "血红蛋白",
    "血糖", "葡萄糖", "glucose", "glu",
    "白细胞", "wbc", "c反应蛋白", "crp", "降钙素原", "pct",
)
_PHARMACY_KEY_LAB_EXACT_TERMS = frozenset({
    "cr", "scr", "egfr", "e-gfr", "crcl", "bun", "cysc", "cys-c",
    "alt", "ast", "alp", "ggt", "tbil", "dbil",
    "inr", "pt", "aptt", "plt", "hb", "hgb",
    "k", "k+", "na", "na+", "ca", "ca2+", "mg", "mg2+",
    "glu", "wbc", "crp", "pct",
})
_CN_ELECTROLYTE_TERMS = ("钾", "钠", "钙", "镁")
_CN_ELECTROLYTE_ALLOWED_PATTERNS = (
    "血{term}", "血清{term}", "尿{term}", "{term}离子", "血{term}离子",
    "血清{term}离子", "尿{term}离子", "血气分析{term}", "血气分析{term}离子",
)
_RENAL_LAB_TERMS = (
    "肌酐", "血肌酐", "scr", "creatinine", "egfr", "e-gfr", "crcl", "肾小球滤过率",
    "内生肌酐清除率", "尿素氮", "bun", "胱抑素", "cystatin", "cysc", "cys-c",
)
_LAB_VALUE_UNIT_PATTERN = re.compile(
    r"(-?\d+(?:\.\d+)?)\s*([a-zA-Zμµ%/^*+\-.0-9]{0,16}(?:/[a-zA-Z]+)?)",
    re.IGNORECASE,
)
_LAB_LINE_TERMS = (
    "肌酐", "血肌酐", "Scr", "Cr", "eGFR", "CrCl", "肾小球滤过率", "内生肌酐清除率",
    "尿素氮", "BUN", "胱抑素C", "CysC", "Cys-C",
    "ALT", "AST", "ALP", "GGT", "TBil", "DBil", "白蛋白", "INR", "PT", "APTT",
    "血小板", "PLT", "血红蛋白", "Hb", "Hgb", "血糖", "葡萄糖", "Glu",
    "白细胞", "WBC", "CRP", "PCT", "钾", "钠", "钙", "镁",
)
_MEDICATION_ORDER_CONTEXT_PATTERN = re.compile(
    r"医嘱|用药|给药|给予|予以|予|使用|应用|加用|改用|继续|停用|口服|静滴|静脉|皮下|肌注|外用|\bpo\b|\biv\b",
    re.IGNORECASE,
)
_LAB_CONTEXT_PATTERN = re.compile(r"检验|检查|实验室|化验|生化|血常规|尿常规|凝血|肝功|肾功|肾功能|结果")
_SEGMENT_JSON_OUTPUT_CONTRACT = """## JSON 输出硬约束
- 只返回一个顶层 JSON object，不要返回数组、多个 JSON 对象、Markdown 代码块或解释文字。
- 不确定的信息用空数组、空字符串或 null，不要输出半截字段。
- 字段值用最短的完整事实表述；不要扩写解释，但必须保留完整诊断名、药物名和关键时间。
- 输出前确认内容可以被 json.loads 直接解析。"""
_SEGMENT_JSON_RETRY_CONTRACT = """## JSON 修复重试要求
上一次输出无法解析为有效 JSON。请重新提取同一段内容，并严格遵守：
- 只返回一个完整 JSON object。
- 不要输出 Markdown、说明文字、前后缀或多个对象。
- 如果没有可提取信息，返回空字段对象，不要返回空白内容。"""
_SEGMENT_JSON_RETRY_TEMPLATE = """{
  "diagnoses": [],
  "medications": [],
  "medication_changes": [],
  "adverse_events": [],
  "lab_results": [],
  "vitals": [],
  "procedures": [],
  "course_events": [],
  "allergies": null,
  "comorbidities": [],
  "chief_complaint": null,
  "discharge_medications": [],
  "followup_plan": null
}"""
_DEFAULT_SEGMENT_MAX_CHARS = 3500
_CHART_QC_SEGMENT_MAX_CHARS = 2500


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


def _raise_if_cancel_requested(state: dict | None) -> None:
    if not isinstance(state, dict):
        return
    cancel_check = state.get("_cancel_check")
    if callable(cancel_check):
        cancel_check()


def _record_segment_runtime_diagnostic(
    state: dict | None,
    *,
    code: str,
    message: str,
    segment_index: int,
    model_name: str = "",
    detail: dict[str, Any] | None = None,
) -> None:
    if not isinstance(state, dict):
        return
    diagnostic = {
        "node": "extract_patient_facts",
        "task": "extract_segment_facts",
        "code": code,
        "severity": "warning",
        "message": message,
        "segment_index": segment_index,
    }
    if model_name:
        diagnostic["model_name"] = model_name
    if detail:
        diagnostic["detail"] = detail
    state.setdefault("runtime_diagnostics", []).append(diagnostic)
    state.setdefault("warnings", []).append(
        {
            "node": "extract_patient_facts",
            "task": "extract_segment_facts",
            "code": code,
            "message": message,
            "severity": "warning",
            "segment_index": segment_index,
        }
    )
    state.setdefault("flags", {})["llm_runtime_degraded"] = True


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
                    if re.search(r"\bw:", value, flags=re.IGNORECASE):
                        continue
                    if not _is_likely_diagnosis_text(value):
                        continue
                    items.append(value[:80])

    if not items:
        for line in lines:
            if "诊断" in line:
                compact = _compact_text(line)
                if re.search(r"\bw:", compact, flags=re.IGNORECASE):
                    continue
                if 2 <= len(compact) <= 80 and _is_likely_diagnosis_text(compact):
                    items.append(compact[:80])
                if len(items) >= 8:
                    break
    return _dedupe_items(items)[:12]


def _is_likely_diagnosis_text(value: str) -> bool:
    compact = _compact_text(value)
    if not compact or len(compact) > 40:
        return False
    if EXCLUSION_TEXT_PATTERN.search(compact):
        return False
    if re.search(r"[:：]", compact):
        return False
    if re.search(r"(病案信息|基本信息|项目|内容|主诉|现病史|入院|出院|病程|查体)", compact):
        return False
    return bool(DIAGNOSIS_TOKEN_PATTERN.search(compact))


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


def _split_into_segments(text: str, max_chars: int = 3500) -> list[str]:
    """Split text into segments for Map-Reduce LLM extraction.

    Tries to split on paragraph boundaries rather than mid-sentence.
    """
    if len(text) <= max_chars:
        return [text] if text.strip() else []

    segments: list[str] = []
    paragraphs = re.split(r"\n{2,}", text)
    current_segment: list[str] = []
    current_len = 0

    for para in paragraphs:
        para_len = len(para)
        if current_len + para_len > max_chars and current_segment:
            segments.append("\n\n".join(current_segment))
            current_segment = [para]
            current_len = para_len
        else:
            current_segment.append(para)
            current_len += para_len

    if current_segment:
        segments.append("\n\n".join(current_segment))

    return [s for s in segments if s.strip()]


def _is_chart_qc_segment_context(state: dict | None) -> bool:
    if not isinstance(state, dict):
        return False
    capability_type = str(state.get("current_capability_type") or "").strip().lower()
    review_types = {str(item or "").strip().lower() for item in (state.get("review_types") or [])}
    return capability_type == "chart_qc" or "chart_qc_case_review" in review_types


def _segment_max_chars_for_state(state: dict | None) -> int:
    if _is_chart_qc_segment_context(state):
        return _CHART_QC_SEGMENT_MAX_CHARS
    return _DEFAULT_SEGMENT_MAX_CHARS


def _build_segment_json_retry_message(
    *,
    segment_index: int,
    total_segments: int,
    segment: str,
    error_code: str,
) -> str:
    return (
        "任务：修复病例片段结构化提取的 JSON 输出。\n\n"
        f"当前为第 {segment_index}/{total_segments} 段。上一次输出错误码：{error_code}。\n"
        "只根据下面这一段病历文本重新输出结构化事实；不要复述病历原文，不要扩写解释。\n"
        "即使无法提取任何信息，也必须返回一个包含全部字段的 JSON object，字段值使用空数组、空字符串或 null；绝不要返回空白内容。\n\n"
        "## 必须保留的 JSON 字段模板\n"
        f"{_SEGMENT_JSON_RETRY_TEMPLATE}\n\n"
        f"{_SEGMENT_JSON_OUTPUT_CONTRACT}\n\n"
        f"{_SEGMENT_JSON_RETRY_CONTRACT}\n\n"
        f"## 当前段落（第 {segment_index}/{total_segments} 段）\n{segment}"
    )


def _merge_segment_facts(all_facts: list[dict]) -> dict:
    """Merge structured facts from multiple segments into a unified patient profile."""
    merged: dict = {
        "diagnoses": [],
        "medications": [],
        "medication_changes": [],
        "adverse_events": [],
        "lab_results": [],
        "vitals": [],
        "procedures": [],
        "course_events": [],
        "allergies": None,
        "comorbidities": [],
        "chief_complaint": None,
        "discharge_medications": [],
        "followup_plan": None,
    }

    seen_diagnoses: set[str] = set()
    seen_meds: set[str] = set()
    seen_comorbidities: set[str] = set()

    for facts in all_facts:
        # Diagnoses (dedup by name)
        for d in (facts.get("diagnoses") or []):
            key = str(d).strip().lower()
            if key and key not in seen_diagnoses:
                seen_diagnoses.add(key)
                merged["diagnoses"].append(str(d).strip())

        # Medications (dedup by name)
        for med in (facts.get("medications") or []):
            if isinstance(med, dict):
                name = str(med.get("name", "")).strip()
            else:
                name = str(med).strip()
            key = name.lower()
            if key and key not in seen_meds:
                seen_meds.add(key)
                merged["medications"].append(med)

        # Lab results (keep all — different times)
        merged["lab_results"].extend(facts.get("lab_results") or [])

        # Vitals
        merged["vitals"].extend(facts.get("vitals") or [])

        # Procedures
        for p in (facts.get("procedures") or []):
            if str(p).strip() not in [str(x).strip() for x in merged["procedures"]]:
                merged["procedures"].append(p)

        # Course events
        merged["course_events"].extend(facts.get("course_events") or [])

        # Comorbidities (dedup)
        for c in (facts.get("comorbidities") or []):
            key = str(c).strip().lower()
            if key and key not in seen_comorbidities:
                seen_comorbidities.add(key)
                merged["comorbidities"].append(str(c).strip())

        # Medication changes (keep all — different events)
        merged["medication_changes"].extend(facts.get("medication_changes") or [])

        # Adverse events (keep all)
        merged["adverse_events"].extend(facts.get("adverse_events") or [])

        # Discharge medications
        for dm in (facts.get("discharge_medications") or []):
            merged["discharge_medications"].append(dm)

        # Followup plan — take first non-empty
        if not merged["followup_plan"] and facts.get("followup_plan"):
            merged["followup_plan"] = facts["followup_plan"]

        # Allergies — take first non-empty
        if not merged["allergies"] and facts.get("allergies"):
            merged["allergies"] = facts["allergies"]

        # Chief complaint — take first non-empty
        if not merged["chief_complaint"] and facts.get("chief_complaint"):
            merged["chief_complaint"] = facts["chief_complaint"]

    return merged


def _normalize_string_list(values: list[str]) -> list[str]:
    return _dedupe_items([str(item or "") for item in values])


def _normalize_medication_items(values: list, *, default_source: str = "segment_llm") -> list[dict]:
    normalized: list[dict] = []
    seen: set[tuple[str, str, str, str, str, str]] = set()

    for item in values or []:
        raw = item if isinstance(item, dict) else {"name": item}
        name = _compact_text(raw.get("name"))
        if not name:
            continue
        dose = _compact_text(raw.get("dose"))
        frequency = _compact_text(raw.get("frequency"))
        route = _compact_text(raw.get("route"))
        start = _compact_text(raw.get("start"))
        stop = _compact_text(raw.get("stop"))
        source = _compact_text(raw.get("source")) or default_source
        key = (
            name.lower(),
            dose.lower(),
            frequency.lower(),
            route.lower(),
            start.lower(),
            stop.lower(),
        )
        if key in seen:
            continue
        seen.add(key)
        normalized.append(
            {
                "name": name,
                "dose": dose,
                "frequency": frequency,
                "route": route,
                "start": start,
                "stop": stop,
                "source": source,
            }
        )
    return normalized


def _normalize_lab_results(values: list) -> list[dict]:
    normalized: list[dict] = []
    seen: set[tuple[str, str, str, str]] = set()
    for item in values or []:
        raw = item if isinstance(item, dict) else {"item": item}
        name = _compact_text(raw.get("item"))
        if not name:
            continue
        value = _compact_text(raw.get("value"))
        unit = _compact_text(raw.get("unit"))
        time = _compact_text(raw.get("time"))
        key = (name.lower(), value.lower(), unit.lower(), time.lower())
        if key in seen:
            continue
        seen.add(key)
        normalized.append({
            "item": name,
            "value": value,
            "unit": unit,
            "time": time,
            "reference_range": _compact_text(raw.get("reference_range")),
            "abnormal_flag": _compact_text(raw.get("abnormal_flag")),
        })
    return normalized


def _normalize_vitals(values: list) -> list[dict]:
    normalized: list[dict] = []
    seen: set[tuple[str, str, str]] = set()
    for item in values or []:
        raw = item if isinstance(item, dict) else {"item": item}
        name = _compact_text(raw.get("item"))
        if not name:
            continue
        value = _compact_text(raw.get("value"))
        time = _compact_text(raw.get("time"))
        key = (name.lower(), value.lower(), time.lower())
        if key in seen:
            continue
        seen.add(key)
        normalized.append({"item": name, "value": value, "time": time})
    return normalized


def _normalize_course_events(values: list) -> list[dict]:
    normalized: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for item in values or []:
        raw = item if isinstance(item, dict) else {"event": item}
        event = _compact_text(raw.get("event"))
        if not event:
            continue
        time = _compact_text(raw.get("time"))
        key = (time.lower(), event.lower())
        if key in seen:
            continue
        seen.add(key)
        normalized.append({"time": time, "event": event})
    return normalized


def _fallback_medication_items(medication_names: list[str]) -> list[dict]:
    return _normalize_medication_items(
        [{"name": item, "source": "merged"} for item in medication_names],
        default_source="merged",
    )


def _clean_medication_name_candidate(value: str) -> str:
    token = _compact_text(value)
    token = re.sub(r"^(?:给予|予以|予|使用|应用|加用|改用|继续|停用|长期医嘱|临时医嘱|医嘱|出院带药)[:：\s]*", "", token)
    token = re.sub(r"^[,，、;；。:\s]+", "", token)
    token = re.sub(r"^(?:口服|静滴|静脉|皮下|肌注|外用)\s*", "", token)
    token = _compact_text(token)
    if not token or len(token) > 24:
        return ""
    if re.search(r"\d", token):
        return ""
    noisy_tokens = {"患者", "病历", "治疗", "给药", "医嘱", "方案", "诊断", "入院", "出院", "复查"}
    return "" if token in noisy_tokens else token


def _extract_frequency_text(text: str) -> str:
    match = FREQUENCY_TEXT_PATTERN.search(text or "")
    return _compact_text(match.group(0)) if match else ""


def _extract_route_text(text: str) -> str:
    match = ROUTE_TEXT_PATTERN.search(text or "")
    return _compact_text(match.group(0)) if match else ""


def _line_contains_lab_term(line: str, term: str) -> bool:
    compact_line = _compact_text(line)
    compact_term = _compact_text(term)
    if not compact_line or not compact_term:
        return False
    if re.search(r"[A-Za-z]", compact_term):
        return bool(re.search(rf"(?<![A-Za-z0-9]){re.escape(compact_term)}(?![A-Za-z0-9])", compact_line, re.IGNORECASE))
    return compact_term in compact_line


def _line_has_lab_term(line: str) -> bool:
    return any(_line_contains_lab_term(line, term) for term in _LAB_LINE_TERMS)


def _is_lab_like_line(line: str) -> bool:
    text = _compact_text(line)
    if not text:
        return False
    return bool(_LAB_CONTEXT_PATTERN.search(text) and _line_has_lab_term(text))


def _is_medication_order_context(text: str) -> bool:
    compact = _compact_text(text)
    if not compact:
        return False
    if _MEDICATION_ORDER_CONTEXT_PATTERN.search(compact):
        return True
    return bool(_extract_frequency_text(compact) and _extract_route_text(compact))


def _extract_medication_order_items(lines: list[str], *, limit: int = 40) -> list[dict]:
    """Extract conservative medication order primitives from explicit text lines.

    This is a fallback for L1 facts only. It does not infer clinical meaning; it
    only captures source-visible name/dose/frequency/route tokens.
    """
    items: list[dict] = []
    seen: set[tuple[str, str, str, str]] = set()
    order_pattern = re.compile(
        r"(?P<name>[\u4e00-\u9fffA-Za-z][\u4e00-\u9fffA-Za-z0-9（）()·.\-]{1,30}?)\s*"
        r"(?P<dose>\d+(?:\.\d+)?\s*(?:mg|g|ml|μg|ug|iu|单位|片|粒|支))",
        re.IGNORECASE,
    )
    for line in lines:
        if not DOSE_VALUE_UNIT_PATTERN.search(line or ""):
            continue
        if _is_lab_like_line(line):
            continue
        if not _is_medication_order_context(line):
            continue
        for part in re.split(r"[；;。]|(?<=\s)[,，、](?=\s)|\n+", line):
            text = _compact_text(part)
            if not text:
                continue
            if _is_lab_like_line(text) or not _is_medication_order_context(text):
                continue
            for match in order_pattern.finditer(text):
                name = _clean_medication_name_candidate(match.group("name"))
                if not name:
                    continue
                tail = text[match.start(): match.end() + 60]
                dose = _compact_text(match.group("dose"))
                frequency = _extract_frequency_text(tail)
                route = _extract_route_text(tail)
                if not (dose or frequency or route):
                    continue
                key = (name.lower(), dose.lower(), frequency.lower(), route.lower())
                if key in seen:
                    continue
                seen.add(key)
                items.append(
                    {
                        "name": name,
                        "dose": dose,
                        "frequency": frequency,
                        "route": route,
                        "source": "document_fallback",
                    }
                )
                if len(items) >= limit:
                    return items
    return items


def _merge_medication_details(primary: list[dict], fallback: list[dict]) -> list[dict]:
    merged = [dict(item) for item in primary if isinstance(item, dict)]
    by_name = {
        _compact_text(item.get("name")).lower(): item
        for item in merged
        if _compact_text(item.get("name"))
    }
    for item in fallback or []:
        if not isinstance(item, dict):
            continue
        name_key = _compact_text(item.get("name")).lower()
        if not name_key:
            continue
        target = by_name.get(name_key)
        if target is None:
            merged.append(dict(item))
            by_name[name_key] = merged[-1]
            continue
        for field in ("dose", "frequency", "route", "start", "stop"):
            if not _compact_text(target.get(field)) and _compact_text(item.get(field)):
                target[field] = _compact_text(item.get(field))
        if _compact_text(target.get("source")) in {"", "merged", "segment_llm"}:
            target["source"] = _compact_text(item.get("source")) or target.get("source")
    return _normalize_medication_items(merged)


def _extract_pharmacy_lab_result_items(lines: list[str], *, limit: int = _MAX_PHARMACY_KEY_LABS) -> list[dict]:
    items: list[dict] = []
    seen: set[tuple[str, str, str]] = set()
    for line in lines:
        text = _compact_text(line)
        if not text:
            continue
        for term in _LAB_LINE_TERMS:
            if not _line_contains_lab_term(text, term):
                continue
            compact_term = _compact_text(term)
            if re.search(r"[A-Za-z]", compact_term):
                match = re.search(rf"(?<![A-Za-z0-9]){re.escape(compact_term)}(?![A-Za-z0-9])", text, re.IGNORECASE)
                if not match:
                    continue
                start = match.start()
            else:
                start = text.find(compact_term)
                if start < 0:
                    continue
            window = text[start:start + 80]
            value_match = _LAB_VALUE_UNIT_PATTERN.search(window)
            if not value_match:
                continue
            name = _compact_text(term)
            if not _is_pharmacy_key_lab_name(name):
                continue
            value = _compact_text(value_match.group(1))
            unit = _compact_text(value_match.group(2))
            key = (name.lower(), value.lower(), unit.lower())
            if key in seen:
                continue
            seen.add(key)
            items.append({"item": name, "value": value, "unit": unit, "time": "", "source": "document_fallback"})
            if len(items) >= limit:
                return items
    return items


def _fallback_course_event_items(course_events: list[str]) -> list[dict]:
    return _normalize_course_events([{"time": "", "event": item} for item in course_events])


def _build_source_refs(tool_hits: list[dict], chunks: list[dict]) -> list[dict]:
    refs: list[dict] = []
    seen: set[str] = set()
    for hit in tool_hits[:5]:
        chunk_id = str(hit.get("chunk_id") or "").strip()
        if not chunk_id or chunk_id in seen:
            continue
        seen.add(chunk_id)
        chunk = get_chunk(chunk_id, chunks) or {}
        label = _compact_text(chunk.get("text") or hit.get("text") or "")[:80]
        refs.append(
            {
                "source_type": "chunk",
                "chunk_id": chunk_id,
                "label": label or "相关文本片段",
            }
        )
    return refs


def _pharmacy_source_ref_from_chunk(chunk: dict) -> dict:
    text = _compact_text(chunk.get("text") or "")[:80]
    source_kind = "manual_context" if str(chunk.get("chunk_id") or "").startswith("case_manual_") else "pdf_extracted"
    return {
        "source_kind": source_kind,
        "page_no": chunk.get("global_page_no") or chunk.get("page_no"),
        "section_id": chunk.get("section_id") or chunk.get("paragraph_id"),
        "chunk_id": chunk.get("chunk_id"),
        "quote": text,
    }


def _find_pharmacy_source_refs(terms: list[str], chunks: list[dict], *, limit: int = 1) -> list[dict]:
    normalized_terms = [_compact_text(term).lower() for term in terms if _compact_text(term)]
    if not normalized_terms:
        return []
    refs: list[dict] = []
    seen: set[str] = set()
    for chunk in chunks or []:
        text = _compact_text(chunk.get("text") or "")
        lowered = text.lower()
        if not lowered:
            continue
        if not any(term in lowered for term in normalized_terms):
            continue
        chunk_id = str(chunk.get("chunk_id") or "")
        if chunk_id in seen:
            continue
        seen.add(chunk_id)
        refs.append(_pharmacy_source_ref_from_chunk(chunk))
        if len(refs) >= limit:
            break
    return refs


def _extract_number(value: Any) -> float | None:
    text = _compact_text(value)
    if not text:
        return None
    match = re.search(r"\d+(?:\.\d+)?", text.replace(",", ""))
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def _parse_dose_value_unit(dose_text: str) -> tuple[float | None, str]:
    match = DOSE_VALUE_UNIT_PATTERN.search(dose_text or "")
    if not match:
        return None, ""
    try:
        value = float(match.group(1))
    except ValueError:
        value = None
    return value, match.group(2)


def _normalize_pharmacy_sex(value: Any) -> str:
    text = _compact_text(value).lower()
    if not text:
        return "unknown"
    if text in {"男", "男性", "male", "m"}:
        return "male"
    if text in {"女", "女性", "female", "f"}:
        return "female"
    return _compact_text(value) or "unknown"


def _first_context_value(*sources: dict, keys: tuple[str, ...]) -> Any:
    for source in sources:
        if not isinstance(source, dict):
            continue
        for key in keys:
            value = source.get(key)
            if value not in (None, "", []):
                return value
    return None


def _extract_patient_basics(
    *,
    parsed_text: str,
    patient_context: dict,
    case_basic: dict,
    chunks: list[dict],
) -> dict:
    age_value = _first_context_value(patient_context, case_basic, keys=("age_years", "age", "patient_age"))
    age_text = _compact_text(age_value)
    if age_value in (None, ""):
        age_match = AGE_PATTERN.search(parsed_text or "") or AGE_SEX_PATTERN.search(parsed_text or "")
        if age_match:
            age_value = age_match.group(1)
            age_text = f"{age_value}岁"
        else:
            sex_age_match = SEX_AGE_PATTERN.search(parsed_text or "")
            if sex_age_match:
                age_value = sex_age_match.group(2)
                age_text = f"{age_value}岁"
    age_years = _extract_number(age_value)
    if age_years is not None and not (0 <= age_years <= 120):
        age_years = None
        age_text = ""

    sex_value = _first_context_value(patient_context, case_basic, keys=("sex", "gender", "patient_sex"))
    if sex_value in (None, ""):
        sex_match = SEX_PATTERN.search(parsed_text or "")
        if sex_match:
            sex_value = sex_match.group(1)
        else:
            age_sex_match = AGE_SEX_PATTERN.search(parsed_text or "")
            if age_sex_match:
                sex_value = age_sex_match.group(2)
            else:
                sex_age_match = SEX_AGE_PATTERN.search(parsed_text or "")
                if sex_age_match:
                    sex_value = sex_age_match.group(1)
    sex = _normalize_pharmacy_sex(sex_value)

    weight_value = _first_context_value(patient_context, case_basic, keys=("weight_kg", "weight", "body_weight"))
    weight_text = _compact_text(weight_value)
    weight_ref_terms = [weight_text] if weight_text else []
    if weight_value in (None, ""):
        header_unit_match = WEIGHT_HEADER_UNIT_PATTERN.search(parsed_text or "")
        weight_match = header_unit_match or WEIGHT_PATTERN.search(parsed_text or "")
        if weight_match and header_unit_match:
            weight_value = header_unit_match.group(2)
            weight_text = f"{header_unit_match.group(2)}{header_unit_match.group(1)}"
            weight_ref_terms = [header_unit_match.group(0), weight_text]
        elif weight_match:
            weight_value = weight_match.group(1)
            weight_text = f"{weight_match.group(1)}{weight_match.group(2)}"
            weight_ref_terms = [weight_text]
    weight_kg = _extract_number(weight_value)
    if weight_kg is not None and not (0 < weight_kg < 400):
        weight_kg = None
        weight_text = ""

    refs_by_field: dict[str, list[dict]] = {}
    if age_text:
        refs_by_field["age_years"] = _find_pharmacy_source_refs([age_text], chunks)
    if sex != "unknown":
        refs_by_field["sex"] = _find_pharmacy_source_refs([str(sex_value or "")], chunks)
    if weight_text:
        refs_by_field["weight_kg"] = _find_pharmacy_source_refs(weight_ref_terms or [weight_text], chunks)

    return {
        "age_years": age_years,
        "age_text": age_text,
        "sex": sex,
        "weight_kg": weight_kg,
        "weight_text": weight_text,
        "source_refs_by_field": refs_by_field,
    }


def _extract_encounter_context(
    *,
    parsed_text: str,
    patient_context: dict,
    case_basic: dict,
    chunks: list[dict],
) -> dict:
    admission_time = _compact_text(_first_context_value(patient_context, case_basic, keys=("admission_time", "admission_date")))
    if not admission_time:
        match = ADMISSION_TIME_PATTERN.search(parsed_text or "")
        if match:
            admission_time = _compact_text(match.group(1))
    discharge_time = _compact_text(_first_context_value(patient_context, case_basic, keys=("discharge_time", "discharge_date")))
    if not discharge_time:
        match = DISCHARGE_TIME_PATTERN.search(parsed_text or "")
        if match:
            discharge_time = _compact_text(match.group(1))
    raw_phase = _compact_text(_first_context_value(patient_context, case_basic, keys=("encounter_phase", "phase")))
    phase_map = {
        "admission": "admission", "入院": "admission",
        "inpatient": "inpatient", "住院": "inpatient",
        "discharge": "discharge", "出院": "discharge",
        "outpatient": "outpatient", "门诊": "outpatient",
    }
    encounter_phase = phase_map.get(raw_phase.lower()) or phase_map.get(raw_phase) or "unknown"
    if encounter_phase == "unknown" and discharge_time:
        encounter_phase = "discharge"

    refs_by_field: dict[str, list[dict]] = {}
    if admission_time:
        refs_by_field["admission_time"] = _find_pharmacy_source_refs([admission_time], chunks)
    if discharge_time:
        refs_by_field["discharge_time"] = _find_pharmacy_source_refs([discharge_time], chunks)
    if encounter_phase != "unknown" and raw_phase:
        refs_by_field["encounter_phase"] = _find_pharmacy_source_refs([raw_phase], chunks)
    return {
        "admission_time": admission_time,
        "discharge_time": discharge_time,
        "encounter_phase": encounter_phase,
        "source_refs_by_field": refs_by_field,
    }


def _medication_phase(source: str) -> str:
    value = _compact_text(source).lower()
    if value in {"home", "admission", "inpatient_active", "temporary", "discharge", "unknown"}:
        return value
    if value == "inpatient":
        return "inpatient_active"
    if "discharge" in value or "出院" in value:
        return "discharge"
    if "admission" in value or "入院" in value:
        return "admission"
    if "home" in value or "长期" in value or "院前" in value:
        return "home"
    if "temporary" in value or "临时" in value:
        return "temporary"
    if "inpatient" in value or "住院" in value:
        return "inpatient_active"
    return "unknown"


def _build_pharmacy_medication_orders(medications: list[dict], chunks: list[dict]) -> list[dict]:
    orders: list[dict] = []
    seen: set[tuple[str, str, str, str, str, str, str]] = set()
    for idx, med in enumerate(medications or [], start=1):
        if not isinstance(med, dict):
            continue
        raw_name = _compact_text(med.get("name"))
        if not raw_name:
            continue
        dose_text = _compact_text(med.get("dose"))
        dose_value, dose_unit = _parse_dose_value_unit(dose_text)
        phase = _medication_phase(med.get("source") or "")
        key = (
            raw_name.lower(),
            dose_text.lower(),
            _compact_text(med.get("frequency")).lower(),
            _compact_text(med.get("route")).lower(),
            _compact_text(med.get("start")).lower(),
            _compact_text(med.get("stop")).lower(),
            phase,
        )
        if key in seen:
            continue
        seen.add(key)
        source_refs = _find_pharmacy_source_refs([raw_name], chunks)
        orders.append(
            {
                "order_id": f"med_{idx}",
                "raw_name": raw_name,
                "normalized_name": _compact_text(med.get("normalized_name") or med.get("canonical_name")),
                "dose_value": dose_value,
                "dose_unit": dose_unit,
                "dose_text": dose_text,
                "frequency": _compact_text(med.get("frequency")),
                "route": _compact_text(med.get("route")),
                "start_time": _compact_text(med.get("start")),
                "stop_time": _compact_text(med.get("stop")),
                "phase": phase,
                "status": "unknown",
                "source_refs": source_refs,
            }
        )
    return orders


def _is_renal_lab_name(name: str) -> bool:
    lowered = _compact_text(name).lower()
    if not lowered:
        return False
    if lowered in {"cr", "scr", "egfr", "e-gfr", "crcl", "bun"}:
        return True
    return any(term in lowered for term in _RENAL_LAB_TERMS)


def _is_pharmacy_key_lab_name(name: str) -> bool:
    lowered = _compact_text(name).lower()
    if not lowered:
        return False
    compact = re.sub(r"\s+", "", lowered)
    if "钙镁磷" in compact:
        return True
    for term in _CN_ELECTROLYTE_TERMS:
        if compact == term:
            return True
        if any(pattern.format(term=term) in compact for pattern in _CN_ELECTROLYTE_ALLOWED_PATTERNS):
            return True
    if compact in _PHARMACY_KEY_LAB_EXACT_TERMS:
        return True
    tokens = [token for token in re.split(r"[^a-z0-9+.-]+", lowered) if token]
    if any(token in _PHARMACY_KEY_LAB_EXACT_TERMS for token in tokens):
        return True
    return any(term in lowered for term in _PHARMACY_KEY_LAB_SUBSTRINGS)


def _build_pharmacy_key_labs(lab_results: list[dict], chunks: list[dict]) -> list[dict]:
    labs: list[dict] = []
    for idx, lab in enumerate(lab_results or [], start=1):
        if not isinstance(lab, dict):
            continue
        name = _compact_text(lab.get("item") or lab.get("name"))
        if not name or not _is_pharmacy_key_lab_name(name):
            continue
        value_text = _compact_text(lab.get("value"))
        source_refs = _find_pharmacy_source_refs([name], chunks)
        labs.append(
            {
                "lab_id": f"lab_{idx}",
                "name": name,
                "value_text": value_text,
                "value_num": _extract_number(value_text),
                "unit": _compact_text(lab.get("unit")),
                "time_text": _compact_text(lab.get("time")),
                "reference_range": _compact_text(lab.get("reference_range")),
                "abnormal_flag": _compact_text(lab.get("abnormal_flag")) or "unknown",
                "source_refs": source_refs,
            }
        )
        if len(labs) >= _MAX_PHARMACY_KEY_LABS:
            break
    return labs


def _pharmacy_missingness_item(
    *,
    key: str,
    related_path: str,
    detail: str,
    source_refs: list[dict] | None = None,
    status: str = "unknown",
) -> dict:
    return {
        "key": key,
        "status": status,
        "related_path": related_path,
        "detail": detail,
        "source_refs": list(source_refs or []),
    }


def _build_pharmacy_missingness(patient_basics: dict, medication_orders: list[dict], key_labs: list[dict]) -> list[dict]:
    missing: list[dict] = []
    if patient_basics.get("age_years") is None:
        missing.append(_pharmacy_missingness_item(
            key="missing_age",
            related_path="patient_facts.pharmacy_core.patient_basics.age_years",
            detail="No explicit patient age was extracted.",
        ))
    if patient_basics.get("sex") in (None, "", "unknown"):
        missing.append(_pharmacy_missingness_item(
            key="missing_sex",
            related_path="patient_facts.pharmacy_core.patient_basics.sex",
            detail="No explicit patient sex was extracted.",
        ))
    if patient_basics.get("weight_kg") is None:
        missing.append(_pharmacy_missingness_item(
            key="missing_weight",
            related_path="patient_facts.pharmacy_core.patient_basics.weight_kg",
            detail="No explicit body weight was extracted.",
        ))
    if not any(_is_renal_lab_name(lab.get("name") or "") for lab in key_labs if isinstance(lab, dict)):
        missing.append(_pharmacy_missingness_item(
            key="missing_renal_function_lab",
            related_path="patient_facts.pharmacy_core.key_labs",
            detail="No Scr/Cr, eGFR, CrCl, or BUN-style renal-function lab was extracted.",
        ))

    for order in medication_orders:
        missing_parts = [
            key
            for key in ("dose_text", "frequency", "route")
            if not _compact_text(order.get(key))
        ]
        if missing_parts:
            normalized_parts = ["dose" if part == "dose_text" else part for part in missing_parts]
            missing.append(_pharmacy_missingness_item(
                key="missing_medication_order_core_fields",
                related_path=f"patient_facts.pharmacy_core.medication_orders.{order.get('order_id') or ''}",
                detail=(
                    f"Medication order {order.get('order_id') or ''} "
                    f"({order.get('raw_name') or 'unknown drug'}) is missing "
                    f"{', '.join(normalized_parts)}."
                ),
                source_refs=order.get("source_refs") or [],
            ))
    return missing


def _combined_pharmacy_medications(
    medications: list[dict],
    discharge_medications: list[dict] | None = None,
) -> list[dict]:
    combined: list[dict] = []
    for med in medications or []:
        if isinstance(med, dict):
            combined.append(dict(med))
    for med in discharge_medications or []:
        if not isinstance(med, dict):
            continue
        item = dict(med)
        if not _compact_text(item.get("source")):
            item["source"] = "discharge"
        combined.append(item)
    return combined


def build_pharmacy_core_v0(
    *,
    parsed_text: str,
    patient_context: dict,
    case_basic: dict,
    chunks: list[dict],
    medications: list[dict],
    lab_results: list[dict],
    discharge_medications: list[dict] | None = None,
) -> dict:
    patient_basics = _extract_patient_basics(
        parsed_text=parsed_text,
        patient_context=patient_context,
        case_basic=case_basic,
        chunks=chunks,
    )
    encounter_context = _extract_encounter_context(
        parsed_text=parsed_text,
        patient_context=patient_context,
        case_basic=case_basic,
        chunks=chunks,
    )
    medication_orders = _build_pharmacy_medication_orders(
        _combined_pharmacy_medications(medications, discharge_medications),
        chunks,
    )
    key_labs = _build_pharmacy_key_labs(lab_results, chunks)
    return {
        "schema_version": "pharmacy_l1_core_v0",
        "patient_basics": patient_basics,
        "encounter_context": encounter_context,
        "medication_orders": medication_orders,
        "key_labs": key_labs,
        "missingness": _build_pharmacy_missingness(patient_basics, medication_orders, key_labs),
    }


def validate_pharmacy_core_v0_consistency(patient_facts: dict) -> list[str]:
    pharmacy_core = patient_facts.get("pharmacy_core") if isinstance(patient_facts, dict) else None
    if not isinstance(pharmacy_core, dict):
        return ["missing pharmacy_core"]

    errors: list[str] = []
    order_names = {
        _compact_text(order.get("raw_name")).lower()
        for order in (pharmacy_core.get("medication_orders") or [])
        if isinstance(order, dict) and _compact_text(order.get("raw_name"))
    }
    top_level_medications = list(patient_facts.get("medications") or []) + list(patient_facts.get("discharge_medications") or [])
    for med in top_level_medications:
        if not isinstance(med, dict):
            continue
        name = _compact_text(med.get("name"))
        if name and name.lower() not in order_names:
            errors.append(f"pharmacy_core medication_orders missing top-level medication: {name}")

    lab_names = {
        _compact_text(lab.get("item") or lab.get("name")).lower()
        for lab in (patient_facts.get("lab_results") or [])
        if isinstance(lab, dict) and _compact_text(lab.get("item") or lab.get("name"))
    }
    for lab in pharmacy_core.get("key_labs") or []:
        if not isinstance(lab, dict):
            continue
        name = _compact_text(lab.get("name"))
        if name and name.lower() not in lab_names:
            errors.append(f"pharmacy_core key_labs item missing from top-level lab_results: {name}")

    return errors


def extract_patient_facts(state: GraphState) -> GraphState:
    _raise_if_cancel_requested(state)
    from app.core.config import get_settings

    settings = get_settings()
    if (
        getattr(settings, "grounded_extraction_engine", "current") == "langextract"
        and not state.get("_grounded_engine_projection")
    ):
        return _extract_patient_facts_with_grounded_engine(state)
    ctx = state.get("patient_context", {})
    parsed_text = state.get("parsed_text", "")
    chunks = state.get("chunks", [])

    tool_hits = search_chunks(query="主诉 过敏 合并症 用药", chunks=chunks, filters=None)
    first_hit = get_chunk(tool_hits[0]["chunk_id"], chunks) if tool_hits else None

    # --- Phase 1: Map-Reduce LLM extraction over full document ---
    grounded_override = state.get("_grounded_patient_facts_override")
    segments = (
        []
        if isinstance(grounded_override, dict)
        else _split_into_segments(parsed_text, max_chars=_segment_max_chars_for_state(state))
    )
    all_segment_facts: list[dict] = [grounded_override] if isinstance(grounded_override, dict) else []

    if segments:

        def _extract_one_segment(i: int, segment: str) -> tuple[int, Optional[dict], Optional[dict]]:
            _raise_if_cancel_requested(state)
            from app.core.config import get_settings
            from app.llm.prompt_loader import load_prompt
            settings = get_settings()
            llm_segment = (_compact_text(segment) or segment) if _is_chart_qc_segment_context(state) else segment
            segment_model = resolve_task_model("extract_segment_facts", settings=settings)
            seg_context = {
                "run_id": state.get("run_id"),
                "llm_config_version": state.get("llm_config_version"),
                "segment_index": i + 1,
                "total_segments": len(segments),
                "segment_text": llm_segment,
                "patient_context": {"chief_complaint": ctx.get("chief_complaint", ""), "manual_notes": ctx.get("manual_notes", "")},
            }
            if getattr(settings, "model_registry_enabled", "false") == "true" or not settings.llm_enabled or settings.llm_mock_mode or not settings.llm_api_key:
                try:
                    seg_facts, seg_meta = llm_extract_segment_facts(seg_context)
                    return i, seg_facts, seg_meta
                except ReviewRunCancelled:
                    raise
                except Exception:
                    return i, None, None

            # Direct LLM call (bypass call_structured to avoid system prompt interference)
            task_prompt = load_prompt("tasks", "extract_segment_facts")
            task_prompt = task_prompt.replace("{{segment_index}}", str(i + 1)).replace("{{total_segments}}", str(len(segments)))

            user_message = (
                f"{task_prompt}\n\n"
                f"## 患者背景\n主诉：{ctx.get('chief_complaint', '未知')}\n\n"
                f"## 当前段落（第 {i+1}/{len(segments)} 段）\n{llm_segment}\n\n"
                f"{_SEGMENT_JSON_OUTPUT_CONTRACT}"
            )
            try:
                from app.llm.registry_runtime import post_chat_completion

                def _segment_source_context(*, retry_attempt: int = 0, retry_reason: str = "") -> dict[str, Any]:
                    source_context = {
                        "source_kind": "review_run",
                        "source_id": str(state.get("run_id") or "unknown"),
                        "run_id": state.get("run_id"),
                        "config_version": state.get("llm_config_version"),
                        "review_type": (state.get("review_types") or [""])[0],
                        "capability_type": state.get("current_capability_type"),
                        "segment_index": i + 1,
                    }
                    if retry_attempt:
                        source_context["retry_attempt"] = retry_attempt
                        source_context["retry_reason"] = retry_reason
                        source_context["retry_of_segment_index"] = i + 1
                    return source_context

                def _call_segment_llm(message: str, *, retry_attempt: int = 0, retry_reason: str = "") -> str:
                    _raise_if_cancel_requested(state)
                    response_json = post_chat_completion(
                        task_name="extract_segment_facts",
                        model_override=segment_model,
                        source_context=_segment_source_context(retry_attempt=retry_attempt, retry_reason=retry_reason),
                        messages=[{"role": "user", "content": message}],
                        temperature=0.0,
                        max_tokens=4000,
                        response_format={"type": "json_object"},
                        timeout=float(getattr(settings, "llm_timeout_seconds", 90) or 90),
                    )
                    return response_json["choices"][0]["message"]["content"].strip()

                def _parse_segment_content(content: str) -> tuple[Optional[dict], Optional[str], Optional[dict], str]:
                    parsed_json = parse_chart_qc_json_output(content)
                    if not parsed_json.ok:
                        detail = {
                            "task": "extract_segment_facts",
                            "model_name": segment_model,
                            "segment_index": i,
                            **parsed_json.diagnostic_detail(),
                        }
                        return (
                            None,
                            parsed_json.error_code or "llm_output_parse_failed",
                            detail,
                            f"模型输出无法解析，未完成病例片段提取：第 {i + 1} 段",
                        )
                    seg_facts = parsed_json.objects[0] if parsed_json.objects else {}
                    if not isinstance(seg_facts, dict):
                        detail = {
                            "task": "extract_segment_facts",
                            "model_name": segment_model,
                            "segment_index": i,
                            **parsed_json.diagnostic_detail(),
                            "parsed_type": type(seg_facts).__name__,
                        }
                        return (
                            None,
                            "json_parse_failed",
                            detail,
                            f"模型输出不是病例片段对象，未完成病例片段提取：第 {i + 1} 段",
                        )
                    return seg_facts, None, None, ""

                content = _call_segment_llm(user_message)
                seg_facts, error_code, parse_detail, error_message = _parse_segment_content(content)
                if error_code:
                    retry_message = _build_segment_json_retry_message(
                        segment_index=i + 1,
                        total_segments=len(segments),
                        segment=llm_segment,
                        error_code=error_code,
                    )
                    try:
                        retry_content = _call_segment_llm(
                            retry_message,
                            retry_attempt=1,
                            retry_reason="json_parse_failure",
                        )
                        retry_facts, retry_error_code, retry_detail, retry_error_message = _parse_segment_content(retry_content)
                    except ReviewRunCancelled:
                        raise
                    except Exception as retry_exc:
                        retry_facts = None
                        retry_error_code = error_code
                        retry_detail = dict(parse_detail or {})
                        retry_detail.update(
                            {
                                "parse_retry_attempted": True,
                                "parse_retry_recovered": False,
                                "retry_exception": str(retry_exc)[:200],
                            }
                        )
                        retry_error_message = error_message

                    if retry_error_code is None and retry_facts is not None:
                        seg_meta = {
                            "task": "extract_segment_facts",
                            "model_name": segment_model,
                            "segment_index": i,
                            "parse_retry_attempted": True,
                            "parse_retry_recovered": True,
                            "initial_error_code": error_code,
                            "initial_parse_detail": parse_detail,
                        }
                        return i, retry_facts, seg_meta

                    final_detail = dict(retry_detail or parse_detail or {})
                    final_detail.update(
                        {
                            "parse_retry_attempted": True,
                            "parse_retry_recovered": False,
                            "initial_error_code": error_code,
                            "initial_parse_detail": parse_detail,
                            "retry_error_code": retry_error_code or error_code,
                        }
                    )
                    detail = {
                        **final_detail,
                    }
                    _record_segment_runtime_diagnostic(
                        state,
                        code=retry_error_code or error_code or "llm_output_parse_failed",
                        message=retry_error_message or error_message,
                        segment_index=i,
                        model_name=segment_model,
                        detail=detail,
                    )
                    seg_meta = {
                        "task": "extract_segment_facts",
                        "model_name": segment_model,
                        "segment_index": i,
                        "error_code": retry_error_code or error_code or "llm_output_parse_failed",
                        "parse_detail": detail,
                        "parse_retry_attempted": True,
                        "parse_retry_recovered": False,
                    }
                    return i, None, seg_meta
                seg_meta = {"task": "extract_segment_facts", "model_name": segment_model, "segment_index": i}
                return i, seg_facts, seg_meta
            except ReviewRunCancelled:
                raise
            except Exception as exc:
                import logging
                logging.getLogger(__name__).warning("Segment %d extraction failed: %s", i, exc)
                return i, None, None

        with ThreadPoolExecutor(max_workers=min(4, len(segments))) as executor:
            futures = {
                executor.submit(_extract_one_segment, i, segment): i
                for i, segment in enumerate(segments)
            }
            results_by_index: dict[int, tuple[Optional[dict], Optional[dict]]] = {}
            for future in as_completed(futures):
                idx, seg_facts, seg_meta = future.result()
                results_by_index[idx] = (seg_facts, seg_meta)
                _raise_if_cancel_requested(state)

        # Collect results in original segment order
        for i in range(len(segments)):
            seg_facts, seg_meta = results_by_index.get(i, (None, None))
            if seg_facts is not None:
                all_segment_facts.append(seg_facts)
            if seg_meta is not None:
                state.setdefault("llm_events", []).append(seg_meta)

    # Merge all segment facts
    if all_segment_facts:
        llm_merged = _merge_segment_facts(all_segment_facts)
    else:
        # Fallback: use old single-call approach for backward compat
        _raise_if_cancel_requested(state)
        llm_input = {
            "run_id": state.get("run_id"),
            "llm_config_version": state.get("llm_config_version"),
            "patient_context": ctx,
            "parsed_text": parsed_text[:4000],
            "tool_results": {
                "search_chunk_ids": [item.get("chunk_id") for item in tool_hits[:5]],
                "first_chunk_preview": (first_hit or {}).get("text", "")[:200],
            },
        }
        llm_facts_single, llm_meta = llm_extract_patient_facts(llm_input)
        state.setdefault("llm_events", []).append(llm_meta)
        llm_merged = llm_facts_single

    # --- Regex-based supplemental extraction (kept as enhancement) ---
    doc_facts = _extract_document_facts(parsed_text)
    document_profile = _extract_document_profile(parsed_text, chunks)
    clinical_flags = _extract_clinical_flags(parsed_text, document_profile)
    coverage = document_profile.get("coverage", {})
    manual_notes_user = _compact_text(ctx.get("manual_notes"))
    manual_notes = _compact_text(manual_notes_user or llm_merged.get("manual_notes"))
    chief_complaint = _compact_text(
        llm_merged.get("chief_complaint") or doc_facts.get("chief_complaint") or ctx.get("chief_complaint")
    )
    known_allergies = _compact_text(
        llm_merged.get("allergies") or doc_facts.get("known_allergies") or ctx.get("known_allergies")
    )
    allergies = _compact_text(llm_merged.get("allergies") or known_allergies)
    comorbidities = _dedupe_items(
        list(llm_merged.get("comorbidities") or [])
        + list(doc_facts.get("comorbidities") or [])
        + list(ctx.get("comorbidities") or [])
    )
    text_length = max(int(llm_merged.get("text_length") or 0), len(parsed_text))
    meaningful_char_count = int(doc_facts.get("meaningful_char_count") or 0)
    domain_hit_count = int(coverage.get("domain_hit_count") or 0)

    # Enrich document_profile with LLM-extracted medication names
    llm_med_names = []
    for med in (llm_merged.get("medications") or []):
        if isinstance(med, dict):
            name = med.get("name", "")
        else:
            name = str(med)
        if name:
            llm_med_names.append(name)
    existing_meds = document_profile.get("medication_names") or []
    document_profile["medication_names"] = _dedupe_items(llm_med_names + existing_meds)

    # Enrich diagnoses
    existing_diag = document_profile.get("diagnoses") or []
    document_profile["diagnoses"] = _dedupe_items(
        list(llm_merged.get("diagnoses") or []) + existing_diag
    )
    diagnoses = _normalize_string_list(document_profile.get("diagnoses") or [])
    medications = _normalize_medication_items(llm_merged.get("medications") or [])
    document_lines = _split_lines(parsed_text, chunks)
    document_medication_orders = _extract_medication_order_items(document_lines)
    if not medications:
        medications = document_medication_orders or _fallback_medication_items(document_profile.get("medication_names") or [])
    else:
        medications = _merge_medication_details(medications, document_medication_orders)
    lab_results = _normalize_lab_results(
        list(llm_merged.get("lab_results") or []) + _extract_pharmacy_lab_result_items(document_lines)
    )
    vitals = _normalize_vitals(llm_merged.get("vitals") or [])
    procedures = _normalize_string_list(
        list(llm_merged.get("procedures") or []) + list(document_profile.get("procedure_lines") or [])
    )
    course_events = _normalize_course_events(llm_merged.get("course_events") or [])
    if not course_events:
        course_events = _fallback_course_event_items(document_profile.get("course_events") or [])

    missing_fields: list[str] = []
    if not chief_complaint:
        missing_fields.append("chief_complaint")
    if meaningful_char_count < 120:
        missing_fields.append("document_text")
    if domain_hit_count < 2:
        missing_fields.append("domain_coverage")
    missing_fields = _normalize_string_list(list(llm_merged.get("missing_fields") or []) + missing_fields)
    source_refs = _build_source_refs(tool_hits, chunks)

    document_profile["focus_terms"] = _dedupe_items(
        list(document_profile.get("focus_terms") or [])
        + comorbidities[:6]
        + ([chief_complaint] if chief_complaint else [])
    )[:24]

    # New timeline/event fields from segment extraction
    medication_changes = [
        item if isinstance(item, dict) else {"drug_name": str(item), "change_type": "started"}
        for item in (llm_merged.get("medication_changes") or [])
    ]
    adverse_events = [
        item if isinstance(item, dict) else {"event": str(item)}
        for item in (llm_merged.get("adverse_events") or [])
    ]
    discharge_medications = _normalize_medication_items(llm_merged.get("discharge_medications") or [], default_source="discharge")
    followup_plan = llm_merged.get("followup_plan") or None

    # Build medication_timeline from medications + medication_changes
    medication_timeline: list[dict] = []
    for med in medications:
        entry = {"drug_name": med.get("name", ""), "action": "active"}
        if med.get("start"):
            entry["time"] = med["start"]
            entry["action"] = "started"
        if med.get("dose"):
            entry["dose"] = med["dose"]
        if med.get("frequency"):
            entry["frequency"] = med["frequency"]
        medication_timeline.append(entry)
    for mc in medication_changes:
        if isinstance(mc, dict):
            medication_timeline.append({
                "drug_name": mc.get("drug_name", ""),
                "action": mc.get("change_type", "changed"),
                "time": mc.get("time"),
                "reason": mc.get("reason"),
                "source_quote": mc.get("source_quote"),
            })

    patient_facts = {
        "schema_version": "patient_facts_v2",
        "manual_notes": manual_notes,
        "manual_notes_user": manual_notes_user,
        "chief_complaint": chief_complaint,
        "known_allergies": known_allergies,
        "allergies": allergies,
        "comorbidities": comorbidities,
        "diagnoses": diagnoses,
        "medications": medications,
        "medication_timeline": medication_timeline,
        "medication_changes": medication_changes,
        "adverse_events": adverse_events,
        "discharge_medications": discharge_medications,
        "followup_plan": followup_plan,
        "lab_results": lab_results,
        "vitals": vitals,
        "procedures": procedures,
        "course_events": course_events,
        "text_length": text_length,
        "document_profile": document_profile,
        "clinical_flags": clinical_flags,
        "document_signals": {
            "meaningful_char_count": meaningful_char_count,
            "chief_from_document": bool(doc_facts.get("chief_complaint")),
            "allergy_from_document": bool(doc_facts.get("known_allergies")),
            "comorbidity_count_from_document": len(doc_facts.get("comorbidities") or []),
            "domain_hit_count": domain_hit_count,
            "llm_segment_count": len(all_segment_facts),
            "llm_medication_count": len(llm_med_names),
            "llm_diagnosis_count": len(llm_merged.get("diagnoses") or []),
        },
        "missing_fields": missing_fields,
        "source_refs": source_refs,
    }
    patient_facts["pharmacy_core"] = build_pharmacy_core_v0(
        parsed_text=parsed_text,
        patient_context=ctx if isinstance(ctx, dict) else {},
        case_basic=state.get("case_basic") or {},
        chunks=chunks,
        medications=medications,
        lab_results=lab_results,
        discharge_medications=discharge_medications,
    )

    has_structured_context = bool(manual_notes_user or chief_complaint or known_allergies or comorbidities)
    has_document_coverage = domain_hit_count >= 2

    if (not has_structured_context) and (not has_document_coverage) and meaningful_char_count < 120:
        state.setdefault("flags", {})["insufficient_info"] = True

    state["patient_facts"] = patient_facts
    return state


def _extract_patient_facts_with_grounded_engine(state: GraphState) -> GraphState:
    """Run the governed extraction engine, then reuse the existing merger.

    This branch is dormant while GROUNDED_EXTRACTION_ENGINE=current. When it
    is explicitly activated, only deterministic verified facts enter the
    existing PatientFacts projection; review-required candidates remain in the
    attached GroundedFactSet for inspection and never reach clinical reasoning.
    """
    from app.services.grounded_extraction.engine import (
        extract_grounded_fact_set,
        grounded_fact_set_to_segment_facts,
    )
    from app.services.grounded_extraction.sources import build_case_source_units

    source_units = build_case_source_units(state)
    fact_set = extract_grounded_fact_set(
        source_units=source_units,
        source_scope={
            "source_kind": "clinical_case",
            "run_id": state.get("run_id"),
            "case_id": state.get("case_id"),
        },
        task_name="extract_patient_facts",
        source_context={
            "source_kind": "review_run",
            "source_id": str(state.get("run_id") or "unknown"),
            "run_id": state.get("run_id"),
            "case_id": state.get("case_id"),
            "config_version": state.get("llm_config_version"),
        },
        engine="langextract",
        mode="batch",
    )
    grounded_segment_facts = grounded_fact_set_to_segment_facts(fact_set)

    # Reuse the current deterministic supplemental extractors and downstream
    # PatientFacts shaping without performing another model call.
    had_override = "_grounded_patient_facts_override" in state
    original_override = state.get("_grounded_patient_facts_override")
    had_projection_flag = "_grounded_engine_projection" in state
    original_projection_flag = state.get("_grounded_engine_projection")
    try:
        state["_grounded_patient_facts_override"] = grounded_segment_facts
        state["_grounded_engine_projection"] = True
        result = extract_patient_facts(state)
    finally:
        if had_override:
            state["_grounded_patient_facts_override"] = original_override
        else:
            state.pop("_grounded_patient_facts_override", None)
        if had_projection_flag:
            state["_grounded_engine_projection"] = original_projection_flag
        else:
            state.pop("_grounded_engine_projection", None)
    # The current projection helper also runs legacy regex supplements. They
    # remain useful for the current engine, but must not bypass the governed
    # engine's verified-only admission rule after activation.
    patient_facts = result.setdefault("patient_facts", {})
    patient_facts["diagnoses"] = list(grounded_segment_facts.get("diagnoses") or [])
    patient_facts["medications"] = list(grounded_segment_facts.get("medications") or [])
    patient_facts["lab_results"] = list(grounded_segment_facts.get("lab_results") or [])
    patient_facts["medication_changes"] = list(grounded_segment_facts.get("medication_changes") or [])
    patient_facts["adverse_events"] = list(grounded_segment_facts.get("adverse_events") or [])
    patient_facts["discharge_medications"] = list(grounded_segment_facts.get("discharge_medications") or [])
    patient_facts["medication_timeline"] = [
        {
            "drug_name": item.get("name", ""),
            "action": "started" if item.get("start") else "active",
            **({"time": item.get("start")} if item.get("start") else {}),
            **({"dose": item.get("dose")} if item.get("dose") else {}),
            **({"frequency": item.get("frequency")} if item.get("frequency") else {}),
        }
        for item in patient_facts["medications"]
        if isinstance(item, dict) and item.get("name")
    ]
    patient_facts["pharmacy_core"] = build_pharmacy_core_v0(
        parsed_text=str(state.get("parsed_text") or ""),
        patient_context=state.get("patient_context") if isinstance(state.get("patient_context"), dict) else {},
        case_basic=state.get("case_basic") or {},
        chunks=state.get("chunks") or [],
        medications=patient_facts["medications"],
        lab_results=patient_facts["lab_results"],
        discharge_medications=patient_facts["discharge_medications"],
    )
    result["grounded_fact_set"] = fact_set.model_dump(mode="json")
    patient_facts["grounded_fact_set"] = fact_set.model_dump(mode="json")
    patient_facts["extraction_engine"] = "langextract"
    return result
