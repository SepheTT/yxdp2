from __future__ import annotations

import unittest

from app.qc_verifier.quote_matcher import match_quote_anchors


class TestQcVerifierQuoteMatcher(unittest.TestCase):
    def test_exact_match_with_whitespace_and_nfkc(self) -> None:
        anchors, misses = match_quote_anchors(
            "报告：Ａ  B\nC。",
            [{"quote_text": "A B C", "page": "3"}],
            source_file_id="sf",
            chart_document_id="doc",
        )

        self.assertEqual(misses, [])
        self.assertEqual(len(anchors), 1)
        self.assertEqual(anchors[0]["page_number"], 3)
        self.assertIsInstance(anchors[0]["start_offset"], int)

    def test_nfkc_canonical_composition_matches_combining_marks(self) -> None:
        text = "cafe\u0301-au-lait spot"

        anchors, misses = match_quote_anchors(text, [{"quote_text": "café-au-lait"}])

        self.assertEqual(misses, [])
        self.assertEqual(len(anchors), 1)
        self.assertEqual(anchors[0]["start_offset"], 0)
        self.assertEqual(anchors[0]["end_offset"], len("cafe\u0301-au-lait"))

    def test_empty_and_duplicate_quotes_are_ignored(self) -> None:
        anchors, misses = match_quote_anchors("alpha beta", ["", "alpha", "alpha"])

        self.assertEqual(misses, [])
        self.assertEqual(len(anchors), 1)

    def test_fuzzy_near_miss_does_not_match(self) -> None:
        anchors, misses = match_quote_anchors("alpha beta", ["alpha gamma"])

        self.assertEqual(anchors, [])
        self.assertEqual(misses[0]["reason"], "quote_exact_match_failed")

    def test_invalid_page_hint_falls_back_to_int_page_number(self) -> None:
        anchors, misses = match_quote_anchors(
            "alpha beta",
            [{"quote_text": "alpha", "page": "not-a-page"}],
            page_number="5",
        )

        self.assertEqual(misses, [])
        self.assertEqual(anchors[0]["page_number"], 5)

    def test_invalid_page_values_resolve_to_none(self) -> None:
        anchors, misses = match_quote_anchors(
            "alpha beta",
            [{"quote_text": "alpha", "page": "not-a-page"}],
            page_number="also-bad",
        )

        self.assertEqual(misses, [])
        self.assertIsNone(anchors[0]["page_number"])


if __name__ == "__main__":
    unittest.main()
