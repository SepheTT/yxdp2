from __future__ import annotations

import json
import unittest
from unittest.mock import ANY, MagicMock, patch


def _tenant_row(**overrides) -> dict:
    row = {
        "tenant_id": "hospital-b",
        "tenant_name": "Hospital B",
        "status": "active",
        "metadata_json": "{}",
        "facade_user_id": "external_facade:hospital-b",
        "facade_username": "external_facade_hospital_b",
        "facade_user_active": True,
        "active_key_prefix": "esk_prefix",
        "active_key_count": 1,
        "active_exposure_count": 2,
        "run_count_30d": 3,
        "last_run_at": "2026-05-21T12:00:00+00:00",
        "last_error_json": json.dumps({"code": "BAD_REQUEST"}),
        "created_at": "created",
        "updated_at": "updated",
    }
    row.update(overrides)
    return row


class ExternalTenantAdminServiceTests(unittest.TestCase):
    @patch(
        "app.services.external_tenant_admin_service.generate_external_api_key",
        return_value=("esk_plain", "esk_prefix", "hash"),
    )
    @patch("app.services.external_tenant_admin_service.ensure_facade_user")
    @patch("app.services.external_tenant_admin_service.execute")
    @patch("app.services.external_tenant_admin_service.fetch_one")
    def test_create_tenant_creates_facade_user_and_returns_plain_key_once(
        self,
        mock_fetch_one,
        mock_execute,
        mock_ensure_user,
        _mock_key,
    ):
        from app.services.external_tenant_admin_service import create_external_tenant

        mock_fetch_one.side_effect = [
            None,  # _tenant_exists
            {"tenant_id": "hospital-b"},  # _lock_tenant
            None,  # _active_key_row
            {"api_key_id": "key-1"},  # _create_active_key insert
            _tenant_row(),  # _load_tenant_summary
        ]

        result = create_external_tenant(
            MagicMock(),
            {
                "tenant_id": "hospital-b",
                "tenant_name": "Hospital B",
                "department": "external",
                "ensure_facade_user": True,
                "generate_api_key": True,
            },
            actor_user_id="admin-1",
        )

        self.assertEqual(result["tenant"]["tenant_id"], "hospital-b")
        self.assertEqual(result["api_key"]["plaintext_key"], "esk_plain")
        self.assertFalse(result["api_key"]["reused_existing"])
        tenant_insert_sql = mock_execute.call_args_list[0].args[1]
        self.assertIn("INSERT INTO external_tenants", tenant_insert_sql)
        mock_ensure_user.assert_called_once_with(
            ANY,
            tenant_id="hospital-b",
            department="external",
            is_active=True,
        )

    @patch("app.services.external_tenant_admin_service.fetch_one")
    def test_create_tenant_rejects_duplicate_post(self, mock_fetch_one):
        from app.services.external_tenant_admin_service import ExternalTenantAdminError, create_external_tenant

        mock_fetch_one.return_value = {"tenant_id": "hospital-b"}

        with self.assertRaises(ExternalTenantAdminError) as ctx:
            create_external_tenant(
                MagicMock(),
                {"tenant_id": "hospital-b", "tenant_name": "Hospital B"},
                actor_user_id="admin-1",
            )

        self.assertEqual(ctx.exception.status_code, 409)
        self.assertEqual(ctx.exception.code, "EXTERNAL_TENANT_ALREADY_EXISTS")

    @patch("app.services.external_tenant_admin_service.ensure_facade_user")
    @patch("app.services.external_tenant_admin_service.execute")
    @patch("app.services.external_tenant_admin_service.fetch_one")
    def test_concurrent_duplicate_tenant_insert_maps_unique_violation_to_409(
        self,
        mock_fetch_one,
        mock_execute,
        mock_ensure_user,
    ):
        from psycopg.errors import UniqueViolation

        from app.services.external_tenant_admin_service import ExternalTenantAdminError, create_external_tenant

        mock_fetch_one.return_value = None
        mock_execute.side_effect = UniqueViolation("duplicate key value violates unique constraint")

        with self.assertRaises(ExternalTenantAdminError) as ctx:
            create_external_tenant(
                MagicMock(),
                {"tenant_id": "hospital-b", "tenant_name": "Hospital B"},
                actor_user_id="admin-1",
            )

        self.assertEqual(ctx.exception.status_code, 409)
        self.assertEqual(ctx.exception.code, "EXTERNAL_TENANT_ALREADY_EXISTS")
        mock_ensure_user.assert_not_called()

    @patch(
        "app.services.external_tenant_admin_service.generate_external_api_key",
        return_value=("esk_new", "esk_new_prefix", "hash-new"),
    )
    @patch("app.services.external_tenant_admin_service.execute")
    @patch("app.services.external_tenant_admin_service.fetch_one")
    def test_rotate_key_revokes_existing_active_keys_and_returns_new_plaintext(
        self,
        mock_fetch_one,
        mock_execute,
        _mock_key,
    ):
        from app.services.external_tenant_admin_service import rotate_external_tenant_key

        mock_fetch_one.side_effect = [
            _tenant_row(),  # _load_tenant_row
            {"tenant_id": "hospital-b"},  # _lock_tenant
            {"api_key_id": "key-new"},  # _create_active_key
            _tenant_row(active_key_prefix="esk_new_prefix"),  # _load_tenant_summary
        ]

        result = rotate_external_tenant_key(MagicMock(), "hospital-b", actor_user_id="admin-1")

        self.assertEqual(result["api_key"]["plaintext_key"], "esk_new")
        revoke_sql = mock_execute.call_args.args[1]
        self.assertIn("UPDATE external_api_keys", revoke_sql)
        self.assertIn("status = 'revoked'", revoke_sql)
        self.assertEqual(mock_execute.call_args.args[2][1], "hospital-b")

    @patch("app.services.external_tenant_admin_service.fetch_all")
    def test_list_tenants_projects_last_failed_error_code(self, mock_fetch_all):
        from app.services.external_tenant_admin_service import list_external_tenants

        mock_fetch_all.return_value = [_tenant_row(last_error_json=json.dumps({"code": "RUNTIME_ERROR"}))]

        result = list_external_tenants(MagicMock(), status="active", search="hospital", limit=100)

        self.assertEqual(result["tenants"][0]["last_error_code"], "RUNTIME_ERROR")
        self.assertEqual(result["tenants"][0]["run_count_30d"], 3)
        sql = mock_fetch_all.call_args.args[1]
        self.assertIn("ILIKE", sql)
        self.assertIn("r.created_at >= %s", sql)

    @patch("app.services.external_tenant_admin_service.fetch_one")
    def test_update_tenant_rejects_invalid_status(self, mock_fetch_one):
        from app.services.external_tenant_admin_service import ExternalTenantAdminError, update_external_tenant

        mock_fetch_one.return_value = _tenant_row()

        with self.assertRaises(ExternalTenantAdminError) as ctx:
            update_external_tenant(
                MagicMock(),
                "hospital-b",
                {"status": "suspended"},
                actor_user_id="admin-1",
            )

        self.assertEqual(ctx.exception.code, "INVALID_TENANT_STATUS")

    @patch("app.services.external_tenant_admin_service.fetch_one")
    def test_ensure_facade_user_rejects_disabled_tenant(self, mock_fetch_one):
        from app.services.external_tenant_admin_service import (
            ExternalTenantAdminError,
            ensure_external_tenant_facade_user,
        )

        mock_fetch_one.return_value = _tenant_row(status="disabled")

        with self.assertRaises(ExternalTenantAdminError) as ctx:
            ensure_external_tenant_facade_user(MagicMock(), "hospital-b")

        self.assertEqual(ctx.exception.status_code, 409)
        self.assertEqual(ctx.exception.code, "TENANT_NOT_ACTIVE")

    @patch("app.services.external_tenant_admin_service.list_external_skill_runs")
    @patch("app.services.external_tenant_admin_service.list_admin_exposures")
    @patch("app.services.external_tenant_admin_service.fetch_all")
    @patch("app.services.external_tenant_admin_service.fetch_one")
    def test_get_tenant_detail_never_projects_key_hash_or_plaintext(
        self,
        mock_fetch_one,
        mock_fetch_all,
        mock_exposures,
        mock_runs,
    ):
        from app.services.external_tenant_admin_service import get_external_tenant

        mock_fetch_one.return_value = _tenant_row()
        mock_fetch_all.return_value = [
            {
                "api_key_id": "key-1",
                "key_prefix": "esk_prefix",
                "display_name": "tenant key",
                "status": "active",
                "created_at": "created",
                "revoked_at": None,
                "last_used_at": None,
                "key_hash": "secret-hash",
                "plaintext_key": "esk_secret",
            }
        ]
        mock_exposures.return_value = {"exposures": []}
        mock_runs.return_value = {"runs": [], "count": 0, "limit": 20}

        result = get_external_tenant(MagicMock(), "hospital-b")

        projected_key = result["api_keys"][0]
        self.assertEqual(projected_key["key_prefix"], "esk_prefix")
        self.assertNotIn("key_hash", projected_key)
        self.assertNotIn("plaintext_key", projected_key)


if __name__ == "__main__":
    unittest.main()
