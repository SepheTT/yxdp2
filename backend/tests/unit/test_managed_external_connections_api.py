"""M2: admin API surface and the member-safe author catalog.

Route-level facts the frozen contract depends on: admin-only CRUD, no
connection delete verb, member-only catalog, ``extra=forbid`` request schemas
and a stable error-code to status-code mapping.
"""

from __future__ import annotations

import unittest
from typing import Any

from fastapi import HTTPException
from pydantic import ValidationError

from app.api.v1 import managed_external_connections as api
from app.schemas.managed_external_connections import (
    CreateExternalConnectionRequest,
    ExternalOperationPayload,
    ExternalOperationUpdateRequest,
    UpdateExternalConnectionRequest,
)
from app.services.managed_external_connection_service import ManagedConnectionError


def route_min_role(route: Any) -> str | None:
    """Read the minimum role a route's require_role dependency enforces."""

    for dependency in route.dependant.dependencies:
        call = dependency.call
        if getattr(call, "__name__", "") != "_checker":
            continue
        cells = call.__closure__ or ()
        freevars = dict(zip(call.__code__.co_freevars, (cell.cell_contents for cell in cells)))
        role = freevars.get("min_role")
        if isinstance(role, str):
            return role
    return None


class RouterSurfaceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.routes = list(api.router.routes)

    def test_frozen_endpoint_set(self):
        surface = sorted(
            (route.path, method)
            for route in self.routes
            for method in sorted(route.methods)
            if method != "HEAD"
        )
        self.assertEqual(
            surface,
            sorted(
                [
                    ("/managed-external-connections", "GET"),
                    ("/managed-external-connections", "POST"),
                    ("/managed-external-connections/{connection_id}", "GET"),
                    ("/managed-external-connections/{connection_id}", "PATCH"),
                    ("/managed-external-connections/{connection_id}/check", "POST"),
                    ("/managed-external-connections/{connection_id}/operations", "POST"),
                    (
                        "/managed-external-connections/{connection_id}/operations/{operation_id}",
                        "PATCH",
                    ),
                    (
                        "/managed-external-connections/{connection_id}/operations/{operation_id}",
                        "DELETE",
                    ),
                ]
            ),
        )

    def test_every_route_is_admin_only(self):
        for route in self.routes:
            self.assertEqual(route_min_role(route), "admin", route.path)

    def test_connections_cannot_be_deleted(self):
        deletable = {
            route.path
            for route in self.routes
            if "DELETE" in route.methods
        }
        self.assertEqual(
            deletable, {"/managed-external-connections/{connection_id}/operations/{operation_id}"}
        )

    def test_catalog_endpoint_is_member_visible(self):
        from app.api.v1 import general_authoring

        route = next(
            item
            for item in general_authoring.router.routes
            if item.path == "/general-authoring/external-operation-catalog"
        )
        self.assertEqual(route_min_role(route), "member")


class ErrorMappingTests(unittest.TestCase):
    def _status(self, code: str) -> int:
        with self.assertRaises(HTTPException) as caught:
            api._raise(ManagedConnectionError(code, "message"))
        return caught.exception.status_code

    def test_missing_objects_are_404(self):
        self.assertEqual(self._status("connection_not_found"), 404)
        self.assertEqual(self._status("operation_not_found"), 404)

    def test_published_and_duplicate_conflicts_are_409(self):
        self.assertEqual(self._status("connection_exists"), 409)
        self.assertEqual(self._status("operation_exists"), 409)
        self.assertEqual(self._status("operation_contract_immutable"), 409)
        self.assertEqual(self._status("operation_referenced_by_published"), 409)

    def test_contract_violations_are_422(self):
        self.assertEqual(self._status("invalid_operation"), 422)
        self.assertEqual(self._status("invalid_auth_type"), 422)
        self.assertEqual(self._status("encryption_key_missing"), 422)

    def test_detail_carries_the_stable_code(self):
        with self.assertRaises(HTTPException) as caught:
            api._raise(ManagedConnectionError("connection_not_ready", "recheck"))
        self.assertEqual(caught.exception.detail["error"], "connection_not_ready")


class RequestSchemaTests(unittest.TestCase):
    def _create_payload(self, **overrides: Any) -> dict[str, Any]:
        payload = {
            "connection_id": "his",
            "display_name": "院内 HIS",
            "base_url": "https://his.example.internal",
            "auth_type": "bearer_token",
            "secret": "token",
            "operations": [],
        }
        payload.update(overrides)
        return payload

    def test_create_forbids_unknown_fields(self):
        with self.assertRaises(ValidationError):
            CreateExternalConnectionRequest.model_validate(
                self._create_payload(retry_policy={"max_attempts": 3})
            )

    def test_create_rejects_unsupported_auth_type(self):
        with self.assertRaises(ValidationError):
            CreateExternalConnectionRequest.model_validate(self._create_payload(auth_type="oauth2"))

    def test_update_forbids_unknown_fields(self):
        with self.assertRaises(ValidationError):
            UpdateExternalConnectionRequest.model_validate({"config_revision": 9})

    def test_update_distinguishes_absent_secret_from_cleared_secret(self):
        absent = UpdateExternalConnectionRequest.model_validate({"display_name": "x"})
        self.assertEqual(absent.model_dump(exclude_unset=True), {"display_name": "x"})
        self.assertNotIn("secret", absent.model_dump(exclude_unset=True))

    def test_operation_payload_forbids_unknown_fields(self):
        with self.assertRaises(ValidationError):
            ExternalOperationPayload.model_validate(
                {
                    "operation_id": "get_patient",
                    "display_name": "查询",
                    "effect": "read",
                    "method": "GET",
                    "path": "/api/patients",
                    "timeout_seconds": 90,
                }
            )

    def test_operation_payload_rejects_non_json_response_format(self):
        with self.assertRaises(ValidationError):
            ExternalOperationPayload.model_validate(
                {
                    "operation_id": "get_patient",
                    "display_name": "查询",
                    "effect": "read",
                    "method": "GET",
                    "path": "/api/patients",
                    "response_format": "xml",
                }
            )

    def test_operation_update_cannot_rewrite_the_operation_id(self):
        with self.assertRaises(ValidationError):
            ExternalOperationUpdateRequest.model_validate({"operation_id": "other"})

    def test_response_field_requires_a_source_path(self):
        with self.assertRaises(ValidationError):
            ExternalOperationPayload.model_validate(
                {
                    "operation_id": "get_patient",
                    "display_name": "查询",
                    "effect": "read",
                    "method": "GET",
                    "path": "/api/patients",
                    "response_fields": [
                        {
                            "field_key": "name",
                            "display_name": "姓名",
                            "type": "text",
                            "required": True,
                            "source_path": [],
                        }
                    ],
                }
            )

    def test_no_response_schema_carries_a_secret(self):
        import app.schemas.managed_external_connections as schemas

        for name in dir(schemas):
            model = getattr(schemas, name)
            fields = getattr(model, "model_fields", None)
            if not isinstance(fields, dict) or name.endswith("Request"):
                continue
            self.assertNotIn("secret", fields, name)


if __name__ == "__main__":
    unittest.main()
