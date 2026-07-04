from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from app.services.skill_runtime_drift_audit_service import (
    SKILL_RUNTIME_DRIFT_AUDIT_SCHEMA_VERSION,
    build_skill_runtime_drift_audit,
)


class SkillRuntimeDriftAuditTests(unittest.TestCase):
    @patch("app.services.skill_runtime_drift_audit_service.fetch_all")
    def test_build_skill_runtime_drift_audit_projects_counts(self, mock_fetch_all):
        mock_fetch_all.side_effect = [
            [
                {
                    "skill_id": "skill-market",
                    "skill_name": "Market Skill",
                    "visibility_scope": "user",
                    "install_user_id": "system",
                    "installed_version_id": "version-1",
                }
            ],
            [
                {
                    "skill_id": "skill-system",
                    "skill_name": "System Skill",
                    "visibility_scope": "system",
                    "system_install_count": 1,
                    "published_listing_count": 0,
                }
            ],
            [
                {
                    "skill_id": "skill-null",
                    "skill_name": "Null Visibility",
                    "visibility_scope": None,
                }
            ],
            [
                {
                    "skill_id": "skill-invalid-pin",
                    "skill_name": "Invalid Pin",
                    "visibility_scope": "system",
                    "install_user_id": "system",
                    "installed_version_id": "version-draft",
                    "is_published": 0,
                    "bundle_status": "ready",
                }
            ],
        ]

        report = build_skill_runtime_drift_audit(MagicMock(), limit=50)

        self.assertEqual(report["schema_version"], SKILL_RUNTIME_DRIFT_AUDIT_SCHEMA_VERSION)
        self.assertEqual(report["limit"], 50)
        self.assertEqual(report["summary"]["ignored_system_install_count"], 1)
        self.assertEqual(report["summary"]["system_visibility_grandfather_count"], 1)
        self.assertEqual(report["summary"]["missing_visibility_count"], 1)
        self.assertEqual(report["summary"]["invalid_runtime_pin_count"], 1)
        self.assertEqual(report["ignored_system_installs"][0]["skill_id"], "skill-market")
        self.assertEqual(report["system_visibility_grandfather"][0]["skill_id"], "skill-system")
        self.assertEqual(report["missing_visibility_values"][0]["skill_id"], "skill-null")
        self.assertEqual(report["invalid_runtime_pins"][0]["skill_id"], "skill-invalid-pin")

        invalid_pin_query = mock_fetch_all.call_args_list[3].args[1]
        self.assertIn("sv.skill_version_id IS NULL", invalid_pin_query)
        self.assertNotIn("installed_version_id), '') IS NOT NULL", invalid_pin_query)


if __name__ == "__main__":
    unittest.main()
