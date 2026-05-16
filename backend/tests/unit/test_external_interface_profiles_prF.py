from __future__ import annotations

import unittest

from app.schemas.external_interface import ExternalInterfaceV1
from app.services.external_interface_profile_service import (
    CHART_QC_CLINICAL_CASE_PROFILE_ID,
    enabled_external_interface_profiles,
    match_external_interface_profile,
)
from app.services.external_skill_exposure_readiness_service import _derive_interface


class ExternalInterfaceProfileRegistryTests(unittest.TestCase):
    def test_enabled_profile_templates_validate_against_external_interface_v1(self):
        for profile in enabled_external_interface_profiles():
            with self.subTest(profile_id=profile.profile_id):
                contract = ExternalInterfaceV1.model_validate(profile.interface_payload)
                self.assertEqual(contract.schema_version, "external-interface/v1")

    def test_chart_qc_clinical_case_profile_matches_expected_skill_version_axes(self):
        profile = match_external_interface_profile(
            {
                "capability_type": "chart_qc",
                "runtime_adapter": "clinical_case",
                "execution_profile": "medical_strict",
            }
        )

        self.assertIsNotNone(profile)
        assert profile is not None
        self.assertEqual(profile.profile_id, CHART_QC_CLINICAL_CASE_PROFILE_ID)
        contract = profile.contract()
        self.assertFalse(contract.accepts_text)
        self.assertEqual(_derive_interface(contract)["adapter_kind"], "case_review_pdf")

    def test_chart_qc_profile_does_not_match_non_medical_or_non_clinical_case_axes(self):
        examples = [
            {"capability_type": "chart_qc", "runtime_adapter": "clinical_case", "execution_profile": "general_flexible"},
            {"capability_type": "chart_qc", "runtime_adapter": "deep_agent", "execution_profile": "medical_strict"},
            {"capability_type": "insurance_appeal", "runtime_adapter": "clinical_case", "execution_profile": "medical_strict"},
        ]
        for row in examples:
            with self.subTest(row=row):
                self.assertIsNone(match_external_interface_profile(row))

    def test_enabled_profiles_have_public_adapter_and_no_internal_caller_fields(self):
        for profile in enabled_external_interface_profiles():
            with self.subTest(profile_id=profile.profile_id):
                contract = profile.contract()
                interface = _derive_interface(contract)
                self.assertIsNotNone(interface)
                assert interface is not None
                self.assertEqual(interface["adapter_kind"], profile.adapter_kind)
                self.assertTrue(interface["label"])
                if contract.accepts_files:
                    self.assertGreaterEqual(contract.file_count.max, contract.file_count.min)
                    self.assertTrue(contract.file_policy.allowed_content_types)
                    self.assertGreater(contract.file_policy.max_file_size_bytes, 0)
                forbidden_fields = {"runtime_origin", "adapter_kind", "selected_skill_ids", "kb_doc_ids"}
                self.assertTrue(
                    forbidden_fields.isdisjoint(set(contract.caller_supplied_fields)),
                    contract.caller_supplied_fields,
                )

    def test_public_projection_strips_internal_result_keys_for_enabled_profiles(self):
        from app.external.adapters import _strip_internal_result_keys
        from app.external.projection import INTERNAL_RESULT_PROJECTION_DENYLIST

        dirty_result = {
            "ok": True,
            "run_id": "internal-run",
            "nested": {
                "file_id": "file-1",
                "storage_key": "secret",
                "_debug": {"review_run_id": "review-1"},
                "visible": "yes",
            },
        }
        for profile in enabled_external_interface_profiles():
            with self.subTest(profile_id=profile.profile_id):
                clean = _strip_internal_result_keys(dirty_result)
                rendered = repr(clean)
                for denied in INTERNAL_RESULT_PROJECTION_DENYLIST:
                    self.assertNotIn(denied, rendered)
                self.assertNotIn("_debug", rendered)
                self.assertEqual(clean["nested"]["visible"], "yes")


if __name__ == "__main__":
    unittest.main()
