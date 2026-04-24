from __future__ import annotations

import unittest

from app.qc_verifier import _actions
from app.qc_verifier.rule_gate import check_label_rewrite_policy, check_rule_applicability


class TestRuleGateApplicability(unittest.TestCase):
    def test_label_rewrite_compliant_issue_to_needs_plan(self):
        verdict = check_label_rewrite_policy(
            {
                "finding_type": "issue",
                "risk_level": "high",
                "reasoning_path": "Hb稳定，方案合理，未见异常。",
            }
        )
        self.assertEqual(verdict.action, _actions.DOWNGRADE_TO_NEEDS_PLAN)
        self.assertEqual(verdict.target_finding_type, "needs_plan")
        self.assertEqual(verdict.target_risk_level, "medium")
        self.assertIsNone(verdict.reclassified_from)

    def test_label_rewrite_needs_plan_insufficient_tag(self):
        verdict = check_label_rewrite_policy({"finding_type": "needs_plan", "reasoning_path": "证据链不完整，需补充。"})
        self.assertEqual(verdict.action, _actions.TAG_INSUFFICIENT_INDICATOR)

    def test_strong_needs_plan_with_dual_source_upgrades_to_issue(self):
        verdict = check_rule_applicability(
            {
                "finding_type": "needs_plan",
                "reasoning_path": "判定不合理，必须停用。",
                "evidence": [{"source_scope": "case"}, {"source_scope": "kb"}],
            }
        )
        self.assertEqual(verdict.action, _actions.UPGRADE_TO_ISSUE)
        self.assertEqual(verdict.reclassified_from, "needs_plan")

    def test_strong_needs_plan_without_dual_source_sanitizes(self):
        verdict = check_rule_applicability({"finding_type": "needs_plan", "reasoning_path": "判定不合理，必须停用。"})
        self.assertEqual(verdict.action, _actions.SANITIZE_WORDING)

    def test_issue_with_insufficient_semantics_downgrades(self):
        verdict = check_rule_applicability(
            {"finding_type": "issue", "risk_level": "high", "reasoning_path": "现有信息不足，无法判定。"}
        )
        self.assertEqual(verdict.action, _actions.DOWNGRADE_TO_NEEDS_PLAN)
        self.assertEqual(verdict.cause, "issue_insufficient_semantics")
        self.assertEqual(verdict.target_risk_level, "medium")
        self.assertEqual(verdict.reclassified_from, "issue")

    def test_issue_with_negation_without_strong_risk_downgrades(self):
        verdict = check_rule_applicability(
            {"finding_type": "issue", "risk_level": "high", "reasoning_path": "未见冲突或禁忌问题。"}
        )
        self.assertEqual(verdict.action, _actions.DOWNGRADE_TO_NEEDS_PLAN)
        self.assertEqual(verdict.cause, "issue_negation_without_strong_risk")

    def test_issue_with_negation_and_strong_risk_passes(self):
        verdict = check_rule_applicability(
            {"finding_type": "issue", "risk_level": "high", "reasoning_path": "虽然未见禁忌问题，但存在出血高风险。"}
        )
        self.assertEqual(verdict.action, _actions.PASS_THROUGH)


if __name__ == "__main__":
    unittest.main()

