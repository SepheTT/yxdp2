"""Post-processing for LLM-generated judgments.

Applies label normalization, trigger_evidence enforcement, and structural
constraints after the LLM produces raw judgments but before aggregation.
"""
from __future__ import annotations

import re
from typing import Any

from app.qc_verifier import _actions as rule_actions
from app.qc_verifier.er34_evaluator import evaluate_chart_qc_rule_gate_v2
from app.qc_verifier.rule_gate import (
    RuleGateVerdict,
    _NEGATION_IN_ISSUE as _RULE_GATE_NEGATION_IN_ISSUE,
    check_info_check_policy,
    check_label_rewrite_policy,
    check_rule_applicability,
    clamp_severity_confidence,
)

_NEGATION_IN_ISSUE = _RULE_GATE_NEGATION_IN_ISSUE

# Replacement map: strong issue wording → neutral wording for needs_plan
_ISSUE_TO_NEUTRAL_MAP = [
    ("判定为不合理", "存在潜在问题需进一步核实"),
    ("判定不合理", "存在潜在问题需进一步核实"),
    ("明确不合理", "存在潜在问题需进一步核实"),
    ("禁忌症冲突", "可能存在禁忌相关问题"),
    ("禁忌冲突", "可能存在禁忌相关问题"),
    ("明确不推荐", "可能不推荐使用"),
    ("严重冲突", "可能存在冲突"),
    ("用药错误", "用药方案待核实"),
    ("方案错误", "方案待核实"),
    ("必须停用", "建议评估是否需要调整"),
    ("立即停药", "建议评估是否需要调整"),
]

# Some clinical units already reason correctly in free text ("this should be
# needs_plan because the direction exists but the timing/threshold is vague"),
# but upstream parsing can still surface them as insufficient. Recover only
# these narrow plan-exists-but-not-concrete cases.
_EXPLICIT_NEEDS_PLAN_RECOVERY = re.compile(
    r"(应判\s*needs_plan|应判\s*\[?\s*needs_plan\s*\]?|应归为\s*needs_plan)",
    re.IGNORECASE,
)
_PLAN_DIRECTION_EXISTS = re.compile(
    r"(闭环方向已存在|计划已存在|已给出.*基本方向|已给出.*恢复意向|"
    r"有随访安排|有恢复意向|择期加用|待.*稳定后)",
)
_PLAN_SPECIFICITY_GAP = re.compile(
    r"(时间窗口不具体|不够具体|缺少具体.*(?:时间|门槛|节点)|"
    r"未明确具体.*(?:时间|门槛|节点)|缺乏具体.*(?:时间|门槛|节点)|"
    r"信息不够充分但非完全缺失|非完全缺失|需进一步明确)",
)


def normalize_finding_type(finding_type: str) -> str:
    """Map legacy finding_type values to the new 4-value system.

    Target enum: issue / needs_plan / ok / insufficient
    """
    mapping = {
        # Legacy values
        "reasonable": "ok",
        "unreasonable": "issue",
        "to_verify": "insufficient",
        # Previous intermediate values
        "compliant": "ok",
        "potentially_inappropriate": "issue",
        "compliant_incomplete": "needs_plan",
        "insufficient_info": "insufficient",
    }
    return mapping.get(finding_type, finding_type)


_VISIBLE_LABEL_BY_TYPE = {
    "issue": "issue",
    "needs_plan": "needs_plan",
    "ok": "pass",
    "insufficient": "insufficient",
}

_INLINE_LABEL_PATTERN = re.compile(
    r"(结论[：:]\s*\[)(issue|needs_plan|pass|insufficient|na)(\])",
    re.IGNORECASE,
)
_CONCLUSION_LABEL_PATTERN = re.compile(
    r"^\s*\[(issue|needs_plan|pass|insufficient|na)\]\s*",
    re.IGNORECASE,
)
_INSUFFICIENT_REASON_PATTERN = re.compile(r"缺失关键信息[：:]\s*([^\n]+)")
_EXTRACTION_GAP_MARKER = re.compile(r"^extraction_gap:([^:]+):(.+)$")


def _replace_visible_label(text: str, expected_label: str) -> str:
    value = str(text or "")
    if not value:
        return value
    value = _INLINE_LABEL_PATTERN.sub(
        lambda match: f"{match.group(1)}{expected_label}{match.group(3)}",
        value,
        count=1,
    )
    value = _CONCLUSION_LABEL_PATTERN.sub(f"[{expected_label}] ", value, count=1)
    return value


def _derive_insufficient_reason(finding: dict[str, Any]) -> str:
    for candidate in (
        finding.get("missing_fact"),
        finding.get("conclusion"),
        finding.get("reasoning_path"),
        finding.get("recommendation"),
    ):
        text = str(candidate or "").strip()
        if not text:
            continue
        match = _INSUFFICIENT_REASON_PATTERN.search(text)
        if match:
            return match.group(1).strip()
        cleaned = _INLINE_LABEL_PATTERN.sub("", text, count=1)
        cleaned = _CONCLUSION_LABEL_PATTERN.sub("", cleaned, count=1).strip()
        if cleaned and cleaned != "请补充完整病历关键信息后重新运行分析。":
            return cleaned[:80]
    return "关键信息缺失，暂无法形成可靠判定"


def _extraction_gap_reasons(finding: dict[str, Any]) -> list[str]:
    reasons: list[str] = []
    for raw in finding.get("missing_required_inputs") or []:
        match = _EXTRACTION_GAP_MARKER.match(str(raw or "").strip())
        if match:
            reason = match.group(2).strip()
            if reason:
                reasons.append(reason)
    return reasons


def _is_chart_qc_0519_finding(finding: dict[str, Any]) -> bool:
    dedupe_key = str(finding.get("dedupe_key") or "")
    source_unit = str(finding.get("_source_unit") or finding.get("source_unit") or "")
    rule_ref = str(finding.get("rule_ref") or "")
    return (
        dedupe_key.startswith("0519·")
        or source_unit.startswith("0519·")
        or rule_ref.startswith("0519规则")
    )


def _apply_0519_extraction_gap_surface(finding: dict[str, Any]) -> bool:
    if not _is_chart_qc_0519_finding(finding):
        return False
    reasons = _extraction_gap_reasons(finding)
    if not reasons:
        return False

    joined = "、".join(dict.fromkeys(reasons))
    summary = f"需复核：系统未能自动抽取{joined}"
    finding["conclusion"] = f"[insufficient] {summary}"[:100]
    finding["reasoning_path"] = (
        f"结论：[insufficient] {summary}。\n"
        "说明：这表示 OCR、文书识别或字段抽取没有拿到可计算字段，不应直接解读为病历原文一定缺少上述内容。"
    )
    finding["recommendation"] = finding.get("recommendation") or "请人工查看对应病历原文，或补充更稳定的字段抽取规则。"
    finding["missing_fact"] = None
    return True


def sync_finding_surface_with_type(finding: dict[str, Any]) -> None:
    """Keep visible text aligned with the final post-gate finding_type.

    The platform may reclassify a finding after LLM generation (for example
    issue -> needs_plan or needs_plan -> insufficient). When that happens we
    must also rewrite the user-visible conclusion/summary text; otherwise the
    UI can show contradictory signals such as a needs_plan badge with an
    inline `[issue]` conclusion.
    """
    if finding.get("_suppressed_by_rule_gate") is True or finding.get("suppressed_by_rule_gate") is True:
        return

    finding_type = normalize_finding_type(str(finding.get("finding_type") or "insufficient"))
    finding["finding_type"] = finding_type
    expected_label = _VISIBLE_LABEL_BY_TYPE.get(finding_type)
    if not expected_label:
        return

    if finding_type == "insufficient":
        if _apply_0519_extraction_gap_surface(finding):
            return
        reason = _derive_insufficient_reason(finding)
        summary = f"缺失关键信息：{reason[:80]}"
        original = str(finding.get("raw_reasoning_path") or "").strip()
        current = str(finding.get("reasoning_path") or "").strip()

        if not original and current and "结论：[insufficient]" not in current:
            original = current
            finding["raw_reasoning_path"] = current

        finding["conclusion"] = f"[insufficient] {summary}"[:80]
        finding["reasoning_path"] = f"结论：[insufficient] {summary}"
        return

    for field in ("conclusion", "reasoning_path"):
        text = str(finding.get(field) or "")
        if not text:
            continue
        finding[field] = _replace_visible_label(text, expected_label)


# ── Template / boilerplate detection ──────────────────────────────────

# Patterns that indicate the reasoning is just echoing a rule title, not clinical judgment
_TEMPLATE_REASONING_PATTERNS = [
    re.compile(r"^结论[:：]\s*(?:先做|场景识别)", re.MULTILINE),
    re.compile(r"判定[:：]\s*不合理[。.\s]*\s*人话解释[:：]\s*病历里已出现"),
    re.compile(r"判定[:：]\s*待核验[。.\s]*\s*人话解释[:：]\s*现有证据还不足"),
    re.compile(r"判定[:：]\s*合理[。.\s]*\s*人话解释[:：]\s*病历情况"),
]

# Template recommendation phrases
_TEMPLATE_RECOMMEND_PATTERNS = [
    re.compile(r"请立即复核.*对应适应证.*禁忌证.*替代方案"),
    re.compile(r"请围绕.*补齐关键证据后确认最终结论"),
    re.compile(r"维持当前方案.*补充.*指南条款"),
]

def _apply_insufficient_template(finding: dict[str, Any], reason: str, *, cause: str = "unclassified") -> None:
    """Unified template for degrading a finding to insufficient.

    Preserves original reasoning instead of overwriting it.
    """
    original_type = finding.get("finding_type", "")
    original_reasoning = finding.get("reasoning_path") or ""
    original_recommendation = finding.get("recommendation") or ""

    finding["finding_type"] = "insufficient"
    # Preserve original reasoning, append insufficient explanation
    if original_reasoning and "缺失关键信息" not in original_reasoning:
        finding["reasoning_path"] = f"{original_reasoning}\n\n[降级说明] 缺失关键信息：{reason}"
        finding["raw_reasoning_path"] = original_reasoning
    else:
        finding["reasoning_path"] = f"缺失关键信息：{reason}"
        finding["raw_reasoning_path"] = ""
    # Preserve original recommendation
    if original_recommendation and "请补充完整病历" not in original_recommendation:
        finding["raw_recommendation"] = original_recommendation
    else:
        finding["raw_recommendation"] = ""
    finding["recommendation"] = original_recommendation or "请补充完整病历关键信息后重新运行分析。"
    finding["risk_level"] = "low"
    finding["action_item"] = None
    finding["missing_fact"] = reason[:60]
    finding["insufficient_cause"] = cause
    if original_type and original_type != "insufficient":
        finding["degraded_from"] = original_type
    sync_finding_surface_with_type(finding)


def _apply_rule_gate_verdict(finding: dict[str, Any], verdict: RuleGateVerdict) -> None:
    """Apply a qc_verifier verdict using this module's legacy side effects."""
    if verdict.action == rule_actions.PASS_THROUGH:
        return
    if verdict.action == rule_actions.APPLY_INSUFFICIENT_TEMPLATE:
        _apply_insufficient_template(
            finding,
            verdict.reason or "信息不足",
            cause=verdict.cause or "unclassified",
        )
        if verdict.target_risk_level:
            finding["risk_level"] = verdict.target_risk_level
        return
    if verdict.action == rule_actions.UPGRADE_TO_ISSUE:
        if verdict.target_finding_type:
            finding["finding_type"] = verdict.target_finding_type
        if verdict.reclassified_from is not None:
            finding["_reclassified_from"] = verdict.reclassified_from
        return
    if verdict.action == rule_actions.DOWNGRADE_TO_NEEDS_PLAN:
        if verdict.target_finding_type:
            finding["finding_type"] = verdict.target_finding_type
        if verdict.target_risk_level:
            finding["risk_level"] = verdict.target_risk_level
        if verdict.reclassified_from is not None:
            finding["_reclassified_from"] = verdict.reclassified_from
        return
    if verdict.action == rule_actions.SANITIZE_WORDING:
        _sanitize_strong_issue_wording(finding)
        return
    if verdict.action == rule_actions.SET_RISK_LEVEL:
        if verdict.target_risk_level:
            finding["risk_level"] = verdict.target_risk_level
        return
    if verdict.action == rule_actions.CLAMP_CONFIDENCE_FLOOR:
        if verdict.confidence_floor is not None:
            finding["confidence_score"] = verdict.confidence_floor
        return
    if verdict.action == rule_actions.TAG_INSUFFICIENT_INDICATOR:
        finding["_insufficient_indicator"] = True
        return
    if verdict.action == rule_actions.SUPPRESS:
        finding["verifier_status"] = "suppressed"
        finding["status"] = "na"
        finding["suppressed_reason"] = verdict.suppressed_reason or verdict.cause
        finding["_suppressed_by_rule_gate"] = True
        finding["suppressed_by_rule_gate"] = True
        finding["pre_suppress_finding_type"] = finding.get("finding_type")
        finding["suppressed_original_reasoning_path"] = finding.get("reasoning_path")
        finding["suppressed_original_conclusion"] = finding.get("conclusion")
        finding["suppressed_original_recommendation"] = finding.get("recommendation")
        finding["blocked"] = False
        return
    raise ValueError(f"unsupported rule gate action for finding_postprocess: {verdict.action}")


# Clinical fact keywords — if reasoning contains NONE of these, it's likely a template
_CLINICAL_FACT_KEYWORDS = re.compile(
    r"(Hb|血红蛋白|血小板|PLT|INR|APTT|潜血|NIHSS|DSA|CTA|MRA|MRI|CT|"
    r"出血|梗死|房颤|AF|心电|溶栓|取栓|支架|球囊|PCI|CABG|"
    r"mg|ml|mmol|μmol|U/L|g/L|"
    r"阿司匹林|氯吡格雷|华法林|利伐沙班|达比加群|替罗非班|肝素|"
    r"他汀|瑞舒伐|阿托伐|洛伐|"
    r"奥美拉唑|泮托拉唑|埃索美拉唑|雷贝拉唑|PPI|"
    r"\d{4}[-/]\d{1,2}[-/]\d{1,2})",  # dates
    re.IGNORECASE,
)


def _is_template_reasoning(finding: dict[str, Any]) -> bool:
    """Detect if reasoning is template regurgitation rather than real clinical judgment."""
    reasoning = str(finding.get("reasoning_path") or "").strip()
    recommendation = str(finding.get("recommendation") or "").strip()

    if not reasoning and not recommendation:
        return True  # Empty = definitely template/useless

    # Check if reasoning matches template patterns
    for pat in _TEMPLATE_REASONING_PATTERNS:
        if pat.search(reasoning):
            # Also check: does reasoning contain ANY clinical fact keywords?
            if not _CLINICAL_FACT_KEYWORDS.search(reasoning):
                return True

    # Check if recommendation matches template patterns
    for pat in _TEMPLATE_RECOMMEND_PATTERNS:
        if pat.search(recommendation):
            # Recommendation is pure template; check reasoning for substance
            if not _CLINICAL_FACT_KEYWORDS.search(reasoning):
                return True

    return False


def apply_chart_qc_rule_gate_v2_to_findings(
    findings: list[dict[str, Any]],
    *,
    enabled: bool,
    qc_verifier_context: dict[str, Any] | None = None,
    warnings: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Apply the Chart QC rule-gate runtime hook after generic postprocessing."""
    for finding in findings:
        if finding.get("blocked") is True:
            continue

        verdict = evaluate_chart_qc_rule_gate_v2(
            finding,
            enabled=enabled,
            qc_verifier_context=qc_verifier_context,
        )
        if verdict.warning and warnings is not None:
            warnings.append(verdict.warning)
        _apply_rule_gate_verdict(finding, verdict)
    return findings



def postprocess_findings(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Apply structural constraints to a list of judgments.

    Steps:
    1. Normalize legacy labels
    2. Detect and degrade template/boilerplate reasoning
    3. Enforce target_medication requirement (issue/needs_plan must have med)
    4. Tag findings lacking evidence_spans (degradation deferred to bind_evidence)
    5. Auto-correct label mismatches
    6. Enforce info_check constraints
    7. Enforce action_item / missing_fact mutual exclusivity
    8. Populate conclusion from reasoning_path if empty
    """
    validation_stats = {
        "template_degraded": 0, "no_med_degraded": 0,
        "no_evidence_degraded": 0, "struct_dropped": 0, "struct_degraded": 0,
    }
    struct_reasons: dict[str, int] = {}  # reason → count for top-reasons logging

    for finding in findings:
        # Step 1: Normalize legacy labels → issue/needs_plan/ok/insufficient
        ft = finding.get("finding_type", "insufficient")
        finding["finding_type"] = normalize_finding_type(ft)

        # Step 1.5: Ensure any newly-normalized insufficient goes through template
        if finding["finding_type"] == "insufficient" and ft != "insufficient":
            _apply_insufficient_template(finding, finding.get("missing_fact") or "信息不足", cause="chart_missing")

        # Step 2: Detect template/boilerplate reasoning → degrade
        if _is_template_reasoning(finding):
            _apply_insufficient_template(finding, "LLM 未产出有效临床判定（模板复述）", cause="llm_inconsistent")
            validation_stats["template_degraded"] += 1

        # Step 3: Tag (not degrade) findings lacking target_medication
        # Actual degradation deferred to aggregate_findings post-bind
        if finding["finding_type"] in ("issue", "needs_plan"):
            trigger = finding.get("trigger_conditions")
            has_med = False
            if isinstance(trigger, dict):
                has_med = bool(trigger.get("target_medications"))
            if not has_med:
                has_med = bool((finding.get("target_medication") or "").strip())
            if not has_med:
                finding["_no_target_med"] = True
                validation_stats["no_med_tagged"] = validation_stats.get("no_med_tagged", 0) + 1

        # Step 4: Tag findings lacking evidence_spans (final check deferred to bind_evidence)
        _enforce_evidence_constraint(finding)

        # Step 5: Auto-correct label mismatches
        _correct_label_mismatch(finding)

        # Step 6: Enforce info_check constraints
        _apply_rule_gate_verdict(finding, check_info_check_policy(finding))

        # Step 7: Enforce mutual exclusivity
        _enforce_mutual_exclusivity(finding)

        # Step 8: Populate conclusion if empty
        _populate_conclusion(finding)
        sync_finding_surface_with_type(finding)

    # ── Step 9: Structural validation (FindingSpec §6) ──
    accepted: list[dict[str, Any]] = []
    for finding in findings:
        verdict, reason = _validate_structured_trigger(finding)
        if verdict == "drop":
            validation_stats["struct_dropped"] += 1
            struct_reasons[reason] = struct_reasons.get(reason, 0) + 1
            continue
        if verdict == "degrade":
            _apply_insufficient_template(finding, reason or "结构验证不通过", cause="policy_blocked")
            validation_stats["struct_degraded"] += 1
            struct_reasons[reason] = struct_reasons.get(reason, 0) + 1
        accepted.append(finding)

    import logging
    logger = logging.getLogger(__name__)
    # Build top-3 reasons string
    top_reasons = sorted(struct_reasons.items(), key=lambda x: -x[1])[:3]
    reasons_str = ", ".join(f"{r}={c}" for r, c in top_reasons) if top_reasons else "none"
    logger.warning(
        "postprocess_findings: %d total, accepted=%d, "
        "template_degraded=%d, no_med_degraded=%d, no_evidence_degraded=%d, "
        "struct_dropped=%d, struct_degraded=%d | top_reasons: %s",
        len(findings), len(accepted),
        validation_stats["template_degraded"],
        validation_stats["no_med_degraded"], validation_stats["no_evidence_degraded"],
        validation_stats["struct_dropped"], validation_stats["struct_degraded"],
        reasons_str,
    )

    return accepted


def enforce_table_batch_table_cell_evidence(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Fail closed when table-batch findings lost their table-cell anchor."""
    for finding in findings:
        finding_type = normalize_finding_type(finding.get("finding_type", "insufficient"))
        if finding_type in {"insufficient", "insufficient_info"}:
            continue
        evidence = finding.get("evidence") or []
        has_table_cell = any(
            isinstance(item, dict)
            and str(item.get("source_kind") or item.get("_evidence_source") or "").strip().lower() == "table_cell"
            and str(item.get("source_scope") or "case").strip().lower() == "case"
            for item in evidence
        )
        if has_table_cell:
            continue
        finding["blocked"] = True
        finding["block_reason"] = "evidence_missing_table_cell_for_table_batch"
        finding["evidence_status"] = "blocked"
    return findings


def _enforce_evidence_constraint(finding: dict[str, Any]) -> None:
    """Check evidence_spans from trigger_conditions.

    We no longer degrade here based on trigger_evidence alone.
    The actual degradation for "no verifiable evidence" happens in
    bind_evidence_node, which checks both evidence_spans AND
    evidence_links (retrieval results).  This function only tags
    findings that lack evidence_spans so downstream can inspect.
    """
    # ---- gather evidence_spans from structured trigger_conditions ----
    trigger = finding.get("trigger_conditions")
    evidence_spans: list = []
    if isinstance(trigger, dict):
        evidence_spans = trigger.get("evidence_spans") or []

    if evidence_spans:
        # Has machine-extracted evidence spans → pass, no degradation
        return

    # No evidence_spans – tag for bind_evidence to make final call
    # (evidence_links from retrieval might still save this finding)
    finding["_no_evidence_spans"] = True


def _sanitize_strong_issue_wording(finding: dict[str, Any]) -> None:
    """Replace strong issue wording with neutral phrasing in needs_plan findings."""
    for field in ("reasoning_path", "recommendation", "conclusion"):
        text = finding.get(field, "")
        if not text:
            continue
        for old, new in _ISSUE_TO_NEUTRAL_MAP:
            text = text.replace(old, new)
        finding[field] = text


def _recover_needs_plan_from_reasoning(finding: dict[str, Any]) -> None:
    """Recover needs_plan from overly harsh insufficient classifications.

    This is intentionally narrow: only fire when the preserved raw reasoning
    explicitly says the care direction exists and the missing part is the
    specificity/timing threshold, which is clinically "needs_plan" rather than
    "no information at all".
    """
    if finding.get("finding_type") != "insufficient":
        return

    raw_reasoning = str(finding.get("raw_reasoning_path") or "")
    raw_recommendation = str(finding.get("raw_recommendation") or "")
    reasoning = str(finding.get("reasoning_path") or "")
    recommendation = str(finding.get("recommendation") or "")
    conclusion = str(finding.get("conclusion") or "")
    combined_text = " ".join(
        part for part in (
            raw_reasoning,
            raw_recommendation,
            reasoning,
            recommendation,
            conclusion,
        ) if part
    )
    if not combined_text.strip():
        return

    explicit_recovery = bool(_EXPLICIT_NEEDS_PLAN_RECOVERY.search(combined_text))
    implicit_recovery = bool(_PLAN_DIRECTION_EXISTS.search(combined_text)) and bool(
        _PLAN_SPECIFICITY_GAP.search(combined_text)
    )
    has_actionable_plan_text = bool((raw_recommendation or recommendation).strip())

    if not has_actionable_plan_text:
        return
    if not (explicit_recovery or implicit_recovery):
        return

    _apply_rule_gate_verdict(
        finding,
        RuleGateVerdict(
            action=rule_actions.DOWNGRADE_TO_NEEDS_PLAN,
            target_finding_type="needs_plan",
            reclassified_from="insufficient",
        ),
    )
    finding.pop("insufficient_cause", None)
    finding["missing_fact"] = None
    if not finding.get("action_item"):
        action_item = (raw_recommendation or recommendation).strip()
        if action_item:
            finding["action_item"] = action_item[:120]
    if not finding.get("conclusion") and raw_reasoning:
        first_line = raw_reasoning.splitlines()[0].strip()
        if first_line:
            finding["conclusion"] = first_line[:80]
    # Two sequential calls: the util returns a single action per call and is
    # priority-based. First pass hits SET_RISK_LEVEL when risk == 'low'; second
    # pass (after risk has been clamped) falls through to the confidence branch
    # and hits CLAMP_CONFIDENCE_FLOOR if confidence_score < 0.45. This mirrors
    # the two independent ifs at legacy finding_postprocess L481-L485 (risk +
    # confidence). Do not collapse into a single call.
    _apply_rule_gate_verdict(finding, clamp_severity_confidence(finding, on_recovery="needs_plan_recovery"))
    _apply_rule_gate_verdict(finding, clamp_severity_confidence(finding, on_recovery="needs_plan_recovery"))


def _correct_label_mismatch(finding: dict[str, Any]) -> None:
    """Detect and correct cases where reasoning says compliant but label says otherwise."""
    rewrite_verdict = check_label_rewrite_policy(finding)
    _apply_rule_gate_verdict(finding, rewrite_verdict)
    if rewrite_verdict.action != rule_actions.TAG_INSUFFICIENT_INDICATOR and finding.get("finding_type") == "needs_plan":
        _apply_rule_gate_verdict(finding, check_label_rewrite_policy(finding))

    _apply_rule_gate_verdict(finding, check_rule_applicability(finding))

    _recover_needs_plan_from_reasoning(finding)


def _enforce_mutual_exclusivity(finding: dict[str, Any]) -> None:
    """Ensure action_item and missing_fact are mutually exclusive."""
    ft = finding["finding_type"]

    if ft == "insufficient":
        # Only missing_fact, no action_item
        if not finding.get("missing_fact"):
            rec = (finding.get("recommendation") or "").strip()
            if rec:
                finding["missing_fact"] = rec[:60]
        finding["action_item"] = None

    elif ft in ("needs_plan", "issue"):
        # Must have action_item, no missing_fact
        if not finding.get("action_item"):
            rec = (finding.get("recommendation") or "").strip()
            if rec:
                finding["action_item"] = rec[:120]
        finding["missing_fact"] = None

    elif ft == "ok":
        # Neither needed
        finding["action_item"] = None
        finding["missing_fact"] = None


def _validate_structured_trigger(finding: dict[str, Any]) -> tuple[str, str]:
    """Validate structured trigger_conditions.

    Returns (verdict, reason) where verdict is 'pass', 'drop', or 'degrade'.
    Ref: FindingSpec §6.1, §6.2
    """
    ft = finding.get("finding_type", "insufficient")
    trigger = finding.get("trigger_conditions")
    if not isinstance(trigger, dict):
        # Legacy format (list) or missing — skip structural validation
        return ("pass", "")

    # Only validate actionable findings
    if ft not in ("issue", "needs_plan", "ok"):
        return ("pass", "")

    # DROP: requires_medication but empty target_medications
    target_meds = trigger.get("target_medications", [])
    if not target_meds:
        requires_med = trigger.get("requires_medication", False)
        if requires_med and ft in ("issue", "needs_plan"):
            return ("drop", "no_target_meds")

    # DROP: title empty or placeholder
    title = trigger.get("title", "")
    if not title or title == "该检查点":
        return ("drop", "empty_title")

    # DROP: dedupe_key empty
    if not trigger.get("dedupe_key"):
        return ("drop", "empty_dedupe_key")

    # evidence_spans check removed — bind_evidence_node handles the
    # combined evidence_spans + evidence_links degradation logic.

    return ("pass", "")


def _populate_conclusion(finding: dict[str, Any]) -> None:
    """If conclusion is empty, derive it from reasoning_path first line."""
    if finding.get("conclusion"):
        return

    reasoning = finding.get("reasoning_path") or ""
    if not reasoning:
        return

    # Try to extract "结论：XXX" from reasoning_path
    match = re.search(r"结论[：:]\s*(.+?)(?:\n|$)", reasoning)
    if match:
        finding["conclusion"] = match.group(1).strip()[:80]
    else:
        # Use first line
        first_line = reasoning.split("\n")[0].strip()
        finding["conclusion"] = first_line[:80]
