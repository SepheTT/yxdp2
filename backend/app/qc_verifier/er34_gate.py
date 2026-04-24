"""ER-34 subtype hard gate check.

P1-A1 only ships the check function. Production hook wiring is deferred to
P1-A2, after a canonical subtype state/build_report_inputs contract exists.
"""
from __future__ import annotations

from app.qc_verifier import _actions as actions
from app.qc_verifier.rule_gate import RuleGateVerdict

ER_34_RULE_CODES: frozenset[str] = frozenset({"ER-34"})


def check_er34_hard_gate(finding: dict, document_subtype: str | None) -> RuleGateVerdict:
    rule_code = str(finding.get("rule_code") or "").strip()
    if rule_code not in ER_34_RULE_CODES:
        return RuleGateVerdict(action=actions.PASS_THROUGH)
    if document_subtype == "pathology_report":
        return RuleGateVerdict(action=actions.PASS_THROUGH, cause="er34_applicable")
    return RuleGateVerdict(
        action=actions.SUPPRESS,
        cause="er34_hard_gate_fail",
        suppressed_reason="er34_subtype_not_applicable",
    )
