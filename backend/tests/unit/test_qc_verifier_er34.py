from __future__ import annotations

import unittest

from app.qc_verifier import _actions
from app.qc_verifier.er34_gate import check_er34_hard_gate


class TestEr34Gate(unittest.TestCase):
    def test_non_er34_passes(self):
        for rule_code in ("NO-MATCH", None, ""):
            with self.subTest(rule_code=rule_code):
                verdict = check_er34_hard_gate({"rule_code": rule_code}, "urinalysis")
                self.assertEqual(verdict.action, _actions.PASS_THROUGH)
                self.assertIsNone(verdict.cause)
                self.assertIsNone(verdict.suppressed_reason)

    def test_er34_pathology_is_applicable(self):
        verdict = check_er34_hard_gate({"rule_code": "ER-34"}, "pathology_report")
        self.assertEqual(verdict.action, _actions.PASS_THROUGH)
        self.assertEqual(verdict.cause, "er34_applicable")
        self.assertIsNone(verdict.suppressed_reason)

    def test_er34_non_pathology_is_suppressed(self):
        for subtype in ("urinalysis", "ct_chest", "ecg", "cbc", None):
            with self.subTest(subtype=subtype):
                verdict = check_er34_hard_gate({"rule_code": "ER-34"}, subtype)
                self.assertEqual(verdict.action, _actions.SUPPRESS)
                self.assertEqual(verdict.cause, "er34_hard_gate_fail")
                self.assertEqual(verdict.suppressed_reason, "er34_subtype_not_applicable")


if __name__ == "__main__":
    unittest.main()

