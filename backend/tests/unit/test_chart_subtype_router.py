from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from app.chart_parser.subtype_router import route_chart_document_subtype
from app.core.config import get_settings
from app.services.chart_document_subtype_classifier import classify_chart_document_subtype


_FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "chart_qc"


class TestChartSubtypeRouter(unittest.TestCase):
    def tearDown(self) -> None:
        get_settings.cache_clear()

    def _with_catalog_flag(self, value: str):
        return patch.dict(os.environ, {"JWT_SECRET": "test-secret", "CHART_QC_NEW_CATALOG": value}, clear=False)

    def test_legacy_flag_off_preserves_first_match_wins(self) -> None:
        with self._with_catalog_flag("false"):
            get_settings.cache_clear()
            result = classify_chart_document_subtype({"title": "CT引导下穿刺病理报告"})

        self.assertEqual(result["final_subtype"], "pathology_report")
        self.assertEqual(result["audit_payload"]["matched_rule"], "pathology_keyword")

    def test_yaml_flag_on_conflict_returns_unknown_with_legacy_keys(self) -> None:
        with self._with_catalog_flag("true"):
            get_settings.cache_clear()
            result = classify_chart_document_subtype({"title": "CT引导下穿刺病理报告"})

        self.assertEqual(result["final_subtype"], "unknown_report")
        payload = result["audit_payload"]
        for key in ("classifier_version", "title_field", "matched_fields", "matched_rule", "unknown_reason"):
            self.assertIn(key, payload)
        self.assertEqual(payload["matched_rule"], "conflict:imaging_report,pathology_report")
        self.assertEqual(payload["conflict_reason"], "conflict:imaging_report,pathology_report")
        self.assertIn("router_version", payload)
        self.assertIn("catalog_hash", payload)

    def test_four_active_v1_subtypes_match_micro_fixtures(self) -> None:
        for fixture_name in ("true_pathology", "urinalysis", "ct_chest", "ecg", "cbc"):
            with self.subTest(fixture=fixture_name):
                payload = json.loads((_FIXTURE_DIR / f"{fixture_name}.json").read_text(encoding="utf-8"))
                document = dict(payload["documents"][0])
                document.pop("subtype_hint", None)
                document["text_preview"] = document.pop("text", "")

                result = route_chart_document_subtype(document)

                self.assertEqual(result["final_subtype"], payload["expected_verdicts"]["document_subtype"])

    def test_microbiology_inactive_is_ignored_for_live_routing(self) -> None:
        result = route_chart_document_subtype({"title": "微生物培养及药敏报告"})

        self.assertEqual(result["final_subtype"], "unknown_report")

    def test_subtype_hint_is_ignored(self) -> None:
        result = route_chart_document_subtype(
            {
                "title": "普通报告",
                "subtype_hint": "pathology_report",
                "text_preview": "未出现可判定 subtype 的关键词。",
            }
        )

        self.assertEqual(result["final_subtype"], "unknown_report")

    def test_patterns_are_ignorecase_regex_searches_with_lookaround(self) -> None:
        self.assertEqual(
            route_chart_document_subtype({"title": "CHEST CT"})["final_subtype"],
            "imaging_report",
        )
        self.assertEqual(
            route_chart_document_subtype({"title": "contract summary"})["final_subtype"],
            "unknown_report",
        )


if __name__ == "__main__":
    unittest.main()

