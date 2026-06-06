from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


def _skill_row(interface_json, **overrides):
    row = {
        "skill_id": "a7f7744b-5129-43ff-9d76-d363a891b529",
        "skill_name": "医保申诉",
        "skill_code": "yibao-appeal",
        "capability_type": "insurance_appeal",
        "execution_profile": "general_flexible",
        "skill_status": "published",
        "skill_version_id": "6e8a66e5-ebc1-4b34-b3ee-cf14018f2b20",
        "version_label": "v0.1.2-restored-bundle-20260513150849",
        "is_published": 1,
        "runtime_mode": "deep_agent",
        "runtime_adapter": "deep_agent",
        "runtime_status": "ready",
        "bundle_status": "ready",
        "external_interface_schema_version": "external-interface/v1" if interface_json is not None else None,
        "interface_json": interface_json,
        "external_interface_source": "batch1_backfill" if interface_json is not None else None,
        "external_interface_updated_at": "2026-05-16T00:00:00+00:00" if interface_json is not None else None,
    }
    row.update(overrides)
    return row


def _text_general_contract():
    return {
        "schema_version": "external-interface/v1",
        "accepts_text": True,
        "accepts_files": False,
        "files_required": False,
        "file_count": {"min": 0, "max": 0},
        "file_policy": {"allowed_content_types": [], "max_file_size_bytes": 100},
        "domain_shape": "general_task",
        "result_shape": "general_result",
    }


def _artifact_general_file_contract():
    return {
        "schema_version": "external-interface/v1",
        "accepts_text": True,
        "accepts_files": True,
        "files_required": True,
        "file_count": {"min": 1, "max": 2},
        "file_policy": {"allowed_content_types": ["application/vnd.sqlite3", "text/plain"], "max_file_size_bytes": 100},
        "domain_shape": "general_task",
        "runtime_file_purpose": "task_materials",
        "result_shape": "artifact_json",
        "result_artifact_path": "yibao_appeal_result.json",
        "result_schema_version": "yibao_appeal_result/v1",
    }


def _case_review_contract():
    return {
        "schema_version": "external-interface/v1",
        "accepts_text": True,
        "accepts_files": True,
        "files_required": True,
        "file_count": {"min": 1, "max": 1},
        "file_policy": {"allowed_content_types": ["application/pdf"], "max_file_size_bytes": 100},
        "domain_shape": "case_review",
        "result_shape": "case_review_report",
    }


def _chart_qc_profile_contract():
    from app.services.external_interface_profile_service import CHART_QC_CLINICAL_CASE_PROFILE

    return dict(CHART_QC_CLINICAL_CASE_PROFILE.interface_payload)


def _admin_user():
    from app.schemas.auth import CurrentUser

    return CurrentUser(
        user_id="admin-1",
        role="admin",
        display_name="Admin",
        auth_method="test",
    )


class ExternalExposureReadinessResolverTests(unittest.TestCase):
    @patch("app.services.external_skill_exposure_readiness_service._attach_existing_exposures")
    @patch("app.services.external_skill_exposure_readiness_service._resolve_external_exposure_readiness_from_row")
    @patch("app.services.external_skill_exposure_readiness_service._load_skill_version_interface")
    def test_single_readiness_attaches_existing_exposure_for_tenant(
        self,
        mock_load_interface,
        mock_resolve_row,
        mock_attach_existing,
    ):
        from app.services.external_skill_exposure_readiness_service import resolve_external_exposure_readiness

        response = {"skill_id": "skill-1", "skill_version_id": "version-1", "blockers": []}
        mock_load_interface.return_value = {"skill_id": "skill-1"}
        mock_resolve_row.return_value = response

        def attach_existing(_conn, *, tenant_id, responses):
            self.assertEqual(tenant_id, "hospital-a")
            responses[0]["existing_exposure"] = {"exposure_id": "exposure-1", "status": "active"}

        mock_attach_existing.side_effect = attach_existing

        result = resolve_external_exposure_readiness(
            MagicMock(),
            skill_id="skill-1",
            skill_version_id="version-1",
            tenant_id="hospital-a",
        )

        self.assertEqual(result["existing_exposure"]["exposure_id"], "exposure-1")
        mock_attach_existing.assert_called_once()

    @patch("app.services.external_skill_exposure_readiness_service._attach_existing_exposures")
    @patch("app.services.external_skill_exposure_readiness_service._tenant_setup_blockers_batch")
    @patch("app.services.external_skill_exposure_readiness_service._resolve_external_exposure_readiness_from_row")
    @patch("app.services.external_skill_exposure_readiness_service._load_skill_version_interfaces")
    def test_batch_readiness_attaches_existing_exposure_for_tenant(
        self,
        mock_load_interfaces,
        mock_resolve_row,
        mock_tenant_blockers_batch,
        mock_attach_existing,
    ):
        from app.services.external_skill_exposure_readiness_service import resolve_external_exposure_readiness_batch

        mock_load_interfaces.return_value = [{"skill_id": "skill-1", "skill_version_id": "version-1"}]
        mock_resolve_row.return_value = {
            "skill_id": "skill-1",
            "skill_version_id": "version-1",
            "status": "ready",
            "contract_source": "explicit",
            "interface": {"adapter_kind": "case_review_pdf", "implemented": True},
            "suggested_external_skill_id": "chart_qc.v1",
            "blockers": [],
        }
        mock_tenant_blockers_batch.return_value = {}

        result = resolve_external_exposure_readiness_batch(
            MagicMock(),
            items=[{"skill_id": "skill-1", "skill_version_id": "version-1"}],
            tenant_id="hospital-a",
        )

        self.assertEqual(result["count"], 1)
        mock_attach_existing.assert_called_once()
        self.assertEqual(mock_attach_existing.call_args.kwargs["tenant_id"], "hospital-a")
        self.assertEqual(mock_attach_existing.call_args.kwargs["responses"][0]["skill_version_id"], "version-1")

    @patch("app.services.external_skill_exposure_readiness_service.fetch_all")
    def test_attach_existing_exposures_prefers_active_and_excludes_archived(self, mock_fetch_all):
        from app.services.external_skill_exposure_readiness_service import _attach_existing_exposures

        mock_fetch_all.return_value = [
            {
                "exposure_id": "active-exposure",
                "external_skill_id": "chart_qc_0516.v1",
                "display_name": "病历质控0516",
                "skill_version_id": "version-1",
                "adapter_kind": "case_review_pdf",
                "status": "active",
                "active_key_prefix": "esk_active",
                "updated_at": "2026-05-17T10:00:00+00:00",
            }
        ]
        responses = [{"skill_version_id": "version-1"}]

        _attach_existing_exposures(MagicMock(), tenant_id="hospital-a", responses=responses)

        sql = mock_fetch_all.call_args.args[1]
        self.assertIn("e.status IN ('active', 'suspended')", sql)
        self.assertIn("CASE e.status WHEN 'active' THEN 0 WHEN 'suspended' THEN 1 ELSE 2 END", sql)
        self.assertEqual(responses[0]["existing_exposure"]["exposure_id"], "active-exposure")
        self.assertEqual(responses[0]["existing_exposure"]["status"], "active")

    @patch("app.services.external_skill_exposure_readiness_service.fetch_one")
    def test_text_only_general_contract_maps_to_ready_text_json_api(self, mock_fetch_one):
        from app.services.external_skill_exposure_readiness_service import resolve_external_exposure_readiness

        mock_fetch_one.side_effect = [_skill_row(_text_general_contract(), capability_type="general_helper"), None]

        result = resolve_external_exposure_readiness(
            MagicMock(),
            skill_id="skill-1",
            skill_version_id="version-1",
        )

        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["interface"]["label"], "Text JSON API")
        self.assertEqual(result["interface"]["adapter_kind"], "general_json_skill")
        self.assertTrue(result["interface"]["implemented"])
        self.assertEqual(result["blockers"], [])

    @patch("app.services.external_skill_exposure_readiness_service.fetch_one")
    def test_insurance_appeal_file_contract_maps_to_ready_file_task_api_after_adapter_enablement(self, mock_fetch_one):
        from app.services.external_skill_interface_metadata_service import insurance_appeal_external_interface_payload
        from app.services.external_skill_exposure_readiness_service import resolve_external_exposure_readiness

        mock_fetch_one.return_value = _skill_row(insurance_appeal_external_interface_payload())

        result = resolve_external_exposure_readiness(
            MagicMock(),
            skill_id="a7f7744b-5129-43ff-9d76-d363a891b529",
            skill_version_id="6e8a66e5-ebc1-4b34-b3ee-cf14018f2b20",
        )

        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["interface"]["label"], "File Task API")
        self.assertEqual(result["interface"]["adapter_kind"], "general_file_skill")
        self.assertTrue(result["interface"]["implemented"])
        self.assertEqual(result["blockers"], [])
        self.assertEqual(result["suggested_file_policy"]["max_files"], 5)
        self.assertEqual(result["suggested_file_policy"]["allowed_content_types"], ["application/pdf"])

    @patch("app.services.external_skill_exposure_readiness_service.fetch_one")
    def test_artifact_json_general_file_contract_maps_to_ready_file_task_api(self, mock_fetch_one):
        from app.services.external_skill_exposure_readiness_service import resolve_external_exposure_readiness

        mock_fetch_one.return_value = _skill_row(_artifact_general_file_contract())

        result = resolve_external_exposure_readiness(
            MagicMock(),
            skill_id="skill-1",
            skill_version_id="version-1",
        )

        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["interface"]["label"], "File Task Artifact JSON API")
        self.assertEqual(result["interface"]["adapter_kind"], "general_file_skill")
        self.assertEqual(result["contract"]["result_shape"], "artifact_json")
        self.assertNotIn("EXECUTION_PROFILE_MISMATCH", [blocker["code"] for blocker in result["blockers"]])

    @patch("app.services.external_skill_exposure_readiness_service.fetch_one")
    def test_missing_external_interface_is_unsupported_without_capability_inference(self, mock_fetch_one):
        from app.services.external_skill_exposure_readiness_service import resolve_external_exposure_readiness

        mock_fetch_one.return_value = _skill_row(None)

        result = resolve_external_exposure_readiness(
            MagicMock(),
            skill_id="skill-1",
            skill_version_id="version-1",
        )

        self.assertEqual(result["status"], "unsupported")
        self.assertEqual(result["contract_source"], "missing")
        self.assertIsNone(result["interface"])
        self.assertEqual(result["blockers"][0]["code"], "EXTERNAL_INPUT_CONTRACT_MISSING")

    @patch("app.services.external_skill_exposure_readiness_service.fetch_one")
    def test_chart_qc_profile_only_readiness_is_blocked_until_materialized(self, mock_fetch_one):
        from app.services.external_skill_exposure_readiness_service import resolve_external_exposure_readiness

        mock_fetch_one.return_value = _skill_row(
            None,
            skill_name="病历质控0514",
            skill_code="platform-chart-qc-0514-v1",
            capability_type="chart_qc",
            execution_profile="medical_strict",
            runtime_adapter="clinical_case",
        )

        result = resolve_external_exposure_readiness(
            MagicMock(),
            skill_id="6be6d766-3256-4128-9749-39808aaddf08",
            skill_version_id="7ff2b03e-430f-4977-b6a4-20e56aafb7ae",
        )

        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["contract_source"], "profile_candidate")
        self.assertEqual(result["blockers"][0]["code"], "EXTERNAL_PROFILE_NOT_MATERIALIZED")
        self.assertEqual(result["profile"]["profile_id"], "chart_qc.clinical_case.single_pdf.v1")
        self.assertEqual(result["profile"]["materialization_status"], "missing")
        self.assertEqual(result["interface"]["adapter_kind"], "case_review_pdf")
        self.assertEqual(result["contract"]["accepts_text"], False)

    @patch("app.services.external_skill_exposure_readiness_service.fetch_one")
    def test_materialized_chart_qc_profile_reports_present_profile_status(self, mock_fetch_one):
        from app.services.external_skill_exposure_readiness_service import resolve_external_exposure_readiness

        mock_fetch_one.return_value = _skill_row(
            _chart_qc_profile_contract(),
            capability_type="chart_qc",
            execution_profile="medical_strict",
            runtime_adapter="clinical_case",
            external_interface_source="profile_backfill_script:chart_qc.clinical_case.single_pdf.v1",
        )

        result = resolve_external_exposure_readiness(
            MagicMock(),
            skill_id="6be6d766-3256-4128-9749-39808aaddf08",
            skill_version_id="7ff2b03e-430f-4977-b6a4-20e56aafb7ae",
        )

        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["profile"]["profile_id"], "chart_qc.clinical_case.single_pdf.v1")
        self.assertEqual(result["profile"]["materialization_status"], "present")
        self.assertEqual(result["blockers"], [])

    @patch("app.services.external_skill_exposure_readiness_service.fetch_one")
    def test_materialized_chart_qc_profile_drift_blocks_readiness(self, mock_fetch_one):
        from app.services.external_skill_exposure_readiness_service import resolve_external_exposure_readiness

        payload = _chart_qc_profile_contract()
        payload["file_policy"] = {"allowed_content_types": ["application/pdf"], "max_file_size_bytes": 12345}
        mock_fetch_one.return_value = _skill_row(
            payload,
            capability_type="chart_qc",
            execution_profile="medical_strict",
            runtime_adapter="clinical_case",
            external_interface_source="profile_backfill_script:chart_qc.clinical_case.single_pdf.v1",
        )

        result = resolve_external_exposure_readiness(
            MagicMock(),
            skill_id="6be6d766-3256-4128-9749-39808aaddf08",
            skill_version_id="7ff2b03e-430f-4977-b6a4-20e56aafb7ae",
        )

        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["profile"]["materialization_status"], "drift")
        self.assertEqual(result["blockers"][0]["code"], "EXTERNAL_INTERFACE_PROFILE_DRIFT")

    @patch("app.services.external_skill_exposure_readiness_service._tenant_setup_blockers")
    @patch("app.services.external_skill_exposure_readiness_service.fetch_one")
    def test_profile_drift_is_not_downgraded_to_setup_required(self, mock_fetch_one, mock_tenant_blockers):
        from app.services.external_skill_exposure_readiness_service import resolve_external_exposure_readiness

        payload = _chart_qc_profile_contract()
        payload["file_policy"] = {"allowed_content_types": ["application/pdf"], "max_file_size_bytes": 12345}
        mock_fetch_one.return_value = _skill_row(
            payload,
            capability_type="chart_qc",
            execution_profile="medical_strict",
            runtime_adapter="clinical_case",
            external_interface_source="profile_backfill_script:chart_qc.clinical_case.single_pdf.v1",
        )
        mock_tenant_blockers.return_value = [
            {"code": "CASE_REVIEW_KB_ALLOWLIST_REQUIRED", "message": "KB setup required."}
        ]

        result = resolve_external_exposure_readiness(
            MagicMock(),
            skill_id="6be6d766-3256-4128-9749-39808aaddf08",
            skill_version_id="7ff2b03e-430f-4977-b6a4-20e56aafb7ae",
            tenant_id="hospital-a",
        )

        self.assertEqual(result["status"], "blocked")
        self.assertEqual([blocker["code"] for blocker in result["blockers"]], ["EXTERNAL_INTERFACE_PROFILE_DRIFT"])
        mock_tenant_blockers.assert_not_called()

    @patch("app.services.external_skill_exposure_readiness_service.fetch_one")
    def test_future_result_shape_is_explicitly_unsupported(self, mock_fetch_one):
        from app.services.external_skill_exposure_readiness_service import resolve_external_exposure_readiness

        payload = _text_general_contract()
        payload["result_shape"] = "table_batch_report"
        mock_fetch_one.return_value = _skill_row(payload)

        result = resolve_external_exposure_readiness(
            MagicMock(),
            skill_id="skill-1",
            skill_version_id="version-1",
        )

        self.assertEqual(result["status"], "unsupported")
        self.assertEqual(result["blockers"][0]["code"], "EXTERNAL_INTERFACE_UNSUPPORTED")

    @patch("app.services.external_skill_exposure_readiness_service.fetch_one")
    def test_unpublished_or_not_ready_version_is_unsupported_before_contract_resolution(self, mock_fetch_one):
        from app.services.external_skill_exposure_readiness_service import resolve_external_exposure_readiness

        mock_fetch_one.return_value = _skill_row(_text_general_contract(), runtime_status="compiling")

        result = resolve_external_exposure_readiness(
            MagicMock(),
            skill_id="skill-1",
            skill_version_id="version-1",
        )

        self.assertEqual(result["status"], "unsupported")
        self.assertEqual(result["contract_source"], "not_checked")
        self.assertEqual(result["blockers"][0]["code"], "RUNTIME_NOT_READY")

    @patch("app.services.external_skill_exposure_readiness_service.fetch_one")
    def test_case_review_contract_requires_medical_strict_profile(self, mock_fetch_one):
        from app.services.external_skill_exposure_readiness_service import resolve_external_exposure_readiness

        mock_fetch_one.return_value = _skill_row(
            _case_review_contract(),
            execution_profile="general_flexible",
            capability_type="case_review",
        )

        result = resolve_external_exposure_readiness(
            MagicMock(),
            skill_id="skill-1",
            skill_version_id="version-1",
        )

        self.assertEqual(result["status"], "unsupported")
        self.assertEqual(result["interface"]["adapter_kind"], "case_review_pdf")
        self.assertEqual(result["blockers"][0]["code"], "EXECUTION_PROFILE_MISMATCH")

    @patch("app.services.library_access_service.resolve_readable_reference_doc_options_for_skill")
    @patch("app.services.external_skill_exposure_readiness_service.fetch_one")
    @patch("app.services.external_skill_exposure_readiness_service.validate_facade_user")
    def test_case_review_tenant_readiness_requires_kb_allowlist(
        self,
        mock_facade_user,
        mock_fetch_one,
        mock_kb_options,
    ):
        from app.services.external_skill_exposure_readiness_service import resolve_external_exposure_readiness

        mock_fetch_one.side_effect = [
            _skill_row(_case_review_contract(), skill_id="skill-1", execution_profile="medical_strict"),
            None,
        ]
        mock_facade_user.return_value = {"user_id": "external_facade:hospital-a", "is_active": True}
        mock_kb_options.return_value = [
            {
                "doc_id": "kb-doc-1",
                "doc_title": "PPI 用药指南",
                "doc_type": "guideline",
                "version_label": "v1",
                "binding_role": "reference",
                "priority": 10,
            }
        ]
        conn = MagicMock()

        result = resolve_external_exposure_readiness(
            conn,
            skill_id="skill-1",
            skill_version_id="version-1",
            tenant_id="hospital-a",
        )

        self.assertEqual(result["status"], "setup_required")
        self.assertEqual(result["blockers"][0]["code"], "CASE_REVIEW_KB_ALLOWLIST_REQUIRED")
        self.assertEqual(result["setup_options"]["kb_doc_ids"][0]["doc_id"], "kb-doc-1")
        mock_kb_options.assert_called_once_with(
            conn,
            user_id="external_facade:hospital-a",
            is_admin=False,
            skill_id="skill-1",
        )

    @patch("app.services.library_access_service.resolve_readable_reference_doc_options_for_skill")
    @patch("app.services.external_skill_exposure_readiness_service.fetch_one")
    @patch("app.services.external_skill_exposure_readiness_service.validate_facade_user")
    def test_case_review_tenant_readiness_skips_kb_allowlist_when_launch_contract_does_not_need_kb(
        self,
        mock_facade_user,
        mock_fetch_one,
        mock_kb_options,
    ):
        from app.services.external_skill_exposure_readiness_service import resolve_external_exposure_readiness

        mock_fetch_one.side_effect = [
            _skill_row(
                _chart_qc_profile_contract(),
                skill_id="skill-0603",
                skill_code="chart_qc_0603",
                capability_type="chart_qc",
                execution_profile="medical_strict",
                runtime_adapter="clinical_case",
                launch_contract_json='{"needs_kb_docs": false}',
            ),
            None,
        ]
        mock_facade_user.return_value = {"user_id": "external_facade:hospital-a", "is_active": True}

        result = resolve_external_exposure_readiness(
            MagicMock(),
            skill_id="skill-0603",
            skill_version_id="version-0603",
            tenant_id="hospital-a",
        )

        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["blockers"], [])
        self.assertFalse(result["kb_docs_required"])
        self.assertIsNone(result["setup_options"])
        self.assertEqual(result["suggested_external_skill_id"], "chart_qc_0603.v1")
        mock_kb_options.assert_not_called()

    @patch("app.services.external_skill_exposure_readiness_service.fetch_one")
    @patch("app.services.external_skill_exposure_readiness_service.validate_general_skill_install_gate")
    @patch("app.services.external_skill_exposure_readiness_service.validate_facade_user")
    def test_tenant_setup_blockers_use_stable_fallback_for_unknown_value_error(
        self,
        mock_facade_user,
        _mock_install_gate,
        mock_fetch_one,
    ):
        from app.services.external_skill_exposure_readiness_service import resolve_external_exposure_readiness

        mock_fetch_one.side_effect = [_skill_row(_text_general_contract(), capability_type="general_helper"), None]
        mock_facade_user.side_effect = ValueError("facade user hospital-a not found")

        result = resolve_external_exposure_readiness(
            MagicMock(),
            skill_id="skill-1",
            skill_version_id="version-1",
            tenant_id="hospital-a",
        )

        self.assertEqual(result["status"], "setup_required")
        self.assertEqual(result["blockers"][0]["code"], "FACADE_USER_VALIDATION_FAILED")


class ExternalExposureReadinessApiTests(unittest.TestCase):
    @patch("app.api.v1.external_admin.resolve_external_exposure_readiness")
    def test_endpoint_normalizes_uuid_ids_before_resolver(self, mock_resolve):
        from app.api.v1.external_admin import external_skill_exposure_readiness_endpoint

        mock_resolve.return_value = {"status": "blocked"}

        result = external_skill_exposure_readiness_endpoint(
            "a7f7744b-5129-43ff-9d76-d363a891b529",
            skill_version_id="6e8a66e5-ebc1-4b34-b3ee-cf14018f2b20",
            tenant_id="hospital-a",
            conn=MagicMock(),
            _current_user=_admin_user(),
        )

        self.assertEqual(result["status"], "blocked")
        mock_resolve.assert_called_once()
        self.assertEqual(
            mock_resolve.call_args.kwargs["skill_id"],
            "a7f7744b-5129-43ff-9d76-d363a891b529",
        )
        self.assertEqual(mock_resolve.call_args.kwargs["tenant_id"], "hospital-a")

    @patch("app.api.v1.external_admin.resolve_external_exposure_readiness")
    def test_endpoint_rejects_non_uuid_before_lookup(self, mock_resolve):
        from fastapi import HTTPException

        from app.api.v1.external_admin import external_skill_exposure_readiness_endpoint

        with self.assertRaises(HTTPException) as ctx:
            external_skill_exposure_readiness_endpoint(
                "not-a-uuid",
                skill_version_id="6e8a66e5-ebc1-4b34-b3ee-cf14018f2b20",
                conn=MagicMock(),
                _current_user=_admin_user(),
            )

        self.assertEqual(ctx.exception.status_code, 404)
        mock_resolve.assert_not_called()

    @patch("app.api.v1.external_admin.resolve_external_exposure_readiness")
    @patch("app.api.v1.external_admin.materialize_matching_external_interface_profile_for_version")
    def test_materialize_profile_endpoint_returns_updated_readiness(self, mock_materialize, mock_resolve):
        from app.api.v1.external_admin import external_skill_profile_materialization_endpoint

        mock_materialize.return_value = {
            "schema_version": "external-interface/v1",
            "profile_id": "chart_qc.clinical_case.single_pdf.v1",
            "inserted": [{"skill_id": "a7f7744b-5129-43ff-9d76-d363a891b529"}],
            "existing": [],
            "skipped": [],
        }
        mock_resolve.return_value = {"status": "setup_required", "blockers": []}

        result = external_skill_profile_materialization_endpoint(
            "a7f7744b-5129-43ff-9d76-d363a891b529",
            "6e8a66e5-ebc1-4b34-b3ee-cf14018f2b20",
            tenant_id="hospital-a",
            conn=MagicMock(),
            _current_user=_admin_user(),
        )

        self.assertEqual(result["materialization"]["profile_id"], "chart_qc.clinical_case.single_pdf.v1")
        self.assertEqual(result["readiness"]["status"], "setup_required")
        self.assertIsNone(result["readiness_error"])
        mock_materialize.assert_called_once()
        self.assertEqual(
            mock_materialize.call_args.kwargs["skill_id"],
            "a7f7744b-5129-43ff-9d76-d363a891b529",
        )
        self.assertEqual(
            mock_materialize.call_args.kwargs["skill_version_id"],
            "6e8a66e5-ebc1-4b34-b3ee-cf14018f2b20",
        )
        mock_resolve.assert_called_once()
        self.assertEqual(mock_resolve.call_args.kwargs["tenant_id"], "hospital-a")

    @patch("app.api.v1.external_admin.resolve_external_exposure_readiness")
    @patch("app.api.v1.external_admin.materialize_matching_external_interface_profile_for_version")
    def test_materialize_profile_endpoint_rejects_skipped_materialization(self, mock_materialize, mock_resolve):
        from fastapi import HTTPException

        from app.api.v1.external_admin import external_skill_profile_materialization_endpoint

        mock_materialize.return_value = {
            "schema_version": "external-interface/v1",
            "inserted": [],
            "existing": [],
            "skipped": [{"reason": "profile_not_matched"}],
        }

        with self.assertRaises(HTTPException) as ctx:
            external_skill_profile_materialization_endpoint(
                "a7f7744b-5129-43ff-9d76-d363a891b529",
                "6e8a66e5-ebc1-4b34-b3ee-cf14018f2b20",
                conn=MagicMock(),
                _current_user=_admin_user(),
            )

        self.assertEqual(ctx.exception.status_code, 409)
        self.assertEqual(ctx.exception.detail["error"], "EXTERNAL_PROFILE_MATERIALIZATION_SKIPPED")
        mock_resolve.assert_not_called()

    @patch("app.api.v1.external_admin.resolve_external_exposure_readiness")
    @patch("app.api.v1.external_admin.materialize_matching_external_interface_profile_for_version")
    def test_materialize_profile_endpoint_returns_materialization_when_readiness_refresh_fails(
        self,
        mock_materialize,
        mock_resolve,
    ):
        from app.services.external_skill_exposure_readiness_service import ExternalExposureReadinessError
        from app.api.v1.external_admin import external_skill_profile_materialization_endpoint

        mock_materialize.return_value = {
            "schema_version": "external-interface/v1",
            "profile_id": "chart_qc.clinical_case.single_pdf.v1",
            "inserted": [{"skill_id": "a7f7744b-5129-43ff-9d76-d363a891b529"}],
            "existing": [],
            "skipped": [],
        }
        mock_resolve.side_effect = ExternalExposureReadinessError(
            503,
            "READINESS_REFRESH_FAILED",
            "readiness refresh failed",
        )

        result = external_skill_profile_materialization_endpoint(
            "a7f7744b-5129-43ff-9d76-d363a891b529",
            "6e8a66e5-ebc1-4b34-b3ee-cf14018f2b20",
            conn=MagicMock(),
            _current_user=_admin_user(),
        )

        self.assertEqual(result["materialization"]["profile_id"], "chart_qc.clinical_case.single_pdf.v1")
        self.assertIsNone(result["readiness"])
        self.assertEqual(result["readiness_error"]["error"], "READINESS_REFRESH_FAILED")
        self.assertEqual(result["readiness_error"]["status_code"], 503)
        mock_materialize.assert_called_once()
        mock_resolve.assert_called_once()


class ExternalInterfaceBoundaryGuardTests(unittest.TestCase):
    def test_runtime_paths_do_not_read_external_interface_metadata(self):
        app_root = Path(__file__).resolve().parents[2] / "app"
        runtime_paths = [
            "services/general_task_service.py",
            "services/general_agent_runtime_service.py",
            "services/deep_agent_tool_runtime_service.py",
            "services/review_service.py",
            "services/skill_run_service.py",
            "services/skill_snapshot_service.py",
            "api/v1/chat.py",
        ]
        forbidden = (
            "skill_version_external_interfaces",
            "external_interface",
            "external_interface_profile_service",
        )
        for rel in runtime_paths:
            source = (app_root / rel).read_text(encoding="utf-8")
            for needle in forbidden:
                with self.subTest(path=rel, needle=needle):
                    self.assertNotIn(needle, source)
        for path in (app_root / "graph").rglob("*.py"):
            source = path.read_text(encoding="utf-8")
            rel = path.relative_to(app_root).as_posix()
            for needle in forbidden:
                with self.subTest(path=rel, needle=needle):
                    self.assertNotIn(needle, source)


if __name__ == "__main__":
    unittest.main()
