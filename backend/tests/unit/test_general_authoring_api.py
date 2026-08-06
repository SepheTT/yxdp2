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
    def test_cancel_preview_only_changes_owned_studio_eval_run(self, fetch_one_mock, append_event):
        from app.api.v1.skill_test import _cancel_saved_version_preview_run

        fetch_one_mock.side_effect = [
            {"run_id": "run-1", "user_id": "u1", "status": "running", "run_purpose": "studio_eval"},
            {"run_id": "run-1"},
        ]
        conn = MagicMock()
        result = _cancel_saved_version_preview_run(conn, "run-1", user_id="u1", is_admin=False)
        self.assertEqual(result, {"run_id": "run-1", "status": "cancelled", "cancelled": True})
        self.assertIn("run_purpose = 'studio_eval'", fetch_one_mock.call_args_list[1].args[1])
        append_event.assert_called_once()
        self.assertEqual(conn.commit.call_count, 2)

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
