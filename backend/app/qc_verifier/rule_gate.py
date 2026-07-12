"""Action-based guard decisions for active Chart QC workflow nodes.

This package owns pure decisions only. Active graph nodes keep side effects, so
this module must not import ``app.graph.nodes.*``.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any

from app.graph.evidence_utils import has_valid_case_and_kb
from app.qc_verifier import _actions as actions


@dataclass(frozen=True)
class RuleGateVerdict:
    action: str = actions.PASS_THROUGH
    cause: str | None = None
    reason: str | None = None
    reasoning_path: str | None = None
    warning: dict[str, Any] | None = None
    target_risk_level: str | None = None
    confidence_floor: float | None = None
    target_finding_type: str | None = None
    reclassified_from: str | None = None
    suppressed_reason: str | None = None

    def __post_init__(self) -> None:
        if self.action not in actions.ALL_ACTIONS:
            raise ValueError(f"unknown rule gate action: {self.action}")


# Keywords that indicate reasoning says "compliant" despite label saying otherwise.
# NOTE: Avoid bare "合理" to prevent false match on "不合理".
_COMPLIANT_KEYWORDS = re.compile(
    r"(方案正确|符合指南|符合规范|处理恰当|用药恰当|方案恰当|处置合理|合规|无异常|"
    r"总体合理|基本合理|可认为合理|结论合理|判断合理|方案合理|处理合理|用药合理)",
)

_NON_COMPLIANT_INDICATORS = re.compile(
    r"(不合理|不恰当|不规范|不合规|不符合|禁忌|冲突|风险升高|错误|问题)",
)

_INSUFFICIENT_INDICATORS = re.compile(
    r"(信息不足|无法判定|证据链不完整|缺乏.*依据|无法确定|缺失.*关键|缺少.*信息)"
)

_STRONG_ISSUE_IN_NEEDS_PLAN = re.compile(
    r"(判定不合理|判定为不合理|明确不合理|禁忌冲突|禁忌症冲突|明确不推荐|"
    r"严重冲突|用药错误|方案错误|必须停用|立即停药)"
)

_INSUFFICIENT_IN_ISSUE = re.compile(
    r"(信息不足无法判定|无法判定|证据不足以定性|缺乏.*判定依据|"
    r"现有信息不足|无法确定是否合理|尚无法判定)"
)

_NEGATION_IN_ISSUE = re.compile(
    r"(未构成.*(?:冲突|风险|禁忌)|"
    r"未见.*(?:冲突|风险|禁忌|不合理)|"
    r"不支持.*(?:命中|判定|结论)|"
    r"不足以.*(?:定性|判定|认定)|"
    r"尚不能.*(?:认定|判定|确认)|"
    r"暂未发现.*(?:冲突|禁忌|问题))"
)

_STRONG_RISK_KEYWORDS = re.compile(r"(出血|严重冲突|必须停药|立即停药|高风险|致命)")

_NEEDS_PLAN_KEYWORDS = re.compile(
    r"(需补充|需明确|需完善|缺.*计划|缺.*方案|缺.*记录|缺.*随访|建议补充|建议明确|建议完善|未注明|"
    r"出院.*未.*明确|疗程.*未.*明确|转换.*未.*明确|停药.*未.*明确)",
)


def _combined_text(finding: dict[str, Any]) -> str:
    return f"{finding.get('reasoning_path', '')} {finding.get('recommendation', '')} {finding.get('conclusion', '')}"


def _has_valid_structured_kb_authority(finding: dict[str, Any], evidence: list[dict[str, Any]]) -> bool:
    if not finding.get("requires_structured_kb_evidence"):
        return False
    for item in evidence:
        ref = item.get("structured_asset_ref") if isinstance(item, dict) else None
        if not isinstance(ref, dict) or not str(ref.get("asset_id") or "").strip():
            continue
        has_source = bool(
            str(ref.get("doc_id") or item.get("source_id") or "").strip()
            or str(ref.get("source_chunk_id") or item.get("source_chunk_id") or "").strip()
        )
        has_integrity = bool(str(ref.get("quote_hash") or item.get("quote_hash") or "").strip())
        if has_source and has_integrity:
            return True
    return False


def check_evidence_integrity(
    finding: dict[str, Any],
    evidence_spans: list,
    evidence: list,
    runtime_options: dict,
    *,
    kb_scope: str,
    kb_candidate_count: int,
    kb_available_doc_count: int,
    kb_selected_doc_count: int,
    has_kb_evidence: bool,
) -> RuleGateVerdict:
    if finding.get("finding_type") == "insufficient_info":
        return RuleGateVerdict(action=actions.SKIP_BINDING)

    if finding.get("_source_unit"):
        return RuleGateVerdict(action=actions.SKIP_BINDING)

    if len(evidence) == 0:
        if evidence_spans:
            reasoning_path = (
                f"{finding.get('reasoning_path') or ''} "
                "检索未命中知识库证据，已按病历内提取的证据段落保留结论。"
            ).strip()
            return RuleGateVerdict(
                action=actions.ANNOTATE_HAS_EVIDENCE_SPANS,
                reasoning_path=reasoning_path,
            )
        return RuleGateVerdict(
            action=actions.APPLY_INSUFFICIENT_TEMPLATE,
            reason="无可验证证据（检索与病历均未命中）",
            cause="evidence_missing",
            warning={
                "node": "bind_evidence",
                "message": f"finding {finding.get('finding_id')} has no evidence_spans and no evidence_links - degraded to insufficient",
            },
        )

    if not has_kb_evidence:
        scope = str(kb_scope or "").lower()
        if scope in {"none", ""} or int(kb_candidate_count or 0) <= 0:
            if bool(runtime_options.get("strict_mode", True)) and not bool(runtime_options.get("allow_case_only", False)):
                return RuleGateVerdict(action=actions.HARD_BLOCK)
            reasoning_path = (
                f"{finding.get('reasoning_path') or ''} "
                "当前运行未检索到可用知识库证据，已按病历证据输出待核验结论。"
            ).strip()
            return RuleGateVerdict(
                action=actions.SOFT_DEGRADE_NO_KB,
                reasoning_path=reasoning_path,
            )
        return RuleGateVerdict(
            action=actions.HARD_BLOCK_WITH_WARNING,
            warning={
                "node": "bind_evidence",
                "message": f"finding {finding.get('finding_id')} missing kb evidence",
            },
        )

    has_structured_kb_authority = _has_valid_structured_kb_authority(finding, evidence)
    if (
        not has_structured_kb_authority
        and int(kb_available_doc_count or 0) >= 2
        and int(kb_selected_doc_count or 0) < 2
    ):
        reasoning_path = (
            f"{finding.get('reasoning_path') or ''} "
            "当前指南依据来源偏单一，需补充至少2份不同指南文献后再定性。"
        ).strip()
        return RuleGateVerdict(
            action=actions.SOFT_DEGRADE_SOURCE_SINGLE,
            reasoning_path=reasoning_path,
        )

    return RuleGateVerdict(action=actions.PASS_THROUGH)


def check_label_rewrite_policy(finding: dict[str, Any]) -> RuleGateVerdict:
    text = _combined_text(finding)
    ft = finding.get("finding_type", "")

    if ft == "issue":
        has_non_compliant = bool(_NON_COMPLIANT_INDICATORS.search(text))
        if (not has_non_compliant) and _COMPLIANT_KEYWORDS.search(text):
            return RuleGateVerdict(
                action=actions.DOWNGRADE_TO_NEEDS_PLAN,
                target_finding_type="needs_plan",
                target_risk_level="medium" if finding.get("risk_level") == "high" else None,
                cause="issue_compliant_semantics",
            )
        if _NEEDS_PLAN_KEYWORDS.search(text):
            return RuleGateVerdict(
                action=actions.DOWNGRADE_TO_NEEDS_PLAN,
                target_finding_type="needs_plan",
                cause="issue_needs_plan_semantics",
            )

    if ft == "needs_plan" and _INSUFFICIENT_INDICATORS.search(text):
        return RuleGateVerdict(action=actions.TAG_INSUFFICIENT_INDICATOR)

    return RuleGateVerdict(action=actions.PASS_THROUGH)


def check_rule_applicability(finding: dict[str, Any]) -> RuleGateVerdict:
    text = _combined_text(finding)
    ft = finding.get("finding_type", "")

    if ft == "needs_plan" and _STRONG_ISSUE_IN_NEEDS_PLAN.search(text):
        has_case, has_kb = has_valid_case_and_kb(finding)
        if has_case and has_kb:
            return RuleGateVerdict(
                action=actions.UPGRADE_TO_ISSUE,
                target_finding_type="issue",
                reclassified_from="needs_plan",
            )
        return RuleGateVerdict(action=actions.SANITIZE_WORDING)

    if ft == "issue" and _INSUFFICIENT_IN_ISSUE.search(text):
        return RuleGateVerdict(
            action=actions.DOWNGRADE_TO_NEEDS_PLAN,
            target_finding_type="needs_plan",
            target_risk_level="medium" if finding.get("risk_level") == "high" else None,
            cause="issue_insufficient_semantics",
            reclassified_from="issue",
        )

    if ft == "issue" and _NEGATION_IN_ISSUE.search(text):
        if not _STRONG_RISK_KEYWORDS.search(text):
            return RuleGateVerdict(
                action=actions.DOWNGRADE_TO_NEEDS_PLAN,
                target_finding_type="needs_plan",
                target_risk_level="medium" if finding.get("risk_level") == "high" else None,
                cause="issue_negation_without_strong_risk",
                reclassified_from="issue",
            )

    return RuleGateVerdict(action=actions.PASS_THROUGH)


def check_info_check_policy(finding: dict[str, Any]) -> RuleGateVerdict:
    if finding.get("rule_type", "medication_review") != "info_check":
        return RuleGateVerdict(action=actions.PASS_THROUGH)

    finding_type = finding.get("finding_type")
    if finding_type in {"issue", "insufficient"}:
        return RuleGateVerdict(
            action=actions.APPLY_INSUFFICIENT_TEMPLATE,
            reason="信息核查项不产出问题判定",
            cause="policy_blocked",
        )

    target_risk_level = "medium" if finding.get("risk_level") == "high" else None
    if target_risk_level:
        return RuleGateVerdict(action=actions.SET_RISK_LEVEL, target_risk_level=target_risk_level)
    return RuleGateVerdict(action=actions.PASS_THROUGH)


def clamp_severity_confidence(finding: dict[str, Any], *, on_recovery: str) -> RuleGateVerdict:
    if on_recovery == "needs_plan_recovery":
        if str(finding.get("risk_level") or "").lower() == "low":
            return RuleGateVerdict(action=actions.SET_RISK_LEVEL, target_risk_level="medium")
        try:
            confidence = float(finding.get("confidence_score") or 0.0)
        except (TypeError, ValueError):
            confidence = 0.0
        if confidence < 0.45:
            return RuleGateVerdict(action=actions.CLAMP_CONFIDENCE_FLOOR, confidence_floor=0.45)
        return RuleGateVerdict(action=actions.PASS_THROUGH)

    if on_recovery in {"issue_downgrade_insufficient", "issue_downgrade_negation"}:
        if finding.get("risk_level") == "high":
            return RuleGateVerdict(action=actions.SET_RISK_LEVEL, target_risk_level="medium")
        return RuleGateVerdict(action=actions.PASS_THROUGH)

    return RuleGateVerdict(action=actions.PASS_THROUGH)


def is_finding_skippable_for_llm_assess(finding: dict[str, Any]) -> bool:
    return finding.get("finding_type") == "insufficient_info" or bool(finding.get("_source_unit"))


_RISK_ORDER = {"low": 1, "medium": 2, "high": 3}


def _max_risk(base: str | None, candidate: str | None) -> str | None:
    left = str(base or "").lower()
    right = str(candidate or "").lower()
    if left not in _RISK_ORDER:
        return right or base
    if right not in _RISK_ORDER:
        return left or candidate
    return left if _RISK_ORDER[left] >= _RISK_ORDER[right] else right


def merge_risk(
    current: str,
    local: str,
    llm: str,
    *,
    local_high_preserves_unreasonable: bool = True,
) -> str:
    # ``local_high_preserves_unreasonable`` documents the protected legacy case.
    # Type selection remains in the caller; risk still follows the legacy max rule.
    _ = local_high_preserves_unreasonable
    return str(_max_risk(current, _max_risk(local, llm)) or current or local or llm or "medium")
