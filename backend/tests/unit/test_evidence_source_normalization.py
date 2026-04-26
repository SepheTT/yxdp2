from __future__ import annotations

import unittest

from app.graph.evidence_utils import (
    has_valid_case_and_kb,
    is_valid_evidence_item,
    normalize_evidence_source_scope,
)


class TestEvidenceSourceNormalization(unittest.TestCase):
    def test_chart_section_source_kind_counts_as_case_scope(self) -> None:
        item = {"source_kind": "chart_section", "quote_text": "用药记录"}

        self.assertEqual(normalize_evidence_source_scope(item), "case")
        self.assertTrue(is_valid_evidence_item(item))
        self.assertEqual(has_valid_case_and_kb({"evidence": [item]}), (True, False))

    def test_kb_chunk_source_kind_counts_as_kb_scope(self) -> None:
        item = {"source_kind": "kb_chunk", "quote_text": "指南条文"}

        self.assertEqual(normalize_evidence_source_scope(item), "kb")
        self.assertTrue(is_valid_evidence_item(item))
        self.assertEqual(has_valid_case_and_kb({"evidence": [item]}), (False, True))


if __name__ == "__main__":
    unittest.main()
