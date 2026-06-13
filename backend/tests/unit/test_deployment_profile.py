"""Tests for hospital offline deployment profile helpers."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "lib"))

from deployment_profile import (  # noqa: E402
    DeploymentProfileError,
    default_deployment_profile,
    normalize_deployment_profile,
)


class TestDeploymentProfile(unittest.TestCase):
    def _profile_with_first_item(self, **updates):
        profile = default_deployment_profile()
        profile["external_skills"][0].update(updates)
        return profile

    def test_missing_manifest_profile_uses_hospital_core_defaults(self):
        profile = normalize_deployment_profile({})

        self.assertEqual(profile["profile_id"], "hospital-core-qc")
        self.assertEqual(
            profile["expected_external_skill_ids"],
            ["chart_qc_0519.v1", "chart_qc_0603.v1"],
        )
        self.assertNotIn("insurance_appeal.v2", profile["expected_external_skill_ids"])
        optional_ids = [
            item["external_skill_id"]
            for item in profile["external_skills"]
            if item["requiredness"] == "optional"
        ]
        self.assertEqual(optional_ids, ["insurance_appeal.v2"])
        self.assertTrue(profile["warnings"])

    def test_explicit_profile_normalizes_required_expected_ids(self):
        manifest = {
            "deployment_profile": default_deployment_profile(),
            "expected_external_skill_ids": ["chart_qc_0519.v1", "chart_qc_0603.v1"],
        }

        profile = normalize_deployment_profile(manifest)

        self.assertEqual(profile["warnings"], [])
        self.assertEqual(profile["profile_id"], "hospital-core-qc")
        self.assertEqual(
            profile["expected_external_skill_ids"],
            ["chart_qc_0519.v1", "chart_qc_0603.v1"],
        )

    def test_duplicate_external_skill_id_is_rejected(self):
        profile = default_deployment_profile()
        profile["external_skills"].append(dict(profile["external_skills"][0]))

        with self.assertRaisesRegex(DeploymentProfileError, "duplicate external_skill_id"):
            normalize_deployment_profile({"deployment_profile": profile})

    def test_required_profile_fields_are_validated(self):
        cases = [
            ("external_skill_id", "", "external_skill_id missing"),
            ("skill_code", "", "skill_code missing"),
            ("display_name", "", "display_name missing"),
            ("requiredness", "sometimes", "requiredness must be required or optional"),
        ]

        for field, value, message in cases:
            with self.subTest(field=field):
                profile = self._profile_with_first_item(**{field: value})
                with self.assertRaisesRegex(DeploymentProfileError, message):
                    normalize_deployment_profile({"deployment_profile": profile})

    def test_empty_external_skills_is_rejected(self):
        profile = default_deployment_profile()
        profile["external_skills"] = []

        with self.assertRaisesRegex(DeploymentProfileError, "must be a non-empty list"):
            normalize_deployment_profile({"deployment_profile": profile})

    def test_legacy_expected_ids_are_order_insensitive(self):
        manifest = {
            "deployment_profile": default_deployment_profile(),
            "expected_external_skill_ids": ["chart_qc_0603.v1", "chart_qc_0519.v1"],
        }

        profile = normalize_deployment_profile(manifest)

        self.assertEqual(profile["warnings"], [])

    def test_legacy_expected_ids_warn_when_set_differs(self):
        manifest = {
            "deployment_profile": default_deployment_profile(),
            "expected_external_skill_ids": ["chart_qc_0519.v1"],
        }

        profile = normalize_deployment_profile(manifest)

        self.assertEqual(
            profile["warnings"],
            ["expected_external_skill_ids differs from deployment_profile required external skills"],
        )


if __name__ == "__main__":
    unittest.main()
