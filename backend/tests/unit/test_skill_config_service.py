from __future__ import annotations

import unittest

from app.services.skill_config_service import infer_skill_scope, normalize_skill_config


class TestSkillConfigService(unittest.TestCase):
    def test_infer_skill_scope_falls_back_from_execution_profile(self):
        self.assertEqual(
            infer_skill_scope(None, execution_profile="general_flexible"),
            "general",
        )
        self.assertEqual(
            infer_skill_scope(None, execution_profile="medical_strict"),
            "case",
        )

    def test_normalize_case_skill_config_filters_to_stable_views(self):
        result = normalize_skill_config(
            "case",
            {
                "required_case_views": ["patient_facts", "clinical_typing", "bad_view"],
                "derived_views": {
                    "enabled": True,
                    "optional_views": ["clinical_phase_draft", "unknown_draft"],
                    "required_local_views": ["risk_event_draft", "unknown_draft"],
                },
                "run_contract": {
                    "needs_case": False,
                    "supports_case_upload": True,
                },
            },
        )

        self.assertEqual(result["required_case_views"], ["patient_facts", "clinical_typing"])
        self.assertEqual(result["derived_views"]["optional_views"], ["clinical_phase_draft"])
        self.assertEqual(result["derived_views"]["required_local_views"], ["risk_event_draft"])
        self.assertTrue(result["run_contract"]["needs_case"])
        self.assertTrue(result["run_contract"]["supports_case_upload"])

    def test_normalize_general_skill_config_disables_case_contract(self):
        result = normalize_skill_config(
            "general",
            {
                "required_case_views": ["patient_facts"],
                "run_contract": {
                    "needs_case": True,
                    "supports_case_upload": True,
                    "needs_data_source": True,
                },
            },
        )

        self.assertEqual(result["required_case_views"], [])
        self.assertFalse(result["run_contract"]["needs_case"])
        self.assertFalse(result["run_contract"]["supports_case_upload"])
        self.assertTrue(result["run_contract"]["needs_data_source"])

    def test_launch_contract_v2_backfills_run_contract_selectors(self):
        result = normalize_skill_config(
            "case",
            {
                "launch_contract": {
                    "contract_schema_version": "v2",
                    "runner_scope": "case",
                    "accepts_file_types": ["xlsx", "xls", "csv"],
                    "requires_upload": True,
                    "needs_kb_docs": True,
                    "needs_rule_assets": True,
                }
            },
        )

        self.assertTrue(result["run_contract"]["needs_case"])
        self.assertTrue(result["run_contract"]["supports_case_upload"])
        self.assertTrue(result["run_contract"]["needs_kb_selector"])
        self.assertTrue(result["run_contract"]["needs_rule_selector"])
        self.assertEqual(result["launch_contract"]["runner_scope"], "case")

    def test_run_contract_overrides_launch_contract_shim(self):
        result = normalize_skill_config(
            "case",
            {
                "launch_contract": {
                    "runner_scope": "case",
                    "accepts_file_types": ["xlsx"],
                    "requires_upload": True,
                    "needs_kb_docs": True,
                    "needs_rule_assets": True,
                },
                "run_contract": {
                    "needs_kb_selector": False,
                    "needs_rule_selector": False,
                },
            },
        )

        self.assertFalse(result["run_contract"]["needs_kb_selector"])
        self.assertFalse(result["run_contract"]["needs_rule_selector"])

    def test_normalize_skill_config_strict_rejects_invalid_case_views(self):
        with self.assertRaisesRegex(ValueError, "unsupported required_case_views"):
            normalize_skill_config(
                "case",
                {"required_case_views": ["patient_facts", "bad_view"]},
                strict=True,
            )


if __name__ == "__main__":
    unittest.main()
