from __future__ import annotations

import unittest

from app.qc_verifier.verdict_mapping import (
    map_content_verifier_outcome,
    map_cross_verifier_outcome,
    map_formal_checker_outcome,
)


class TestQcVerifierVerdictMapping(unittest.TestCase):
    def test_formal_mapping(self) -> None:
        self.assertEqual(map_formal_checker_outcome("pass")["status"], "pass")
        self.assertEqual(map_formal_checker_outcome("fail")["status"], "fail")
        self.assertEqual(map_formal_checker_outcome("na")["verifier_status"], "confirmed")
        self.assertEqual(
            map_formal_checker_outcome(
                "na",
                na_is_suppressed=True,
                na_suppressed_reason="not_applicable",
            ),
            {"status": "na", "verifier_status": "suppressed", "suppressed_reason": "not_applicable"},
        )
        self.assertEqual(
            map_formal_checker_outcome("blocked", suppressed_reason="quote_exact_match_failed")["status"],
            "blocked",
        )

    def test_suppressed_requires_reason(self) -> None:
        with self.assertRaises(ValueError):
            map_formal_checker_outcome("na", na_is_suppressed=True)
        with self.assertRaises(ValueError):
            map_content_verifier_outcome("suppressed")

    def test_content_and_cross_mapping(self) -> None:
        self.assertEqual(map_content_verifier_outcome("no_candidate")["status"], "pass")
        self.assertEqual(map_content_verifier_outcome("confirmed"), {"status": "fail", "verifier_status": "confirmed", "suppressed_reason": None})
        self.assertEqual(map_content_verifier_outcome("needs_review")["verifier_status"], "needs_review")
        self.assertEqual(map_content_verifier_outcome("suppressed", suppressed_reason="low_confidence")["status"], "na")
        self.assertEqual(map_cross_verifier_outcome("no_candidate")["status"], "pass")
        self.assertEqual(
            map_cross_verifier_outcome("missing_required_doc", suppressed_reason="missing_required_doc:lab_report"),
            {"status": "blocked", "verifier_status": "suppressed", "suppressed_reason": "missing_required_doc:lab_report"},
        )

    def test_unknown_outcome_fails(self) -> None:
        with self.assertRaises(ValueError):
            map_formal_checker_outcome("maybe")
        with self.assertRaises(ValueError):
            map_cross_verifier_outcome("maybe")


if __name__ == "__main__":
    unittest.main()
