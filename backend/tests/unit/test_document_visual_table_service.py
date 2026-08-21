from __future__ import annotations

import sys
import unittest
from pathlib import Path


_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))


class TestDocumentVisualTableService(unittest.TestCase):
    def _candidate(self) -> dict:
        return {
            "contract_version": "document_visual_table/v1",
            "structure_kind": "table",
            "caption": [{"text": "表1 诊断标准", "bbox": [10, 10, 990, 80]}],
            "row_count": 3,
            "column_count": 2,
            "cells": [
                {"row_index": 1, "column_index": 1, "text": "项目", "is_header": True},
                {"row_index": 1, "column_index": 2, "text": "阈值", "is_header": True},
                {"row_index": 2, "column_index": 1, "text": "空腹血糖"},
                {"row_index": 2, "column_index": 2, "text": "≥7.0 mmol/L"},
                {"row_index": 3, "column_index": 1, "text": "HbA1c"},
                {"row_index": 3, "column_index": 2, "text": "≥6.5%"},
            ],
            "footnotes": [],
            "key_tokens": [
                {"raw_text": "1", "kind": "number"},
                {"raw_text": "≥", "kind": "operator"},
                {"raw_text": "7.0", "kind": "number"},
                {"raw_text": "mmol/L", "kind": "unit"},
                {"raw_text": "≥", "kind": "operator"},
                {"raw_text": "6.5", "kind": "number"},
                {"raw_text": "%", "kind": "unit"},
            ],
            "needs_human_review": False,
            "ambiguities": [],
        }

    def test_key_tokens_preserve_clinical_operators_and_decimal_punctuation(self) -> None:
        from app.services.document_visual_table_service import extract_key_tokens

        self.assertEqual(
            extract_key_tokens("≥7.0 mmol/L; 7.0; ≥70; 7,0; <50×10⁹·L⁻¹"),
            ["≥", "7.0", "mmol/l", "7.0", "≥", "70", "7,0", "<", "50", "×109·l-1"],
        )

    def test_complete_matrix_and_declared_tokens_validate(self) -> None:
        from app.services.document_visual_table_service import validate_visual_table_candidate

        result = validate_visual_table_candidate(self._candidate())
        self.assertTrue(result["valid"], result)

    def test_overlap_and_incomplete_token_inventory_fail_closed(self) -> None:
        from app.services.document_visual_table_service import validate_visual_table_candidate

        candidate = self._candidate()
        candidate["cells"][2]["rowspan"] = 2
        candidate["key_tokens"] = []
        result = validate_visual_table_candidate(candidate)
        self.assertFalse(result["valid"])
        self.assertIn("visual_table_span_overlap", result["errors"])
        self.assertIn("visual_table_key_token_inventory_incomplete", result["warnings"])

    def test_provider_json_stringified_arrays_are_parsed_without_semantic_repair(self) -> None:
        import json

        from app.services.document_visual_table_service import VisualTableCandidate

        candidate = self._candidate()
        candidate["cells"] = json.dumps(candidate["cells"], ensure_ascii=False)
        parsed = VisualTableCandidate.model_validate(candidate)
        self.assertEqual(len(parsed.cells), 6)
        self.assertEqual(parsed.cells[3].text, "≥7.0 mmol/L")

    def test_parallel_unbordered_rows_split_only_for_explicit_markers(self) -> None:
        from app.services.document_visual_table_service import normalize_visual_table_candidate

        candidate = self._candidate()
        candidate["row_count"] = 2
        candidate["cells"] = candidate["cells"][:2] + [
            {"row_index": 2, "column_index": 1, "text": "或空腹血糖\n或负荷后2 h血糖"},
            {"row_index": 2, "column_index": 2, "text": "≥7.0 mmol/L\n≥11.1 mmol/L"},
        ]
        normalized = normalize_visual_table_candidate(candidate)
        self.assertEqual(normalized["row_count"], 3)
        self.assertEqual(
            [cell["text"] for cell in normalized["cells"] if cell["column_index"] == 1],
            ["项目", "或空腹血糖", "或负荷后2 h血糖"],
        )
        self.assertIn("parallel_line_row_split:2", normalized["ambiguities"])

    def test_trailing_empty_dimensions_are_trimmed_to_observed_spans(self) -> None:
        from app.services.document_visual_table_service import normalize_visual_table_candidate

        candidate = self._candidate()
        candidate["row_count"] = 4
        normalized = normalize_visual_table_candidate(candidate)
        self.assertEqual(normalized["row_count"], 3)

    def test_declared_dimensions_expand_and_missing_slots_become_explicit_blanks(self) -> None:
        from app.services.document_visual_table_service import normalize_visual_table_candidate

        candidate = self._candidate()
        candidate["row_count"] = 2
        candidate["cells"] = [cell for cell in candidate["cells"] if not (cell["row_index"] == 2 and cell["column_index"] == 2)]
        normalized = normalize_visual_table_candidate(candidate)
        self.assertEqual(normalized["row_count"], 3)
        self.assertTrue(normalized["needs_human_review"])
        self.assertIn("declared_row_count_mismatch:2:3", normalized["ambiguities"])
        self.assertIn("filled_missing_slots:1", normalized["ambiguities"])
        blank = next(cell for cell in normalized["cells"] if cell["row_index"] == 2 and cell["column_index"] == 2)
        self.assertEqual(blank["text"], "")

    def test_missing_interior_slot_is_explicitly_review_required(self) -> None:
        from app.services.document_visual_table_service import normalize_visual_table_candidate

        candidate = self._candidate()
        candidate["cells"] = [
            cell
            for cell in candidate["cells"]
            if not (cell["row_index"] == 2 and cell["column_index"] == 2)
        ]
        normalized = normalize_visual_table_candidate(candidate)
        self.assertTrue(normalized["needs_human_review"])
        self.assertIn("filled_missing_slots:1", normalized["ambiguities"])


if __name__ == "__main__":
    unittest.main()
