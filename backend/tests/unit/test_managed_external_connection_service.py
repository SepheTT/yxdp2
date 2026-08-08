"""M2: the single managed external connection owner.

Covers the frozen contract: auth enum + write-only secret, operation contract
validation, config_revision / last_checked_revision semantics, the published
reference resolver, the immutability gate and the member-safe catalog.
"""

from __future__ import annotations

import json
import unittest
from contextlib import contextmanager
from typing import Any
from unittest.mock import MagicMock, patch

from app.services import managed_external_connection_service as svc
from app.services.managed_external_connection_service import (
    ManagedConnectionError,
    connection_ready,
    external_binding_hash,
    normalize_auth,
    normalize_external_operation_bindings,
    normalize_operation,
    operation_contract_snapshot,
)


def read_operation(**overrides: Any) -> dict[str, Any]:
    payload = {
        "operation_id": "get_patient",
        "display_name": "查询患者信息",
        "status": "active",
        "effect": "read",
        "method": "GET",
        "path": "/api/v1/patients/{patient_no}",
        "request_fields": [
            {
                "field_key": "patient_no",
                "display_name": "患者编号",
                "type": "text",
                "required": True,
                "location": "path",
            }
        ],
        "response_format": "json",
        "response_fields": [
            {
                "field_key": "patient_name",
                "display_name": "姓名",
                "type": "text",
                "required": True,
                "source_path": ["data", "name"],
            }
        ],
        "sample_response": {"data": {"name": "示例"}},
    }
    payload.update(overrides)
    return payload


def write_operation(**overrides: Any) -> dict[str, Any]:
    payload = {
        "operation_id": "create_ticket",
        "display_name": "创建工单",
        "status": "active",
        "effect": "write",
        "method": "POST",
        "path": "/api/v1/tickets",
        "request_fields": [
            {
                "field_key": "summary",
                "display_name": "问题摘要",
                "type": "text",
                "required": True,
                "location": "body",
            }
        ],
        "response_format": "json",
        "response_fields": [
            {
                "field_key": "ticket_id",
                "display_name": "工单编号",
                "type": "text",
                "required": True,
                "source_path": ["data", "ticket_id"],
            }
        ],
        "sample_response": {"data": {"ticket_id": "WO-DEMO-001"}},
    }
    payload.update(overrides)
    return payload


class FakeDB:
    """Minimal row store for the exact statements this service issues.

    Statements are matched literally on purpose: if the service starts issuing
    a different query the test fails loudly instead of silently passing.
    """

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self.published_versions: list[dict[str, Any]] = []

    # -- helpers ------------------------------------------------------
    @staticmethod
    def _flat(sql: str) -> str:
        return " ".join(sql.split())

    def fetch_one(self, conn: Any, sql: str, params: tuple = ()) -> dict[str, Any] | None:
        flat = self._flat(sql)
        if flat.startswith("SELECT 1 FROM managed_external_connections WHERE connection_id"):
            return {"exists": 1} if params[0] in self.rows else None
        if flat.startswith("SELECT * FROM managed_external_connections WHERE connection_id"):
            row = self.rows.get(params[0])
            return dict(row) if row else None
        if flat.startswith("SELECT connection_id FROM managed_external_connections WHERE connection_id"):
            row = self.rows.get(params[0])
            return {"connection_id": row["connection_id"]} if row else None
        raise AssertionError(f"unexpected fetch_one: {flat}")

    def fetch_all(self, conn: Any, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        flat = self._flat(sql)
        if "FROM managed_external_connections ORDER BY" in flat:
            return [dict(row) for row in sorted(self.rows.values(), key=lambda item: item["connection_id"])]
        if "FROM skill_versions" in flat:
            return [dict(row) for row in self.published_versions]
        raise AssertionError(f"unexpected fetch_all: {flat}")

    def execute(self, conn: Any, sql: str, params: tuple = ()) -> None:
        flat = self._flat(sql)
        if flat.startswith("INSERT INTO managed_external_connections"):
            keys = (
                "connection_id", "display_name", "status", "base_url", "auth_type",
                "auth_config_json", "encrypted_secret_json", "operations_json",
                "config_revision", "last_checked_revision", "last_check_status",
                "last_checked_at", "created_by", "updated_by", "created_at", "updated_at",
            )
            row = dict(zip(keys, params))
            self.rows[row["connection_id"]] = row
            return
        if "SET display_name = %s, status = %s, base_url = %s" in flat:
            (
                display_name, status, base_url, auth_type, auth_config_json,
                cipher, config_revision, last_check_status, updated_by, updated_at,
                connection_id,
            ) = params
            self.rows[connection_id].update(
                display_name=display_name,
                status=status,
                base_url=base_url,
                auth_type=auth_type,
                auth_config_json=auth_config_json,
                encrypted_secret_json=cipher,
                config_revision=config_revision,
                last_check_status=last_check_status,
                updated_by=updated_by,
                updated_at=updated_at,
            )
            return
        if "SET operations_json = %s" in flat:
            operations_json, updated_by, updated_at, connection_id = params
            self.rows[connection_id].update(
                operations_json=operations_json, updated_by=updated_by, updated_at=updated_at
            )
            return
        if "last_check_status = 'success'" in flat:
            now, actor, _updated_at, connection_id = params
            row = self.rows[connection_id]
            row.update(
                last_check_status="success",
                last_checked_revision=row["config_revision"],
                last_checked_at=now,
                updated_by=actor,
            )
            return
        if "last_check_status = 'failed'" in flat:
            now, actor, _updated_at, connection_id = params
            self.rows[connection_id].update(
                last_check_status="failed", last_checked_at=now, updated_by=actor
            )
            return
        raise AssertionError(f"unexpected execute: {flat}")

    @contextmanager
    def patched(self):
        with patch.object(svc, "fetch_one", self.fetch_one), \
             patch.object(svc, "fetch_all", self.fetch_all), \
             patch.object(svc, "execute", self.execute):
            yield


class OperationContractTests(unittest.TestCase):
    def test_read_operation_normalizes(self):
        normalized = normalize_operation(read_operation())
        self.assertEqual(normalized["effect"], "read")
        self.assertEqual(normalized["method"], "GET")
        self.assertEqual(normalized["response_format"], "json")

    def test_unknown_field_type_is_rejected(self):
        payload = read_operation()
        payload["request_fields"][0]["type"] = "date"
        with self.assertRaises(ManagedConnectionError):
            normalize_operation(payload)

    def test_unknown_location_is_rejected(self):
        payload = read_operation()
        payload["request_fields"][0]["location"] = "header"
        with self.assertRaises(ManagedConnectionError):
            normalize_operation(payload)

    def test_unknown_operation_key_is_rejected(self):
        payload = read_operation()
        payload["retry_policy"] = {"max": 3}
        with self.assertRaises(ManagedConnectionError):
            normalize_operation(payload)

    def test_read_cannot_use_put(self):
        with self.assertRaises(ManagedConnectionError):
            normalize_operation(read_operation(method="PUT"))

    def test_write_cannot_use_get_or_delete(self):
        with self.assertRaises(ManagedConnectionError):
            normalize_operation(write_operation(method="GET"))
        with self.assertRaises(ManagedConnectionError):
            normalize_operation(write_operation(method="DELETE"))

    def test_get_cannot_declare_body_fields(self):
        payload = read_operation(path="/api/v1/patients")
        payload["request_fields"] = [
            {
                "field_key": "patient_no",
                "display_name": "编号",
                "type": "text",
                "required": True,
                "location": "body",
            }
        ]
        with self.assertRaises(ManagedConnectionError):
            normalize_operation(payload)

    def test_absolute_url_path_is_rejected(self):
        with self.assertRaises(ManagedConnectionError):
            normalize_operation(read_operation(path="https://evil.example.com/api", request_fields=[]))

    def test_path_placeholder_must_match_required_path_fields(self):
        payload = read_operation(path="/api/v1/patients/{other}")
        with self.assertRaises(ManagedConnectionError):
            normalize_operation(payload)

    def test_non_json_response_format_is_rejected(self):
        with self.assertRaises(ManagedConnectionError):
            normalize_operation(read_operation(response_format="xml"))

    def test_response_field_requires_source_path(self):
        payload = read_operation()
        payload["response_fields"][0]["source_path"] = []
        with self.assertRaises(ManagedConnectionError):
            normalize_operation(payload)

    def test_contract_snapshot_excludes_display_and_status(self):
        snapshot = operation_contract_snapshot(normalize_operation(read_operation()))
        self.assertNotIn("display_name", snapshot)
        self.assertNotIn("status", snapshot)
        self.assertNotIn("sample_response", snapshot)
        renamed = operation_contract_snapshot(
            normalize_operation(read_operation(display_name="改名", status="inactive"))
        )
        self.assertEqual(snapshot, renamed)


class AuthContractTests(unittest.TestCase):
    def test_unsupported_auth_type_is_rejected(self):
        with self.assertRaises(ManagedConnectionError):
            normalize_auth("oauth2", {}, "x")

    def test_none_takes_no_secret(self):
        kind, config, secret = normalize_auth("none", {}, None)
        self.assertEqual((kind, config, secret), ("none", {}, {}))
        with self.assertRaises(ManagedConnectionError):
            normalize_auth("none", {}, "token")

    def test_bearer_requires_secret_on_first_save(self):
        with self.assertRaises(ManagedConnectionError):
            normalize_auth("bearer_token", {}, None)
        kind, config, secret = normalize_auth("bearer_token", {}, "abc")
        self.assertEqual(secret, {"token": "abc"})
        self.assertEqual(config, {})

    def test_bearer_keeps_existing_secret_when_omitted(self):
        _, _, secret = normalize_auth("bearer_token", {}, None, existing_secret_present=True)
        self.assertIsNone(secret)

    def test_api_key_header_requires_header_name(self):
        with self.assertRaises(ManagedConnectionError):
            normalize_auth("api_key_header", {}, "k")
        _, config, secret = normalize_auth("api_key_header", {"header_name": "X-Api-Key"}, "k")
        self.assertEqual(config, {"header_name": "X-Api-Key"})
        self.assertEqual(secret, {"api_key": "k"})

    def test_basic_requires_username(self):
        _, config, secret = normalize_auth("basic", {"username": "svc"}, "pw")
        self.assertEqual(config, {"username": "svc"})
        self.assertEqual(secret, {"password": "pw"})

    def test_auth_config_cannot_smuggle_extra_fields(self):
        with self.assertRaises(ManagedConnectionError):
            normalize_auth("basic", {"username": "svc", "password": "pw"}, "pw")


class BindingNormalizationTests(unittest.TestCase):
    def test_dedupes_and_sorts(self):
        bindings = normalize_external_operation_bindings(
            [
                {"connection_id": "workorder", "operation_id": "create_ticket"},
                {"connection_id": "his", "operation_id": "get_patient"},
                {"connection_id": "workorder", "operation_id": "create_ticket"},
            ]
        )
        self.assertEqual(
            bindings,
            [
                {"connection_id": "his", "operation_id": "get_patient"},
                {"connection_id": "workorder", "operation_id": "create_ticket"},
            ],
        )

    def test_rejects_extra_keys(self):
        with self.assertRaises(ManagedConnectionError):
            normalize_external_operation_bindings(
                [{"connection_id": "his", "operation_id": "get_patient", "base_url": "http://x"}]
            )

    def test_hash_is_order_independent(self):
        left = normalize_external_operation_bindings(
            [
                {"connection_id": "his", "operation_id": "get_patient"},
                {"connection_id": "workorder", "operation_id": "create_ticket"},
            ]
        )
        right = normalize_external_operation_bindings(
            [
                {"connection_id": "workorder", "operation_id": "create_ticket"},
                {"connection_id": "his", "operation_id": "get_patient"},
            ]
        )
        self.assertEqual(external_binding_hash(left), external_binding_hash(right))


class ConnectionLifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = FakeDB()
        self.conn = MagicMock()

    def _create(self, **overrides: Any) -> dict[str, Any]:
        payload = {
            "connection_id": "his",
            "display_name": "院内 HIS",
            "base_url": "https://his.example.internal/",
            "auth_type": "bearer_token",
            "secret": "token-1",
            "operations": [read_operation(), write_operation()],
        }
        payload.update(overrides)
        with self.db.patched():
            return svc.create_connection(self.conn, payload, actor="admin")

    def test_create_starts_unready_and_never_echoes_the_secret(self):
        created = self._create()
        self.assertEqual(created["config_revision"], 1)
        self.assertEqual(created["last_checked_revision"], 0)
        self.assertEqual(created["last_check_status"], "needs_recheck")
        self.assertTrue(created["secret_configured"])
        self.assertFalse(connection_ready(created))
        self.assertNotIn("secret", created)
        self.assertNotIn("encrypted_secret_json", created)
        self.assertNotIn("token-1", json.dumps(created, ensure_ascii=False))

    def test_base_url_trailing_slash_is_normalized(self):
        created = self._create()
        self.assertEqual(created["base_url"], "https://his.example.internal")

    def test_base_url_with_credentials_is_rejected(self):
        with self.assertRaises(ManagedConnectionError):
            self._create(base_url="https://user:pw@his.example.internal")

    def test_non_http_base_url_is_rejected(self):
        with self.assertRaises(ManagedConnectionError):
            self._create(base_url="file:///etc/passwd")

    def test_check_success_makes_connection_ready(self):
        self._create()
        response = MagicMock(status_code=404)
        with self.db.patched(), patch("httpx.request", return_value=response):
            checked = svc.check_connection(self.conn, "his", actor="admin")
        self.assertEqual(checked["last_check_status"], "success")
        self.assertEqual(checked["last_checked_revision"], checked["config_revision"])
        self.assertTrue(checked["ready"])
        self.assertTrue(checked["check_result"]["ok"])

    def test_check_treats_401_as_failure(self):
        self._create()
        response = MagicMock(status_code=401)
        with self.db.patched(), patch("httpx.request", return_value=response):
            checked = svc.check_connection(self.conn, "his", actor="admin")
        self.assertEqual(checked["last_check_status"], "failed")
        self.assertFalse(checked["ready"])
        self.assertEqual(checked["check_result"]["detail"], "authentication_failed")

    def _ready_connection(self) -> dict[str, Any]:
        self._create()
        response = MagicMock(status_code=200)
        with self.db.patched(), patch("httpx.request", return_value=response):
            return svc.check_connection(self.conn, "his", actor="admin")

    def test_base_url_change_bumps_revision_and_clears_readiness(self):
        self._ready_connection()
        with self.db.patched():
            updated = svc.update_connection(
                self.conn, "his", {"base_url": "https://his2.example.internal"}, actor="admin"
            )
        self.assertEqual(updated["config_revision"], 2)
        self.assertEqual(updated["last_checked_revision"], 1)
        self.assertEqual(updated["last_check_status"], "needs_recheck")
        self.assertFalse(updated["ready"])

    def test_secret_change_bumps_revision(self):
        self._ready_connection()
        with self.db.patched():
            updated = svc.update_connection(self.conn, "his", {"secret": "token-2"}, actor="admin")
        self.assertEqual(updated["config_revision"], 2)
        self.assertFalse(updated["ready"])

    def test_display_name_change_does_not_bump_revision(self):
        self._ready_connection()
        with self.db.patched():
            updated = svc.update_connection(self.conn, "his", {"display_name": "新名字"}, actor="admin")
        self.assertEqual(updated["config_revision"], 1)
        self.assertTrue(updated["ready"])

    def test_deactivate_does_not_bump_revision_but_blocks_readiness(self):
        self._ready_connection()
        with self.db.patched():
            updated = svc.update_connection(self.conn, "his", {"status": "inactive"}, actor="admin")
        self.assertEqual(updated["config_revision"], 1)
        self.assertFalse(updated["ready"])

    def test_resolve_binding_fails_closed_when_unchecked(self):
        self._create()
        with self.db.patched():
            with self.assertRaises(ManagedConnectionError) as ctx:
                svc.resolve_binding(self.conn, connection_id="his", operation_id="get_patient")
        self.assertEqual(ctx.exception.code, "connection_not_ready")

    def test_resolve_binding_rejects_effect_mismatch(self):
        self._ready_connection()
        with self.db.patched():
            with self.assertRaises(ManagedConnectionError) as ctx:
                svc.resolve_binding(
                    self.conn, connection_id="his", operation_id="get_patient", effect="write"
                )
        self.assertEqual(ctx.exception.code, "operation_contract_mismatch")

    def test_resolve_binding_rejects_inactive_operation(self):
        self._ready_connection()
        with self.db.patched():
            svc.update_operation(self.conn, "his", "get_patient", {"status": "inactive"}, actor="admin")
            with self.assertRaises(ManagedConnectionError) as ctx:
                svc.resolve_binding(self.conn, connection_id="his", operation_id="get_patient")
        self.assertEqual(ctx.exception.code, "operation_not_found")

    def test_catalog_hides_address_auth_and_inactive_entries(self):
        self._ready_connection()
        with self.db.patched():
            svc.update_operation(self.conn, "his", "get_patient", {"status": "inactive"}, actor="admin")
            catalog = svc.build_operation_catalog(self.conn)
        encoded = json.dumps(catalog, ensure_ascii=False)
        self.assertNotIn("his.example.internal", encoded)
        self.assertNotIn("bearer_token", encoded)
        self.assertNotIn("secret_configured", encoded)
        operations = catalog["connections"][0]["operations"]
        self.assertEqual([item["operation_id"] for item in operations], ["create_ticket"])

    def test_catalog_omits_connections_that_are_not_ready(self):
        self._create()
        with self.db.patched():
            catalog = svc.build_operation_catalog(self.conn)
        self.assertEqual(catalog["connections"], [])


class PublishedReferenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = FakeDB()
        self.conn = MagicMock()
        with self.db.patched():
            svc.create_connection(
                self.conn,
                {
                    "connection_id": "his",
                    "display_name": "院内 HIS",
                    "base_url": "https://his.example.internal",
                    "auth_type": "none",
                    "operations": [read_operation(), write_operation()],
                },
                actor="admin",
            )

    def _publish_skill_reference(self):
        self.db.published_versions = [
            {
                "skill_id": "skill-1",
                "skill_version_id": "ver-1",
                "skill_config_json": json.dumps(
                    {"external_operations": [{"connection_id": "his", "operation_id": "get_patient"}]}
                ),
                "compiled_dsl_json": None,
            }
        ]

    def _publish_workflow_reference(self):
        self.db.published_versions = [
            {
                "skill_id": "wf-1",
                "skill_version_id": "wf-ver-1",
                "skill_config_json": None,
                "compiled_dsl_json": json.dumps(
                    {
                        "format": "general_workflow_v2",
                        "nodes": [
                            {
                                "id": "n1",
                                "type": "external_action",
                                "config": {
                                    "connection_id": "his",
                                    "operation_id": "create_ticket",
                                    "effect": "write",
                                },
                            }
                        ],
                    }
                ),
            }
        ]

    def _publish_iteration_body_reference(self):
        """A published V2 whose only external_action lives inside an iteration body."""

        self.db.published_versions = [
            {
                "skill_id": "wf-loop",
                "skill_version_id": "wf-loop-ver-1",
                "skill_config_json": None,
                "compiled_dsl_json": json.dumps(
                    {
                        "format": "general_workflow_v2",
                        "nodes": [
                            {
                                "id": "loop",
                                "type": "iteration",
                                "config": {
                                    "body": {
                                        "nodes": [
                                            {
                                                "id": "loop_write",
                                                "type": "external_action",
                                                "config": {
                                                    "connection_id": "his",
                                                    "operation_id": "create_ticket",
                                                    "effect": "write",
                                                },
                                            }
                                        ],
                                        "edges": [],
                                    }
                                },
                            }
                        ],
                    }
                ),
            }
        ]

    def test_iteration_body_reference_is_counted(self):
        self._publish_iteration_body_reference()
        with self.db.patched():
            usage = svc.resolve_published_operation_references(self.conn)
            projected = svc.get_connection(self.conn, "his")
        self.assertEqual(len(usage[("his", "create_ticket")]), 1)
        self.assertEqual(usage[("his", "create_ticket")][0]["kind"], "workflow")
        operation = next(
            item for item in projected["operations"] if item["operation_id"] == "create_ticket"
        )
        self.assertEqual(operation["in_use_count"], 1)

    def test_iteration_body_reference_blocks_contract_edit(self):
        self._publish_iteration_body_reference()
        with self.db.patched():
            with self.assertRaises(ManagedConnectionError) as ctx:
                svc.update_operation(
                    self.conn, "his", "create_ticket", {"path": "/api/v2/tickets"}, actor="admin"
                )
        self.assertEqual(ctx.exception.code, "operation_contract_immutable")

    def test_iteration_body_reference_blocks_delete(self):
        self._publish_iteration_body_reference()
        with self.db.patched():
            with self.assertRaises(ManagedConnectionError) as ctx:
                svc.delete_operation(self.conn, "his", "create_ticket", actor="admin")
        self.assertEqual(ctx.exception.code, "operation_referenced_by_published")

    def test_iteration_body_reference_still_allows_rename(self):
        self._publish_iteration_body_reference()
        with self.db.patched():
            renamed = svc.update_operation(
                self.conn, "his", "create_ticket", {"display_name": "创建工单(旧)"}, actor="admin"
            )
        operation = next(
            item for item in renamed["operations"] if item["operation_id"] == "create_ticket"
        )
        self.assertEqual(operation["display_name"], "创建工单(旧)")

    def test_nested_iteration_body_is_not_walked(self):
        """The walk stops at one level, matching the validator's own rule."""

        self.db.published_versions = [
            {
                "skill_id": "wf-bad",
                "skill_version_id": "wf-bad-1",
                "skill_config_json": None,
                "compiled_dsl_json": json.dumps(
                    {
                        "format": "general_workflow_v2",
                        "nodes": [
                            {
                                "id": "outer",
                                "type": "iteration",
                                "config": {
                                    "body": {
                                        "nodes": [
                                            {
                                                "id": "inner",
                                                "type": "iteration",
                                                "config": {
                                                    "body": {
                                                        "nodes": [
                                                            {
                                                                "id": "deep_write",
                                                                "type": "external_action",
                                                                "config": {
                                                                    "connection_id": "his",
                                                                    "operation_id": "create_ticket",
                                                                    "effect": "write",
                                                                },
                                                            }
                                                        ]
                                                    }
                                                },
                                            }
                                        ]
                                    }
                                },
                            }
                        ],
                    }
                ),
            }
        ]
        with self.db.patched():
            usage = svc.resolve_published_operation_references(self.conn)
        self.assertEqual(usage, {})

    def test_resolver_sees_both_skill_and_workflow_references(self):
        self.db.published_versions = []
        self._publish_skill_reference()
        skill_refs = self.db.published_versions
        self._publish_workflow_reference()
        self.db.published_versions = skill_refs + self.db.published_versions
        with self.db.patched():
            usage = svc.resolve_published_operation_references(self.conn)
        self.assertEqual(len(usage[("his", "get_patient")]), 1)
        self.assertEqual(usage[("his", "get_patient")][0]["kind"], "skill")
        self.assertEqual(usage[("his", "create_ticket")][0]["kind"], "workflow")

    def test_published_reference_blocks_contract_edit(self):
        self._publish_skill_reference()
        with self.db.patched():
            with self.assertRaises(ManagedConnectionError) as ctx:
                svc.update_operation(
                    self.conn, "his", "get_patient", {"path": "/api/v2/patients/{patient_no}"}, actor="admin"
                )
        self.assertEqual(ctx.exception.code, "operation_contract_immutable")

    def test_published_reference_still_allows_rename_and_deactivate(self):
        self._publish_skill_reference()
        with self.db.patched():
            renamed = svc.update_operation(
                self.conn, "his", "get_patient", {"display_name": "查询患者(旧)"}, actor="admin"
            )
            deactivated = svc.update_operation(
                self.conn, "his", "get_patient", {"status": "inactive"}, actor="admin"
            )
        operation = next(
            item for item in deactivated["operations"] if item["operation_id"] == "get_patient"
        )
        self.assertEqual(operation["display_name"], "查询患者(旧)")
        self.assertEqual(operation["status"], "inactive")
        self.assertEqual(renamed["in_use_count"], 1)

    def test_published_reference_blocks_delete(self):
        self._publish_skill_reference()
        with self.db.patched():
            with self.assertRaises(ManagedConnectionError) as ctx:
                svc.delete_operation(self.conn, "his", "get_patient", actor="admin")
        self.assertEqual(ctx.exception.code, "operation_referenced_by_published")

    def test_unreferenced_operation_can_be_edited_and_deleted(self):
        self.db.published_versions = []
        with self.db.patched():
            svc.update_operation(
                self.conn, "his", "get_patient", {"path": "/api/v2/patients/{patient_no}"}, actor="admin"
            )
            after = svc.delete_operation(self.conn, "his", "get_patient", actor="admin")
        self.assertEqual([item["operation_id"] for item in after["operations"]], ["create_ticket"])

    def test_new_operation_id_is_the_migration_path(self):
        self._publish_skill_reference()
        with self.db.patched():
            after = svc.create_operation(
                self.conn,
                "his",
                read_operation(operation_id="get_patient_v2", path="/api/v2/patients/{patient_no}"),
                actor="admin",
            )
        self.assertIn("get_patient_v2", [item["operation_id"] for item in after["operations"]])


class BindingProofTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = FakeDB()
        self.conn = MagicMock()
        with self.db.patched():
            svc.create_connection(
                self.conn,
                {
                    "connection_id": "his",
                    "display_name": "院内 HIS",
                    "base_url": "https://his.example.internal",
                    "auth_type": "none",
                    "operations": [read_operation()],
                },
                actor="admin",
            )
        response = MagicMock(status_code=200)
        with self.db.patched(), patch("httpx.request", return_value=response):
            svc.check_connection(self.conn, "his", actor="admin")

    def test_proof_records_revision_and_contract(self):
        bindings = [{"connection_id": "his", "operation_id": "get_patient"}]
        with self.db.patched():
            proof = svc.build_binding_proof(self.conn, bindings)
        self.assertEqual(proof["external_connection_config_revisions"], {"his": 1})
        self.assertEqual(proof["external_unresolved_bindings"], [])
        self.assertIn("his:get_patient", proof["external_operation_contract_snapshots"])

    def test_revision_change_changes_the_proof(self):
        bindings = [{"connection_id": "his", "operation_id": "get_patient"}]
        with self.db.patched():
            before = svc.build_binding_proof(self.conn, bindings)
            svc.update_connection(self.conn, "his", {"base_url": "https://his2.example.internal"}, actor="admin")
            after = svc.build_binding_proof(self.conn, bindings)
        self.assertEqual(before["external_binding_hash"], after["external_binding_hash"])
        self.assertNotEqual(
            before["external_connection_config_revisions"],
            after["external_connection_config_revisions"],
        )
        self.assertEqual(after["external_unresolved_bindings"][0]["error_code"], "connection_not_ready")


class PublishLockOrderTests(unittest.TestCase):
    """P1-6: publish recomputation takes the same row locks the editor takes."""

    def setUp(self) -> None:
        self.conn = MagicMock()
        self.statements: list[tuple[str, tuple]] = []

    def _fetch_one(self, conn, sql, params=()):
        self.statements.append((" ".join(sql.split()), params))
        return None

    def test_lock_helper_uses_for_update_in_stable_order(self):
        bindings = [
            {"connection_id": "workorder", "operation_id": "create_ticket"},
            {"connection_id": "his", "operation_id": "get_patient"},
            {"connection_id": "workorder", "operation_id": "close_ticket"},
        ]
        with patch.object(svc, "fetch_one", self._fetch_one):
            locked = svc.lock_connections_for_publish(self.conn, bindings)
        self.assertEqual(locked, ["his", "workorder"])
        self.assertEqual([params[0] for _, params in self.statements], ["his", "workorder"])
        for sql, _ in self.statements:
            self.assertIn("FOR UPDATE", sql)

    def test_build_binding_proof_locks_only_when_asked(self):
        bindings = [{"connection_id": "his", "operation_id": "get_patient"}]
        with patch.object(svc, "fetch_one", self._fetch_one):
            svc.build_binding_proof(self.conn, bindings, lock=False)
        self.assertTrue(all("FOR UPDATE" not in sql for sql, _ in self.statements))

        self.statements.clear()
        with patch.object(svc, "fetch_one", self._fetch_one):
            svc.build_binding_proof(self.conn, bindings, lock=True)
        self.assertTrue(any("FOR UPDATE" in sql for sql, _ in self.statements))

    def test_operation_editor_and_publish_lock_the_same_row(self):
        db = FakeDB()
        conn = MagicMock()
        with db.patched():
            svc.create_connection(
                conn,
                {
                    "connection_id": "his",
                    "display_name": "院内 HIS",
                    "base_url": "https://his.example.internal",
                    "auth_type": "none",
                    "operations": [read_operation()],
                },
                actor="admin",
            )
        seen: list[str] = []

        def _tracking_fetch_one(conn_, sql, params=()):
            flat = " ".join(sql.split())
            if "FOR UPDATE" in flat:
                seen.append(str(params[0]))
            return db.fetch_one(conn_, sql, params)

        with patch.object(svc, "fetch_one", _tracking_fetch_one), \
             patch.object(svc, "fetch_all", db.fetch_all), \
             patch.object(svc, "execute", db.execute):
            svc.update_operation(conn, "his", "get_patient", {"display_name": "x"}, actor="admin")
            editor_locks = list(seen)
            seen.clear()
            svc.build_binding_proof(
                conn, [{"connection_id": "his", "operation_id": "get_patient"}], lock=True
            )
        self.assertEqual(editor_locks, ["his"])
        self.assertIn("his", seen)


class WorkflowV2ResolverTests(unittest.TestCase):
    """The V2 external_action dependency resolver uses the same single owner."""

    def setUp(self) -> None:
        self.db = FakeDB()
        self.conn = MagicMock()
        with self.db.patched():
            svc.create_connection(
                self.conn,
                {
                    "connection_id": "his",
                    "display_name": "院内 HIS",
                    "base_url": "https://his.example.internal",
                    "auth_type": "none",
                    "operations": [read_operation()],
                },
                actor="admin",
            )

    def _resolver(self):
        from app.services.general_workflow_v2_service import DbDependencyResolver

        return DbDependencyResolver(self.conn, user_id="u1", is_admin=False)

    def _make_ready(self):
        response = MagicMock(status_code=200)
        with self.db.patched(), patch("httpx.request", return_value=response):
            svc.check_connection(self.conn, "his", actor="admin")

    def test_ready_operation_resolves_with_snapshot_and_revision(self):
        self._make_ready()
        with self.db.patched():
            manifest = self._resolver().resolve_external_operation(
                node_id="ext-1", connection_id="his", operation_id="get_patient", effect="read"
            )
        self.assertEqual(manifest["config_revision"], 1)
        self.assertEqual(manifest["operation_display_name"], "查询患者信息")
        self.assertEqual(manifest["contract_snapshot"]["effect"], "read")
        self.assertNotIn("base_url", manifest)

    def test_unready_connection_is_a_dependency_failure(self):
        from app.services.general_workflow_v2_service import DependencyUnavailable

        with self.db.patched():
            with self.assertRaises(DependencyUnavailable) as ctx:
                self._resolver().resolve_external_operation(
                    node_id="ext-1", connection_id="his", operation_id="get_patient", effect="read"
                )
        self.assertEqual(ctx.exception.code, "connection_not_ready")

    def test_effect_mismatch_is_a_dependency_failure(self):
        from app.services.general_workflow_v2_service import DependencyUnavailable

        self._make_ready()
        with self.db.patched():
            with self.assertRaises(DependencyUnavailable) as ctx:
                self._resolver().resolve_external_operation(
                    node_id="ext-1", connection_id="his", operation_id="get_patient", effect="write"
                )
        self.assertEqual(ctx.exception.code, "operation_contract_mismatch")


if __name__ == "__main__":
    unittest.main()
