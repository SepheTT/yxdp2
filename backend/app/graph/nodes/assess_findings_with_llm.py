from __future__ import annotations

import re
from typing import Any

from app.core.config import get_settings
from app.graph.state import GraphState
from app.llm.guardrails import apply_output_guardrails, summarize_guardrail_results
from app.llm.integration import llm_assess_medication_finding
from app.qc_verifier.rule_gate import is_finding_skippable_for_llm_assess, merge_risk


RISK_ORDER = {"low": 1, "medium": 2, "high": 3}
FINDING_LABEL = {
    "reasonable": "合理",
    "unreasonable": "不合理",
    "to_verify": "待核验",
    "insufficient_info": "信息不足",
}
FINDING_ORDER = {"insufficient_info": 0, "reasonable": 1, "to_verify": 2, "unreasonable": 3}
MAX_REMOTE_ASSESS_CALLS = 999  # Phase 2: effectively unlimited — every finding gets LLM assessment
GENERIC_REASONING_PATTERNS = (
    "病历与指南证据提示",
    "证据链不完整",
    "当前证据仍不足",
    "未发现直接冲突",
    "需补充",
    "暂不能给出稳定",
    "暂列待核验",
)

MEDICATION_ALIASES: dict[str, list[str]] = {
    "阿司匹林": ["阿司匹林", "拜阿司匹林", "aspirin"],
    "氯吡格雷": ["氯吡格雷", "波立维", "clopidogrel"],
    "替格瑞洛": ["替格瑞洛", "ticagrelor"],
    "替罗非班": ["替罗非班", "tirofiban"],
    "瑞舒伐他汀": ["瑞舒伐他汀", "瑞舒伐他汀钙", "rosuvastatin"],
    "阿托伐他汀": ["阿托伐他汀", "阿托伐他汀钙", "atorvastatin"],
    "依洛尤单抗": ["依洛尤单抗", "evolocumab", "pcsk9"],
    "奥美拉唑": ["奥美拉唑", "omeprazole", "ppi"],
    "泮托拉唑": ["泮托拉唑", "pantoprazole", "ppi"],
    "艾司奥美拉唑": ["艾司奥美拉唑", "esomeprazole", "ppi"],
    "银杏叶提取物": ["银杏叶提取物", "银杏", "ginkgo"],
}


def _is_meaningful_text(value: str | None) -> bool:
    text = str(value or "").strip()
    if not text:
        return False
    lowered = text.lower()
    if lowered in {"-", "--", "none", "null", "n/a", "na", "unknown", "未提取", "无"}:
        return False
    return True


def _max_risk(base: str | None, candidate: str | None) -> str | None:
    left = str(base or "").lower()
    right = str(candidate or "").lower()
    if left not in RISK_ORDER:
        return right or base
    if right not in RISK_ORDER:
        return left or candidate
    return left if RISK_ORDER[left] >= RISK_ORDER[right] else right


def _evidence_payload(evidence: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "doc_title": item.get("doc_title"),
            "doc_version": item.get("doc_version"),
            "page_no": item.get("page_no"),
            "paragraph_id": item.get("paragraph_id"),
            "quote_text": str(item.get("quote_text") or "")[:260],
            "source_scope": item.get("source_scope"),
            "retrieval_score": item.get("retrieval_score"),
        }
        for item in evidence[:8]
    ]


def _compact(value: str | None, *, max_len: int = 80) -> str:
    text = " ".join(str(value or "").split())
    text = text.replace("|", " ")
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        return text[:max_len] + "..."
    return text


def _sanitize_llm_text(value: str | None) -> str:
    text = str(value or "")
    # Drop CoT-like wrappers leaked by some providers.
    text = re.sub(r"<think>[\s\S]*?</think>", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"</?think>", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"^\s*```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```\s*$", "", text)
    return " ".join(text.split()).strip()


def _is_generic_reasoning_text(value: str | None) -> bool:
    text = str(value or "").strip()
    if not text:
        return True
    lowered = text.lower()
    has_generic = any(pattern in text for pattern in GENERIC_REASONING_PATTERNS)
    has_detail_signal = bool(
        re.search(
            r"(?:因为|由于|因此|可能导致|导致|风险|机制|禁忌|不推荐|慎用|停用|过敏|出血|肾功能|肝功能|剂量|疗程|适应证)",
            text,
            flags=re.IGNORECASE,
        )
    )
    if len(lowered) >= 28 and has_detail_signal:
        return False
    return has_generic


def _reasoning_supports_type(reasoning: str, finding_type: str) -> bool:
    text = str(reasoning or "")
    if not text:
        return False
    if finding_type == "unreasonable":
        return bool(re.search(r"(不合理|冲突|禁忌|不推荐|慎用|停用|高风险|可能导致|出血|过敏)", text))
    if finding_type == "reasonable":
        return bool(re.search(r"(合理|支持|未见冲突|可维持|可继续|获益)", text))
    if finding_type == "to_verify":
        return bool(re.search(r"(待核验|证据不足|需补充|暂不能定性|补充)", text))
    return True


def _choose_reasoning_text(
    *,
    local_reasoning: str,
    llm_reasoning: str,
    merged_type: str,
    llm_type: str,
) -> str:
    local_text = _sanitize_llm_text(local_reasoning)
    llm_text = _sanitize_llm_text(llm_reasoning)
    if not local_text:
        return llm_text
    if not llm_text:
        return local_text

    local_generic = _is_generic_reasoning_text(local_text)
    llm_generic = _is_generic_reasoning_text(llm_text)
    llm_support = _reasoning_supports_type(llm_text, merged_type)

    if merged_type == llm_type:
        if local_generic and llm_support and not llm_generic:
            return llm_text
        if llm_support:
            return llm_text
        return local_text

    if local_generic and llm_support and not llm_generic:
        return llm_text
    if llm_support and len(llm_text) >= max(26, len(local_text) // 2):
        # Keep local type/risk but use richer model explanation if it better matches the merged type.
        return llm_text
    return local_text


def _extract_medication_name(finding: dict[str, Any]) -> str:
    target = str(finding.get("target_medication") or "").strip()
    if target:
        return target
    trigger = finding.get("trigger_conditions")
    if isinstance(trigger, dict):
        # Structured dict: read fields directly
        meds = trigger.get("target_medications") or []
        if isinstance(meds, list) and meds:
            return str(meds[0]).strip()
        med_text = str(trigger.get("target_medication_text") or "").strip()
        if med_text:
            return med_text
        # Fall through to regex on stringified values
        trigger_items = [str(v) for v in trigger.values() if v]
    else:
        trigger_items = [str(item or "") for item in (trigger or [])]
    for text in trigger_items:
        match = re.search(r"(?:病历用药|用药)\s*[=:：]\s*([^\s；;，,]+)", text)
        if match:
            return match.group(1).strip()
        related = re.search(r"(?:关联用药|目标用药)\s*[=:：]\s*([^\n；;]+)", text)
        if related:
            values = [part.strip() for part in re.split(r"[、,，/]", related.group(1)) if part.strip()]
            if values:
                return values[0]
    return ""


def _extract_finding_subject(finding: dict[str, Any]) -> str:
    subject = _compact(str(finding.get("finding_subject") or ""), max_len=56)
    if subject:
        return subject

    medication = _extract_medication_name(finding)
    if medication:
        return medication

    trigger = finding.get("trigger_conditions")
    if isinstance(trigger, dict):
        title = str(trigger.get("title") or "").strip()
        if title:
            return _compact(title, max_len=56)
        trigger_items = [str(v) for v in trigger.values() if v]
    else:
        trigger_items = [str(item or "") for item in (trigger or [])]
    for text in trigger_items:
        checkpoint = re.search(r"(?:检查点|条件)\s*[=:：]\s*([^\n；;]{2,80})", text)
        if checkpoint:
            return _compact(checkpoint.group(1), max_len=56)
    return "该检查点"


def _medication_aliases(medication: str) -> list[str]:
    name = str(medication or "").strip()
    if not name:
        return []
    for canonical, aliases in MEDICATION_ALIASES.items():
        if name == canonical or name in aliases:
            return aliases[:6]
    return [name]


def _is_medication_like(value: str) -> bool:
    text = str(value or "").strip()
    if not text:
        return False
    if any(token in text for token in ["检查点", "策略", "匹配", "证据", "摘要", "风险", "病因", "分型", "规则"]):
        return False
    if text in MEDICATION_ALIASES:
        return True
    return bool(
        re.search(
            r"(?:片|胶囊|注射|他汀|沙坦|洛尔|普利|地平|拉唑|霉素|头孢|肝素|华法林|沙班|加群|替格瑞洛|阿司匹林|氯吡格雷)",
            text,
        )
    )


def _evidence_reasoning_notes(evidence: list[dict[str, Any]]) -> tuple[str, str]:
    case = next((item for item in evidence if str(item.get("source_scope") or "").lower() == "case"), None)
    kb_items = [item for item in evidence if str(item.get("source_scope") or "").lower() == "kb"]

    case_note = ""
    if case:
        case_note = (
            f"病历证据：{_compact(str(case.get('doc_title') or '病历'))} "
            f"p.{case.get('page_no') if case.get('page_no') is not None else '-'} "
            f"{_compact(str(case.get('quote_text') or ''), max_len=72)}"
        )

    kb_note = ""
    if kb_items:
        segments: list[str] = []
        seen_docs: set[str] = set()
        for item in kb_items:
            title = _compact(str(item.get("doc_title") or "指南"), max_len=42)
            doc_key = title.lower()
            if doc_key in seen_docs:
                continue
            seen_docs.add(doc_key)
            page = item.get("page_no")
            segments.append(
                f"{title} p.{page if page is not None else '-'} {_compact(str(item.get('quote_text') or ''), max_len=56)}"
            )
            if len(segments) >= 2:
                break
        if segments:
            kb_note = f"指南证据：{'；'.join(segments)}"
    return case_note, kb_note


def _split_trigger_segments(raw_items: list[Any]) -> list[str]:
    output: list[str] = []
    seen: set[str] = set()
    for raw in raw_items or []:
        text = str(raw or "").replace("\r\n", "\n").replace("|", "；").replace("｜", "；").strip()
        if not text:
            continue
        for segment in re.split(r"[；;\n]+", text):
            item = segment.strip()
            if not item or item in seen:
                continue
            seen.add(item)
            output.append(item)
    return output


def _trigger_kv_pairs(trigger_conditions: list[Any]) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for segment in _split_trigger_segments(trigger_conditions):
        match = re.match(r"^([^=：:]{1,24})[=：:]\s*(.+)$", segment)
        if match:
            key = match.group(1).strip()
            value = match.group(2).strip()
            if key and value:
                pairs.append((key, value))
    return pairs


def _pick_best_case_evidence(evidence: list[dict[str, Any]], subject: str) -> dict[str, Any] | None:
    case_items = [item for item in evidence if str(item.get("source_scope") or "").lower() == "case"]
    if not case_items:
        return None

    subject_tokens: list[str] = []
    if _is_meaningful_text(subject):
        subject_tokens = [token for token in re.split(r"[、,，/ ]+", str(subject)) if token]

    def _score(item: dict[str, Any]) -> float:
        score = float(item.get("retrieval_score") or 0.0)
        quote = str(item.get("quote_text") or "")
        if any(token and token in quote for token in subject_tokens):
            score += 1.2
        if re.search(r"(过敏|出血|黑便|呕血|禁忌|不推荐|慎用|肝功能|肾功能|肌酐|低密度|ldl)", quote, flags=re.IGNORECASE):
            score += 0.6
        return score

    return max(case_items, key=_score)


def _pick_best_kb_evidence(evidence: list[dict[str, Any]], medication: str) -> dict[str, Any] | None:
    kb_items = [item for item in evidence if str(item.get("source_scope") or "").lower() == "kb"]
    if not kb_items:
        return None

    med_aliases = [token.lower() for token in _medication_aliases(medication)]

    def _score(item: dict[str, Any]) -> float:
        score = float(item.get("retrieval_score") or 0.0)
        quote = str(item.get("quote_text") or "")
        lowered = quote.lower()
        if med_aliases and any(token in lowered for token in med_aliases):
            score += 1.2
        if re.search(r"(禁忌|不推荐|慎用|避免|停用|适应证|疗程|剂量|推荐)", quote, flags=re.IGNORECASE):
            score += 0.8
        return score

    return max(kb_items, key=_score)


def _first_trigger_value(trigger_pairs: list[tuple[str, str]], keys: tuple[str, ...]) -> str:
    key_set = set(keys)
    for key, value in trigger_pairs:
        if key in key_set and _is_meaningful_text(value):
            return str(value).strip()
    return ""


def _extract_case_condition(trigger_pairs: list[tuple[str, str]], case_item: dict[str, Any] | None) -> str:
    preferred = _first_trigger_value(
        trigger_pairs,
        ("病程摘要", "主诉", "诊断摘要", "临床表现", "合并症", "检查点", "条件"),
    )
    if preferred:
        return _compact(preferred, max_len=100)
    if case_item:
        quote = str(case_item.get("quote_text") or "")
        if _is_meaningful_text(quote):
            return _compact(quote, max_len=100)
    return ""


def _extract_case_regimen(
    finding: dict[str, Any],
    trigger_pairs: list[tuple[str, str]],
    case_item: dict[str, Any] | None,
) -> str:
    preferred = _first_trigger_value(
        trigger_pairs,
        ("病历用药", "关联用药", "用药概览", "目标用药", "当前用药"),
    )
    if preferred:
        return _compact(preferred, max_len=100)

    related = [str(item).strip() for item in finding.get("related_medications") or [] if str(item).strip()]
    target = _extract_medication_name(finding)
    regimen_items: list[str] = []
    if target:
        regimen_items.append(target)
    for med in related:
        if med and med not in regimen_items:
            regimen_items.append(med)
    if regimen_items:
        return _compact("、".join(regimen_items), max_len=100)

    if case_item:
        quote = str(case_item.get("quote_text") or "")
        med_hint = re.search(r"(?:用药|给予|予以|口服|静滴|静注|bid|qd)[^。；;\n]{2,90}", quote, flags=re.IGNORECASE)
        if med_hint:
            return _compact(med_hint.group(0), max_len=100)
    return ""


def _extract_guideline_clause(kb_item: dict[str, Any] | None) -> str:
    if not kb_item:
        return ""
    title = _compact(str(kb_item.get("doc_title") or "指南"), max_len=56)
    page = kb_item.get("page_no")
    quote = _compact(str(kb_item.get("quote_text") or ""), max_len=110)
    return f"{title} p.{page if page is not None else '-'}：{quote}".strip()


def _build_conflict_point(
    finding: dict[str, Any],
    local_result: dict[str, Any],
    case_condition: str,
    case_regimen: str,
    guideline_clause: str,
    analysis_reason: str,
) -> str:
    finding_type = str(finding.get("finding_type") or "")
    subject = _extract_finding_subject(finding)
    medication = _extract_medication_name(finding)
    base_reason = _compact(str(local_result.get("reasoning_path") or ""), max_len=120)
    analysis_text = _compact(_sanitize_llm_text(analysis_reason), max_len=220)
    merged_text = analysis_text or base_reason

    combined = f"{case_condition} {case_regimen} {guideline_clause}".lower()
    mechanism = _infer_risk_mechanism(combined)

    if finding_type == "unreasonable":
        condition_text = case_condition or "病程存在风险信号"
        regimen_text = case_regimen or medication or subject
        clause_text = guideline_clause or "相关指南条款"
        if merged_text and not _is_generic_reasoning_text(merged_text):
            output = merged_text
            if clause_text not in output and not re.search(r"(指南|条款|不推荐|禁忌|慎用|避免|停用)", output):
                output = f"{output} 与“{clause_text}”存在冲突。"
            need_mechanism = False
            if re.search(r"(出血|黑便|呕血|潜血)", combined) and not re.search(r"(出血|止血|再出血)", output):
                need_mechanism = True
            elif re.search(r"(过敏)", combined) and not re.search(r"(过敏|超敏)", output):
                need_mechanism = True
            elif not re.search(r"(可能导致|导致|机制)", output):
                need_mechanism = True
            if need_mechanism:
                output = f"{output} {mechanism}"
            return output
        return f"病历提示“{condition_text}”，当前方案“{regimen_text}”与指南“{clause_text}”不一致。{mechanism}"

    if finding_type == "reasonable":
        condition_text = case_condition or subject
        regimen_text = case_regimen or medication or subject
        clause_text = guideline_clause or "相关指南条款"
        return f"病历“{condition_text}”与方案“{regimen_text}”可被指南“{clause_text}”支持，当前未见直接冲突。"

    if finding_type == "to_verify":
        condition_text = case_condition or subject
        regimen_text = case_regimen or medication or subject
        if guideline_clause:
            return f"病历“{condition_text}”与方案“{regimen_text}”需与“{guideline_clause}”进一步核验关键指标后定性。"
        return f"病历“{condition_text}”与方案“{regimen_text}”仍缺少直接指南条款支撑，暂不能定性。"

    return base_reason or "当前证据链不足，暂无法输出稳定冲突判定。"


def _infer_risk_mechanism(combined_text: str) -> str:
    combined = str(combined_text or "").lower()
    if re.search(r"(过敏)", combined):
        return "患者有过敏背景，继续使用相关药物可诱发超敏反应并带来严重安全风险。"
    has_bleed = bool(re.search(r"(出血|黑便|呕血|潜血)", combined))
    has_antithrombotic = bool(re.search(r"(阿司匹林|氯吡格雷|替格瑞洛|替罗非班|肝素|华法林|沙班|抗栓|双抗)", combined))
    if has_bleed and has_antithrombotic:
        return "在出血风险阶段继续强化抗栓会进一步抑制止血，增加持续出血和再出血风险。"
    has_low_ldl = bool(re.search(r"(ldl|低密度|偏低)", combined))
    has_intense_lipid = bool(re.search(r"(pcsk9|依洛尤单抗|阿利西尤单抗|他汀)", combined))
    if has_low_ldl and has_intense_lipid:
        return "在 LDL 已偏低时继续强化降脂可能带来过度治疗风险，获益与风险比需重新评估。"
    if re.search(r"(禁忌|不推荐|慎用|避免|停用)", combined):
        return "该方案与指南禁忌/不推荐条款直接冲突，可能增加严重不良反应并影响预后。"
    return "当前病情与用药策略匹配度不足，存在疗效不足或不良反应上升的风险。"


def _build_plain_explanation(
    *,
    finding_type: str,
    subject: str,
    case_condition: str,
    case_regimen: str,
    guideline_clause: str,
    conflict_point: str,
    analysis_reason: str,
) -> str:
    reason = _sanitize_llm_text(analysis_reason)
    conflict = _sanitize_llm_text(conflict_point)
    condition_text = case_condition or "当前病情信息"
    regimen_text = case_regimen or subject
    clause_text = guideline_clause or "相关指南条款"
    mechanism = _infer_risk_mechanism(f"{condition_text} {regimen_text} {clause_text}")

    if finding_type == "unreasonable":
        llm_hint = ""
        if reason and not _is_generic_reasoning_text(reason):
            llm_hint = _compact(reason, max_len=88)
        elif conflict:
            llm_hint = _compact(conflict, max_len=88)

        summary = (
            f"病历里已出现“{condition_text}”，但当前仍在使用“{regimen_text}”。"
            f"指南“{clause_text}”不支持这种用法，所以判定不合理。{mechanism}"
        )
        if llm_hint and llm_hint not in summary and len(llm_hint) <= 48:
            summary = f"{summary}（LLM要点：{llm_hint}）"
        return summary

    if finding_type == "reasonable":
        return (
            f"病历情况“{condition_text}”与当前方案“{regimen_text}”总体符合“{clause_text}”的要求，"
            "目前看获益与风险可接受。"
        )

    if finding_type == "to_verify":
        return (
            f"现有证据还不足以判断“{regimen_text}”是否真正适合当前“{condition_text}”，"
            f"需要补充与“{clause_text}”直接对应的关键指标后再定性。"
        )

    return "当前信息不足，暂无法给出稳定的人话解释。"


def _compose_structured_reasoning(
    finding: dict[str, Any],
    evidence: list[dict[str, Any]],
    local_result: dict[str, Any],
    case_note: str,
    kb_note: str,
    original_reasoning: str,
) -> str:
    subject = _extract_finding_subject(finding)
    finding_type = str(finding.get("finding_type") or "")
    label = FINDING_LABEL.get(finding_type, finding_type or "待核验")
    medication = _extract_medication_name(finding)

    trigger_pairs = _trigger_kv_pairs(finding.get("trigger_conditions") or [])
    case_item = _pick_best_case_evidence(evidence, subject)
    kb_item = _pick_best_kb_evidence(evidence, medication)

    case_condition = _extract_case_condition(trigger_pairs, case_item)
    case_regimen = _extract_case_regimen(finding, trigger_pairs, case_item)
    guideline_clause = _extract_guideline_clause(kb_item)
    conflict_point = _build_conflict_point(
        finding,
        local_result,
        case_condition,
        case_regimen,
        guideline_clause,
        original_reasoning,
    )
    plain_explanation = _build_plain_explanation(
        finding_type=finding_type,
        subject=subject,
        case_condition=case_condition,
        case_regimen=case_regimen,
        guideline_clause=guideline_clause,
        conflict_point=conflict_point,
        analysis_reason=original_reasoning,
    )

    parts = [f"结论：{subject}判定：{label}。"]
    if _is_meaningful_text(plain_explanation):
        parts.append(f"人话解释：{_compact(plain_explanation, max_len=240)}")
    if original_reasoning:
        parts.append(f"判定依据：{original_reasoning}")
    if _is_meaningful_text(case_condition):
        parts.append(f"病历具体情况：{case_condition}")
    if _is_meaningful_text(case_regimen):
        parts.append(f"病历用药方案：{case_regimen}")
    if _is_meaningful_text(guideline_clause):
        parts.append(f"指南具体条款：{guideline_clause}")
    if _is_meaningful_text(conflict_point):
        if finding_type == "unreasonable":
            parts.append(f"冲突点：{conflict_point}")
        elif finding_type == "reasonable":
            parts.append(f"一致点：{conflict_point}")
        else:
            parts.append(f"核验点：{conflict_point}")
    if case_note:
        parts.append(case_note)
    if kb_note:
        parts.append(kb_note)
    return "\n".join(part for part in parts if str(part or "").strip()).strip()


def _normalize_text(value: str | None) -> str:
    text = " ".join(str(value or "").split())
    return text.replace("|", " ")


def _is_no_allergy_text(value: str) -> bool:
    return bool(re.search(r"(?:无|否认|未见|阴性|none)", value, flags=re.IGNORECASE))


def _max_finding_type(left: str, right: str) -> str:
    if FINDING_ORDER.get(left, 0) >= FINDING_ORDER.get(right, 0):
        return left
    return right


def _medication_class_tokens(medication: str) -> list[str]:
    name = str(medication or "").strip()
    if not name:
        return []
    if any(token in name for token in ["阿司匹林", "氯吡格雷", "替格瑞洛", "替罗非班", "依替巴肽"]):
        return ["抗血小板", "双联抗血小板", "抗栓"]
    if any(token in name for token in ["华法林", "沙班", "达比加群", "肝素"]):
        return ["抗凝", "抗栓"]
    if any(token in name for token in ["依洛尤单抗", "阿利西尤单抗", "他汀"]):
        return ["降脂", "强化降脂"]
    if any(token in name for token in ["奥美拉唑", "泮托拉唑", "艾司奥美拉唑", "PPI", "ppi"]):
        return ["胃黏膜保护", "抑酸"]
    return []


def _kb_has_negative_signal(kb_texts: list[str], medication: str) -> bool:
    if not kb_texts:
        return False
    negative_keywords = ["禁忌", "避免", "不推荐", "慎用", "停用", "不宜", "禁用", "过敏"]
    med_aliases = [token.lower() for token in _medication_aliases(medication)]
    class_tokens = [token.lower() for token in _medication_class_tokens(medication)]
    for text in kb_texts:
        lowered = text.lower()
        has_negative = any(token in lowered for token in negative_keywords)
        if not has_negative:
            continue
        if med_aliases and any(token in lowered for token in med_aliases):
            return True
        if class_tokens and any(token in lowered for token in class_tokens):
            return True
        if not medication and has_negative:
            return True
    return False


def _assess_locally(
    finding: dict[str, Any],
    *,
    patient_facts: dict[str, Any],
    strict_mode: bool,
) -> dict[str, Any]:
    subject = _extract_finding_subject(finding)
    medication = _extract_medication_name(finding)
    medication_aliases = [token.lower() for token in _medication_aliases(medication)]
    has_specific_medication = bool(medication and medication_aliases and _is_medication_like(medication))
    evidence = finding.get("evidence") or []
    case_items = [item for item in evidence if str(item.get("source_scope") or "").lower() == "case"]
    kb_items = [item for item in evidence if str(item.get("source_scope") or "").lower() == "kb"]
    case_texts = [_normalize_text(item.get("quote_text")) for item in case_items]
    kb_texts = [_normalize_text(item.get("quote_text")) for item in kb_items]
    joined_case = " ".join(case_texts).lower()
    joined_kb = " ".join(kb_texts).lower()
    case_hint = _compact(case_texts[0] if case_texts else "", max_len=88)
    kb_hint = _compact(kb_texts[0] if kb_texts else "", max_len=88)

    known_allergies = _normalize_text(str(patient_facts.get("known_allergies") or ""))
    allergy_hit = bool(
        medication
        and known_allergies
        and not _is_no_allergy_text(known_allergies)
        and any(token in known_allergies.lower() for token in medication_aliases)
    )
    flags = patient_facts.get("clinical_flags") or {}
    has_bleed = bool(flags.get("has_gi_bleed_signal")) or any(
        token in joined_case for token in ["消化道出血", "潜血阳性", "咖啡渣", "黑便", "呕血"]
    )
    has_dual_antiplatelet = bool(
        ("阿司匹林" in joined_case and "氯吡格雷" in joined_case)
        or ("阿司匹林" in joined_case and "替格瑞洛" in joined_case)
        or ("双联抗血小板" in joined_case)
    )
    has_intensity_risk = bool(flags.get("has_antiplatelet_intensity_risk")) or has_dual_antiplatelet or (
        ("阿司匹林" in joined_case and "氯吡格雷" in joined_case and "替罗非班" in joined_case)
    )
    has_low_ldl = bool(flags.get("has_low_ldl_signal"))

    has_case = bool(case_items)
    has_kb = bool(kb_items)
    kb_specific = bool(medication_aliases and any(token in joined_kb for token in medication_aliases))
    kb_negative = _kb_has_negative_signal(kb_texts, medication)
    is_antiplatelet = bool(any(token in medication for token in ["阿司匹林", "氯吡格雷", "替格瑞洛"]))
    is_gp = bool(any(token in medication for token in ["替罗非班", "依替巴肽"]))
    is_pcsk9 = bool(any(token in medication for token in ["依洛尤单抗", "阿利西尤单抗"]))
    is_ppi = bool(any(token in medication for token in ["拉唑", "PPI", "ppi"]))
    is_adjunct_bleed = bool(any(token in medication for token in ["银杏", "丹参", "血塞通", "红花"]))

    if allergy_hit or kb_negative:
        if allergy_hit:
            reasoning = (
                f"病历显示“{known_allergies}”且当前方案包含“{medication or subject}”；"
                "继续使用可能诱发超敏反应，属于高风险禁忌情形。"
            )
        else:
            reasoning = (
                f"病历提示“{case_hint or '存在高风险临床背景'}”，指南条款提示“{kb_hint or '该情形不推荐继续当前方案'}”；"
                f"当前“{medication or subject}”与条款冲突，存在明确安全风险。"
            )
        return {
            "finding_type": "unreasonable",
            "risk_level": "high",
            "reasoning_path": reasoning,
            "recommendation": f"请立即复核“{subject}”对应适应证、禁忌证及替代方案，并评估停药/换药。",
            "confidence_score": 0.86 if allergy_hit else 0.76,
        }

    if has_specific_medication and (is_antiplatelet or is_gp or is_adjunct_bleed) and has_bleed and has_intensity_risk:
        return {
            "finding_type": "unreasonable",
            "risk_level": "high",
            "reasoning_path": (
                f"病历存在出血信号（{case_hint or '如黑便/潜血阳性'}）且抗栓强度偏高；"
                f"当前“{medication}”继续使用会进一步抑制止血，增加持续出血与再出血风险。"
            ),
            "recommendation": "建议先处理出血风险并降阶抗栓，优先明确单抗重启时机并全程合并PPI。",
            "confidence_score": 0.82,
        }

    if has_specific_medication and is_pcsk9 and has_low_ldl:
        return {
            "finding_type": "to_verify",
            "risk_level": "medium",
            "reasoning_path": f"病历存在 LDL 偏低信号，当前“{medication}”强化降脂指征需补充证据链。",
            "recommendation": "请补充既往血脂与阶梯治疗失败证据，再决定是否继续使用 PCSK9 抑制剂。",
            "confidence_score": 0.72,
        }

    if has_specific_medication and is_ppi and has_bleed:
        return {
            "finding_type": "reasonable",
            "risk_level": "medium",
            "reasoning_path": f"出血风险背景下使用“{medication}”进行胃黏膜保护具有合理性。",
            "recommendation": "建议与抗栓重启策略联动，明确PPI疗程并监测再出血风险。",
            "confidence_score": 0.78,
        }

    if not has_case or not has_kb:
        return {
            "finding_type": "to_verify",
            "risk_level": "medium",
            "reasoning_path": "证据链不完整（病历证据或知识库证据缺失），暂不能给出稳定合理性结论。",
            "recommendation": "请补充完整病历关键信息并确保命中对应指南条文后重跑。",
            "confidence_score": 0.54,
        }

    if has_specific_medication and medication and not kb_specific:
        if strict_mode and len(kb_items) < 1:
            return {
                "finding_type": "to_verify",
                "risk_level": "medium",
                "reasoning_path": f"知识库证据未直接命中“{medication}”条文，当前需补充更直接的指南条款。",
                "recommendation": f"请检索并引用与“{medication}”直接相关的指南条款（适应证/禁忌证/剂量/疗程）。",
                "confidence_score": 0.56,
            }
        return {
            "finding_type": "reasonable",
            "risk_level": "medium",
            "reasoning_path": f"知识库证据为同病种通用条文，未直接点名“{medication}”，当前暂按相容性判定为合理并建议继续复核。",
            "recommendation": f"维持当前方案，同时补充“{medication}”专属指南条款以提高结论确定性。",
            "confidence_score": 0.64,
        }

    if strict_mode and len(kb_items) < 1:
        return {
            "finding_type": "to_verify",
            "risk_level": "medium",
            "reasoning_path": "严格模式下缺少稳定指南证据，暂列待核验。",
            "recommendation": "请补充指南证据后重跑。",
            "confidence_score": 0.56,
        }

    if has_specific_medication:
        return {
            "finding_type": "reasonable",
            "risk_level": "medium",
            "reasoning_path": f"病历证据与指南证据均已覆盖，当前“{medication}”未发现直接冲突信号。",
            "recommendation": f"可维持{medication}方案，并持续监测疗效与不良反应。",
            "confidence_score": 0.72,
        }

    return {
        "finding_type": "to_verify" if strict_mode else "reasonable",
        "risk_level": "medium",
        "reasoning_path": f"病历与指南证据可覆盖“{subject}”，但仍需按规则检查点完成最终核验。",
        "recommendation": f"请围绕“{subject}”补齐关键证据后确认最终结论与调整路径。",
        "confidence_score": 0.68 if strict_mode else 0.72,
    }


def _merge_assessment(
    *,
    current_type: str,
    current_risk: str,
    local_result: dict[str, Any],
    llm_result: dict[str, Any] | None,
) -> dict[str, Any]:
    local_type = str(local_result.get("finding_type") or "to_verify")
    local_risk = str(local_result.get("risk_level") or "medium")

    if not llm_result:
        merged_type = local_type
        if current_type == "unreasonable":
            merged_type = "unreasonable"
        if current_type == "insufficient_info":
            merged_type = "insufficient_info"
        merged_risk = merge_risk(current_risk, local_risk, "")
        return {
            "finding_type": merged_type,
            "risk_level": merged_risk,
            "reasoning_path": local_result.get("reasoning_path"),
            "recommendation": local_result.get("recommendation"),
            "confidence_score": local_result.get("confidence_score"),
        }

    llm_type = str(llm_result.get("finding_type") or "to_verify")
    llm_risk = str(llm_result.get("risk_level") or "medium")

    merged_type = llm_type if llm_type != "to_verify" else local_type
    # Do not downgrade high-risk local findings to "reasonable" only by model preference.
    if local_type in {"to_verify", "unreasonable"} and local_risk == "high" and llm_type == "reasonable":
        merged_type = local_type
    if local_type == "unreasonable":
        merged_type = "unreasonable"
    if current_type == "unreasonable":
        merged_type = "unreasonable"
    if current_type == "insufficient_info":
        merged_type = "insufficient_info"

    merged_risk = merge_risk(current_risk, local_risk, llm_risk)

    llm_reasoning = _sanitize_llm_text(llm_result.get("reasoning_path"))
    llm_recommendation = _sanitize_llm_text(llm_result.get("recommendation"))
    local_reasoning = str(local_result.get("reasoning_path") or "").strip()
    local_recommendation = str(local_result.get("recommendation") or "").strip()
    reasoning = _choose_reasoning_text(
        local_reasoning=local_reasoning,
        llm_reasoning=llm_reasoning,
        merged_type=merged_type,
        llm_type=llm_type,
    )
    if merged_type != llm_type and local_recommendation:
        recommendation = local_recommendation
    else:
        recommendation = llm_recommendation or local_recommendation
    confidence = llm_result.get("confidence_score")
    if confidence is None:
        confidence = local_result.get("confidence_score")

    return {
        "finding_type": merged_type,
        "risk_level": merged_risk,
        "reasoning_path": reasoning,
        "recommendation": recommendation,
        "confidence_score": confidence,
    }


def assess_findings_with_llm(state: GraphState) -> GraphState:
    settings = get_settings()
    patient_facts = state.get("patient_facts", {})
    runtime_opts = state.get("runtime_options", {}) or {}
    strict_mode = bool(runtime_opts.get("strict_mode", True))
    document_profile = patient_facts.get("document_profile") or {}
    diagnoses = patient_facts.get("diagnoses") or document_profile.get("diagnoses") or []
    remote_calls = 0

    for finding in state.get("findings", []):
        # Platform reasoning_units findings already have structured reasoning —
        # skip LLM re-assessment to preserve the original reasoning_path.
        if is_finding_skippable_for_llm_assess(finding):
            continue
        evidence = finding.get("evidence") or []
        if not evidence:
            continue

        current_type = str(finding.get("finding_type") or "to_verify")
        current_risk = str(finding.get("risk_level") or "medium")
        # Phase 2: LLM assessment first, safety guard only upgrades risk
        context = {
            "run_id": state.get("run_id"),
            "llm_config_version": state.get("llm_config_version"),
            "strict_mode": strict_mode,
            "review_types": state.get("review_types", []),
            "patient_summary": {
                "chief_complaint": patient_facts.get("chief_complaint"),
                "known_allergies": patient_facts.get("known_allergies"),
                "comorbidities": patient_facts.get("comorbidities") or [],
                "diagnoses": diagnoses[:12],
            },
            "finding": {
                "finding_id": finding.get("finding_id"),
                "target_medication": finding.get("target_medication"),
                "finding_subject": finding.get("finding_subject"),
                "related_medications": finding.get("related_medications") or [],
                "trigger_conditions": finding.get("trigger_conditions") or [],
                "reasoning_path": finding.get("reasoning_path"),
                "recommendation": finding.get("recommendation"),
                "existing_finding_type": finding.get("finding_type"),
                "existing_risk_level": finding.get("risk_level"),
            },
            "evidence": _evidence_payload(evidence),
        }

        llm_result: dict[str, Any] | None = None
        try:
            llm_result, llm_meta = llm_assess_medication_finding(context)
            state.setdefault("llm_events", []).append(llm_meta)
            remote_calls += 1
        except Exception as exc:  # noqa: BLE001
            state.setdefault("llm_events", []).append(
                {
                    "task": "assess_medication_finding",
                    "llm_mode": "safety_guard_fallback",
                    "remote_error": f"{type(exc).__name__}: {str(exc)[:240]}",
                }
            )

        # Safety guard: only checks allergy/contraindication — can upgrade risk but not downgrade
        local_result = _assess_locally(finding, patient_facts=patient_facts, strict_mode=strict_mode)

        merged = _merge_assessment(
            current_type=current_type,
            current_risk=current_risk,
            local_result=local_result,
            llm_result=llm_result,
        )

        finding["finding_type"] = merged["finding_type"]
        finding["risk_level"] = merged["risk_level"]
        finding["reasoning_path"] = merged["reasoning_path"] or finding.get("reasoning_path")
        finding["recommendation"] = merged["recommendation"] or finding.get("recommendation")
        if merged.get("confidence_score") is not None:
            finding["confidence_score"] = float(merged["confidence_score"])

        subject = _extract_finding_subject(finding)
        case_note, kb_note = _evidence_reasoning_notes(evidence)
        original_reasoning = _compact(_sanitize_llm_text(str(finding.get("reasoning_path") or "")), max_len=220)

        finding["reasoning_path"] = _compose_structured_reasoning(
            finding,
            evidence,
            local_result,
            case_note,
            kb_note,
            original_reasoning,
        )

        recommendation = _compact(_sanitize_llm_text(str(finding.get("recommendation") or "")), max_len=200)
        if not recommendation:
            if str(finding.get("finding_type") or "") == "unreasonable":
                recommendation = f"请立即复核“{subject}”的适应证/禁忌证与当前病程，并依据指南调整方案。"
            elif str(finding.get("finding_type") or "") == "reasonable":
                recommendation = f"当前可按“{subject}”继续执行，建议按指南持续监测疗效与不良反应。"
            else:
                recommendation = f"请补充“{subject}”相关关键医疗文档信息与指南证据后重新运行分析。"
        finding["recommendation"] = recommendation

    guardrails_override = runtime_opts.get("enable_guardrails")
    if guardrails_override is None:
        guardrails_enabled = bool(getattr(settings, "guardrails_enabled", False))
    else:
        guardrails_enabled = bool(guardrails_override)

    if guardrails_enabled and state.get("findings"):
        try:
            state["findings"] = apply_output_guardrails(state.get("findings") or [], state)
            summary = summarize_guardrail_results(state["findings"])
            if int(summary.get("total_warnings") or 0) > 0:
                state.setdefault("warnings", []).append(
                    {
                        "node": "assess_findings",
                        "type": "guardrails_applied",
                        "severity": "medium",
                        "message": (
                            f"guardrails flagged {summary.get('findings_with_warnings', 0)} findings "
                            f"({summary.get('total_warnings', 0)} warnings)"
                        ),
                        "summary": summary,
                    }
                )
        except Exception as exc:  # noqa: BLE001
            state.setdefault("warnings", []).append(
                {
                    "node": "assess_findings",
                    "type": "guardrails_failed",
                    "severity": "low",
                    "message": f"guardrails execution failed: {type(exc).__name__}",
                }
            )

    return state
