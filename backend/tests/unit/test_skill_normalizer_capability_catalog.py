from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.skill_normalizer.capability_catalog import (
    catalog_manifest_errors,
    get_capability_catalog_entry,
    list_capability_catalog_entries,
    recommended_capability_chain_for_method,
    validate_capability_chain_for_method,
)
from app.services.skill_normalizer.pipeline import _nl_case_review_pipeline


class TestSkillNormalizerCapabilityCatalog(unittest.TestCase):
    def test_catalog_manifest_uses_existing_runtime_steps_only(self) -> None:
        self.assertFalse(catalog_manifest_errors())

    def test_publishable_mvp_capabilities_are_cataloged(self) -> None:
        entries = {entry.capability_id: entry for entry in list_capability_catalog_entries()}
        for capability_id in (
            "parse_pdf",
            "chunk_documents",
            "extract_patient_facts",
            "extract_clinical_facts_v1",
            "load_skill_version",
            "pre_retrieve_kb",
            "run_reasoning_units",
            "retrieve_evidence",
            "bind_evidence",
            "generate_report",
            "persist_finding",
            "persist_artifact",
            "audit_persist",
            "finalize_run",
        ):
            with self.subTest(capability_id=capability_id):
                self.assertIn(capability_id, entries)
                self.assertTrue(entries[capability_id].display_name)
                self.assertTrue(entries[capability_id].runtime_step)
                self.assertTrue(entries[capability_id].applicable_method_types)

    def test_catalog_covers_publishable_pipeline_steps(self) -> None:
        catalog_ids = {entry.capability_id for entry in list_capability_catalog_entries()}
        for capability_type in ("chart_qc", "medication_analysis", "clinical_method", "hybrid_method"):
            with self.subTest(capability_type=capability_type):
                self.assertTrue(set(_nl_case_review_pipeline(capability_type)).issubset(catalog_ids))

    def test_medication_recommendation_explains_each_group_and_validates(self) -> None:
        chain = recommended_capability_chain_for_method("medication_analysis_case_review")

        self.assertLessEqual(len(chain), 6)
        self.assertTrue(all(group.get("reason") for group in chain))
        self.assertFalse(validate_capability_chain_for_method("medication_analysis_case_review", chain))

    def test_chart_qc_recommendation_keeps_chart_specific_capabilities_suitable(self) -> None:
        chain = recommended_capability_chain_for_method("chart_qc_case_review")
        ids = {
            capability_id
            for group in chain
            for capability_id in group.get("capability_ids", [])
        }

        self.assertIn("populate_chart_assets", ids)
        self.assertFalse(validate_capability_chain_for_method("chart_qc_case_review", chain))

    def test_followup_plan_recommendation_uses_generic_clinical_capabilities(self) -> None:
        chain = recommended_capability_chain_for_method("followup_plan")
        ids = {
            capability_id
            for group in chain
            for capability_id in group.get("capability_ids", [])
        }

        self.assertLessEqual(len(chain), 6)
        self.assertIn("extract_patient_facts", ids)
        self.assertIn("run_reasoning_units", ids)
        self.assertNotIn("populate_chart_assets", ids)
        self.assertFalse(validate_capability_chain_for_method("followup_plan", chain))

    def test_insurance_appeal_recommendation_exposes_hybrid_contract_groups_without_fake_capabilities(self) -> None:
        chain = recommended_capability_chain_for_method(
            "insurance_appeal",
            capability_type="hybrid_method",
            support_status="planned_hybrid",
        )

        self.assertLessEqual(len(chain), 6)
        self.assertIn("hybrid_bundle_contract", {group["group_id"] for group in chain})
        self.assertIn("policy_dependency", {group["group_id"] for group in chain})
        self.assertTrue(all(group.get("reason") for group in chain))
        self.assertTrue(all(not group.get("capability_ids") for group in chain))
        self.assertFalse(validate_capability_chain_for_method("insurance_appeal", chain))

    def test_validator_rejects_unknown_and_unsuitable_capabilities(self) -> None:
        chain = [
            {
                "group_id": "bad_group",
                "group_label": "错误能力",
                "capability_ids": ["missing_capability", "populate_chart_assets"],
                "status": "ready",
                "reason": "测试用能力链。",
            }
        ]

        issues = validate_capability_chain_for_method("medication_analysis_case_review", chain)
        self.assertEqual(
            {issue["reason"] for issue in issues},
            {"capability_not_registered", "capability_not_suitable_for_method_type"},
        )

    def test_catalog_lookup_returns_none_for_unknown_capability(self) -> None:
        self.assertIsNone(get_capability_catalog_entry("missing_capability"))


if __name__ == "__main__":
    unittest.main()
