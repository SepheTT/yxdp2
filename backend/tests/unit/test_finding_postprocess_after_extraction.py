from __future__ import annotations

import unittest

from app.graph.nodes.finding_postprocess import postprocess_findings


def finding(**overrides):
    payload = {
        "finding_id": "f1",
        "finding_type": "issue",
        "risk_level": "high",
        "confidence_score": 0.8,
        "reasoning_path": "Hb稳定，方案合理。",
        "recommendation": "建议继续观察。",
        "conclusion": "结论合理。",
        "trigger_conditions": ["legacy-trigger"],
    }
    payload.update(overrides)
    return payload


class TestFindingPostprocessAfterExtraction(unittest.TestCase):
    def test_compliant_issue_rewrites_without_reclassified_from(self):
        result = postprocess_findings([finding()])[0]
        self.assertEqual(result["finding_type"], "needs_plan")
        self.assertEqual(result["risk_level"], "medium")
        self.assertNotIn("_reclassified_from", result)

    def test_needs_plan_insufficient_indicator_tag(self):
        result = postprocess_findings(
            [
                finding(
                    finding_type="needs_plan",
                    risk_level="medium",
                    reasoning_path="证据链不完整，需补充Hb复查。",
                )
            ]
        )[0]
        self.assertEqual(result["finding_type"], "needs_plan")
        self.assertTrue(result["_insufficient_indicator"])

    def test_strong_needs_plan_with_dual_source_upgrades(self):
        result = postprocess_findings(
            [
                finding(
                    finding_type="needs_plan",
                    reasoning_path="判定不合理，必须停用。",
                    evidence=[{"source_scope": "case"}, {"source_scope": "kb"}],
                )
            ]
        )[0]
        self.assertEqual(result["finding_type"], "issue")
        self.assertEqual(result["_reclassified_from"], "needs_plan")

    def test_issue_with_insufficient_semantics_downgrades(self):
        result = postprocess_findings(
            [
                finding(
                    reasoning_path="现有信息不足，无法判定是否合理。",
                    recommendation="暂无进一步建议。",
                    conclusion="无法判定。",
                )
            ]
        )[0]
        self.assertEqual(result["finding_type"], "needs_plan")
        self.assertEqual(result["_reclassified_from"], "issue")

    def test_info_check_issue_applies_policy_template(self):
        result = postprocess_findings(
            [
                finding(
                    rule_type="info_check",
                    reasoning_path="存在不合理用药风险，Hb异常。",
                    recommendation="请核查风险。",
                    conclusion="存在问题。",
                )
            ]
        )[0]
        self.assertEqual(result["finding_type"], "insufficient")
        self.assertEqual(result["risk_level"], "low")
        self.assertEqual(result["insufficient_cause"], "policy_blocked")


if __name__ == "__main__":
    unittest.main()
