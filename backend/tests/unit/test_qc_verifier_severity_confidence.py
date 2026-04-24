from __future__ import annotations

import unittest

from app.qc_verifier import _actions
from app.qc_verifier.rule_gate import clamp_severity_confidence


class TestClampSeverityConfidence(unittest.TestCase):
    def test_needs_plan_recovery_raises_low_to_medium(self):
        verdict = clamp_severity_confidence({"risk_level": "low", "confidence_score": 0.2}, on_recovery="needs_plan_recovery")
        self.assertEqual(verdict.action, _actions.SET_RISK_LEVEL)
        self.assertEqual(verdict.target_risk_level, "medium")

    def test_needs_plan_recovery_floors_confidence_after_risk_is_fixed(self):
        finding = {"risk_level": "medium", "confidence_score": 0.2}
        verdict = clamp_severity_confidence(finding, on_recovery="needs_plan_recovery")
        self.assertEqual(verdict.action, _actions.CLAMP_CONFIDENCE_FLOOR)
        self.assertEqual(verdict.confidence_floor, 0.45)

    def test_issue_downgrade_caps_high_to_medium(self):
        verdict = clamp_severity_confidence({"risk_level": "high"}, on_recovery="issue_downgrade_insufficient")
        self.assertEqual(verdict.action, _actions.SET_RISK_LEVEL)
        self.assertEqual(verdict.target_risk_level, "medium")

    def test_noop_when_threshold_not_met(self):
        verdict = clamp_severity_confidence({"risk_level": "medium", "confidence_score": 0.9}, on_recovery="needs_plan_recovery")
        self.assertEqual(verdict.action, _actions.PASS_THROUGH)


if __name__ == "__main__":
    unittest.main()

