"""Structured reasoning composer.

Extracted from assess_findings_with_llm.py so that bind_evidence.py can
rewrite raw LLM reasoning_path into structured sections consumed by
the doctor report and frontend display.
"""
from __future__ import annotations

import re
from typing import Any

from app.constants.medication_constants import MEDICATION_ALIASES


FINDING_LABEL = {
    "reasonable": "合理",
    "unreasonable": "不合理",
    "to_verify": "待核验",
    "insufficient_info": "信息不足",
}

GENERIC_REASONING_PATTERNS = (
    "病历与指南证据提示",
    "证据链不完整",
    "当前证据仍不足",
    "未发现直接冲突",
    "需补充",
    "暂不能给出稳定",
    "暂列待核验",
)


# ─── Text utilities ──────────────────────────────────────────────────

def _compact(value: str | None, *, max_len: int = 80) -> str:
    text = " ".join(str(value or "").split())
    text = text.replace("|", " ")
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        return text[:max_len] + "..."
    return text


def _is_meaningful_text(value: str | None) -> bool:
    text = str(value or "").strip()
    if not text:
        return False
    lowered = text.lower()
    if lowered in {"-", "--", "none", "null", "n/a", "na", "unknown", "未提取", "无"}:
        return False
    return True


def _sanitize_llm_text(value: str | None) -> str:
    text = str(value or "")
    text = re.sub(r"<think>[\s\S]*?</think>", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"</?think>", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"^\s*```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```\s*$", "", text)
    return " ".join(text.split()).strip()


def _is_generic_reasoning_text(value: str | None) -> bool:
    text = str(value or "").strip()
    if not text:
        return True
    has_generic = any(pattern in text for pattern in GENERIC_REASONING_PATTERNS)
    has_detail_signal = bool(
        re.search(
            r"(?:因为|由于|因此|可能导致|导致|风险|机制|禁忌|不推荐|慎用|停用|过敏|出血|肾功能|肝功能|剂量|疗程|适应证)",
            text,
            flags=re.IGNORECASE,
        )
    )
    if len(text) >= 28 and has_detail_signal:
        return False
    return has_generic


# ─── Extractors ──────────────────────────────────────────────────────

def _extract_medication_name(finding: dict[str, Any]) -> str:
    target = str(finding.get("target_medication") or "").strip()
    if target:
        return target
    for item in finding.get("trigger_conditions", []) or []:
        text = str(item or "")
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
    for item in finding.get("trigger_conditions", []) or []:
        text = str(item or "")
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


# ─── Evidence helpers ────────────────────────────────────────────────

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


def _first_trigger_value(trigger_pairs: list[tuple[str, str]], keys: tuple[str, ...]) -> str:
    key_set = set(keys)
    for key, value in trigger_pairs:
        if key in key_set and _is_meaningful_text(value):
            return str(value).strip()
    return ""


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


# ─── Section extractors ──────────────────────────────────────────────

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


# ─── Risk mechanism ──────────────────────────────────────────────────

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


# ─── Conflict / alignment / plain explanation builders ───────────────

def _build_conflict_point(
    finding: dict[str, Any],
    case_condition: str,
    case_regimen: str,
    guideline_clause: str,
    original_reasoning: str,
) -> str:
    finding_type = str(finding.get("finding_type") or "")
    subject = _extract_finding_subject(finding)
    medication = _extract_medication_name(finding)
    analysis_text = _compact(_sanitize_llm_text(original_reasoning), max_len=220)

    combined = f"{case_condition} {case_regimen} {guideline_clause}".lower()
    mechanism = _infer_risk_mechanism(combined)

    if finding_type == "unreasonable":
        condition_text = case_condition or "病程存在风险信号"
        regimen_text = case_regimen or medication or subject
        clause_text = guideline_clause or "相关指南条款"
        if analysis_text and not _is_generic_reasoning_text(analysis_text):
            output = analysis_text
            if clause_text not in output and not re.search(r"(指南|条款|不推荐|禁忌|慎用|避免|停用)", output):
                output = f"{output} 与「{clause_text}」存在冲突。"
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
        return f"病历提示「{condition_text}」，当前方案「{regimen_text}」与指南「{clause_text}」不一致。{mechanism}"

    if finding_type == "reasonable":
        condition_text = case_condition or subject
        regimen_text = case_regimen or medication or subject
        clause_text = guideline_clause or "相关指南条款"
        return f"病历「{condition_text}」与方案「{regimen_text}」可被指南「{clause_text}」支持，当前未见直接冲突。"

    if finding_type == "to_verify":
        condition_text = case_condition or subject
        regimen_text = case_regimen or medication or subject
        if guideline_clause:
            return f"病历「{condition_text}」与方案「{regimen_text}」需与「{guideline_clause}」进一步核验关键指标后定性。"
        return f"病历「{condition_text}」与方案「{regimen_text}」仍缺少直接指南条款支撑，暂不能定性。"

    return analysis_text or "当前证据链不足，暂无法输出稳定冲突判定。"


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
    condition_text = case_condition or "当前病情信息"
    regimen_text = case_regimen or subject
    clause_text = guideline_clause or "相关指南条款"
    mechanism = _infer_risk_mechanism(f"{condition_text} {regimen_text} {clause_text}")

    if finding_type == "unreasonable":
        llm_hint = ""
        if reason and not _is_generic_reasoning_text(reason):
            llm_hint = _compact(reason, max_len=88)
        elif conflict_point:
            llm_hint = _compact(conflict_point, max_len=88)

        summary = (
            f"病历里已出现「{condition_text}」，但当前仍在使用「{regimen_text}」。"
            f"指南「{clause_text}」不支持这种用法，所以判定不合理。{mechanism}"
        )
        if llm_hint and llm_hint not in summary and len(llm_hint) <= 48:
            summary = f"{summary}（LLM要点：{llm_hint}）"
        return summary

    if finding_type == "reasonable":
        return (
            f"病历情况「{condition_text}」与当前方案「{regimen_text}」总体符合「{clause_text}」的要求，"
            "目前看获益与风险可接受。"
        )

    if finding_type == "to_verify":
        return (
            f"现有证据还不足以判断「{regimen_text}」是否真正适合当前「{condition_text}」，"
            f"需要补充与「{clause_text}」直接对应的关键指标后再定性。"
        )

    return "当前信息不足，暂无法给出稳定的人话解释。"


# ─── Main entry point ────────────────────────────────────────────────

def compose_structured_reasoning(
    finding: dict[str, Any],
    evidence: list[dict[str, Any]],
) -> str:
    """Rewrite a finding's reasoning_path into structured sections.

    Produces a multi-line string with prefixed sections:
    结论 / 安全警告 / 人话解释 / 判定依据 / 病历具体情况 / 病历用药方案
    / 指南具体条款 / 冲突点|一致点|核验点 / 病历证据 / 指南证据 / 证据备注
    """
    subject = _extract_finding_subject(finding)
    finding_type = str(finding.get("finding_type") or "")
    label = FINDING_LABEL.get(finding_type, finding_type or "待核验")
    medication = _extract_medication_name(finding)
    original_reasoning = str(finding.get("reasoning_path") or "")

    trigger_pairs = _trigger_kv_pairs(finding.get("trigger_conditions") or [])
    case_item = _pick_best_case_evidence(evidence, subject)
    kb_item = _pick_best_kb_evidence(evidence, medication)

    case_condition = _extract_case_condition(trigger_pairs, case_item)
    case_regimen = _extract_case_regimen(finding, trigger_pairs, case_item)
    guideline_clause = _extract_guideline_clause(kb_item)
    conflict_point = _build_conflict_point(
        finding,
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
    case_note, kb_note = _evidence_reasoning_notes(evidence)

    # ── Build output with strict length limits for readability ──
    parts = [f"结论：{subject}判定：{label}。"]

    # Safety alert from _apply_local_assessment (highest priority — always shown first)
    safety_alert = finding.get("_safety_alert")
    if safety_alert:
        parts.append(f"安全警告：{safety_alert}")

    if _is_meaningful_text(plain_explanation):
        parts.append(f"人话解释：{_compact(plain_explanation, max_len=160)}")
    # Judgment basis: extract the meaningful core, NOT the raw 1000+ char dump
    _basis = _sanitize_llm_text(original_reasoning)
    if _basis and not _is_generic_reasoning_text(_basis):
        parts.append(f"判定依据：{_compact(_basis, max_len=150)}")
    if _is_meaningful_text(case_condition):
        parts.append(f"病历情况：{_compact(case_condition, max_len=80)}")
    if _is_meaningful_text(case_regimen):
        parts.append(f"用药方案：{_compact(case_regimen, max_len=80)}")
    if _is_meaningful_text(guideline_clause):
        parts.append(f"指南条款：{_compact(guideline_clause, max_len=120)}")
    if _is_meaningful_text(conflict_point):
        point_label = {"unreasonable": "冲突点", "reasonable": "一致点"}.get(finding_type, "核验点")
        parts.append(f"{point_label}：{_compact(conflict_point, max_len=160)}")
    if case_note:
        parts.append(f"病历证据：{_compact(case_note, max_len=100)}")
    if kb_note:
        parts.append(f"指南证据：{_compact(kb_note, max_len=120)}")

    # Evidence note from _apply_local_assessment (appended at end)
    evidence_note = finding.get("_evidence_note")
    if evidence_note:
        parts.append(f"证据备注：{evidence_note}")

    return "\n".join(part for part in parts if str(part or "").strip()).strip()

