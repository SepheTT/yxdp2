from __future__ import annotations

import unittest

from app.qc_verifier.rule_identity import get_rule_code_candidates, is_er34_finding


class TestRuleIdentity(unittest.TestCase):
    def test_active_platform_checkpoint_fields_identify_er34(self):
        self.assertTrue(is_er34_finding({"_checkpoint_id": "ER-34"}))
        self.assertTrue(
            is_er34_finding(
                {
                    "trigger_conditions": [
                        {"checkpoint_id": "ER-34"},
                    ]
                }
            )
        )

    def test_forward_compatible_fields_are_candidates(self):
        finding = {
            "rule_code": "ER-34",
            "rule_id": "RULE-X",
            "checkpoint_id": "CP-X",
            "trigger_conditions": {
                "rule_code": "TRIGGER-RULE",
                "rule_id": "TRIGGER-ID",
            },
        }
        self.assertEqual(
            get_rule_code_candidates(finding),
            ["ER-34", "RULE-X", "CP-X", "TRIGGER-RULE", "TRIGGER-ID"],
        )
        self.assertTrue(is_er34_finding(finding))

    def test_missing_or_blank_candidates_do_not_match(self):
        self.assertFalse(is_er34_finding({}))
        self.assertFalse(is_er34_finding({"rule_code": "  "}))
        self.assertFalse(is_er34_finding({"trigger_conditions": [{"checkpoint_id": "ER-35"}]}))


if __name__ == "__main__":
    unittest.main()
