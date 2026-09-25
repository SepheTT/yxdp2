from __future__ import annotations

import sys
import unittest
from pathlib import Path


_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))


class TestDocumentSourceCoverageFigures(unittest.TestCase):
    def test_ocr_unverified_table_page_warns_even_without_body_blocks(self) -> None:
        from app.services.canonical_ingest_service import _document_ir_warning_codes
        from app.services.document_ingest_contract import WARNING_TEXT_LAYER_UNMAPPABLE_OCR_UNVERIFIED

        warnings = _document_ir_warning_codes(
            {"blocks": [], "figures": []},
            table_page_alignment={"ocr_unverified_page_numbers": [1]},
        )
        self.assertEqual(warnings, [WARNING_TEXT_LAYER_UNMAPPABLE_OCR_UNVERIFIED])

    def test_figure_and_its_visual_block_are_nonblocking_separate_review_units(self) -> None:
        from app.services.canonical_ingest_service import _document_ir_warning_codes
        from app.services.document_ingest_contract import WARNING_FIGURE_STRUCTURE_UNVERIFIED
        from app.services.document_source_coverage_service import build_source_coverage_ledger

        document_ir = {
            "parse_run_id": "run-1",
            "ir_hash": "sha256:ir",
            "blocks": [{
                "block_id": "block-figure-1",
                "block_kind": "figure",
                "role_hint": "body",
                "page_no": 9,
            }],
            "tables": [],
            "table_rows": [],
            "table_cells": [],
            "figures": [{
                "figure_id": "figure-1",
                "graph_extraction_status": "unsupported",
                "page_no": 9,
            }],
        }
        ledger = build_source_coverage_ledger(document_ir)

        self.assertTrue(ledger["coverage_complete"])
        self.assertEqual(0, ledger["metrics"]["blocking_unit_count"])
        reasons = {unit["reason"] for unit in ledger["units"]}
        self.assertIn("visual_unit_covered_by_figure_unit", reasons)
        self.assertIn("visual_structure_route_unavailable", reasons)
        self.assertEqual([WARNING_FIGURE_STRUCTURE_UNVERIFIED], _document_ir_warning_codes(document_ir))


if __name__ == "__main__":
    unittest.main()
