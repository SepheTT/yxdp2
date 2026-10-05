from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch


def _general_file_contract() -> dict:
    return {
        "schema_version": "external-interface/v1",
        "accepts_text": True,
        "accepts_files": True,
        "files_required": True,
        "file_count": {"min": 1, "max": 5},
        "file_policy": {"allowed_content_types": ["application/pdf"], "max_file_size_bytes": 50 * 1024 * 1024},
        "domain_shape": "general_task",
        "runtime_file_purpose": "task_materials",
        "result_shape": "general_result",
        "caller_supplied_fields": ["input.input_text", "files"],
        "admin_fixed_fields": ["skill_id", "skill_version_id"],
    }


def _skill_row(**overrides) -> dict:
    row = {
        "skill_id": "11111111-1111-4111-8111-111111111111",
        "skill_name": "医保申诉",
        "skill_code": "insurance_appeal",
        "capability_type": "insurance_appeal",
        "execution_profile": "general_flexible",
        "skill_status": "published",
        "skill_version_id": "22222222-2222-4222-8222-222222222222",
        "version_label": "v1",
        "is_published": 1,
        "runtime_mode": "deep_agent",
        "runtime_adapter": "deep_agent",
        "runtime_status": "ready",
        "bundle_status": "ready",
        "external_interface_schema_version": "external-interface/v1",
        "interface_json": _general_file_contract(),
        "external_interface_source": "profile_backfill_script:general_task.file_pdf.v1",
        "external_interface_updated_at": "2026-05-16T00:00:00+00:00",
    }
    row.update(overrides)
    return row


class ExternalBatchReadinessServiceTests(unittest.TestCase):
    @patch("app.services.external_skill_exposure_readiness_service.fetch_all")
    def test_batch_readiness_loads_requested_versions_with_one_values_query(self, mock_fetch_all):
        from app.services.external_skill_exposure_readiness_service import resolve_external_exposure_readiness_batch

        mock_fetch_all.return_value = [_skill_row()]

        result = resolve_external_exposure_readiness_batch(
            MagicMock(),
            items=[
                {
                    "skill_id": "11111111-1111-4111-8111-111111111111",
                    "skill_version_id": "22222222-2222-4222-8222-222222222222",
                }
            ],
        )

        self.assertEqual(result["count"], 1)
        self.assertEqual(result["items"][0]["status"], "ready")
        self.assertEqual(result["items"][0]["interface"]["adapter_kind"], "general_file_skill")
        sql_text = mock_fetch_all.call_args.args[1]
        self.assertIn("FROM (VALUES", sql_text)
        self.assertIn("requested(skill_id, skill_version_id)", sql_text)

    @patch("app.services.external_skill_exposure_readiness_service.fetch_all")
    def test_batch_readiness_not_found_shape_includes_setup_options(self, mock_fetch_all):
        from app.services.external_skill_exposure_readiness_service import resolve_external_exposure_readiness_batch

        mock_fetch_all.return_value = []

        result = resolve_external_exposure_readiness_batch(
            MagicMock(),
            items=[
                {
                    "skill_id": "11111111-1111-4111-8111-111111111111",
                    "skill_version_id": "22222222-2222-4222-8222-222222222222",
                }
            ],
        )

        item = result["items"][0]
        self.assertEqual(item["status"], "unsupported")
        self.assertEqual(item["blockers"][0]["code"], "SKILL_VERSION_NOT_FOUND")
        self.assertIn("setup_options", item)
        self.assertIsNone(item["setup_options"])

    @patch("app.services.external_skill_exposure_readiness_service.fetch_one")
    @patch("app.services.external_skill_exposure_readiness_service.validate_facade_user")
    @patch("app.services.external_skill_exposure_readiness_service.fetch_all")
    def test_readiness_list_uses_list_query_and_batches_tenant_setup(self, mock_fetch_all, mock_validate_user, mock_fetch_one):
        from app.services.external_skill_exposure_readiness_service import list_external_exposure_readiness

        def rows(conn, sql, *args):
            if "WITH latest_published AS" in sql:
                return [_skill_row()]
            if "FROM skill_installs" in sql:
                return [{"install_id": "install-1", "install_user_id": "external_facade:hospital-a", "installed_version_id": _skill_row()["skill_version_id"], "pin_version": False}]
            return []
        mock_fetch_all.side_effect = rows
        mock_fetch_one.side_effect = lambda conn, sql, *a: {**_skill_row(), "status": "published", "skill_scope": "general", "visibility_scope": "shared"} if "FROM skills" in sql else _skill_row() if "FROM skill_versions" in sql else None
        mock_validate_user.return_value = {"user_id": "external_facade:hospital-a", "role": "member", "is_active": True}

        result = list_external_exposure_readiness(
            MagicMock(),
            tenant_id="hospital-a",
            capability_type="insurance_appeal",
            limit=25,
        )

        self.assertEqual(result["count"], 1)
        self.assertEqual(result["items"][0]["status"], "ready")
        first_sql = mock_fetch_all.call_args_list[0].args[1]
        self.assertIn("WITH latest_published AS", first_sql)
        self.assertIn("s.status IN ('published', 'active')", first_sql)
        self.assertIn("s.capability_type = %s", first_sql)
        combined_sql = "\n".join(call.args[1] for call in mock_fetch_all.call_args_list)
        self.assertIn("installed_skill_id = %s", combined_sql)
        self.assertIn("external_skill_id = ANY(%s)", combined_sql)


class ExternalBatchReadinessEndpointTests(unittest.TestCase):
    @patch("app.api.v1.external_admin.resolve_external_exposure_readiness_batch")
    def test_batch_endpoint_normalizes_uuid_ids_before_service_call(self, mock_batch):
        from app.api.v1.external_admin import (
            AdminExposureReadinessBatchItem,
            AdminExposureReadinessBatchRequest,
            external_skill_exposure_readiness_batch_endpoint,
        )

        mock_batch.return_value = {"items": [], "count": 0}
        body = AdminExposureReadinessBatchRequest(
            tenant_id="hospital-a",
            items=[
                AdminExposureReadinessBatchItem(
                    skill_id="11111111-1111-4111-8111-111111111111",
                    skill_version_id="22222222-2222-4222-8222-222222222222",
                )
            ],
        )

        result = external_skill_exposure_readiness_batch_endpoint(
            body,
            conn=MagicMock(),
            _current_user=object(),
        )

        self.assertEqual(result["count"], 0)
        mock_batch.assert_called_once()
        kwargs = mock_batch.call_args.kwargs
        self.assertEqual(kwargs["tenant_id"], "hospital-a")
        self.assertEqual(
            kwargs["items"],
            [
                {
                    "skill_id": "11111111-1111-4111-8111-111111111111",
                    "skill_version_id": "22222222-2222-4222-8222-222222222222",
                }
            ],
        )


if __name__ == "__main__":
    unittest.main()
