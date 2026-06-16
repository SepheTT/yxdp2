"""Unit tests for _g1_verdict — G1 evidence-presence gate pure helper."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # backend/ on path for `app` under discover

from app.services.evidence_convergence_service import _g1_verdict


class TestG1Verdict(unittest.TestCase):
    # ------------------------------------------------------------------ keep --
    def test_surviving_gt0_always_keep_even_with_attempt(self):
        """surviving > 0 wins regardless of had_source_backed_attempt."""
        self.assertEqual(_g1_verdict("reasonable", 2, True), ("keep", None))

    def test_surviving_gt0_needs_review_no_attempt(self):
        """surviving > 0, no prior attempt — still keep."""
        self.assertEqual(_g1_verdict("needs_review", 1, False), ("keep", None))

    def test_non_hard_status_keep(self):
        """insufficient_info is not a hard conclusion; G1 does not govern it."""
        self.assertEqual(_g1_verdict("insufficient_info", 0, True), ("keep", None))

    # --------------------------------------------------------------- downgrade -
    def test_reasonable_no_surviving_no_attempt_downgrade(self):
        """reasonable + 0 surviving + never attempted → downgrade (unverified)."""
        self.assertEqual(
            _g1_verdict("reasonable", 0, False),
            ("downgrade", "G1_downgraded_unverified"),
        )

    # ----------------------------------------------------------------- block --
    def test_needs_review_no_surviving_no_attempt_block(self):
        """needs_review with no evidence at all → block."""
        self.assertEqual(
            _g1_verdict("needs_review", 0, False),
            ("block", "G1_no_source_backed"),
        )

    def test_unreasonable_no_surviving_no_attempt_block(self):
        """unreasonable with no evidence at all → block."""
        self.assertEqual(
            _g1_verdict("unreasonable", 0, False),
            ("block", "G1_no_source_backed"),
        )

    def test_reasonable_no_surviving_had_attempt_block_invalid_citation(self):
        """reasonable + had a citation that failed validation → BLOCK (invalid_citation).

        KEY: must NOT be 'downgrade' — a fabricated/bad citation is more serious
        than merely not having one.
        """
        result = _g1_verdict("reasonable", 0, True)
        self.assertEqual(result, ("block", "invalid_citation"))
        # Explicit guard: must not be downgrade
        self.assertNotEqual(result[0], "downgrade")

    def test_needs_review_no_surviving_had_attempt_block_invalid_citation(self):
        """needs_review + failed citation → block (invalid_citation)."""
        self.assertEqual(
            _g1_verdict("needs_review", 0, True),
            ("block", "invalid_citation"),
        )


if __name__ == "__main__":
    unittest.main()
