from __future__ import annotations

import unittest

from app.qc_verifier import _actions
from app.qc_verifier.rule_gate import check_info_check_policy


class TestInfoCheckPolicy(unittest.TestCase):
    def test_non_info_check_passes(self):
        self.assertEqual(check_info_check_policy({"rule_type": "medication_review"}).action, _actions.PASS_THROUGH)

    def test_issue_info_check_applies_template(self):
        verdict = check_info_check_policy({"rule_type": "info_check", "finding_type": "issue", "risk_level": "high"})
        self.assertEqual(verdict.action, _actions.APPLY_INSUFFICIENT_TEMPLATE)
        self.assertEqual(verdict.cause, "policy_blocked")
        self.assertIsNone(verdict.target_risk_level)

    def test_insufficient_info_check_applies_template(self):
        verdict = check_info_check_policy({"rule_type": "info_check", "finding_type": "insufficient", "risk_level": "low"})
        self.assertEqual(verdict.action, _actions.APPLY_INSUFFICIENT_TEMPLATE)
        self.assertIsNone(verdict.target_risk_level)

    def test_other_high_info_check_only_lowers_risk(self):
        verdict = check_info_check_policy({"rule_type": "info_check", "finding_type": "needs_plan", "risk_level": "high"})
        self.assertEqual(verdict.action, _actions.SET_RISK_LEVEL)
        self.assertEqual(verdict.target_risk_level, "medium")

    def test_other_non_high_info_check_passes(self):
        verdict = check_info_check_policy({"rule_type": "info_check", "finding_type": "needs_plan", "risk_level": "medium"})
        self.assertEqual(verdict.action, _actions.PASS_THROUGH)


if __name__ == "__main__":
    unittest.main()
