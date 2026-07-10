from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.services.rule_asset_service import (
    _build_mapped_rule,
    _load_candidate_file_rows,
    publish_rule_candidates,
)
from app.skills_runtime.prescription_review_engine.facts import CLINICAL_DICTIONARY_FILES


class TestRuleAssetFileImport(unittest.TestCase):
    def test_load_candidate_file_rows_parses_csv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "rules.csv"
            with open(path, "w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(["规则编码", "规则名称", "判定要求"])
                writer.writerow(["R-1", "出院主诉核查", "检查是否存在主诉"])
                writer.writerow(["R-2", "出院诊断核查", "检查是否存在诊断"])

            rows = _load_candidate_file_rows(
                {
                    "file_id": "file-1",
                    "original_name": "rules.csv",
                    "stored_path": str(path),
                }
            )

        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0][1], 2)
        self.assertEqual(rows[0][2]["规则编码"], "R-1")
        self.assertEqual(rows[1][2]["规则名称"], "出院诊断核查")

    def test_build_mapped_rule_generates_rule_card(self) -> None:
        mapped = _build_mapped_rule(
            {
                "规则编码": "R-1",
                "规则名称": "出院记录主诉检查",
                "判定要求": "检查出院记录是否包含主诉",
                "风险等级": "B",
                "说明": "若缺失则提示人工复核",
                "适用场景": "stroke, discharge_record",
            },
            file_row={"file_id": "file-1", "original_name": "rules.csv"},
            sheet_name=None,
            row_number=2,
            column_mapping={
                "rule_code": "规则编码",
                "rule_name": "规则名称",
                "judgment_instruction": "判定要求",
                "severity": "风险等级",
                "explanation_template": "说明",
                "clinical_domains": "适用场景",
            },
            defaults={
                "capability_type": "chart_qc",
                "scope": "case",
                "required_views": "patient_facts,clinical_typing,bad_view",
                "output_finding_type": "issue",
            },
        )

        self.assertEqual(mapped["rule_code"], "R-1")
        self.assertEqual(mapped["capability_type"], "chart_qc")
        self.assertEqual(mapped["scope"], "case")
        self.assertEqual(
            mapped["rule_card_json"]["required_views"],
            ["patient_facts", "clinical_typing"],
        )
        self.assertEqual(mapped["rule_card_json"]["output_template"]["risk_level"], "medium")
        self.assertEqual(mapped["source_trace"]["row_number"], 2)


class TestPublishRuleCandidates(unittest.TestCase):
    @patch("app.services.rule_asset_service.register_asset_identity", return_value="asset-doc-1")
    @patch("app.services.rule_asset_service.compute_asset_content_hash", return_value="sha256:test")
    @patch("app.services.rule_asset_service.execute")
    @patch("app.services.rule_asset_service.fetch_all")
    @patch("app.services.rule_asset_service.fetch_one")
    def test_publish_rule_candidates_creates_rule_asset(
        self,
        mock_fetch_one,
        mock_fetch_all,
        mock_execute,
        mock_compute_asset_content_hash,
        mock_register_asset_identity,
    ) -> None:
        mock_fetch_one.side_effect = [
            {
                "collection_id": "col-1",
                "collection_name": "Collection 1",
                "capability_type": "chart_qc",
                "scope": "case",
                "owner_user_id": "member-1",
                "status": "signed",
                "draft_dictionaries_json": json.dumps(
                    {key: {} for key in CLINICAL_DICTIONARY_FILES}
                ),
            },
            None,
        ]
        rule_card_json = (
            '{"rule_id":"rule-1","judgment_instruction":"检查主诉",'
            '"output_template":{"finding_type":"issue","title":"出院记录主诉检查",'
            '"risk_level":"medium"}}'
        )
        mock_fetch_all.side_effect = [
            [
                {
                    "candidate_row_id": "cand-1",
                    "collection_id": "col-1",
                    "source_file_id": "file-1",
                    "source_sheet_name": None,
                    "source_row_number": 2,
                    "raw_row_json": '{"规则编码":"R-1","规则名称":"出院记录主诉检查"}',
                    "mapped_rule_json": (
                        '{"rule_code":"R-1","rule_name":"出院记录主诉检查",'
                        '"capability_type":"chart_qc","severity":"B","scope":"case",'
                        f'"rule_card_json":{rule_card_json},'
                        '"source_trace":{"file_id":"file-1","row_number":2}}'
                    ),
                    "review_status": "approved",
                    "created_at": "2026-04-01T00:00:00Z",
                }
            ],
            [{"rule_id": "rule-1", "rule_card_json": rule_card_json}],
        ]

        result = publish_rule_candidates(
            MagicMock(),
            "col-1",
            candidate_row_ids=["cand-1"],
            user_id="member-1",
            is_admin=False,
        )

        self.assertEqual(result["published_count"], 1)
        self.assertEqual(result["rules"][0]["rule_code"], "R-1")
        self.assertEqual(result["rules"][0]["capability_type"], "chart_qc")
        self.assertEqual(result["asset_doc_id"], "asset-doc-1")
        self.assertGreaterEqual(mock_execute.call_count, 4)
        mock_compute_asset_content_hash.assert_called_once()
        mock_register_asset_identity.assert_called_once()


if __name__ == "__main__":
    unittest.main()
