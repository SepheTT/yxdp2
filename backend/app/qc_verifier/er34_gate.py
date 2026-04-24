"""ER-34 subtype hard gate placeholder.

P1-A1.g implements the pure gate. Production hook wiring is deferred to P1-A2,
after a canonical subtype state/build_report_inputs contract exists.
"""
from __future__ import annotations

from app.qc_verifier.rule_gate import RuleGateVerdict


def check_er34_hard_gate(finding: dict, document_subtype: str | None) -> RuleGateVerdict:
    raise NotImplementedError
