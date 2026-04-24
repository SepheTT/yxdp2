from __future__ import annotations

import unittest

from app.graph.nodes.finding_postprocess import _apply_rule_gate_verdict
from app.qc_verifier import _actions
from app.qc_verifier.rule_gate import RuleGateVerdict


class TestApplyRuleGateVerdict(unittest.TestCase):
    def test_apply_insufficient_template_uses_legacy_helper(self):
        finding = {"finding_type": "issue", "reasoning_path": "原始推理", "recommendation": "原始建议"}
        _apply_rule_gate_verdict(
            finding,
            RuleGateVerdict(
                action=_actions.APPLY_INSUFFICIENT_TEMPLATE,
                reason="信息核查项不产出问题判定",
                cause="policy_blocked",
                target_risk_level="medium",
            ),
        )
        self.assertEqual(finding["finding_type"], "insufficient")
        self.assertEqual(finding["risk_level"], "medium")
        self.assertEqual(finding["insufficient_cause"], "policy_blocked")

    def test_reclassified_from_is_explicit(self):
        finding = {"finding_type": "needs_plan"}
        _apply_rule_gate_verdict(
            finding,
            RuleGateVerdict(
                action=_actions.UPGRADE_TO_ISSUE,
                target_finding_type="issue",
                reclassified_from="needs_plan",
            ),
        )
        self.assertEqual(finding["finding_type"], "issue")
        self.assertEqual(finding["_reclassified_from"], "needs_plan")

    def test_label_rewrite_does_not_write_reclassified_from_when_absent(self):
        finding = {"finding_type": "issue", "risk_level": "high"}
        _apply_rule_gate_verdict(
            finding,
            RuleGateVerdict(
                action=_actions.DOWNGRADE_TO_NEEDS_PLAN,
                target_finding_type="needs_plan",
                target_risk_level="medium",
            ),
        )
        self.assertEqual(finding["finding_type"], "needs_plan")
        self.assertEqual(finding["risk_level"], "medium")
        self.assertNotIn("_reclassified_from", finding)

    def test_tag_and_confidence_actions(self):
        finding = {}
        _apply_rule_gate_verdict(finding, RuleGateVerdict(action=_actions.TAG_INSUFFICIENT_INDICATOR))
        self.assertTrue(finding["_insufficient_indicator"])
        _apply_rule_gate_verdict(finding, RuleGateVerdict(action=_actions.CLAMP_CONFIDENCE_FLOOR, confidence_floor=0.45))
        self.assertEqual(finding["confidence_score"], 0.45)


if __name__ == "__main__":
    unittest.main()

