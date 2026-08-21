from __future__ import annotations

import unittest

from app.services.document_structure_contract import (
    CELL_PARSE_UNKNOWN,
    TABLE_MATRIX_SAFE,
    TABLE_MATRIX_UNTRUSTED,
    expand_table_slot_map,
    graph_qa_eligible,
)


class DocumentStructureContractTests(unittest.TestCase):
    def test_explicit_blank_and_span_form_complete_safe_matrix(self) -> None:
        projection = expand_table_slot_map(
            {
                "table_id": "table-1",
                "row_count": 2,
                "column_count": 2,
                "structure_status": "structured",
                "matrix_source_version": "v3",
            },
            [
                {
                    "table_id": "table-1",
                    "cell_id": "cell-a",
                    "row_index": 1,
                    "column_index": 1,
                    "rowspan": 2,
                    "colspan": 1,
                    "cell_value_state": "source_value",
                    "text": "A",
                },
                {
                    "table_id": "table-1",
                    "cell_id": "cell-b",
                    "row_index": 1,
                    "column_index": 2,
                    "cell_value_state": "source_blank",
                    "text": "",
                },
                {
                    "table_id": "table-1",
                    "cell_id": "cell-c",
                    "row_index": 2,
                    "column_index": 2,
                    "cell_value_state": "source_value",
                    "text": "C",
                },
            ],
        )

        self.assertEqual(projection["matrix_status"], TABLE_MATRIX_SAFE)
        self.assertEqual(len(projection["slots"]), 4)
        inherited = next(slot for slot in projection["slots"] if slot["row_index"] == 2 and slot["column_index"] == 1)
        self.assertEqual(inherited["cell_value_state"], "merged_inherited")

    def test_missing_slot_is_unknown_not_source_blank(self) -> None:
        projection = expand_table_slot_map(
            {
                "table_id": "table-1",
                "row_count": 1,
                "column_count": 2,
                "structure_status": "structured",
                "matrix_source_version": "v3",
            },
            [{
                "table_id": "table-1",
                "cell_id": "cell-a",
                "row_index": 1,
                "column_index": 1,
                "cell_value_state": "source_value",
                "text": "A",
            }],
        )

        self.assertEqual(projection["matrix_status"], TABLE_MATRIX_UNTRUSTED)
        missing = next(slot for slot in projection["slots"] if slot["column_index"] == 2)
        self.assertEqual(missing["cell_value_state"], CELL_PARSE_UNKNOWN)
        self.assertIn("missing_slot", projection["unknown_reasons"])

    def test_span_overlap_downgrades_colliding_coordinate(self) -> None:
        projection = expand_table_slot_map(
            {
                "table_id": "table-1",
                "row_count": 1,
                "column_count": 2,
                "structure_status": "structured",
                "matrix_source_version": "v3",
            },
            [
                {
                    "table_id": "table-1", "cell_id": "cell-a", "row_index": 1,
                    "column_index": 1, "colspan": 2, "cell_value_state": "source_value", "text": "A",
                },
                {
                    "table_id": "table-1", "cell_id": "cell-b", "row_index": 1,
                    "column_index": 2, "cell_value_state": "source_value", "text": "B",
                },
            ],
        )

        collision = next(slot for slot in projection["slots"] if slot["column_index"] == 2)
        self.assertEqual(projection["matrix_status"], TABLE_MATRIX_UNTRUSTED)
        self.assertEqual(collision["slot_kind"], "ambiguous")
        self.assertEqual(collision["cell_value_state"], CELL_PARSE_UNKNOWN)
        self.assertIsNone(collision["origin_cell_id"])

    def test_graph_requires_exact_accepted_review(self) -> None:
        base = {
            "graph_extraction_status": "structured",
            "graph_review_status": "accepted",
            "graph_hash": "sha256:graph",
            "structure_review": {
                "graph_hash": "sha256:graph",
                "reviewer_user_id": "admin-1",
            },
        }
        self.assertTrue(graph_qa_eligible(base))
        self.assertTrue(graph_qa_eligible({**base, "graph_extraction_status": "needs_human_review"}))
        self.assertFalse(graph_qa_eligible({**base, "structure_review": {**base["structure_review"], "graph_hash": "sha256:old"}}))
        self.assertFalse(graph_qa_eligible({**base, "graph_extraction_status": "parse_failed"}))
        self.assertTrue(graph_qa_eligible({
            **base,
            "parse_run_id": "parse-2",
            "structure_review": {**base["structure_review"], "parse_run_id": "parse-2"},
        }))
        self.assertFalse(graph_qa_eligible({
            **base,
            "parse_run_id": "parse-2",
            "structure_review": {**base["structure_review"], "parse_run_id": "parse-1"},
        }))


if __name__ == "__main__":
    unittest.main()
