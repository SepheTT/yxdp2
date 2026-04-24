"""Action-based guard decisions for active Chart QC workflow nodes.

This package owns pure decisions only. Active graph nodes keep side effects, so
this module must not import ``app.graph.nodes.*``.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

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

    if int(kb_available_doc_count or 0) >= 2 and int(kb_selected_doc_count or 0) < 2:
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
    raise NotImplementedError


def check_rule_applicability(finding: dict[str, Any]) -> RuleGateVerdict:
    raise NotImplementedError


def check_info_check_policy(finding: dict[str, Any]) -> RuleGateVerdict:
    raise NotImplementedError


def clamp_severity_confidence(finding: dict[str, Any], *, on_recovery: str) -> RuleGateVerdict:
    raise NotImplementedError


def is_finding_skippable_for_llm_assess(finding: dict[str, Any]) -> bool:
    raise NotImplementedError


def merge_risk(
    current: str,
    local: str,
    llm: str,
    *,
    local_high_preserves_unreasonable: bool = True,
) -> str:
    raise NotImplementedError
