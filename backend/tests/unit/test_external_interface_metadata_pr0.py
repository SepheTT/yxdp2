from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from pydantic import ValidationError


def _insurance_row(*, has_external_interface: bool = False) -> dict:
    return {
        "skill_id": "skill-insurance",
        "skill_name": "医保申诉",
        "skill_code": "yibao-appeal",
        "capability_type": "insurance_appeal",
        "execution_profile": "general_flexible",
        "skill_status": "published",
        "skill_version_id": "version-insurance",
        "version_label": "v0.1.2-restored-bundle-20260513150849",
        "is_published": 1,
        "runtime_mode": "deep_agent",
        "runtime_adapter": "deep_agent",
        "runtime_status": "ready",
        "bundle_status": "ready",
        "created_at": "2026-05-13T15:08:49.766655+00:00",
        "has_external_interface": has_external_interface,
    }


class ExternalInterfaceSchemaTests(unittest.TestCase):
    def test_insurance_appeal_payload_is_valid_file_contract(self):
        from app.services.external_skill_interface_metadata_service import (
            insurance_appeal_external_interface_payload,
            validate_external_interface_payload,
        )

        contract = validate_external_interface_payload(insurance_appeal_external_interface_payload())

        self.assertEqual(contract.schema_version, "external-interface/v1")
        self.assertTrue(contract.accepts_text)
        self.assertTrue(contract.accepts_files)
        self.assertTrue(contract.files_required)
        self.assertEqual(contract.file_count.min, 1)
        self.assertEqual(contract.file_count.max, 5)
        self.assertEqual(contract.file_policy.allowed_content_types, ["application/pdf"])
        self.assertEqual(contract.domain_shape, "general_task")
        self.assertEqual(contract.result_shape, "general_result")

    def test_rejects_inconsistent_file_axes(self):
        from app.services.external_skill_interface_metadata_service import validate_external_interface_payload

        with self.assertRaises(ValidationError):
            validate_external_interface_payload(
                {
                    "schema_version": "external-interface/v1",
                    "accepts_text": True,
                    "accepts_files": False,
                    "files_required": False,
                    "file_count": {"min": 0, "max": 1},
                    "file_policy": {"allowed_content_types": [], "max_file_size_bytes": 100},
                    "domain_shape": "general_task",
                    "result_shape": "general_result",
                }
            )

    def test_future_result_shape_can_be_stored_for_resolver_to_mark_unsupported(self):
        from app.services.external_skill_interface_metadata_service import validate_external_interface_payload

        contract = validate_external_interface_payload(
            {
                "schema_version": "external-interface/v1",
                "accepts_text": True,
                "accepts_files": False,
                "files_required": False,
                "file_count": {"min": 0, "max": 0},
                "file_policy": {"allowed_content_types": [], "max_file_size_bytes": 100},
                "domain_shape": "general_task",
                "result_shape": "table_batch_report",
            }
        )

        self.assertEqual(contract.result_shape, "table_batch_report")

    def test_result_shape_is_case_normalized(self):
        from app.services.external_skill_interface_metadata_service import validate_external_interface_payload

        contract = validate_external_interface_payload(
            {
                "schema_version": "external-interface/v1",
                "accepts_text": True,
                "accepts_files": False,
                "files_required": False,
                "file_count": {"min": 0, "max": 0},
                "file_policy": {"allowed_content_types": [], "max_file_size_bytes": 100},
                "domain_shape": "general_task",
                "result_shape": "General_Result",
            }
        )

        self.assertEqual(contract.result_shape, "general_result")


class ExternalInterfaceBackfillTests(unittest.TestCase):
    @patch("app.services.external_skill_interface_metadata_service.fetch_one")
    @patch("app.services.external_skill_interface_metadata_service.fetch_all")
    def test_backfill_inserts_only_audited_insurance_appeal_without_overwrite(
        self,
        mock_fetch_all,
        mock_fetch_one,
    ):
        from app.services.external_skill_interface_metadata_service import backfill_external_interface_metadata

        mock_fetch_all.return_value = [_insurance_row()]
        mock_fetch_one.return_value = {"skill_id": "skill-insurance", "skill_version_id": "version-insurance"}

        report = backfill_external_interface_metadata(MagicMock(), dry_run=False)

        self.assertEqual(report["inserted"], [{"capability_type": "insurance_appeal", "skill_id": "skill-insurance", "skill_version_id": "version-insurance", "dry_run": False}])
        self.assertEqual({item["capability_type"] for item in report["skipped"]}, {"follow_up", "medication_analysis_general"})
        sql = mock_fetch_one.call_args.args[1]
        params = mock_fetch_one.call_args.args[2]
        self.assertIn("INSERT INTO skill_version_external_interfaces", sql)
        self.assertIn("ON CONFLICT (skill_version_id) DO NOTHING", sql)
        self.assertEqual(params[0], "version-insurance")
        self.assertEqual(params[1], "skill-insurance")
        self.assertEqual(params[2], "external-interface/v1")

    @patch("app.services.external_skill_interface_metadata_service.fetch_one")
    @patch("app.services.external_skill_interface_metadata_service.fetch_all")
    def test_backfill_skips_existing_interface_row_without_update(self, mock_fetch_all, mock_fetch_one):
        from app.services.external_skill_interface_metadata_service import backfill_external_interface_metadata

        mock_fetch_all.return_value = [_insurance_row(has_external_interface=True)]

        report = backfill_external_interface_metadata(MagicMock(), dry_run=False)

        self.assertEqual(report["inserted"], [])
        self.assertEqual(report["existing"][0]["skill_version_id"], "version-insurance")
        mock_fetch_one.assert_not_called()

    @patch("app.services.external_skill_interface_metadata_service.fetch_one")
    @patch("app.services.external_skill_interface_metadata_service.fetch_all")
    def test_backfill_dry_run_does_not_insert(self, mock_fetch_all, mock_fetch_one):
        from app.services.external_skill_interface_metadata_service import backfill_external_interface_metadata

        mock_fetch_all.return_value = [_insurance_row()]

        report = backfill_external_interface_metadata(MagicMock(), dry_run=True)

        self.assertEqual(report["inserted"][0]["dry_run"], True)
        mock_fetch_one.assert_not_called()


if __name__ == "__main__":
    unittest.main()
