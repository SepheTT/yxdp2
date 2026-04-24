import json
import unittest
from pathlib import Path

from app.services.chart_document_subtype_classifier import (
    CLASSIFIER_VERSION,
    classify_chart_document_subtype,
)


_FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "chart_qc"


class ChartDocumentSubtypeClassifierTests(unittest.TestCase):
    def test_micro_fixtures_match_expected_subtypes_without_subtype_hint(self) -> None:
        for fixture_name in ("true_pathology", "urinalysis", "ct_chest", "ecg", "cbc"):
            with self.subTest(fixture=fixture_name):
                payload = json.loads((_FIXTURE_DIR / f"{fixture_name}.json").read_text(encoding="utf-8"))
                document = dict(payload["documents"][0])
                document.pop("subtype_hint", None)
                document["text_preview"] = document.pop("text", "")

                result = classify_chart_document_subtype(document)

                self.assertEqual(result["final_subtype"], payload["expected_verdicts"]["document_subtype"])
                self.assertEqual(result["rule_based_subtype"], result["final_subtype"])
                self.assertIsNone(result["llm_subtype"])
                self.assertEqual(result["decision_source"], "rule_based")
                json.dumps(result["audit_payload"], ensure_ascii=False)

    def test_subtype_hint_is_ignored_even_when_present(self) -> None:
        result = classify_chart_document_subtype(
            {
                "title": "报告单",
                "subtype_hint": "pathology_report",
                "text_preview": "普通记录内容，未提供可用于判定报告类型的标题信息。",
            }
        )

        self.assertEqual(result["final_subtype"], "unknown_report")
        self.assertEqual(result["audit_payload"]["unknown_reason"], "no_subtype_keyword_matched")

    def test_title_fallback_accepts_normalized_title_without_title(self) -> None:
        result = classify_chart_document_subtype({"normalized_title": "胸部CT平扫"})

        self.assertEqual(result["final_subtype"], "imaging_report")
        self.assertEqual(result["audit_payload"]["title_field"], "normalized_title")

    def test_missing_title_fields_returns_unknown_even_with_other_metadata(self) -> None:
        result = classify_chart_document_subtype({"document_type": "病理诊断报告"})

        self.assertEqual(result["final_subtype"], "unknown_report")
        self.assertEqual(result["decision_source"], "rule_based")
        self.assertEqual(result["audit_payload"]["classifier_version"], CLASSIFIER_VERSION)
        self.assertEqual(result["audit_payload"]["unknown_reason"], "missing_title_fields")
        self.assertEqual(
            result["audit_payload"]["missing_title_fields"],
            ["normalized_title", "document_title", "title"],
        )

    def test_ambiguous_generic_report_defaults_unknown(self) -> None:
        result = classify_chart_document_subtype({"title": "报告单"})

        self.assertEqual(result["final_subtype"], "unknown_report")
        self.assertEqual(result["audit_payload"]["unknown_reason"], "no_subtype_keyword_matched")


if __name__ == "__main__":
    unittest.main()
