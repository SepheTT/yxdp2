from __future__ import annotations

import unittest

from app.schemas.reviews import AggregatedFindingItem


class TestAggregatedFindingItemVerifierFields(unittest.TestCase):
    def test_declared_verifier_fields_survive_model_dump(self):
        item = AggregatedFindingItem.model_validate(
            {
                "finding_id": "f-er34",
                "finding_type": "issue",
                "status": "na",
                "verifier_status": "suppressed",
                "suppressed_reason": "er34_subtype_not_applicable",
                "pre_suppress_finding_type": "issue",
                "suppressed_original_reasoning_path": "原始推理",
                "suppressed_original_conclusion": "原始结论",
                "suppressed_original_recommendation": "原始建议",
                "suppressed_by_rule_gate": True,
            }
        )
        dumped = item.model_dump()
        self.assertEqual(dumped["status"], "na")
        self.assertEqual(dumped["verifier_status"], "suppressed")
        self.assertEqual(dumped["suppressed_reason"], "er34_subtype_not_applicable")
        self.assertEqual(dumped["pre_suppress_finding_type"], "issue")
        self.assertEqual(dumped["suppressed_original_reasoning_path"], "原始推理")
        self.assertEqual(dumped["suppressed_original_conclusion"], "原始结论")
        self.assertEqual(dumped["suppressed_original_recommendation"], "原始建议")
        self.assertTrue(dumped["suppressed_by_rule_gate"])

    def test_private_runtime_sentinel_is_not_the_persisted_schema_field(self):
        dumped = AggregatedFindingItem.model_validate({"_suppressed_by_rule_gate": True}).model_dump()
        self.assertNotIn("_suppressed_by_rule_gate", dumped)
        self.assertIsNone(dumped["suppressed_by_rule_gate"])


if __name__ == "__main__":
    unittest.main()
