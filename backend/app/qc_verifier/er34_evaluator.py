"""Flag-aware ER-34 evaluator contract for Chart QC rule gate v2."""
from __future__ import annotations

from typing import Any

from app.qc_verifier import _actions as actions
from app.qc_verifier.er34_gate import check_er34_hard_gate
from app.qc_verifier.rule_gate import RuleGateVerdict
from app.qc_verifier.rule_identity import is_er34_finding
from app.qc_verifier.subtype_context import resolve_document_subtype_for_finding


def _warning_payload(finding: dict[str, Any], warning_type: str) -> dict[str, Any]:
    return {
        "node": "er34_evaluator",
        "type": warning_type,
        "finding_id": finding.get("finding_id"),
    }


def evaluate_chart_qc_rule_gate_v2(
    finding: dict[str, Any],
    *,
    enabled: bool,
    qc_verifier_context: dict[str, Any] | None = None,
) -> RuleGateVerdict:
    if not enabled:
        return RuleGateVerdict(action=actions.PASS_THROUGH)
    if not is_er34_finding(finding):
        return RuleGateVerdict(action=actions.PASS_THROUGH)

    subtype = resolve_document_subtype_for_finding(finding, qc_verifier_context)
    if not subtype:
        return RuleGateVerdict(
            action=actions.PASS_THROUGH,
            cause="er34_subtype_context_missing",
            warning=_warning_payload(finding, "er34_subtype_context_missing"),
        )
    if subtype == "unknown_report":
        return RuleGateVerdict(
            action=actions.PASS_THROUGH,
            cause="er34_subtype_unknown_report",
            warning=_warning_payload(finding, "er34_subtype_unknown_report"),
        )

    return evaluate_er34_with_subtype(
        finding,
        subtype,
        enabled=enabled,
        context=qc_verifier_context,
    )


def evaluate_er34_with_subtype(
    finding: dict[str, Any],
    subtype: str | None,
    *,
    enabled: bool = True,
    context: dict[str, Any] | None = None,
) -> RuleGateVerdict:
    """Evaluate ER-34 when the caller already resolved the document subtype.

    The shadow catalog path may synthesize a finding-shaped payload from a
    chart document when no real candidate finding exists. ``context`` is kept
    for future pure helper inputs and intentionally does not trigger subtype
    lookup here.
    """
    _ = context
    if not enabled:
        return RuleGateVerdict(action=actions.PASS_THROUGH)
    if not is_er34_finding(finding):
        return RuleGateVerdict(action=actions.PASS_THROUGH)
    return check_er34_hard_gate(finding, subtype)
