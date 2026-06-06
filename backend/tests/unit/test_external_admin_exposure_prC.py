from __future__ import annotations

import json
import unittest
from types import SimpleNamespace
from unittest.mock import ANY, MagicMock, patch

from pydantic import ValidationError


def _ready_file_task() -> dict:
    return {
        "status": "ready",
        "skill_id": "skill-1",
        "skill_version_id": "version-1",
        "skill_name": "医保申诉",
        "version_label": "v1",
        "interface": {"label": "File Task API", "adapter_kind": "general_file_skill", "implemented": True},
        "contract": {
            "accepts_text": True,
            "accepts_files": True,
            "files_required": True,
            "file_count": {"min": 1, "max": 5},
            "domain_shape": "general_task",
            "result_shape": "general_result",
        },
        "blockers": [],
        "suggested_file_policy": {
            "max_files": 5,
            "allowed_content_types": ["application/pdf"],
            "max_file_size_bytes": 50 * 1024 * 1024,
        },
    }


def _ready_artifact_file_task() -> dict:
    readiness = _ready_file_task()
    readiness["interface"] = {"label": "File Task Artifact JSON API", "adapter_kind": "general_file_skill", "implemented": True}
    readiness["contract"] = {
        **readiness["contract"],
        "result_shape": "artifact_json",
        "result_artifact_path": "yibao_appeal_result.json",
        "result_schema_version": "yibao_appeal_result/v1",
    }
    return readiness


def _setup_required_case_review() -> dict:
    return {
        "status": "setup_required",
        "skill_id": "skill-chart-qc",
        "skill_version_id": "version-chart-qc",
        "skill_name": "病历质控0514",
        "version_label": "v1",
        "interface": {"label": "Single PDF Case Review API", "adapter_kind": "case_review_pdf", "implemented": True},
        "contract": {
            "accepts_text": False,
            "accepts_files": True,
            "files_required": True,
            "file_count": {"min": 1, "max": 1},
            "domain_shape": "case_review",
            "result_shape": "case_review_report",
        },
        "blockers": [
            {
                "code": "CASE_REVIEW_KB_ALLOWLIST_REQUIRED",
                "message": "case_review_pdf exposures require tenant KB allowlist setup.",
                "setup_fields": ["kb_doc_ids"],
            }
        ],
        "suggested_file_policy": {
            "max_files": 1,
            "allowed_content_types": ["application/pdf"],
            "max_file_size_bytes": 50 * 1024 * 1024,
        },
    }


def _setup_required_case_review_with_suggested_id_collision() -> dict:
    readiness = _setup_required_case_review()
    readiness["suggested_external_skill_id"] = "chart_qc.v1"
    readiness["blockers"] = [
        *readiness["blockers"],
        {
            "code": "EXTERNAL_SKILL_ID_ALREADY_EXPOSED",
            "message": "An active exposure already uses the suggested external skill id for this tenant.",
        },
    ]
    return readiness


def _exposure_row(**overrides) -> dict:
    row = {
        "exposure_id": "exposure-1",
        "tenant_id": "tenant-1",
        "tenant_name": "Hospital A",
        "external_skill_id": "insurance_appeal.v1",
        "display_name": "医保申诉",
        "skill_id": "skill-1",
        "skill_name": "医保申诉",
        "skill_version_id": "version-1",
        "version_label": "v1",
        "adapter_kind": "general_file_skill",
        "status": "active",
        "input_schema_json": "{}",
        "output_schema_json": "{}",
        "file_policy_json": json.dumps(
            {
                "max_files": 5,
                "allowed_content_types": ["application/pdf"],
                "max_file_size_bytes": 50 * 1024 * 1024,
            }
        ),
        "runtime_options_json": "{}",
        "active_key_prefix": "esk_prefix",
        "created_by": "admin-1",
        "created_at": "created",
        "updated_at": "updated",
    }
    row.update(overrides)
    return row


class AdminExposureApiServiceTests(unittest.TestCase):
    def test_exposure_update_request_rejects_result_envelope_version(self):
        from app.api.v1.external_admin import AdminExposureUpdateRequest

        with self.assertRaises(ValidationError):
            AdminExposureUpdateRequest.model_validate(
                {"display_name": "医保申诉0601", "result_envelope_version": "external_result_envelope/v1"}
            )

    @patch(
        "app.services.external_skill_exposure_admin_service.generate_external_api_key",
        return_value=("esk_plain", "esk_prefix", "hash"),
    )
    @patch("app.services.external_skill_exposure_admin_service.resolve_external_exposure_readiness")
    @patch("app.services.external_skill_exposure_admin_service.fetch_one")
    def test_create_general_file_exposure_uses_resolver_metadata_and_returns_key_once(
        self,
        mock_fetch_one,
        mock_readiness,
        _mock_key,
    ):
        from app.services.external_skill_exposure_admin_service import create_admin_exposure

        inserted = _exposure_row(adapter_kind="general_file_skill")
        mock_readiness.return_value = _ready_file_task()
        mock_fetch_one.side_effect = [
            {"tenant_id": "tenant-1", "status": "active"},
            None,
            inserted,
            None,
            {"api_key_id": "key-1"},
        ]

        result = create_admin_exposure(
            MagicMock(),
            {
                "tenant_id": "tenant-1",
                "skill_id": "skill-1",
                "skill_version_id": "version-1",
                "external_skill_id": "insurance_appeal.v1",
                "display_name": "医保申诉",
                "file_policy": {"max_files": 3, "allowed_content_types": ["application/pdf"]},
            },
            actor_user_id="admin-1",
        )

        self.assertEqual(result["exposure"]["adapter_kind"], "general_file_skill")
        self.assertEqual(result["exposure"]["file_policy"]["max_files"], 5)
        self.assertEqual(result["api_key"]["plain_key"], "esk_plain")
        self.assertTrue(result["api_key"]["display_once"])
        insert_sql = mock_fetch_one.call_args_list[2].args[1]
        self.assertIn("INSERT INTO external_skill_exposures", insert_sql)
        self.assertIn("adapter_kind", insert_sql)
        mock_readiness.assert_called_once_with(
            ANY,
            skill_id="skill-1",
            skill_version_id="version-1",
            tenant_id="tenant-1",
        )

    @patch(
        "app.services.external_skill_exposure_admin_service.generate_external_api_key",
        return_value=("esk_plain", "esk_prefix", "hash"),
    )
    @patch("app.services.external_skill_exposure_admin_service.resolve_external_exposure_readiness")
    @patch("app.services.external_skill_exposure_admin_service.fetch_one")
    def test_create_artifact_json_exposure_persists_output_contract(
        self,
        mock_fetch_one,
        mock_readiness,
        _mock_key,
    ):
        from app.services.external_skill_exposure_admin_service import create_admin_exposure

        mock_readiness.return_value = _ready_artifact_file_task()
        mock_fetch_one.side_effect = [
            {"tenant_id": "tenant-1", "status": "active"},
            None,
            _exposure_row(
                adapter_kind="general_file_skill",
                output_schema_json=json.dumps(
                    {
                        "schema_version": "external-output/v1",
                        "result_shape": "artifact_json",
                        "result_artifact_path": "yibao_appeal_result.json",
                        "result_schema_version": "yibao_appeal_result/v1",
                    }
                ),
            ),
            None,
            {"api_key_id": "key-1"},
        ]

        result = create_admin_exposure(
            MagicMock(),
            {
                "tenant_id": "tenant-1",
                "skill_id": "skill-1",
                "skill_version_id": "version-1",
                "external_skill_id": "insurance_appeal.v2",
                "display_name": "医保申诉",
            },
            actor_user_id="admin-1",
        )

        self.assertEqual(result["exposure"]["output_schema"]["result_shape"], "artifact_json")
        self.assertEqual(result["exposure"]["output_schema"]["result_artifact_path"], "yibao_appeal_result.json")
        self.assertEqual(result["exposure"]["output_schema"]["result_schema_version"], "yibao_appeal_result/v1")
        insert_params = mock_fetch_one.call_args_list[2].args[2]
        inserted_output_schema = json.loads(insert_params[8])
        self.assertEqual(inserted_output_schema["result_shape"], "artifact_json")
        self.assertEqual(inserted_output_schema["result_artifact_path"], "yibao_appeal_result.json")
        self.assertEqual(inserted_output_schema["result_schema_version"], "yibao_appeal_result/v1")

    @patch(
        "app.services.external_skill_exposure_admin_service.generate_external_api_key",
        return_value=("esk_plain", "esk_prefix", "hash"),
    )
    @patch("app.services.external_skill_exposure_admin_service.resolve_external_exposure_readiness")
    @patch("app.services.external_skill_exposure_admin_service.fetch_one")
    def test_create_exposure_persists_envelope_opt_in_to_output_schema(
        self,
        mock_fetch_one,
        mock_readiness,
        _mock_key,
    ):
        from app.services.external_skill_exposure_admin_service import create_admin_exposure

        mock_readiness.return_value = _ready_artifact_file_task()
        mock_fetch_one.side_effect = [
            {"tenant_id": "tenant-1", "status": "active"},
            None,
            _exposure_row(
                adapter_kind="general_file_skill",
                external_skill_id="insurance_appeal.v2",
                display_name="医保申诉0601",
                output_schema_json=json.dumps(
                    {
                        "schema_version": "external-output/v1",
                        "result_shape": "artifact_json",
                        "result_artifact_path": "yibao_appeal_result.json",
                        "result_schema_version": "yibao_appeal_result/v1",
                        "result_envelope_version": "external_result_envelope/v1",
                    }
                ),
            ),
            None,
            {"api_key_id": "key-1"},
        ]

        result = create_admin_exposure(
            MagicMock(),
            {
                "tenant_id": "tenant-1",
                "skill_id": "skill-1",
                "skill_version_id": "version-1",
                "external_skill_id": "insurance_appeal.v2",
                "display_name": "医保申诉0601",
                "result_envelope_version": "external_result_envelope/v1",
            },
            actor_user_id="admin-1",
        )

        self.assertEqual(result["exposure"]["output_schema"]["result_envelope_version"], "external_result_envelope/v1")
        insert_params = mock_fetch_one.call_args_list[2].args[2]
        inserted_output_schema = json.loads(insert_params[8])
        self.assertEqual(inserted_output_schema["result_envelope_version"], "external_result_envelope/v1")
        self.assertEqual(inserted_output_schema["result_schema_version"], "yibao_appeal_result/v1")

    def test_create_exposure_rejects_invalid_envelope_version(self):
        from app.services.external_skill_exposure_admin_service import ExternalExposureAdminError, create_admin_exposure

        with self.assertRaises(ExternalExposureAdminError) as ctx:
            create_admin_exposure(
                MagicMock(),
                {
                    "skill_id": "skill-1",
                    "skill_version_id": "version-1",
                    "external_skill_id": "insurance_appeal.v2",
                    "display_name": "医保申诉0601",
                    "result_envelope_version": "external_result_envelope/v2",
                },
                actor_user_id="admin-1",
            )

        self.assertEqual(ctx.exception.code, "INVALID_RESULT_ENVELOPE_VERSION")

    @patch("app.services.external_skill_exposure_admin_service.generate_external_api_key")
    @patch("app.services.external_skill_exposure_admin_service.resolve_external_exposure_readiness")
    @patch("app.services.external_skill_exposure_admin_service.fetch_one")
    def test_create_second_tenant_exposure_reuses_existing_active_key(
        self,
        mock_fetch_one,
        mock_readiness,
        mock_key,
    ):
        from app.services.external_skill_exposure_admin_service import create_admin_exposure

        mock_readiness.return_value = _ready_file_task()
        mock_fetch_one.side_effect = [
            {"tenant_id": "tenant-1", "status": "active"},
            None,
            _exposure_row(exposure_id="exposure-2", external_skill_id="other_skill.v1"),
            {"api_key_id": "key-existing", "key_prefix": "esk_existing"},
        ]

        result = create_admin_exposure(
            MagicMock(),
            {
                "tenant_id": "tenant-1",
                "skill_id": "skill-1",
                "skill_version_id": "version-1",
                "external_skill_id": "other_skill.v1",
                "display_name": "Other skill",
            },
            actor_user_id="admin-1",
        )

        self.assertEqual(result["api_key"]["api_key_id"], "key-existing")
        self.assertEqual(result["api_key"]["key_prefix"], "esk_existing")
        self.assertFalse(result["api_key"]["display_once"])
        self.assertTrue(result["api_key"]["reuse_existing"])
        self.assertNotIn("plain_key", result["api_key"])
        mock_key.assert_not_called()

    def test_create_rejects_raw_adapter_override(self):
        from app.services.external_skill_exposure_admin_service import (
            ExternalExposureAdminError,
            create_admin_exposure,
        )

        with self.assertRaises(ExternalExposureAdminError) as ctx:
            create_admin_exposure(
                MagicMock(),
                {
                    "adapter_kind": "general_file_skill",
                    "skill_id": "skill-1",
                    "skill_version_id": "version-1",
                    "external_skill_id": "insurance_appeal.v1",
                    "display_name": "医保申诉",
                },
                actor_user_id="admin-1",
            )

        self.assertEqual(ctx.exception.code, "ADAPTER_OVERRIDE_FORBIDDEN")

    @patch("app.services.external_skill_exposure_admin_service._validated_runtime_options_for_adapter")
    @patch("app.services.external_skill_exposure_admin_service.resolve_external_exposure_readiness")
    @patch("app.services.external_skill_exposure_admin_service.fetch_one")
    def test_create_case_review_exposure_allows_kb_setup_runtime_options(
        self,
        mock_fetch_one,
        mock_readiness,
        mock_validate_runtime_options,
    ):
        from app.services.external_skill_exposure_admin_service import create_admin_exposure

        sanitized_options = {"selected_skill_ids": ["skill-chart-qc"], "kb_doc_ids": ["doc-1"]}
        mock_validate_runtime_options.return_value = sanitized_options
        mock_readiness.return_value = _setup_required_case_review()
        mock_fetch_one.side_effect = [
            {"tenant_id": "hospital-a", "status": "active"},
            None,
            _exposure_row(
                tenant_id="hospital-a",
                external_skill_id="chart_qc.v1",
                display_name="病历质控0514",
                skill_id="skill-chart-qc",
                skill_version_id="version-chart-qc",
                adapter_kind="case_review_pdf",
                runtime_options_json=json.dumps(sanitized_options),
            ),
            {"api_key_id": "key-existing", "key_prefix": "esk_existing"},
        ]

        result = create_admin_exposure(
            MagicMock(),
            {
                "tenant_id": "hospital-a",
                "skill_id": "skill-chart-qc",
                "skill_version_id": "version-chart-qc",
                "external_skill_id": "chart_qc.v1",
                "display_name": "病历质控0514",
                "runtime_options": sanitized_options,
            },
            actor_user_id="admin-1",
        )

        self.assertEqual(result["exposure"]["adapter_kind"], "case_review_pdf")
        self.assertEqual(result["exposure"]["runtime_options"], sanitized_options)
        self.assertEqual(result["exposure"]["output_schema"]["result_shape"], "case_review_report")
        self.assertEqual(result["exposure"]["output_schema"]["default_projection"], "actionable_findings")
        self.assertFalse(result["exposure"]["output_schema"]["includes_markdown"])
        insert_params = mock_fetch_one.call_args_list[2].args[2]
        inserted_output_schema = json.loads(insert_params[8])
        self.assertEqual(inserted_output_schema["default_projection"], "actionable_findings")
        self.assertFalse(inserted_output_schema["includes_markdown"])
        mock_validate_runtime_options.assert_called_once_with(
            ANY,
            adapter_kind="case_review_pdf",
            tenant_id="hospital-a",
            skill_id="skill-chart-qc",
            runtime_options=sanitized_options,
            readiness=mock_readiness.return_value,
        )

    @patch("app.services.external_skill_exposure_admin_service._validated_runtime_options_for_adapter")
    @patch("app.services.external_skill_exposure_admin_service.generate_external_api_key")
    @patch("app.services.external_skill_exposure_admin_service.resolve_external_exposure_readiness")
    @patch("app.services.external_skill_exposure_admin_service.fetch_one")
    def test_create_reactivates_archived_exposure_for_same_tenant_external_id(
        self,
        mock_fetch_one,
        mock_readiness,
        mock_key,
        mock_validate_runtime_options,
    ):
        from app.services.external_skill_exposure_admin_service import create_admin_exposure

        sanitized_options = {"selected_skill_ids": ["skill-chart-qc"], "kb_doc_ids": ["doc-1"]}
        mock_validate_runtime_options.return_value = sanitized_options
        mock_readiness.return_value = _setup_required_case_review()
        mock_fetch_one.side_effect = [
            {"tenant_id": "hospital-a", "status": "active"},
            _exposure_row(
                exposure_id="archived-exposure",
                tenant_id="hospital-a",
                external_skill_id="chart_qc.v1",
                status="archived",
            ),
            _exposure_row(
                exposure_id="archived-exposure",
                tenant_id="hospital-a",
                external_skill_id="chart_qc.v1",
                display_name="病历质控0514",
                skill_id="skill-chart-qc",
                skill_version_id="version-chart-qc",
                adapter_kind="case_review_pdf",
                status="active",
                runtime_options_json=json.dumps(sanitized_options),
            ),
            {"api_key_id": "key-existing", "key_prefix": "esk_existing"},
        ]

        result = create_admin_exposure(
            MagicMock(),
            {
                "tenant_id": "hospital-a",
                "skill_id": "skill-chart-qc",
                "skill_version_id": "version-chart-qc",
                "external_skill_id": "chart_qc.v1",
                "display_name": "病历质控0514",
                "runtime_options": sanitized_options,
            },
            actor_user_id="admin-1",
        )

        self.assertEqual(result["exposure"]["exposure_id"], "archived-exposure")
        self.assertEqual(result["exposure"]["status"], "active")
        self.assertEqual(result["exposure"]["runtime_options"], sanitized_options)
        self.assertTrue(result["api_key"]["reuse_existing"])
        mock_key.assert_not_called()
        update_sql = mock_fetch_one.call_args_list[2].args[1]
        self.assertIn("UPDATE external_skill_exposures", update_sql)
        self.assertIn("status = 'active'", update_sql)
        self.assertNotIn("INSERT INTO external_skill_exposures", update_sql)
        update_params = mock_fetch_one.call_args_list[2].args[2]
        self.assertEqual(update_params[-1], "archived-exposure")

    @patch("app.services.external_skill_exposure_admin_service._validated_runtime_options_for_adapter")
    @patch("app.services.external_skill_exposure_admin_service.resolve_external_exposure_readiness")
    @patch("app.services.external_skill_exposure_admin_service.fetch_one")
    def test_create_allows_custom_external_skill_id_when_suggested_id_is_taken(
        self,
        mock_fetch_one,
        mock_readiness,
        mock_validate_runtime_options,
    ):
        from app.services.external_skill_exposure_admin_service import create_admin_exposure

        sanitized_options = {"selected_skill_ids": ["skill-chart-qc"], "kb_doc_ids": ["doc-1"]}
        mock_validate_runtime_options.return_value = sanitized_options
        mock_readiness.return_value = _setup_required_case_review_with_suggested_id_collision()
        mock_fetch_one.side_effect = [
            {"tenant_id": "hospital-a", "status": "active"},
            None,
            _exposure_row(
                tenant_id="hospital-a",
                external_skill_id="chart_qc_0516.v1",
                display_name="病历质控0516",
                skill_id="skill-chart-qc",
                skill_version_id="version-chart-qc",
                adapter_kind="case_review_pdf",
                runtime_options_json=json.dumps(sanitized_options),
            ),
            {"api_key_id": "key-existing", "key_prefix": "esk_existing"},
        ]

        result = create_admin_exposure(
            MagicMock(),
            {
                "tenant_id": "hospital-a",
                "skill_id": "skill-chart-qc",
                "skill_version_id": "version-chart-qc",
                "external_skill_id": "chart_qc_0516.v1",
                "display_name": "病历质控0516",
                "runtime_options": sanitized_options,
            },
            actor_user_id="admin-1",
        )

        self.assertEqual(result["exposure"]["external_skill_id"], "chart_qc_0516.v1")
        self.assertEqual(result["exposure"]["runtime_options"], sanitized_options)

    def test_requested_external_skill_id_normalizes_suggested_id_collision_blocker(self):
        from app.services.external_skill_exposure_admin_service import (
            _readiness_for_requested_external_skill_id,
        )

        readiness = _setup_required_case_review_with_suggested_id_collision()
        normalized = _readiness_for_requested_external_skill_id(readiness, "chart_qc_0516.v1")

        self.assertEqual(normalized["status"], "setup_required")
        self.assertEqual(
            [blocker["code"] for blocker in normalized["blockers"]],
            ["CASE_REVIEW_KB_ALLOWLIST_REQUIRED"],
        )

        unchanged = _readiness_for_requested_external_skill_id(readiness, "chart_qc.v1")
        self.assertIs(unchanged, readiness)

    @patch("app.services.external_skill_exposure_admin_service._validated_runtime_options_for_adapter")
    @patch("app.services.external_skill_exposure_admin_service.resolve_external_exposure_readiness")
    @patch("app.services.external_skill_exposure_admin_service.fetch_one")
    def test_create_rejects_custom_external_skill_id_when_already_taken(
        self,
        mock_fetch_one,
        mock_readiness,
        mock_validate_runtime_options,
    ):
        from app.services.external_skill_exposure_admin_service import (
            ExternalExposureAdminError,
            create_admin_exposure,
        )

        sanitized_options = {"selected_skill_ids": ["skill-chart-qc"], "kb_doc_ids": ["doc-1"]}
        mock_validate_runtime_options.return_value = sanitized_options
        mock_readiness.return_value = _setup_required_case_review_with_suggested_id_collision()
        mock_fetch_one.side_effect = [
            {"tenant_id": "hospital-a", "status": "active"},
            {"exposure_id": "existing-custom-exposure"},
        ]

        with self.assertRaises(ExternalExposureAdminError) as ctx:
            create_admin_exposure(
                MagicMock(),
                {
                    "tenant_id": "hospital-a",
                    "skill_id": "skill-chart-qc",
                    "skill_version_id": "version-chart-qc",
                    "external_skill_id": "chart_qc_0516.v1",
                    "display_name": "病历质控0516",
                    "runtime_options": sanitized_options,
                },
                actor_user_id="admin-1",
            )

        self.assertEqual(ctx.exception.status_code, 409)
        self.assertEqual(ctx.exception.code, "EXTERNAL_SKILL_ID_COLLISION")

    @patch("app.services.external_skill_exposure_admin_service.resolve_external_exposure_readiness")
    @patch("app.services.external_skill_exposure_admin_service.fetch_one")
    def test_create_rejects_blocked_or_unsupported_readiness(self, mock_fetch_one, mock_readiness):
        from app.services.external_skill_exposure_admin_service import (
            ExternalExposureAdminError,
            create_admin_exposure,
        )

        mock_fetch_one.return_value = {"tenant_id": "tenant-1", "status": "active"}
        mock_readiness.return_value = {
            **_ready_file_task(),
            "status": "blocked",
            "blockers": [{"code": "ADAPTER_NOT_IMPLEMENTED", "message": "blocked"}],
        }

        with self.assertRaises(ExternalExposureAdminError) as ctx:
            create_admin_exposure(
                MagicMock(),
                {
                    "tenant_id": "tenant-1",
                    "skill_id": "skill-1",
                    "skill_version_id": "version-1",
                    "external_skill_id": "insurance_appeal.v1",
                    "display_name": "医保申诉",
                },
                actor_user_id="admin-1",
            )

        self.assertEqual(ctx.exception.status_code, 409)
        self.assertEqual(ctx.exception.code, "EXPOSURE_NOT_READY")
        self.assertEqual(ctx.exception.details["blockers"][0]["code"], "ADAPTER_NOT_IMPLEMENTED")

    @patch("app.services.external_skill_exposure_admin_service.resolve_external_exposure_readiness")
    @patch("app.services.external_skill_exposure_admin_service.fetch_one")
    def test_create_rejects_file_policy_widening(self, mock_fetch_one, mock_readiness):
        from app.services.external_skill_exposure_admin_service import (
            ExternalExposureAdminError,
            create_admin_exposure,
        )

        mock_fetch_one.side_effect = [{"tenant_id": "tenant-1", "status": "active"}, None]
        mock_readiness.return_value = _ready_file_task()

        with self.assertRaises(ExternalExposureAdminError) as ctx:
            create_admin_exposure(
                MagicMock(),
                {
                    "tenant_id": "tenant-1",
                    "skill_id": "skill-1",
                    "skill_version_id": "version-1",
                    "external_skill_id": "insurance_appeal.v1",
                    "display_name": "医保申诉",
                    "file_policy": {"max_files": 6, "allowed_content_types": ["application/pdf"]},
                },
                actor_user_id="admin-1",
            )

        self.assertEqual(ctx.exception.code, "FILE_POLICY_WIDENS_VERSION_CONTRACT")

    @patch("app.services.external_skill_exposure_admin_service.resolve_external_exposure_readiness")
    @patch("app.services.external_skill_exposure_admin_service.execute")
    @patch("app.services.external_skill_exposure_admin_service.fetch_one")
    def test_validate_request_has_no_run_import_or_llm_side_effects(
        self,
        mock_fetch_one,
        mock_execute,
        mock_readiness,
    ):
        from app.services.external_skill_exposure_admin_service import validate_admin_exposure_request

        mock_fetch_one.return_value = _exposure_row()
        mock_readiness.return_value = _ready_file_task()

        result = validate_admin_exposure_request(
            MagicMock(),
            "exposure-1",
            {
                "idempotency_key": "idem-1",
                "request": {
                    "external_skill_id": "insurance_appeal.v1",
                    "input": {"input_text": "hello"},
                    "options": {"mode": "sandbox"},
                },
                "files": [
                    {
                        "client_file_id": "case-1",
                        "original_name": "case.pdf",
                        "content_type": "application/pdf",
                        "size_bytes": 1024,
                    }
                ],
            },
        )

        self.assertTrue(result["valid"])
        mock_execute.assert_not_called()

    @patch("app.services.external_skill_exposure_admin_service.resolve_external_exposure_readiness")
    @patch("app.services.external_skill_exposure_admin_service.execute")
    @patch("app.services.external_skill_exposure_admin_service.fetch_one")
    def test_validate_request_ignores_current_exposure_suggested_id_collision(
        self,
        mock_fetch_one,
        mock_execute,
        mock_readiness,
    ):
        from app.services.external_skill_exposure_admin_service import validate_admin_exposure_request

        exposure = _exposure_row(
            exposure_id="exposure-0603",
            external_skill_id="chart_qc_0603.v1",
            skill_id="skill-0603",
            skill_version_id="version-0603",
            adapter_kind="case_review_pdf",
            runtime_options_json=json.dumps({"selected_skill_ids": ["skill-0603"], "kb_doc_ids": []}),
            file_policy_json=json.dumps(
                {
                    "max_files": 1,
                    "allowed_content_types": ["application/pdf"],
                    "max_file_size_bytes": 50 * 1024 * 1024,
                }
            ),
        )
        mock_fetch_one.side_effect = [
            exposure,
            {"exposure_id": "exposure-0603", "status": "active"},
        ]
        mock_readiness.return_value = {
            "status": "setup_required",
            "suggested_external_skill_id": "chart_qc_0603.v1",
            "kb_docs_required": False,
            "interface": {"label": "Single PDF Case Review API", "adapter_kind": "case_review_pdf", "implemented": True},
            "contract": {
                "accepts_text": False,
                "accepts_files": True,
                "files_required": True,
                "file_count": {"min": 1, "max": 1},
                "domain_shape": "case_review",
                "result_shape": "case_review_report",
            },
            "blockers": [
                {
                    "code": "EXTERNAL_SKILL_ID_ALREADY_EXPOSED",
                    "message": "An active exposure already uses the suggested external skill id for this tenant.",
                }
            ],
            "suggested_file_policy": {
                "max_files": 1,
                "allowed_content_types": ["application/pdf"],
                "max_file_size_bytes": 50 * 1024 * 1024,
            },
        }

        result = validate_admin_exposure_request(
            MagicMock(),
            "exposure-0603",
            {
                "idempotency_key": "idem-0603",
                "request": {
                    "external_skill_id": "chart_qc_0603.v1",
                    "input": {"case_name": "0603开放API本地测试"},
                    "options": {"mode": "sandbox"},
                },
                "files": [
                    {
                        "client_file_id": "case_pdf",
                        "original_name": "case.pdf",
                        "content_type": "application/pdf",
                        "size_bytes": 1024,
                    }
                ],
            },
        )

        self.assertTrue(result["valid"])
        self.assertEqual(result["checks"]["readiness_status"], "ready")
        mock_execute.assert_not_called()

    @patch("app.services.external_skill_exposure_admin_service.resolve_external_exposure_readiness")
    @patch("app.services.external_skill_exposure_admin_service.fetch_one")
    def test_validate_request_reports_format_errors_without_creating_run(self, mock_fetch_one, mock_readiness):
        from app.services.external_skill_exposure_admin_service import validate_admin_exposure_request

        mock_fetch_one.return_value = _exposure_row()
        mock_readiness.return_value = _ready_file_task()

        result = validate_admin_exposure_request(
            MagicMock(),
            "exposure-1",
            {
                "idempotency_key": "",
                "request": {"external_skill_id": "other.v1", "input": []},
                "files": [
                    {
                        "client_file_id": "case-1",
                        "content_type": "application/docx",
                        "size_bytes": 999999999,
                    }
                ],
            },
        )

        self.assertFalse(result["valid"])
        self.assertIn("IDEMPOTENCY_KEY_REQUIRED", {item["code"] for item in result["errors"]})
        self.assertIn("EXTERNAL_SKILL_ID_MISMATCH", {item["code"] for item in result["errors"]})
        self.assertIn("CONTENT_TYPE_NOT_ALLOWED", {item["code"] for item in result["errors"]})

    @patch("app.services.external_skill_exposure_admin_service.resolve_external_exposure_readiness")
    @patch("app.services.external_skill_exposure_admin_service.fetch_one")
    def test_validate_request_reports_forbidden_internal_fields(self, mock_fetch_one, mock_readiness):
        from app.services.external_skill_exposure_admin_service import validate_admin_exposure_request

        mock_fetch_one.return_value = _exposure_row()
        mock_readiness.return_value = _ready_file_task()

        result = validate_admin_exposure_request(
            MagicMock(),
            "exposure-1",
            {
                "idempotency_key": "idem-1",
                "request": {
                    "external_skill_id": "insurance_appeal.v1",
                    "input": {"input_text": "hello", "_internal_key": "secret"},
                    "options": {
                        "mode": "sandbox",
                        "client_reference_id": "case-1",
                        "runtime_origin": "internal",
                        "selected_skill_ids": ["skill-2"],
                    },
                },
                "files": [
                    {
                        "client_file_id": "case-1",
                        "content_type": "application/pdf",
                        "size_bytes": 1024,
                    }
                ],
            },
        )

        self.assertFalse(result["valid"])
        messages = {item["message"] for item in result["errors"] if item["code"] == "FORBIDDEN_REQUEST_FIELD"}
        self.assertIn("request.input._internal_key is not accepted by the external facade.", messages)
        self.assertIn("request.options.runtime_origin is not accepted by the external facade.", messages)
        self.assertIn("request.options.selected_skill_ids is not accepted by the external facade.", messages)
        self.assertNotIn("request.options.mode is not accepted by the external facade.", messages)

    @patch(
        "app.services.external_skill_exposure_admin_service.generate_external_api_key",
        return_value=("esk_new", "esk_new_prefix", "hash-new"),
    )
    @patch("app.services.external_skill_exposure_admin_service.execute")
    @patch("app.services.external_skill_exposure_admin_service.fetch_one")
    def test_rotate_tenant_key_revokes_existing_tenant_keys_and_returns_new_plain_key(
        self,
        mock_fetch_one,
        mock_execute,
        _mock_key,
    ):
        from app.services.external_skill_exposure_admin_service import rotate_admin_exposure_key

        mock_fetch_one.side_effect = [_exposure_row(), {"api_key_id": "key-new"}]

        result = rotate_admin_exposure_key(MagicMock(), "exposure-1", actor_user_id="admin-1")

        self.assertEqual(result["api_key"]["plain_key"], "esk_new")
        self.assertTrue(result["api_key"]["display_once"])
        revoke_sql = mock_execute.call_args.args[1]
        self.assertIn("UPDATE external_api_keys", revoke_sql)
        self.assertIn("WHERE tenant_id = %s AND status = 'active'", revoke_sql)
        self.assertEqual(mock_execute.call_args.args[2], (ANY, "tenant-1"))

    @patch("app.services.external_skill_exposure_admin_service.resolve_external_exposure_readiness")
    @patch("app.services.external_skill_exposure_admin_service.fetch_one")
    def test_update_file_policy_requires_current_readiness_ready(self, mock_fetch_one, mock_readiness):
        from app.services.external_skill_exposure_admin_service import (
            ExternalExposureAdminError,
            update_admin_exposure,
        )

        mock_fetch_one.return_value = _exposure_row()
        mock_readiness.return_value = {
            **_ready_file_task(),
            "status": "blocked",
            "blockers": [{"code": "ADAPTER_NOT_IMPLEMENTED", "message": "blocked"}],
        }

        with self.assertRaises(ExternalExposureAdminError) as ctx:
            update_admin_exposure(
                MagicMock(),
                "exposure-1",
                {"file_policy": {"max_files": 2}},
                actor_user_id="admin-1",
            )

        self.assertEqual(ctx.exception.code, "EXPOSURE_NOT_READY")

    @patch("app.services.external_skill_exposure_admin_service.fetch_one")
    def test_update_status_allows_mutable_statuses(self, mock_fetch_one):
        from app.services.external_skill_exposure_admin_service import update_admin_exposure

        mock_fetch_one.side_effect = [
            _exposure_row(status="active"),
            _exposure_row(status="suspended"),
        ]

        result = update_admin_exposure(
            MagicMock(),
            "exposure-1",
            {"status": "suspended"},
            actor_user_id="admin-1",
        )

        self.assertEqual(result["exposure"]["status"], "suspended")
        update_sql = mock_fetch_one.call_args.args[1]
        self.assertIn("UPDATE external_skill_exposures", update_sql)
        self.assertIn("status = %s", update_sql)

    @patch("app.services.external_skill_exposure_admin_service.fetch_all")
    def test_list_exposures_filters_by_tenant_and_status(self, mock_fetch_all):
        from app.services.external_skill_exposure_admin_service import list_admin_exposures

        mock_fetch_all.return_value = [_exposure_row()]

        result = list_admin_exposures(MagicMock(), tenant_id="tenant-1", status="active")

        self.assertEqual(result["exposures"][0]["exposure_id"], "exposure-1")
        sql_text = mock_fetch_all.call_args.args[1]
        self.assertIn("e.tenant_id = %s", sql_text)
        self.assertIn("e.status = %s", sql_text)
        self.assertEqual(mock_fetch_all.call_args.args[2], ("tenant-1", "active"))


class ExternalIdempotencyMismatchTests(unittest.TestCase):
    def _ctx(self):
        from app.services.external_skill_facade_service import ExternalAuthContext

        return ExternalAuthContext(
            api_key_id="key-1",
            tenant_id="tenant-1",
            allowed_modes=["production"],
            scopes=[],
        )

    @patch("app.services.external_skill_facade_service.execute")
    @patch("app.services.external_skill_facade_service.fetch_one")
    def test_idempotency_replay_keeps_first_response_and_audits_body_mismatch(
        self,
        mock_fetch_one,
        mock_execute,
    ):
        from app.services.external_skill_facade_service import create_external_run

        mock_fetch_one.return_value = {
            "external_skill_id": "insurance_appeal.v1",
            "first_request_fingerprint_json": '{"sha256":"old"}',
            "response_json": json.dumps(
                {
                    "external_run_id": "11111111-1111-1111-1111-111111111111",
                    "external_skill_id": "insurance_appeal.v1",
                    "status": "accepted",
                    "idempotent_replay": False,
                    "created_at": "created",
                }
            ),
        }

        result = create_external_run(
            MagicMock(),
            self._ctx(),
            idempotency_key="idem-1",
            envelope={
                "external_skill_id": "insurance_appeal.v1",
                "input": {"input_text": "different"},
                "options": {},
            },
        )

        self.assertTrue(result["idempotent_replay"])
        self.assertTrue(result["_idempotency_mismatch"])
        sql_text = "\n".join(call.args[1] for call in mock_execute.call_args_list)
        self.assertIn("pg_advisory_xact_lock", sql_text)
        self.assertIn("replay_warning_json", sql_text)

    def test_public_create_response_emits_mismatch_header_without_body_flag(self):
        from app.api.v1.external import _public_create_response

        response = SimpleNamespace(headers={})
        payload = _public_create_response(
            {"external_run_id": "run-1", "_idempotency_mismatch": True},
            response,
        )

        self.assertEqual(response.headers["X-Idempotency-Mismatch"], "true")
        self.assertNotIn("_idempotency_mismatch", payload)


class ExternalFacadePrCSchemaTests(unittest.TestCase):
    def test_idempotency_audit_columns_exist_in_model_and_migration(self):
        from pathlib import Path

        from app.core import database_pg as db

        table = db.external_idempotency_keys
        self.assertIn("first_request_fingerprint_json", table.c)
        self.assertIn("replay_warning_json", table.c)

        migration = (
            Path(__file__).resolve().parents[2]
            / "alembic/versions/20260516_0002_external_facade_admin_exposure.py"
        ).read_text(encoding="utf-8")
        self.assertIn("ADD COLUMN IF NOT EXISTS first_request_fingerprint_json TEXT", migration)
        self.assertIn("ADD COLUMN IF NOT EXISTS replay_warning_json TEXT", migration)


if __name__ == "__main__":
    unittest.main()
