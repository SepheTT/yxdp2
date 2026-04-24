from __future__ import annotations

import json
import os
import unittest
from unittest.mock import patch

from app.core.config import get_settings


def _row(review_type: str, capability_type: str) -> dict:
    return {
        "skill_id": f"skill-{review_type}",
        "skill_code": f"skill-{review_type}",
        "execution_profile": "",
        "skill_scope": "",
        "capability_type": capability_type,
        "skill_version_id": f"sv-{review_type}",
        "version_label": "v1",
        "compiled_dsl_json": json.dumps({"rules": [{"rule_id": "R1", "checkpoint": "阿司匹林用药"}]}),
        "validation_result": "ok",
        "skill_config_json": None,
        "section_schema_json": None,
        "facts_contract_json": None,
        "report_template_json": None,
        "authoring_meta_json": None,
        "reasoning_schema_json": None,
        "runtime_bundle_json": None,
        "authoring_bundle_json": None,
        "clinical_intent": "",
        "logic_notes": "",
        "bound_doc_count": 1,
    }


class TestQcNewCatalogLiveHook(unittest.TestCase):
    def tearDown(self) -> None:
        get_settings.cache_clear()

    def _run_loader(self, flag: str):
        from app.graph.nodes.load_skill_version import load_skill_version

        rows = {
            "chart_qc": _row("chart_qc", "chart_qc"),
            "med_review": _row("med_review", "medication_review"),
        }

        def fake_find_auto(_conn, review_type):
            return rows[review_type]

        state = {"review_types": ["chart_qc", "med_review"], "runtime_options": {}, "patient_facts": {}, "clinical_decision_facts": {}}
        with patch.dict(os.environ, {"JWT_SECRET": "test-secret", "CHART_QC_NEW_CATALOG": flag}, clear=False):
            get_settings.cache_clear()
            with patch("app.graph.nodes.load_skill_version._find_selected_published_skill", return_value=None), patch(
                "app.graph.nodes.load_skill_version._find_auto_published_skill",
                side_effect=fake_find_auto,
            ), patch("app.graph.nodes.load_skill_version.resolve_clinical_runtime_context", return_value={}), patch(
                "app.graph.nodes.load_skill_version.resolve_case_skill_resources",
                return_value={"skill_config": {}, "resolved_rule_assets": [], "reference_scope": {}, "resolved_data_sources": []},
            ), patch("app.graph.nodes.load_skill_version.load_rule_citation_registry_from_db", return_value={}), patch(
                "app.graph.nodes.load_skill_version.load_active_catalog",
                return_value={"version": "v", "catalog_hash": "h", "active_rules": [{"rule_code": "ER-A"}], "inactive_rules": []},
            ) as mock_load, patch("app.graph.nodes.load_skill_version.augment_skill_bundle", wraps=__import__(
                "app.qc_rules.loader",
                fromlist=["augment_skill_bundle"],
            ).augment_skill_bundle) as mock_augment:
                out = load_skill_version(state, object())
        return out, mock_load, mock_augment

    def test_flag_false_does_not_call_augment(self) -> None:
        out, mock_load, mock_augment = self._run_loader("false")

        mock_load.assert_not_called()
        mock_augment.assert_not_called()
        self.assertNotIn("catalog_rules", out["skill_dsl_bundle"]["chart_qc"])

    def test_flag_true_augments_only_chart_qc_review_types(self) -> None:
        out, mock_load, mock_augment = self._run_loader("true")

        mock_load.assert_called_once_with(include_inactive=False)
        mock_augment.assert_called_once()
        self.assertEqual(out["skill_dsl_bundle"]["chart_qc"]["catalog_rules"], [{"rule_code": "ER-A"}])
        self.assertNotIn("catalog_rules", out["skill_dsl_bundle"]["med_review"])


if __name__ == "__main__":
    unittest.main()

