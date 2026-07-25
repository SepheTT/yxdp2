from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from app.services import document_distillation_lifecycle_service as lifecycle


class DocumentCurrentDerivedServiceTest(unittest.TestCase):
    def test_current_derived_is_reconstructed_from_database_without_run_files(self) -> None:
        version = {
            "version_id": "version-1",
            "version_number": 1,
            "collection_id": "collection-1",
            "parse_run_id": "parse-1",
            "activated_at": "2026-07-25T00:00:00+00:00",
        }
        collection = {
            "source_summary_json": json.dumps(
                {
                    "objective_text": "提取妊娠期建议",
                    "objective_hash": "sha256:objective",
                    "source_run_id": "source-1",
                },
                ensure_ascii=False,
            )
        }
        parse_row = {
            "parse_run_id": "parse-1",
            "distillation_run_id": "source-1",
            "document_ir_hash": "sha256:ir",
            "source_file_id": "file-1",
            "source_file_sha256": "sha256:file",
        }
        ref = {
            "section": "妊娠期",
            "page_no": 3,
            "quote_text": "妊娠期间应监测血药浓度。",
            "quote_hash": "sha256:quote",
            "paragraph_id": "paragraph-1",
            "source_chunk_id": "block-1",
            "document_block_id": "document-block-1",
            "table_id": "table-1",
            "row_id": "row-1",
            "cell_ids": ["cell-1"],
            "cell_header_paths": {"cell-1": ["监测建议"]},
        }
        item = {
            "item_id": "item-1",
            "item_type": "recommendation",
            "claim_text": "建议监测血药浓度。",
            "source_refs_json": json.dumps([ref], ensure_ascii=False),
            "review_decision_json": json.dumps(
                {
                    "action": "accept",
                    "original_statement_text": "监测血药浓度。",
                    "revised_statement_text": "建议监测血药浓度。",
                },
                ensure_ascii=False,
            ),
        }
        with (
            patch.object(
                lifecycle,
                "get_document",
                return_value={"document_id": "doc-1", "title": "指南"},
            ),
            patch.object(
                lifecycle,
                "fetch_one",
                side_effect=[version, collection, parse_row],
            ),
            patch.object(lifecycle, "fetch_all", return_value=[item]),
            patch.object(
                Path,
                "read_text",
                side_effect=AssertionError("current-derived must not read run artifacts"),
            ),
        ):
            result = lifecycle.get_current_derived_document(object(), "doc-1")

        self.assertEqual("提取妊娠期建议", result["objective"]["text"])
        self.assertEqual("source-1", result["source"]["source_run_id"])
        self.assertEqual(1, result["item_count"])
        derived = result["sections"][0]["items"][0]
        self.assertTrue(derived["was_edited"])
        self.assertEqual("监测血药浓度。", derived["original_statement_text"])
        self.assertEqual("建议监测血药浓度。", derived["statement_text"])
        self.assertEqual(
            {"cell-1": ["监测建议"]},
            derived["evidence"][0]["cell_header_paths"],
        )


if __name__ == "__main__":
    unittest.main()
