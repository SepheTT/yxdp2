from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from app.core.config import get_settings
from app.qc_report.inputs import (
    MissingChartAssetsError,
    UnsupportedScopeError,
    build_compiler_applicability_rows,
    build_report_inputs_from_state,
)


def _catalog(rule: dict | None = None) -> dict:
    return {
        "version": "v",
        "catalog_hash": "hash",
        "active_rules": [
            rule
            or {
                "rule_code": "ER-C",
                "qc_type": "content_qc",
                "rule_name": "content",
                "rule_summary": "summary",
                "severity": "minor",
                "applicability": {"scope": "listed_subtypes", "subtypes": ["lab_report"]},
                "is_active": True,
                "clinical_reviewer": "reviewer",
            }
        ],
        "inactive_rules": [],
    }


def _state() -> dict:
    return {
        "run_id": "rr-d",
        "case_id": "case-1",
        "review_types": ["chart_qc"],
        "skill_meta_bundle": {"chart_qc": {"capability_type": "chart_qc"}},
        "findings": [],
        "document_sections_bundle": {
            "chart_qc": {
                "section_files": [
                    {
                        "index": 1,
                        "section_type": "lab_report",
                        "text": "text",
                        "chart_document_id": "doc-lab",
                        "source_file_id": "sf-lab",
                    }
                ]
            }
        },
        "chart_assets": {
            "source_files": [{"source_file_id": "sf-lab"}],
            "chart_documents": [{"chart_document_id": "doc-lab", "source_file_id": "sf-lab", "normalized_title": "lab"}],
            "subtype_audit_by_chart_document_id": {
                "doc-lab": {"final_subtype": "lab_report", "audit_payload": {"unknown_reason": None}}
            },
            "context": {},
        },
        "qc_verifier_context": {},
    }


class TestQcReportInputsBuilder(unittest.TestCase):
    def tearDown(self) -> None:
        get_settings.cache_clear()

    def test_missing_chart_assets_fails_closed(self) -> None:
        state = _state()
        state.pop("chart_assets")
        with self.assertRaises(MissingChartAssetsError):
            build_report_inputs_from_state(state, catalog=_catalog())

    def test_build_report_inputs_uses_live_final_subtype_not_catalog_shadow(self) -> None:
        state = _state()
        state["catalog_shadow"] = {"shadow_findings": [{"shadow_subtype": "pathology_report"}]}
        inputs = build_report_inputs_from_state(state, catalog=_catalog())

        self.assertEqual(inputs["review_run_id"], "rr-d")
        self.assertEqual(inputs["qc_run_id"], "rr-d::qc")
        self.assertEqual(inputs["catalog_hash"], "hash")
        self.assertEqual(inputs["findings"][0]["status"], "pass")
        self.assertNotIn("pathology_report", str(inputs["findings"]))

    def test_compiler_applicability_rows_match_catalog_verifier_shape(self) -> None:
        rows = build_compiler_applicability_rows(_state(), _catalog())

        self.assertEqual(rows[0]["shadow_subtype"], "lab_report")
        self.assertEqual(rows[0]["shadow_verdict"], "applicable")
        self.assertIn("chart_section_id", rows[0])

    def test_section_only_without_persisted_section_id_fails(self) -> None:
        rule = {
            "rule_code": "ER-SECTION",
            "qc_type": "form_qc",
            "rule_name": "section",
            "rule_summary": "summary",
            "severity": "minor",
            "applicability": {"scope": "section_only"},
            "is_active": True,
            "clinical_reviewer": "reviewer",
        }
        with self.assertRaises(UnsupportedScopeError):
            build_compiler_applicability_rows(_state(), _catalog(rule))

    def test_graph_node_noops_under_legacy(self) -> None:
        from app.graph.nodes.build_report_inputs import build_report_inputs

        state = _state()
        with patch.dict(os.environ, {"JWT_SECRET": "test-secret", "CHART_QC_COMPILER": "legacy"}, clear=False):
            get_settings.cache_clear()
            out = build_report_inputs(state)
        self.assertIs(out, state)
        self.assertNotIn("report_inputs", state)

    def test_graph_node_runs_under_new_primary(self) -> None:
        from app.graph.nodes.build_report_inputs import build_report_inputs

        state = _state()
        with patch.dict(os.environ, {"JWT_SECRET": "test-secret", "CHART_QC_COMPILER": "new_primary"}, clear=False):
            get_settings.cache_clear()
            out = build_report_inputs(state)
        self.assertIs(out, state)
        self.assertIn("report_inputs", state)


if __name__ == "__main__":
    unittest.main()
