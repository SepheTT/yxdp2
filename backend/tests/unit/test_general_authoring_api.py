from __future__ import annotations

import unittest
from contextlib import nullcontext
import json
from unittest.mock import MagicMock, patch

from fastapi import HTTPException


class TestGeneralAuthoringApiErrors(unittest.TestCase):
    def test_retired_http_wrappers_are_absent_and_shared_routes_remain(self):
        from app.api.v1.general_authoring import router

        routes = {(method, route.path) for route in router.routes for method in route.methods}
        retired = [
            ('GET', '/readiness'), ('PUT', '/sessions/{session_id}/brief'),
            ('POST', '/sessions/{session_id}/brief/confirm'),
            ('POST', '/sessions/{session_id}/bundle-assets/operations'),
            ('POST', '/sessions/{session_id}/turns/{turn_id}/cancel'),
            ('PUT', '/sessions/{session_id}/candidate'), ('POST', '/sessions/{session_id}/undo'),
            ('POST', '/drafts/generate'), ('GET', '/requests/{request_id}'),
            ('POST', '/requests/{request_id}/cancel'), ('GET', '/drafts/{draft_id}'),
            ('PUT', '/drafts/{draft_id}'), ('POST', '/drafts/{draft_id}/discard'),
            ('POST', '/drafts/{draft_id}/apply'),
            # The old flow drawer's conversational session routes retired with it (Batch 2).
            ('POST', '/sessions'), ('GET', '/sessions/{session_id}'), ('POST', '/sessions/{session_id}/turns'),
            ('POST', '/sessions/{session_id}/discard'), ('POST', '/sessions/{session_id}/apply'),
            ('GET', '/batch-flow/options'), ('POST', '/forms/{form_draft_id}/workflow-return-context'),
            ('POST', '/forms/{form_draft_id}/workflow-return-context/{context_id}/complete'),
            # Retirement batch 3: old-form assistant, examples, analyses, rule-package authoring and catalogs.
            ('GET', '/brief-options'), ('GET', '/external-operation-catalog'), ('GET', '/workflow-v2/catalog'),
            ('POST', '/forms/{form_draft_id}/requirement-review'), ('POST', '/forms/{form_draft_id}/shape-proposal'),
            ('PUT', '/forms/{form_draft_id}/assist/choice'), ('POST', '/forms/{form_draft_id}/analyses'),
            ('POST', '/forms/{form_draft_id}/examples'), ('POST', '/forms/{form_draft_id}/decision/import'),
        ]
        for method, path in retired:
            self.assertTrue((method, '/general-authoring' + path) not in routes, path)
        for method, path in [('POST', '/forms/workspaces'), ('POST', '/forms'), ('POST', '/forms/{form_draft_id}/prepare'),
                ('POST', '/forms/{form_draft_id}/generate')]:
            self.assertTrue((method, '/general-authoring' + path) in routes, path)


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


if __name__ == "__main__":
    unittest.main()
