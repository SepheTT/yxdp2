from __future__ import annotations

import unittest
from copy import deepcopy
from unittest.mock import patch

from app.qc_rules.loader import load_active_catalog
from app.qc_rules.shadow_evaluator import evaluate_shadow_catalog


def _state() -> dict:
    return {
        "run_id": "rr-shadow",
        "findings": [{"finding_id": "live-1"}],
        "document_sections_bundle": {
            "chart_qc": {
                "section_files": [
                    {
                        "index": 0,
                        "section_type": "lab_report",
                        "instance_name": "血常规报告",
                        "text": "血常规：WBC 18.5。",
                    }
                ]
            }
        },
        "qc_verifier_context": {
            "chart_document_id_by_section_id": {"lab_report#0": "cdoc-lab"},
            "source_file_id_by_section_id": {"lab_report#0": "sf-lab"},
        },
    }


class TestQcCatalogShadowEvaluator(unittest.TestCase):
    def test_shadow_payload_is_deterministic_and_has_required_shape(self) -> None:
        catalog = load_active_catalog(include_inactive=True)
        state = _state()
        original_findings = deepcopy(state["findings"])

        first = evaluate_shadow_catalog(state, catalog)
        second = evaluate_shadow_catalog(state, catalog)

        self.assertEqual(first, second)
        self.assertEqual(state["findings"], original_findings)
        self.assertEqual(first["shadow_summary"]["candidate_count"], len(first["shadow_findings"]))
        self.assertIn("blocked_count", first["shadow_summary"])
        required = {
            "rule_code",
            "qc_type",
            "subject_type",
            "subject_ref",
            "chart_document_id",
            "source_file_id",
            "shadow_subtype",
            "shadow_verdict",
            "suppressed_reason",
            "notes",
        }
        self.assertTrue(first["shadow_findings"])
        for item in first["shadow_findings"]:
            self.assertTrue(required.issubset(item.keys()))

    def test_er34_non_pathology_uses_pure_helper_and_does_not_mutate_context(self) -> None:
        catalog = load_active_catalog(include_inactive=True)
        state = _state()
        original_context = deepcopy(state["qc_verifier_context"])

        with patch("app.qc_rules.shadow_evaluator.evaluate_er34_with_subtype", wraps=__import__(
            "app.qc_verifier.er34_evaluator",
            fromlist=["evaluate_er34_with_subtype"],
        ).evaluate_er34_with_subtype) as mock_helper:
            payload = evaluate_shadow_catalog(state, catalog)

        mock_helper.assert_called()
        self.assertEqual(state["qc_verifier_context"], original_context)
        er34_rows = [item for item in payload["shadow_findings"] if item["rule_code"] == "ER-34"]
        self.assertEqual(er34_rows[0]["shadow_verdict"], "hard_gate_fail")
        self.assertEqual(er34_rows[0]["suppressed_reason"], "er34_subtype_not_applicable")

    def test_no_llm_calls_are_made(self) -> None:
        catalog = load_active_catalog(include_inactive=True)
        with patch("app.llm.client.LLMClient.call_structured") as mock_call:
            evaluate_shadow_catalog(_state(), catalog)
        mock_call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
