from __future__ import annotations

import copy
import unittest
from unittest.mock import patch

from app.services import document_table_page_safety_service as safety


class DocumentTablePageSafetyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.receipt = safety.build_table_page_safety_receipt(
            excluded_page_numbers=[2, 2],
            checked_page_numbers=[1, 2],
            checked_cell_count=3,
            minimum_similarity=0.2,
            threshold=0.9,
        )

    def test_receipt_is_sorted_stable_and_tamper_evident(self):
        self.assertEqual(self.receipt["excluded_page_numbers"], [2])
        replay = safety.build_table_page_safety_receipt(
            excluded_page_numbers={2},
            checked_page_numbers={2, 1},
            checked_cell_count=3,
            minimum_similarity=0.2,
            threshold=0.9,
        )
        self.assertEqual(self.receipt, replay)
        tampered = copy.deepcopy(self.receipt)
        tampered["excluded_page_numbers"] = [3]
        with self.assertRaisesRegex(safety.TablePageSafetyError, "hash_mismatch"):
            safety.validate_table_page_safety_receipt(tampered)

    def test_block_authority_uses_union_and_rejects_conflicting_receipts(self):
        block = {
            "page_no": 1,
            "source_ref": {"page_no": 2, "source_item_page_no": 3},
            "source_boundary_receipt": {"page_no": 2},
        }
        self.assertEqual(safety.block_authority_pages(block), {1, 2, 3})
        block["source_ref"]["source_boundary_receipt"] = {"page_no": 3}
        self.assertIsNone(safety.block_authority_pages(block))

    def test_filter_excludes_cross_page_table_and_all_figures(self):
        ir = {
            "blocks": [
                {"block_id": "safe", "page_no": 1},
                {"block_id": "excluded", "page_no": 2},
                {"block_id": "unknown"},
            ],
            "tables": [{"table_id": "t1", "page_no": 1, "page_numbers": [1, 2]}],
            "table_rows": [{"row_id": "r1", "table_id": "t1", "page_no": 1}],
            "table_cells": [{"cell_id": "c1", "table_id": "t1", "page_no": 1}],
            "figures": [{"figure_id": "f1", "page_no": 1}],
            "figure_nodes": [{"figure_id": "f1"}],
            "figure_edges": [{"figure_id": "f1"}],
        }
        filtered = safety.filter_document_ir_for_table_page_safety(ir, self.receipt)
        self.assertEqual([item["block_id"] for item in filtered["blocks"]], ["safe"])
        self.assertEqual(filtered["tables"], [])
        self.assertEqual(filtered["table_rows"], [])
        self.assertEqual(filtered["table_cells"], [])
        self.assertEqual(filtered["figures"], [])

    def test_source_state_requires_active_matching_receipt(self):
        row = {
            "doc_id": "doc-1",
            "active_parse_run_id": "run-1",
            "active_retrieval_projection_id": "projection-1",
            "ingest_warning_codes_json": '["table_pages_excluded"]',
            "projection_document_id": "doc-1",
            "projection_parse_run_id": "run-1",
            "projection_status": "active",
            "stats_json": {
                "table_page_safety": self.receipt,
                "table_page_safety_hash": self.receipt["receipt_hash"],
            },
        }
        with patch.object(safety, "fetch_one", return_value=row):
            resolved = safety.resolve_canonical_source_safety(object(), "file-1")
        self.assertEqual(resolved["state"], "degraded")
        self.assertEqual(resolved["excluded_page_numbers"], [2])

        row["stats_json"]["table_page_safety_hash"] = "sha256:wrong"
        with patch.object(safety, "fetch_one", return_value=row):
            resolved = safety.resolve_canonical_source_safety(object(), "file-1")
        self.assertEqual(resolved["state"], "indeterminate")

    def test_degraded_text_query_failure_omits_source(self):
        resolved = {
            "state": "degraded",
            "doc_id": "doc-1",
            "parse_run_id": "run-1",
            "projection_id": "projection-1",
            "excluded_page_numbers": [2],
            "warnings": [{"code": "table_pages_excluded", "excluded_page_numbers": [2]}],
        }
        with (
            patch.object(safety, "resolve_canonical_source_safety", return_value=resolved),
            patch.object(safety, "fetch_all", side_effect=RuntimeError("db unavailable")),
        ):
            result = safety.read_degraded_safe_text(object(), "file-1")
        self.assertEqual(result["state"], "indeterminate")
        self.assertEqual(result["content"], "")
        self.assertEqual(result["warnings"][0]["code"], "document_source_safety_indeterminate")


if __name__ == "__main__":
    unittest.main()
