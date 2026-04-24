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
    raise NotImplementedError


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
