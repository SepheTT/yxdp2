from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.document_rule_citation_service import (  # noqa: E402
    build_rule_citation_registry_from_directory,
    build_rule_citation_registry_from_rule_asset_rows,
    load_rule_citation_registry_from_db,
    merge_rule_citation_registries,
    normalize_rule_ref,
    resolve_rule_citation,
)


_FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "chart_qc_eval"


class DocumentRuleCitationServiceTests(unittest.TestCase):
    def test_normalize_rule_ref_handles_rules_and_indicators(self) -> None:
        self.assertEqual(normalize_rule_ref("规则 0038：时间逻辑检查"), "规则0038")
        self.assertEqual(normalize_rule_ref("指标名称 13:二级护理/三级护理出院率"), "指标13")

    def test_build_rule_citation_registry_extracts_real_kb_quotes(self) -> None:
        registry = build_rule_citation_registry_from_directory(_FIXTURE_DIR)

        self.assertIn("规则0038", registry)
        self.assertIn("指标13", registry)

        rule_entry = resolve_rule_citation("规则0038", registry)
        indicator_entry = resolve_rule_citation("指标13", registry)

        self.assertEqual(rule_entry["doc_title"], "kb_rules_excerpt.md")
        self.assertIn("出院时间不能早于入院时间", rule_entry["quote_text"])
        self.assertEqual(indicator_entry["doc_title"], "kb_indicators_excerpt.md")
        self.assertIn("二级护理/三级护理出院率", indicator_entry["quote_text"])

    def test_build_rule_citation_registry_from_rule_asset_rows(self) -> None:
        registry = build_rule_citation_registry_from_rule_asset_rows(
            [
                {
                    "rule_id": "rule-38",
                    "collection_id": "collection-1",
                    "collection_name": "病历质控正式规则源",
                    "rule_code": "规则 0038",
                    "rule_name": "时间逻辑检查",
                    "source_file_id": "file-1",
                    "kb_doc_id": "doc-1",
                    "source_sheet_name": "规则总表",
                    "source_row_number": 12,
                    "source_text": "出院时间不能早于入院时间；若早于入院时间则判为缺陷。",
                    "source_trace_json": '{"raw_row":{"规则编码":"规则0038","要求":"出院时间不能早于入院时间"}}',
                    "kb_doc_title": "chart_qc_rules.xlsx",
                    "source_original_name": "chart_qc_rules.xlsx",
                }
            ]
        )

        self.assertIn("规则0038", registry)
        entry = resolve_rule_citation("规则0038", registry)
        self.assertEqual(entry["source_type"], "rule_asset_source")
        self.assertEqual(entry["doc_title"], "chart_qc_rules.xlsx")
        self.assertEqual(entry["heading"], "时间逻辑检查")
        self.assertIn("出院时间不能早于入院时间", entry["quote_text"])
        self.assertEqual(entry["source_anchor"]["row_number"], 12)

    def test_merge_rule_citation_registries_prefers_rule_asset_sources(self) -> None:
        db_registry = build_rule_citation_registry_from_rule_asset_rows(
            [
                {
                    "rule_id": "rule-38",
                    "collection_id": "collection-1",
                    "collection_name": "病历质控正式规则源",
                    "rule_code": "规则 0038",
                    "rule_name": "时间逻辑检查",
                    "source_file_id": "file-1",
                    "kb_doc_id": "doc-1",
                    "source_sheet_name": "规则总表",
                    "source_row_number": 12,
                    "source_text": "正式规则源：出院时间不能早于入院时间。",
                    "source_trace_json": '{"raw_row":{"规则编码":"规则0038"}}',
                    "kb_doc_title": "chart_qc_rules.xlsx",
                    "source_original_name": "chart_qc_rules.xlsx",
                }
            ]
        )
        fixture_registry = build_rule_citation_registry_from_directory(_FIXTURE_DIR)

        merged = merge_rule_citation_registries(db_registry, fixture_registry)
        resolved = resolve_rule_citation("规则0038", merged)

        self.assertEqual(resolved["source_type"], "rule_asset_source")
        self.assertEqual(resolved["doc_title"], "chart_qc_rules.xlsx")
        self.assertGreaterEqual(len(merged["规则0038"]), 2)

    @patch("app.services.document_rule_citation_service.fetch_all")
    def test_load_rule_citation_registry_from_db_prefers_rule_ids(self, mock_fetch_all) -> None:
        mock_fetch_all.return_value = [
            {
                "rule_id": "rule-38",
                "collection_id": "collection-1",
                "collection_name": "病历质控正式规则源",
                "rule_code": "规则 0038",
                "rule_name": "时间逻辑检查",
                "source_file_id": "file-1",
                "kb_doc_id": "doc-1",
                "source_sheet_name": "规则总表",
                "source_row_number": 12,
                "source_text": "出院时间不能早于入院时间。",
                "source_trace_json": '{"raw_row":{"规则编码":"规则0038"}}',
                "kb_doc_title": "chart_qc_rules.xlsx",
                "source_original_name": "chart_qc_rules.xlsx",
            }
        ]

        registry = load_rule_citation_registry_from_db(
            object(),
            capability_type="chart_qc",
            collection_ids=["collection-fallback"],
            rule_ids=["rule-38"],
        )

        self.assertIn("ra.rule_id = ANY(%s)", mock_fetch_all.call_args.args[1])
        self.assertEqual(mock_fetch_all.call_args.args[2], (["rule-38"],))
        self.assertIn("规则0038", registry)


if __name__ == "__main__":
    unittest.main()
