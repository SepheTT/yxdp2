from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock, patch


def _chart_qc_row(**overrides):
    row = {
        "skill_id": "6be6d766-3256-4128-9749-39808aaddf08",
        "skill_name": "病历质控0514",
        "skill_code": "platform-chart-qc-0514-v1",
        "capability_type": "chart_qc",
        "execution_profile": "medical_strict",
        "skill_status": "published",
        "skill_version_id": "7ff2b03e-430f-4977-b6a4-20e56aafb7ae",
        "version_label": "0514-complete-json-stability-shangjichafang-mp3-20260516",
        "is_published": 1,
        "runtime_mode": "review",
        "runtime_adapter": "clinical_case",
        "runtime_status": None,
        "bundle_status": None,
        "created_at": "2026-05-16T00:00:00+00:00",
        "has_external_interface": False,
    }
    row.update(overrides)
    return row


class ExternalChartQcProfileBackfillTests(unittest.TestCase):
    @patch("app.services.external_interface_profile_materialization_service.fetch_one")
    @patch("app.services.external_interface_profile_materialization_service.fetch_all")
    def test_materializes_chart_qc_profile_without_touching_launch_contract(self, mock_fetch_all, mock_fetch_one):
        from app.services.external_interface_profile_materialization_service import (
            materialize_external_interface_profile,
        )

        mock_fetch_all.return_value = [_chart_qc_row()]
        mock_fetch_one.return_value = {"skill_version_id": "7ff2b03e-430f-4977-b6a4-20e56aafb7ae"}

        report = materialize_external_interface_profile(
            MagicMock(),
            profile_id="chart_qc.clinical_case.single_pdf.v1",
            skill_id="6be6d766-3256-4128-9749-39808aaddf08",
            dry_run=False,
        )

        self.assertEqual(len(report["inserted"]), 1)
        self.assertEqual(report["source"], "profile_backfill_script:chart_qc.clinical_case.single_pdf.v1")
        select_sql = mock_fetch_all.call_args.args[1]
        self.assertNotIn("launch_contract_json", select_sql)
        insert_sql = mock_fetch_one.call_args.args[1]
        params = mock_fetch_one.call_args.args[2]
        self.assertIn("INSERT INTO skill_version_external_interfaces", insert_sql)
        self.assertIn("ON CONFLICT (skill_version_id) DO NOTHING", insert_sql)
        self.assertNotIn("skill_versions", insert_sql)
        self.assertEqual(params[2], "external-interface/v1")
        payload = json.loads(params[3])
        self.assertFalse(payload["accepts_text"])
        self.assertEqual(payload["domain_shape"], "case_review")
        self.assertEqual(payload["admin_fixed_fields"], ["skill_id", "skill_version_id", "selected_skill_ids", "kb_doc_ids"])

    @patch("app.services.external_interface_profile_materialization_service.fetch_one")
    @patch("app.services.external_interface_profile_materialization_service.fetch_all")
    def test_dry_run_does_not_insert(self, mock_fetch_all, mock_fetch_one):
        from app.services.external_interface_profile_materialization_service import (
            materialize_external_interface_profile,
        )

        mock_fetch_all.return_value = [_chart_qc_row()]

        report = materialize_external_interface_profile(
            MagicMock(),
            profile_id="chart_qc.clinical_case.single_pdf.v1",
            skill_version_id="7ff2b03e-430f-4977-b6a4-20e56aafb7ae",
            dry_run=True,
        )

        self.assertEqual(report["inserted"][0]["dry_run"], True)
        mock_fetch_one.assert_not_called()

    @patch("app.services.external_interface_profile_materialization_service.fetch_one")
    @patch("app.services.external_interface_profile_materialization_service.fetch_all")
    def test_existing_interface_row_is_not_overwritten(self, mock_fetch_all, mock_fetch_one):
        from app.services.external_interface_profile_materialization_service import (
            materialize_external_interface_profile,
        )

        mock_fetch_all.return_value = [_chart_qc_row(has_external_interface=True)]

        report = materialize_external_interface_profile(
            MagicMock(),
            profile_id="chart_qc.clinical_case.single_pdf.v1",
            all_matching=True,
            dry_run=False,
        )

        self.assertEqual(report["inserted"], [])
        self.assertEqual(report["existing"][0]["skill_version_id"], "7ff2b03e-430f-4977-b6a4-20e56aafb7ae")
        mock_fetch_one.assert_not_called()

    @patch("app.services.external_interface_profile_materialization_service.fetch_one")
    @patch("app.services.external_interface_profile_materialization_service.fetch_all")
    def test_publish_hook_materializes_matching_profile_with_publish_source(self, mock_fetch_all, mock_fetch_one):
        from app.services.external_interface_profile_materialization_service import (
            materialize_matching_external_interface_profile_for_version,
        )

        mock_fetch_all.return_value = [_chart_qc_row()]
        mock_fetch_one.return_value = {"skill_version_id": "7ff2b03e-430f-4977-b6a4-20e56aafb7ae"}

        report = materialize_matching_external_interface_profile_for_version(
            MagicMock(),
            skill_id="6be6d766-3256-4128-9749-39808aaddf08",
            skill_version_id="7ff2b03e-430f-4977-b6a4-20e56aafb7ae",
        )

        self.assertEqual(len(report["inserted"]), 1)
        self.assertEqual(report["source"], "profile_publish_hook:chart_qc.clinical_case.single_pdf.v1")
        params = mock_fetch_one.call_args.args[2]
        self.assertEqual(params[4], "profile_publish_hook:chart_qc.clinical_case.single_pdf.v1")
        self.assertEqual(params[5], "external_facade_profile_publish_hook")

    def test_materialization_requires_explicit_scope_or_all(self):
        from app.services.external_interface_profile_materialization_service import (
            ExternalInterfaceProfileMaterializationError,
            materialize_external_interface_profile,
        )

        with self.assertRaises(ExternalInterfaceProfileMaterializationError):
            materialize_external_interface_profile(
                MagicMock(),
                profile_id="chart_qc.clinical_case.single_pdf.v1",
            )

    @patch("app.services.external_interface_profile_materialization_service.fetch_one")
    @patch("app.services.external_interface_profile_materialization_service.fetch_all")
    def test_skips_non_chart_qc_and_non_clinical_case_versions(self, mock_fetch_all, mock_fetch_one):
        from app.services.external_interface_profile_materialization_service import (
            materialize_external_interface_profile,
        )

        mock_fetch_all.return_value = [
            _chart_qc_row(capability_type="insurance_appeal"),
            _chart_qc_row(runtime_adapter="deep_agent"),
        ]

        report = materialize_external_interface_profile(
            MagicMock(),
            profile_id="chart_qc.clinical_case.single_pdf.v1",
            all_matching=True,
            dry_run=False,
        )

        self.assertEqual(report["inserted"], [])
        self.assertEqual({item["reason"] for item in report["skipped"]}, {"profile_not_matched"})
        mock_fetch_one.assert_not_called()


if __name__ == "__main__":
    unittest.main()
