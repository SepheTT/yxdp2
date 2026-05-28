from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock, patch


def _profile_row(**overrides):
    payload = {
        "schema_version": "external-interface/v1",
        "accepts_text": False,
        "accepts_files": True,
        "files_required": True,
        "file_count": {"min": 1, "max": 1},
        "file_policy": {
            "allowed_content_types": ["application/pdf"],
            "max_file_size_bytes": 50 * 1024 * 1024,
        },
        "domain_shape": "case_review",
        "runtime_file_purpose": "case_pdf",
        "result_shape": "case_review_report",
        "caller_supplied_fields": [
            "input.case_name",
            "input.patient_id_masked",
            "input.patient_context",
            "files",
        ],
        "admin_fixed_fields": ["skill_id", "skill_version_id", "selected_skill_ids", "kb_doc_ids"],
    }
    row = {
        "skill_id": "skill-1",
        "skill_name": "病历质控0514",
        "skill_code": "chart-qc",
        "capability_type": "chart_qc",
        "execution_profile": "medical_strict",
        "skill_status": "published",
        "skill_version_id": "version-1",
        "version_label": "v1",
        "is_published": 1,
        "runtime_mode": "review",
        "runtime_adapter": "clinical_case",
        "runtime_status": "ready",
        "bundle_status": "ready",
        "external_interface_schema_version": "external-interface/v1",
        "interface_json": payload,
        "source": "profile_publish_hook:chart_qc.clinical_case.single_pdf.v1",
        "updated_at": "now",
    }
    row.update(overrides)
    return row


class ExternalProfilePublishHookTests(unittest.TestCase):
    @patch("app.services.external_interface_profile_materialization_service.materialize_matching_external_interface_profile_for_version")
    def test_publish_hook_uses_savepoint_and_does_not_warn_on_success(self, mock_materialize):
        from app.services.skill_service import _run_external_interface_profile_publish_hook

        mock_materialize.return_value = {"inserted": [{"skill_version_id": "version-1"}]}
        conn = MagicMock()

        warning = _run_external_interface_profile_publish_hook(conn, "skill-1", "version-1")

        self.assertIsNone(warning)
        sql_text = "\n".join(call.args[0] for call in conn.execute.call_args_list)
        self.assertIn("SAVEPOINT external_interface_profile_publish_hook", sql_text)
        self.assertIn("RELEASE SAVEPOINT external_interface_profile_publish_hook", sql_text)
        mock_materialize.assert_called_once_with(
            conn,
            skill_id="skill-1",
            skill_version_id="version-1",
            dry_run=False,
        )

    @patch("app.services.external_interface_profile_materialization_service.materialize_matching_external_interface_profile_for_version")
    def test_publish_hook_failure_rolls_back_savepoint_and_returns_warning(self, mock_materialize):
        from app.services.skill_service import _run_external_interface_profile_publish_hook

        mock_materialize.side_effect = RuntimeError("profile registry unavailable")
        conn = MagicMock()

        warning = _run_external_interface_profile_publish_hook(conn, "skill-1", "version-1")

        self.assertEqual(warning, "external interface profile publish hook failed (see server log)")
        self.assertNotIn("profile registry unavailable", warning or "")
        sql_text = "\n".join(call.args[0] for call in conn.execute.call_args_list)
        self.assertIn("ROLLBACK TO SAVEPOINT external_interface_profile_publish_hook", sql_text)
        self.assertIn("RELEASE SAVEPOINT external_interface_profile_publish_hook", sql_text)


class ExternalProfileDriftReportTests(unittest.TestCase):
    @patch("app.services.external_interface_profile_drift_service.fetch_all")
    def test_drift_report_marks_in_sync_profile_rows(self, mock_fetch_all):
        from app.services.external_interface_profile_drift_service import build_external_interface_profile_drift_report

        mock_fetch_all.return_value = [_profile_row()]

        report = build_external_interface_profile_drift_report(MagicMock())

        self.assertEqual(report["counts"], {"in_sync": 1})
        self.assertEqual(report["items"][0]["profile_version_known"], True)

    @patch("app.services.external_interface_profile_drift_service.fetch_all")
    def test_drift_report_treats_null_optional_fields_as_missing(self, mock_fetch_all):
        from app.services.external_interface_profile_drift_service import build_external_interface_profile_drift_report

        payload = dict(_profile_row()["interface_json"])
        payload["result_artifact_path"] = None
        payload["result_schema_version"] = None
        mock_fetch_all.return_value = [_profile_row(interface_json=payload)]

        report = build_external_interface_profile_drift_report(MagicMock())

        self.assertEqual(report["counts"], {"in_sync": 1})
        self.assertEqual(report["items"][0]["reasons"], [])

    @patch("app.services.external_interface_profile_drift_service.fetch_all")
    def test_drift_report_detects_contract_and_profile_id_drift(self, mock_fetch_all):
        from app.services.external_interface_profile_drift_service import build_external_interface_profile_drift_report

        changed = _profile_row(
            interface_json=json.dumps({"schema_version": "external-interface/v1", "accepts_text": True}),
            source="profile_publish_hook:chart_qc.clinical_case.single_pdf.v0",
        )
        mock_fetch_all.return_value = [changed]

        report = build_external_interface_profile_drift_report(MagicMock())

        item = report["items"][0]
        self.assertEqual(item["status"], "drift")
        self.assertIn("contract_drift", item["reasons"])
        self.assertIn("profile_id_drift", item["reasons"])

    @patch("app.services.external_interface_profile_drift_service.fetch_all")
    def test_drift_report_treats_legacy_sources_as_unknown_without_crashing(self, mock_fetch_all):
        from app.services.external_interface_profile_drift_service import build_external_interface_profile_drift_report

        mock_fetch_all.return_value = [_profile_row(source="batch1_backfill")]

        report = build_external_interface_profile_drift_report(MagicMock())

        item = report["items"][0]
        self.assertEqual(item["status"], "legacy_or_unknown")
        self.assertFalse(item["profile_version_known"])
        self.assertIn("legacy_source", item["reasons"])


if __name__ == "__main__":
    unittest.main()
