from __future__ import annotations

import unittest

from app.qc_verifier.rule_gate import is_finding_skippable_for_llm_assess, merge_risk


class TestSkippableAndMerge(unittest.TestCase):
    def test_assess_skip_semantics(self):
        self.assertTrue(is_finding_skippable_for_llm_assess({"finding_type": "insufficient_info"}))
        self.assertTrue(is_finding_skippable_for_llm_assess({"finding_type": "issue", "_source_unit": True}))
        self.assertTrue(is_finding_skippable_for_llm_assess({"finding_type": "insufficient_info", "_source_unit": True}))
        self.assertFalse(is_finding_skippable_for_llm_assess({"finding_type": "insufficient"}))

    def test_merge_risk_keeps_maximum(self):
        self.assertEqual(merge_risk("low", "medium", "high"), "high")
        self.assertEqual(merge_risk("medium", "high", "low"), "high")
        self.assertEqual(merge_risk("low", "low", "low"), "low")
        self.assertEqual(merge_risk("high", "low", "medium"), "high")


if __name__ == "__main__":
    unittest.main()

