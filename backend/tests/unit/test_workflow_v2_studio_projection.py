"""M5: the three Studio projections the frozen Workflow V2 UI needs.

These routes exist so the UI can be driven by backend facts instead of guesses.
The tests therefore pin the *boundary* properties, not the internals:

- the resource catalog carries business names, readiness and counts, and never
  a resolved document id;
- publish readiness is whatever the real compiler and the real publish gate say,
  reduced to stable codes with no candidate text attached;
- every route is member-scoped and disappears while the feature flag is off.
"""

from __future__ import annotations

import json
import unittest
from typing import Any
from unittest.mock import patch

from fastapi import HTTPException

from app.api.v1 import workflow_v2_studio as api
from app.services import general_workflow_v2_studio_projection as projection

#: Distinguishes "no row argument" from an explicit missing row.
_UNSET = object()


def route_min_role(route: Any) -> str | None:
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
    def test_frozen_endpoint_set(self):
        surface = sorted(
            (route.path, method)
            for route in api.router.routes
            for method in sorted(route.methods)
            if method != "HEAD"
        )
        self.assertEqual(
            surface,
            sorted([
                ("/workflow-v2/resource-catalog", "GET"),
                ("/workflow-v2/skills/{skill_id}/versions/{version_id}/call-contract", "GET"),
                ("/workflow-v2/skills/{skill_id}/versions/{version_id}/cards", "GET"),
                ("/workflow-v2/skills/{skill_id}/versions/{version_id}/cards", "PUT"),
                ("/workflow-v2/skills/{skill_id}/versions/{version_id}/draft", "GET"),
                ("/workflow-v2/skills/{skill_id}/versions/{version_id}/draft", "PUT"),
                ("/workflow-v2/skills/{skill_id}/versions/{version_id}/test-runs", "GET"),
                ("/workflow-v2/test-runs/{run_id}/events", "GET"),
                ("/workflow-v2/skills/{skill_id}/versions/{version_id}/resume-plan", "GET"),
                ("/workflow-v2/skills/{skill_id}/versions/{version_id}/publish-readiness", "GET"),
                ("/workflow-v2/skills/{skill_id}/versions/{version_id}/publish-result", "GET"),
                ("/workflow-v2/skills/{skill_id}/upgrade-from-v1", "POST"),
            ]),
        )

    def test_every_route_requires_a_member(self):
        for route in api.router.routes:
            self.assertEqual(route_min_role(route), "member", route.path)

    def test_routes_are_gone_while_the_flag_is_off(self):
        with patch.object(api, "workflow_v2_enabled", return_value=False):
            with self.assertRaises(HTTPException) as caught:
                api._require_enabled()
        self.assertEqual(caught.exception.status_code, 404)
        self.assertEqual(caught.exception.detail, "workflow_v2_disabled")

    def test_autosave_request_rejects_unknown_fields(self):
        from pydantic import ValidationError

        with self.assertRaises(ValidationError):
            api.WorkflowV2DraftAutosaveRequest(
                expected_draft_etag_hash="abc",
                workflow_definition={},
                frozen_dependencies={"knowledge_scopes": {}},
            )


class ResourceCatalogTests(unittest.TestCase):
    """The picker may only offer what the host would actually freeze."""

    def _catalog(self, *, documents, folders, readiness, capabilities):
        with patch.object(projection, "_document_rows", return_value=documents), \
                patch(
                    "app.services.library_folder_service.list_folders",
                    return_value=folders,
                ), \
                patch(
                    "app.services.general_workflow_v2_service.workflow_v2_collection_readiness",
                    side_effect=lambda conn, *, collection_id, user_id, is_admin: readiness[collection_id],
                ), \
                patch(
                    "app.services.general_workflow_v2_service.build_workflow_v2_skill_catalog",
                    return_value=capabilities,
                ), patch('app.services.runtime_capability_catalog_service.fetch_one',
                    return_value={'role':'member','is_active':True,'access_profile':'standard'}), \
                patch('app.services.managed_external_connection_service.build_operation_catalog', return_value={'connections':[]}):
            result = projection.build_workflow_v2_resource_catalog(
                object(), user_id="member-1", is_admin=False
            )
            # Assert the new shared identity separately, then keep checking the
            # original business projection and its confidentiality contract.
            for view in ('documents','collections','capabilities'):
                for item in result[view]:
                    self.assertIn('catalog_entry_ref', item)
                    self.assertIn('selectable', item)
                    for field in ('catalog_entry_ref','selectable','available','unavailable_reason','catalog_status'):
                        item.pop(field, None)
            return result

    def test_documents_carry_business_facts_and_readiness(self):
        catalog = self._catalog(
            documents=[
                {"doc_id": "doc-1", "doc_title": "高风险用药管理制度", "index_status": "success", "is_searchable": True},
                {"doc_id": "doc-2", "doc_title": "还在建索引", "index_status": "running", "is_searchable": False},
                {"doc_id": "", "doc_title": "no id", "index_status": "success", "is_searchable": True},
            ],
            folders=[{"folder_id": "folder-1", "folder_name": "药学制度库"}],
            readiness={"folder-1": {"ready": True, "reason_code": None, "document_count": 5}},
            capabilities=[],
        )
        self.assertEqual(
            catalog["documents"],
            [
                {"id": "doc-1", "display_name": "高风险用药管理制度", "ready": True, "reason_code": None},
                {
                    "id": "doc-2",
                    "display_name": "还在建索引",
                    "ready": False,
                    "reason_code": "workflow_knowledge_not_indexed",
                },
            ],
        )
        self.assertEqual(
            catalog["collections"],
            [{
                "id": "folder-1",
                "display_name": "药学制度库",
                "ready": True,
                "reason_code": None,
                "document_count": 5,
            }],
        )

    def test_a_collection_never_leaks_its_resolved_documents(self):
        catalog = self._catalog(
            documents=[],
            folders=[{"folder_id": "folder-1", "folder_name": "药学制度库"}],
            readiness={"folder-1": {"ready": True, "reason_code": None, "document_count": 3}},
            capabilities=[],
        )
        payload = repr(catalog)
        self.assertNotIn("resolved_doc_ids", payload)
        self.assertNotIn("doc_ids", payload)
        self.assertEqual(set(catalog["collections"][0]), {
            "id", "display_name", "ready", "reason_code", "document_count",
        })

    def test_a_not_ready_collection_keeps_its_stable_reason(self):
        catalog = self._catalog(
            documents=[],
            folders=[{"folder_id": "folder-1", "folder_name": "空文件夹"}],
            readiness={
                "folder-1": {"ready": False, "reason_code": "workflow_knowledge_scope_empty", "document_count": 0}
            },
            capabilities=[],
        )
        self.assertEqual(catalog["collections"][0]["ready"], False)
        self.assertEqual(catalog["collections"][0]["reason_code"], "workflow_knowledge_scope_empty")

    def test_capabilities_come_from_the_same_catalog_the_host_validates_against(self):
        entry = {
            "skill_id": "sk-1",
            "display_name": "风险点评能力",
            "callable": False,
            "not_callable_reason": "external_write",
            "input_fields": [{"key": "input", "required": True, "type": "text"}],
        }
        catalog = self._catalog(documents=[], folders=[], readiness={}, capabilities=[entry])
        self.assertEqual(catalog["capabilities"], [entry])
        self.assertEqual(catalog["schema_version"], 1)


class DraftReadTests(unittest.TestCase):
    """The editor reads the ETag; it never invents or bypasses it."""

    ROW = {
        "skill_version_id": "ver-1",
        "is_published": 0,
        "compiled_dsl_json": json.dumps({
            "format": "general_workflow_v2",
            "schema_version": 1,
            "nodes": [],
            "edges": [],
        }),
        "validation_result": "pass",
        "validation_messages_json": json.dumps([]),
        "owner_user_id": "member-1",
        "updated_by": "member-1",
    }

    def _read(self, *, row=_UNSET, user="member-1", is_admin=False):
        with patch.object(projection, "fetch_one", return_value=self.ROW if row is _UNSET else row), \
                patch("app.services.general_workflow_v2_service.require_workflow_v2_enabled", return_value=None):
            return projection.read_workflow_v2_draft(
                object(), skill_id="sk-1", version_id="ver-1", user_id=user, is_admin=is_admin
            )

    def test_returns_the_definition_and_a_non_empty_etag(self):
        draft = self._read()
        self.assertEqual(draft["workflow_definition"]["format"], "general_workflow_v2")
        self.assertTrue(draft["draft_etag_hash"])
        self.assertIn("execution_definition_hash", draft)
        self.assertEqual(draft["validation_result"], "pass")

    def test_a_non_owner_member_is_refused(self):
        with self.assertRaises(PermissionError):
            self._read(user="member-2")

    def test_an_admin_may_read_it(self):
        self.assertTrue(self._read(user="admin-1", is_admin=True)["draft_etag_hash"])

    def test_missing_and_non_v2_versions_fail_closed(self):
        with self.assertRaises(LookupError):
            self._read(row=None)
        with self.assertRaises(ValueError):
            self._read(row={**self.ROW, "compiled_dsl_json": json.dumps({"format": "general_workflow_v1"})})


class PublishReadinessTests(unittest.TestCase):
    ROW = {
        "skill_version_id": "ver-1",
        "skill_id": "sk-1",
        "version_label": "v2.3",
        "is_published": 0,
        "compiled_dsl_json": json.dumps({"format": "general_workflow_v2", "nodes": [], "edges": []}),
        "owner_user_id": "member-1",
        "updated_by": "member-1",
        "skill_name": "高风险判断",
    }

    def _readiness(self, *, row=_UNSET, compile_result=None, compile_error=None, proof_error=None, user="member-1", is_admin=False):
        def _compile(*_args, **_kwargs):
            if compile_error is not None:
                raise compile_error
            return compile_result

        def _proof(*_args, **_kwargs):
            if proof_error is not None:
                raise proof_error

        with patch.object(projection, "fetch_one", return_value=self.ROW if row is _UNSET else row), \
                patch("app.services.general_workflow_v2_service.require_workflow_v2_enabled", return_value=None), \
                patch("app.services.general_workflow_v2_service.compile_workflow_v2_for_version", _compile), \
                patch("app.services.general_workflow_v2_service.assert_workflow_v2_publish_proof", _proof):
            return projection.build_workflow_v2_publish_readiness(
                object(), skill_id="sk-1", version_id="ver-1", user_id=user, is_admin=is_admin
            )

    def test_publishable_when_the_real_gate_says_so(self):
        result = self._readiness(
            compile_result=("pass", [], {
                "format": "general_workflow_v2",
                "frozen_dependencies": {
                    "knowledge_scopes": {"kb": {"resolved_doc_ids": ["doc-1", "doc-2"]}},
                    "skills": {"s1": {"skill_id": "sk-2", "skill_version_id": "ver-2"}},
                    "external_operations": {
                        "w1": {"connection_id": "ticket", "operation_id": "create"},
                    },
                    "model_routes": {"llm": {"task_name": "general_task"}},
                },
            }),
        )
        self.assertTrue(result["publishable"])
        self.assertTrue(result["definition_valid"])
        self.assertTrue(result["tested"])
        self.assertEqual(result["blocking"], [])
        self.assertEqual(result["dependencies"], {
            "knowledge_document_count": 2,
            "capability_count": 1,
            "capability_versions_locked": True,
            "external_connection_count": 1,
            "external_operation_count": 1,
            "model_route_count": 1,
        })

    def test_a_failing_proof_becomes_a_stable_code_without_its_detail(self):
        result = self._readiness(
            compile_result=("pass", [], {"format": "general_workflow_v2", "frozen_dependencies": {}}),
            proof_error=ValueError(
                "cannot publish: workflow_v2_write_step_untested — these external write "
                "steps never ran: node_abc"
            ),
        )
        self.assertFalse(result["publishable"])
        self.assertFalse(result["tested"])
        self.assertEqual(result["blocking"], [{"code": "workflow_v2_write_step_untested"}])
        self.assertNotIn("node_abc", repr(result))

    def test_an_invalid_definition_reports_per_node_issues_and_skips_the_proof(self):
        calls: list[str] = []

        def _proof(*_args, **_kwargs):
            calls.append("proof")

        with patch.object(projection, "fetch_one", return_value=self.ROW), \
                patch("app.services.general_workflow_v2_service.require_workflow_v2_enabled", return_value=None), \
                patch(
                    "app.services.general_workflow_v2_service.compile_workflow_v2_for_version",
                    return_value=("error", [{"code": "workflow_node_invalid", "node_id": "n1", "field": "prompt_template"}], {}),
                ), \
                patch("app.services.general_workflow_v2_service.assert_workflow_v2_publish_proof", _proof):
            result = projection.build_workflow_v2_publish_readiness(
                object(), skill_id="sk-1", version_id="ver-1", user_id="member-1", is_admin=False
            )
        self.assertFalse(result["definition_valid"])
        self.assertFalse(result["publishable"])
        self.assertEqual(
            result["blocking"],
            [{"code": "workflow_node_invalid", "node_id": "n1", "field": "prompt_template"}],
        )
        self.assertEqual(calls, [], "the publish gate is not asked about an invalid definition")

    def test_a_published_version_is_not_publishable_again(self):
        result = self._readiness(
            row={**self.ROW, "is_published": 1},
            compile_result=("pass", [], {"format": "general_workflow_v2", "frozen_dependencies": {}}),
        )
        self.assertTrue(result["is_published"])
        self.assertFalse(result["publishable"])

    def test_a_non_owner_member_is_refused(self):
        result = self._readiness(user="member-2")
        self.assertEqual(result["blocking"], [{"code": "resource_access_denied"}])
        self.assertFalse(result["publishable"])

    def test_an_admin_may_read_another_owner_s_version(self):
        result = self._readiness(
            user="admin-1",
            is_admin=True,
            compile_result=("pass", [], {"format": "general_workflow_v2", "frozen_dependencies": {}}),
        )
        self.assertTrue(result["publishable"])

    def test_a_missing_version_and_a_non_v2_version_fail_closed(self):
        self.assertEqual(
            self._readiness(row=None)["blocking"], [{"code": "version_not_found"}]
        )
        self.assertEqual(
            self._readiness(row={**self.ROW, "compiled_dsl_json": json.dumps({"format": "general_workflow_v1"})})["blocking"],
            [{"code": "workflow_format_unsupported"}],
        )

    def test_a_compiler_crash_is_reported_as_a_stable_code(self):
        result = self._readiness(compile_error=ValueError("workflow_dependency_unresolved: doc-42 is gone"))
        self.assertFalse(result["publishable"])
        self.assertEqual(result["blocking"], [{"code": "workflow_dependency_unresolved"}])
        self.assertNotIn("doc-42", repr(result))


class StablePublishCodeTests(unittest.TestCase):
    def test_the_gate_prefix_and_detail_are_stripped(self):
        self.assertEqual(
            projection._stable_publish_code("cannot publish: workflow_v2_proof_required"),
            "workflow_v2_proof_required",
        )
        self.assertEqual(
            projection._stable_publish_code(
                "cannot publish: external_operation_unavailable:ticket/create:connection_inactive"
            ),
            "external_operation_unavailable",
        )
        self.assertEqual(projection._stable_publish_code(""), "workflow_v2_publish_blocked")


if __name__ == "__main__":
    unittest.main()
