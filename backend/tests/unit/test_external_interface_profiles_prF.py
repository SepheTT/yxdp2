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


if __name__ == "__main__":
    unittest.main()
