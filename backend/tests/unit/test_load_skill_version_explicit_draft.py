from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestLoadSkillVersionExplicitDraft(unittest.TestCase):
    @patch("app.graph.nodes.load_skill_version._find_auto_published_skill")
    @patch("app.graph.nodes.load_skill_version._find_selected_published_skill")
    @patch("app.graph.nodes.load_skill_version.load_rule_citation_registry_from_db")
    @patch("app.graph.nodes.load_skill_version.resolve_case_skill_resources")
    @patch("app.graph.nodes.load_skill_version._find_explicit_version_for_run")
    def test_explicit_draft_version_bypasses_published_lookup(
        self,
        mock_find_explicit,
        mock_resolve_resources,
        mock_load_citations,
        mock_find_selected,
        mock_find_auto,
    ) -> None:
        from app.graph.nodes.load_skill_version import load_skill_version

        mock_find_explicit.return_value = {
            "skill_id": "skill-1",
            "skill_code": "skill_code",
            "execution_profile": "medical_strict",
            "skill_scope": "case",
            "capability_type": "chart_qc",
            "applicable_review_type": "chart_qc_case_review",
            "skill_version_id": "draft-1",
            "version_label": "v0.1",
            "compiled_dsl_json": json.dumps({"rules": []}, ensure_ascii=False),
            "validation_result": "pass",
            "skill_config_json": json.dumps({}, ensure_ascii=False),
            "section_schema_json": json.dumps({"sections": []}, ensure_ascii=False),
            "facts_contract_json": json.dumps({"facts": []}, ensure_ascii=False),
            "report_template_json": json.dumps({"template_id": "t-1"}, ensure_ascii=False),
            "authoring_meta_json": json.dumps({}, ensure_ascii=False),
            "reasoning_schema_json": json.dumps({"reasoning_units": []}, ensure_ascii=False),
            "runtime_bundle_json": json.dumps({"bundle_type": "clinical_method_bundle"}, ensure_ascii=False),
            "authoring_bundle_json": json.dumps({}, ensure_ascii=False),
            "clinical_intent": "intent",
            "logic_notes": "notes",
            "facts_contract_id": "chart_qc_inpatient_v2",
            "catalog_id": "chart_qc_shandong_inpatient_v1",
            "catalog_version": "1.0.0",
            "catalog_hash": "sha256:catalog",
            "report_template_id": "chart_qc_inpatient_v1",
            "method_compile_hash": "sha256:compile",
            "bound_doc_count": 0,
        }
        mock_resolve_resources.return_value = {
            "skill_config": {},
            "reference_scope": {},
            "resolved_rule_assets": [],
            "resolved_data_sources": [],
        }
        mock_load_citations.return_value = {}
        state = {
            "review_types": ["chart_qc_case_review"],
            "runtime_options": {"draft_version_id": "draft-1"},
            "patient_facts": {},
            "clinical_decision_facts": {},
            "case_id": "case-1",
            "case_version": 1,
            "flags": {"blocked": False},
            "errors": [],
            "warnings": [],
        }

        result = load_skill_version(state, object())

        self.assertEqual(result["skill_meta_bundle"]["chart_qc_case_review"]["row_source"], "explicit")
        self.assertEqual(result["facts_contract_id"], "chart_qc_inpatient_v2")
        self.assertEqual(result["catalog_id"], "chart_qc_shandong_inpatient_v1")
        self.assertEqual(result["catalog_version"], "1.0.0")
        self.assertEqual(result["catalog_hash"], "sha256:catalog")
        self.assertEqual(result["report_template_id"], "chart_qc_inpatient_v1")
        self.assertEqual(result["method_compile_hash"], "sha256:compile")
        self.assertEqual(
            result["skill_meta_bundle"]["chart_qc_case_review"]["facts_contract_id"],
            "chart_qc_inpatient_v2",
        )
        mock_find_selected.assert_not_called()
        mock_find_auto.assert_not_called()


if __name__ == "__main__":
    unittest.main()
