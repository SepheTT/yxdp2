from __future__ import annotations

import unittest
from contextlib import nullcontext
import json
from unittest.mock import MagicMock, patch

from fastapi import HTTPException


class TestGeneralAuthoringApiErrors(unittest.TestCase):
    def test_public_projection_hides_internal_provider_and_owner_metadata(self):
        from app.api.v1.general_authoring import _public_authoring_payload

        projected = _public_authoring_payload({
            "draft_id": "draft-1",
            "owner_user_id": "u1",
            "authoring_model": {
                "provider_id": "provider-1",
                "model_name": "private-model-name",
            },
            "generation_meta": {"model_id": "model-1", "config_version": 7},
            "apply_lease_expires_at": 123,
        })
        self.assertEqual(projected, {
            "draft_id": "draft-1",
            "generation_meta": {"model_id": "model-1", "config_version": 7},
        })

    def test_owner_denial_is_hidden_as_not_found(self):
        from app.api.v1.general_authoring import _raise_authoring_error
        from app.services.general_authoring_draft_store import DraftAccessDenied

        with self.assertRaises(HTTPException) as caught:
            _raise_authoring_error(DraftAccessDenied("draft_access_denied"))
        self.assertEqual(caught.exception.status_code, 404)

    def test_revision_conflict_is_409(self):
        from app.api.v1.general_authoring import _raise_authoring_error
        from app.services.general_authoring_draft_store import DraftConflict

        with self.assertRaises(HTTPException) as caught:
            _raise_authoring_error(DraftConflict("revision_conflict"))
        self.assertEqual(caught.exception.status_code, 409)

    def test_store_outage_is_503(self):
        from app.api.v1.general_authoring import _raise_authoring_error
        from app.services.general_authoring_draft_store import DraftStoreUnavailable

        with self.assertRaises(HTTPException) as caught:
            _raise_authoring_error(DraftStoreUnavailable("draft_store_unavailable"))
        self.assertEqual(caught.exception.status_code, 503)

    def test_request_schema_forbids_model_override(self):
        from pydantic import ValidationError

        from app.schemas.general_authoring import GenerateAuthoringDraftRequest

        with self.assertRaises(ValidationError):
            GenerateAuthoringDraftRequest.model_validate({
                "request_id": "request-123",
                "object_type": "skill",
                "description": "create",
                "resources": [],
                "model_id": "client-choice",
            })


class TestSkillStudioCompatibilityAdapter(unittest.TestCase):
    def test_public_tool_catalog_has_no_update_or_eval(self):
        from app.api.v1.skill_studio import STUDIO_TOOLS, STUDIO_TOOL_EXECUTORS

        names = {item["function"]["name"] for item in STUDIO_TOOLS}
        self.assertNotIn("update_skill_prompt", names)
        self.assertNotIn("eval_skill", names)
        self.assertNotIn("update_skill_prompt", STUDIO_TOOL_EXECUTORS)
        self.assertNotIn("eval_skill", STUDIO_TOOL_EXECUTORS)

    @patch("app.services.general_authoring_service.generate_authoring_draft")
    @patch("app.api.v1.skill_studio.get_conn")
    def test_create_tool_returns_transient_review_contract_only(self, get_conn, generate):
        from app.api.v1.skill_studio import _execute_create_skill

        get_conn.return_value = nullcontext(MagicMock())
        generate.return_value = {
            "draft_id": "draft-1",
            "request_id": "request-1",
            "state": "generated",
        }
        result = json.loads(_execute_create_skill(
            {"skill_name": "问答", "clinical_intent": "回答问题", "prompt_template": "回答"},
            context={"user_id": "u1", "caller_is_admin": False, "file_ids": []},
        ))
        self.assertTrue(result["ok"])
        self.assertEqual(result["draft_id"], "draft-1")
        for forbidden in ("skill_id", "version_id", "creation_token", "activation_hint"):
            self.assertNotIn(forbidden, result)

    def test_legacy_create_and_publish_body_is_fail_closed(self):
        from app.api.v1.skill_studio import _execute_create_skill_legacy_disabled

        with self.assertRaisesRegex(RuntimeError, "legacy_create_and_publish_disabled"):
            _execute_create_skill_legacy_disabled({"skill_name": "x"})


class TestSavedVersionPreviewSurface(unittest.TestCase):
    def test_preview_run_id_is_readable_across_the_local_frontend_origin(self):
        from app.api.v1.skill_test import _saved_version_preview_headers

        headers = _saved_version_preview_headers("run-1")
        self.assertEqual(headers["X-Run-Id"], "run-1")
        self.assertIn("X-Run-Id", headers["Access-Control-Expose-Headers"])

    @patch("app.api.v1.skill_test.get_settings")
    def test_preview_feature_guard_is_endpoint_local_and_fail_closed(self, get_settings):
        from app.api.v1.skill_test import _require_saved_version_preview

        get_settings.return_value.feature_skill_studio = False
        with self.assertRaises(HTTPException) as caught:
            _require_saved_version_preview()
        self.assertEqual(caught.exception.status_code, 404)

    @patch("app.api.v1.skill_test.append_general_run_event")
    @patch("app.api.v1.skill_test.fetch_one")
    def test_cancelling_a_running_preview_only_records_the_request(
        self, fetch_one_mock, append_event
    ):
        """A run that has already started keeps one terminal-write owner.

        Writing `status='cancelled'` + `ended_at` here would stamp the moment
        the *user asked* as the moment execution stopped, and the worker's
        `WHERE status='running'` guard would then discard the real stop time,
        the partial trace and the terminal event entirely.
        """

        from app.api.v1.skill_test import _cancel_saved_version_preview_run

        fetch_one_mock.side_effect = [
            {"run_id": "run-1", "user_id": "u1", "status": "running", "run_purpose": "studio_eval"},
            {"run_id": "run-1", "cancel_requested_at": "2026-08-08T00:00:00Z"},
        ]
        conn = MagicMock()
        result = _cancel_saved_version_preview_run(conn, "run-1", user_id="u1", is_admin=False)

        self.assertEqual(result["status"], "running", "still running until the worker stops it")
        self.assertFalse(result["cancelled"])
        self.assertTrue(result["cancel_requested"])

        update_sql = fetch_one_mock.call_args_list[1].args[1]
        self.assertIn("cancel_requested_at", update_sql)
        self.assertIn("run_purpose = 'studio_eval'", update_sql)
        self.assertNotIn("ended_at", update_sql, "the real stop time belongs to the worker")
        self.assertNotIn("'cancelled'", update_sql, "no premature terminal status")

        # The projected event is explicitly non-terminal.
        append_event.assert_called_once()
        self.assertEqual(append_event.call_args.kwargs["status"], "running")
        self.assertEqual(append_event.call_args.kwargs["label"], "正在取消")

    @patch("app.api.v1.skill_test.append_general_run_event")
    @patch("app.api.v1.skill_test.fetch_one")
    def test_cancelling_a_queued_preview_terminates_atomically(
        self, fetch_one_mock, append_event
    ):
        """Nothing executed yet, so this entry may own the terminal write.

        The `status = 'queued'` guard is what makes it safe: if a worker picked
        the run up in between, the UPDATE matches nothing and the running-run
        semantics apply instead.
        """

        from app.api.v1.skill_test import _cancel_saved_version_preview_run

        fetch_one_mock.side_effect = [
            {"run_id": "run-1", "user_id": "u1", "status": "queued", "run_purpose": "studio_eval"},
            {"run_id": "run-1"},
        ]
        conn = MagicMock()
        result = _cancel_saved_version_preview_run(conn, "run-1", user_id="u1", is_admin=False)

        self.assertEqual(result["status"], "cancelled")
        self.assertTrue(result["cancelled"])
        update_sql = fetch_one_mock.call_args_list[1].args[1]
        self.assertIn("status = 'queued'", update_sql)
        self.assertIn("ended_at", update_sql)
        self.assertEqual(append_event.call_args.kwargs["status"], "cancelled")

    @patch("app.api.v1.skill_test.append_general_run_event")
    @patch("app.api.v1.skill_test.fetch_one")
    def test_a_queued_run_the_worker_just_claimed_falls_through_to_request_only(
        self, fetch_one_mock, append_event
    ):
        from app.api.v1.skill_test import _cancel_saved_version_preview_run

        fetch_one_mock.side_effect = [
            {"run_id": "run-1", "user_id": "u1", "status": "queued", "run_purpose": "studio_eval"},
            None,                                   # the queued UPDATE lost the race
            {"status": "running"},                  # the worker owns it now
            {"run_id": "run-1", "cancel_requested_at": "t"},
        ]
        result = _cancel_saved_version_preview_run(MagicMock(), "run-1", user_id="u1", is_admin=False)

        self.assertEqual(result["status"], "running")
        self.assertFalse(result["cancelled"])
        self.assertTrue(result["cancel_requested"])
        self.assertEqual(append_event.call_args.kwargs["label"], "正在取消")

    @patch("app.api.v1.skill_test.fetch_one")
    def test_cancel_preview_hides_non_preview_run(self, fetch_one_mock):
        from app.api.v1.skill_test import _cancel_saved_version_preview_run

        fetch_one_mock.return_value = {
            "run_id": "run-1",
            "user_id": "u1",
            "status": "running",
            "run_purpose": "production_review",
        }
        with self.assertRaises(HTTPException) as caught:
            _cancel_saved_version_preview_run(MagicMock(), "run-1", user_id="u1", is_admin=False)
        self.assertEqual(caught.exception.status_code, 404)


class TestAuthoringCollectionRouteContract(unittest.TestCase):
    """`POST /general-authoring/sessions` with a 资料库 scope, end to end.

    The picker submits folder ids only.  Everything the author then reads about
    a folder — its name, whether it is usable, how many documents it covers —
    has to be produced on this side of the wire by the folder ACL and the M3
    readiness resolver, and an id the user cannot see has to fail closed before
    a session exists at all.
    """

    _SESSION = "app.services.general_authoring_session_service"
    _V2 = "app.services.general_workflow_v2_service"

    def setUp(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from app.api.deps import get_current_user, get_db
        from app.api.v1.general_authoring import router
        from app.schemas.auth import CurrentUser

        self.app = FastAPI()
        self.app.include_router(router, prefix="/api/v1")
        self.app.dependency_overrides[get_db] = lambda: MagicMock()
        self.app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            user_id="u1", role="member", display_name="member", auth_method="test"
        )
        self.client = TestClient(self.app)

    def tearDown(self):
        self.app.dependency_overrides.clear()

    def _store(self):
        from app.services.general_authoring_draft_store import GeneralAuthoringDraftStore

        saved: dict = {}

        class _Store(GeneralAuthoringDraftStore):
            def __init__(self):  # no Redis in a route test
                pass

            def create_session(self, *, user_id, request_id, session):
                saved.update(session)
                return session

        self._saved = saved
        return _Store

    def _post(
        self,
        *,
        collections,
        folders=({"folder_id": "folder-1", "folder_name": "指南库"},),
        readiness=None,
        v2_enabled=True,
        object_type="workflow",
    ):
        with patch(f"{self._SESSION}.GeneralAuthoringDraftStore", self._store()), \
             patch(f"{self._SESSION}._resolve_route", return_value=MagicMock()), \
             patch(f"{self._SESSION}.route_is_qualified", return_value=True), \
             patch(f"{self._SESSION}._runtime_model_ready", return_value=True), \
             patch(f"{self._SESSION}.route_provenance", return_value={
                 "provider_id": "test-provider", "model_id": "test-model", "config_version": 1,
             }), \
             patch(f"{self._V2}.workflow_v2_enabled", return_value=v2_enabled), \
             patch(
                 "app.services.library_folder_service.list_folders",
                 return_value=[dict(item) for item in folders],
             ), \
             patch(
                 f"{self._V2}.workflow_v2_collection_readiness",
                 return_value=readiness or {"ready": True, "reason_code": None, "document_count": 3},
             ):
            return self.client.post(
                "/api/v1/general-authoring/sessions",
                json={
                    "request_id": "req_route_1",
                    "object_type": object_type,
                    "operation": "create",
                    "description": "先查制度库再回答",
                    "resources": [],
                    "collections": collections,
                },
            )

    def test_a_picked_folder_reaches_the_session_through_acl_and_readiness(self):
        response = self._post(collections=[{"collection_id": "folder-1"}])
        self.assertEqual(response.status_code, 200)
        published = response.json()["data"]["collections"]
        self.assertEqual(published, [{
            "collection_id": "folder-1",
            "display_name": "指南库",
            "editable": True,
            "ready": True,
            "reason_code": None,
            "document_count": 3,
        }])
        # The name and the count are the host's, not the browser's: the request
        # carried an id and nothing else.
        self.assertEqual(
            self._saved["collections"][0]["display_name"], "指南库"
        )

    def test_the_model_sees_the_folder_as_an_opaque_id_and_a_name(self):
        from app.services.general_authoring_session_service import _workflow_v2_context_message

        self._post(collections=[{"collection_id": "folder-1"}])
        context = json.loads(
            _workflow_v2_context_message(
                self._saved,
                "加一步检索",
                node_catalog={},
                skill_catalog=[],
                operation_catalog={"connections": []},
            )
        )
        self.assertEqual(
            context["available_collections"],
            [{"id": "folder-1", "display_name": "指南库", "ready": True}],
        )
        # The folder's membership is expanded at freeze time by the host; the
        # model never receives a document id it could reference directly.
        self.assertNotIn("doc-", json.dumps(context, ensure_ascii=False))

    def test_an_unready_folder_is_published_with_its_reason_instead_of_a_count(self):
        response = self._post(
            collections=[{"collection_id": "folder-1"}],
            readiness={
                "ready": False,
                "reason_code": "workflow_knowledge_not_indexed",
                "document_count": 0,
            },
        )
        self.assertEqual(response.status_code, 200)
        published = response.json()["data"]["collections"][0]
        self.assertFalse(published["ready"])
        self.assertEqual(published["reason_code"], "workflow_knowledge_not_indexed")

    def test_a_folder_the_caller_cannot_see_fails_closed(self):
        response = self._post(collections=[{"collection_id": "folder-9"}])
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["detail"], "resource_not_accessible")
        self.assertEqual(self._saved, {}, "no session is created for a refused folder")

    def test_one_bad_id_refuses_the_whole_request(self):
        response = self._post(
            collections=[{"collection_id": "folder-1"}, {"collection_id": "folder-9"}],
        )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self._saved, {})

    def test_a_folder_scope_is_refused_when_the_format_does_not_take_one(self):
        # Flag off → a new Workflow is V1, whose knowledge step has no folder
        # scope, so the pick must be refused rather than silently dropped.
        response = self._post(collections=[{"collection_id": "folder-1"}], v2_enabled=False)
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["detail"], "workflow_v2_disabled")
        self.assertEqual(self._saved, {})

    def test_a_skill_session_cannot_carry_a_folder_scope(self):
        response = self._post(collections=[{"collection_id": "folder-1"}], object_type="skill")
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self._saved, {})

    def test_a_revise_session_cannot_widen_the_scope_at_the_route(self):
        response = self.client.post(
            "/api/v1/general-authoring/sessions",
            json={
                "request_id": "req_route_2",
                "object_type": "workflow",
                "operation": "revise",
                "base": {"skill_id": "sk-1", "version_id": "sv-1"},
                "collections": [{"collection_id": "folder-1"}],
            },
        )
        self.assertEqual(response.status_code, 422)

    def test_a_forged_collection_field_is_rejected_by_the_request_contract(self):
        response = self.client.post(
            "/api/v1/general-authoring/sessions",
            json={
                "request_id": "req_route_3",
                "object_type": "workflow",
                "operation": "create",
                "collections": [
                    {"collection_id": "folder-1", "display_name": "我自己写的名字", "ready": True}
                ],
            },
        )
        self.assertEqual(response.status_code, 422)

    @patch(f"{_SESSION}.GeneralAuthoringDraftStore")
    def test_readiness_tells_the_form_whether_a_folder_scope_exists(self, store):
        # The step-2 picker is gated on this fact, so it must be reported even
        # when the route itself is not ready — the form is drawn either way.
        store.return_value.ping.side_effect = RuntimeError("no redis")
        with patch(f"{self._V2}.workflow_v2_enabled", return_value=True):
            enabled = self.client.get("/api/v1/general-authoring/readiness").json()["data"]
        with patch(f"{self._V2}.workflow_v2_enabled", return_value=False):
            disabled = self.client.get("/api/v1/general-authoring/readiness").json()["data"]
        self.assertFalse(enabled["authoring_ready"])
        self.assertTrue(enabled["workflow_knowledge_scope_supported"])
        self.assertFalse(disabled["workflow_knowledge_scope_supported"])


if __name__ == "__main__":
    unittest.main()
