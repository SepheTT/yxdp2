from __future__ import annotations

from datetime import datetime, timezone
import os
from types import SimpleNamespace
import unittest
import uuid
from unittest.mock import MagicMock, patch

from fastapi import HTTPException
from pydantic import ValidationError

from app.api.v1.general_authoring import (
    create_experimental_agent_draft_endpoint,
    create_experimental_agent_run_endpoint,
    create_experimental_agent_session_endpoint,
    router as general_authoring_router,
)
from app.schemas.auth import CurrentUser
from app.schemas.general_authoring import (
    ExperimentalAgentAuthoringDraftCreateRequest,
    ExperimentalAgentAuthoringRunCreateRequest,
    ExperimentalAgentAuthoringSessionCreateRequest,
)
from app.services.agent_authoring_revision_service import AgentAuthoringError
from app.services.agent_session_binding_service import AgentBindingError


def _user(*, department: str | None = "pharmacy") -> CurrentUser:
    return CurrentUser(
        user_id="member-1",
        role="member",
        display_name="Member One",
        auth_method="debug",
        department=department,
    )


class ExperimentalAgentAuthoringApiTests(unittest.TestCase):
    def test_run_timestamp_requires_an_explicit_strict_json_integer(self) -> None:
        base = {"run_id": "run-1", "prepare_request_id": "prepare-1", "message": "修改名称"}
        for malformed in (
            {},
            {"message_timestamp_ms": "1776000000123"},
            {"message_timestamp_ms": 1_776_000_000_123.0},
            {"message_timestamp_ms": True},
        ):
            with self.subTest(malformed=malformed), self.assertRaises(ValidationError):
                ExperimentalAgentAuthoringRunCreateRequest.model_validate({**base, **malformed})
        accepted = ExperimentalAgentAuthoringRunCreateRequest.model_validate({
            **base, "message_timestamp_ms": 1_776_000_000_123,
        })
        self.assertEqual(accepted.message_timestamp_ms, 1_776_000_000_123)

    def test_experimental_routes_are_hidden_from_openapi(self) -> None:
        paths = {
            "/general-authoring/agent-runtime/experimental/drafts",
            "/general-authoring/agent-runtime/experimental/drafts/{draft_id}/sessions",
            "/general-authoring/agent-runtime/experimental/sessions/{session_id}/runs",
        }
        routes = {route.path: route for route in general_authoring_router.routes if route.path in paths}
        self.assertEqual(set(routes), paths)
        self.assertTrue(all(route.include_in_schema is False for route in routes.values()))

    def test_python_authoring_switch_defaults_false_and_is_independent(self) -> None:
        from app.core.config import get_settings

        with patch("app.core.config._load_env_file"), patch.dict(os.environ, {}, clear=True):
            get_settings.cache_clear()
            try:
                defaults = get_settings()
                self.assertFalse(defaults.agent_runtime_enabled)
                self.assertFalse(defaults.agent_runtime_experimental_authoring_enabled)
                os.environ.update({
                    "AGENT_RUNTIME_ENABLED": "true",
                    "AGENT_RUNTIME_NODE_SERVICE_TOKEN": "N" * 32,
                    "AGENT_RUNTIME_PYTHON_SERVICE_TOKEN": "P" * 32,
                    "AGENT_RUNTIME_GRANT_DERIVATION_KEY": "G" * 32,
                })
                get_settings.cache_clear()
                global_only = get_settings()
                self.assertTrue(global_only.agent_runtime_enabled)
                self.assertFalse(global_only.agent_runtime_experimental_authoring_enabled)
            finally:
                get_settings.cache_clear()

    def test_create_is_hidden_by_the_python_service_gate(self) -> None:
        payload = ExperimentalAgentAuthoringDraftCreateRequest(
            create_request_id=str(uuid.uuid4()),
            candidate_snapshot={"object_type": "skill"},
        )
        with patch(
            "app.api.v1.general_authoring.create_authoring_draft",
            side_effect=AgentAuthoringError("agent_experimental_authoring_forbidden", status_code=403),
        ):
            with self.assertRaises(HTTPException) as caught:
                create_experimental_agent_draft_endpoint(payload, conn=object(), current_user=_user())
        self.assertEqual(caught.exception.status_code, 403)
        self.assertEqual(caught.exception.detail, {"code": "agent_experimental_authoring_forbidden"})

    def test_session_is_owner_bound_profiled_and_closes_the_node_client(self) -> None:
        draft_id = str(uuid.uuid4())
        payload = ExperimentalAgentAuthoringSessionCreateRequest(
            request_id="request-1", session_id="session-1",
        )
        node = MagicMock()
        settings = SimpleNamespace(
            agent_runtime_enabled=True,
            agent_runtime_experimental_authoring_enabled=True,
        )
        with patch("app.api.v1.general_authoring._require_agent_authoring_owner") as owner, patch(
            "app.api.v1.general_authoring.AgentRuntimeNodeClient", return_value=node
        ), patch("app.api.v1.general_authoring.get_settings", return_value=settings), patch(
            "app.api.v1.general_authoring.provision_session",
            return_value={
                "session_id": "session-1", "runtime_profile": "authoring_revision_v1", "state": "active",
            },
        ) as provision:
            response = create_experimental_agent_session_endpoint(
                draft_id, payload, conn=object(), current_user=_user(),
            )
        owner.assert_called_once()
        self.assertEqual(response["data"]["runtime_profile"], "authoring_revision_v1")
        self.assertEqual(provision.call_args.kwargs["resource_kind"], "authoring_draft")
        self.assertEqual(provision.call_args.kwargs["resource_id"], draft_id)
        self.assertTrue(provision.call_args.kwargs["allow_authoring"])
        node.close.assert_called_once()

    def test_run_issues_exact_tools_and_a_fifteen_minute_grant(self) -> None:
        payload = ExperimentalAgentAuthoringRunCreateRequest(
            run_id="run-1", prepare_request_id="prepare-1", message="修改名称，不要发布",
            message_timestamp_ms=1_776_000_000_123,
        )
        node = MagicMock()
        settings = SimpleNamespace(
            agent_runtime_enabled=True,
            agent_runtime_experimental_authoring_enabled=True,
        )
        started = datetime.now(timezone.utc)
        with patch("app.api.v1.general_authoring.get_settings", return_value=settings), patch(
            "app.api.v1.general_authoring.fetch_one",
            return_value={"session_id": "session-1", "state": "active"},
        ), patch(
            "app.api.v1.general_authoring.AgentRuntimeNodeClient", return_value=node
        ), patch(
            "app.api.v1.general_authoring.provision_run",
            return_value={"binding": {"run_id": "run-1"}, "node": {"engine_state": "running"}},
        ) as provision:
            response = create_experimental_agent_run_endpoint(
                "session-1", payload, conn=object(), current_user=_user(),
            )
            replay = create_experimental_agent_run_endpoint(
                "session-1", payload, conn=object(), current_user=_user(),
            )
        ended = datetime.now(timezone.utc)
        self.assertEqual(response["data"]["binding"]["run_id"], "run-1")
        self.assertEqual(replay["data"]["binding"]["run_id"], "run-1")
        first_call, second_call = provision.call_args_list
        self.assertEqual(first_call.kwargs["body"], second_call.kwargs["body"])
        self.assertEqual(
            first_call.kwargs["body"]["initial_messages"][0]["timestamp"],
            payload.message_timestamp_ms,
        )
        self.assertEqual(
            first_call.kwargs["allowed_tools"],
            ["authoring.draft.get", "authoring.draft.revise"],
        )
        self.assertEqual(first_call.kwargs["max_effect"], "draft_write")
        for call in (first_call, second_call):
            expires = call.kwargs["grant_expires_at"]
            self.assertGreaterEqual(expires.timestamp(), started.timestamp() + 15 * 60)
            self.assertLessEqual(expires.timestamp(), ended.timestamp() + 15 * 60)
        self.assertEqual(node.close.call_count, 2)

    def test_failed_run_prefix_maps_to_http_409(self) -> None:
        payload = ExperimentalAgentAuthoringRunCreateRequest(
            run_id="run-1", prepare_request_id="prepare-1", message="修改名称",
            message_timestamp_ms=1_776_000_000_123,
        )
        settings = SimpleNamespace(
            agent_runtime_enabled=True,
            agent_runtime_experimental_authoring_enabled=True,
        )
        with patch("app.api.v1.general_authoring.get_settings", return_value=settings), patch(
            "app.api.v1.general_authoring.fetch_one", return_value={"session_id": "session-1"}
        ), patch("app.api.v1.general_authoring.AgentRuntimeNodeClient", return_value=MagicMock()), patch(
            "app.api.v1.general_authoring.provision_run",
            side_effect=AgentBindingError("agent_run_provisioning_failed"),
        ):
            with self.assertRaises(HTTPException) as caught:
                create_experimental_agent_run_endpoint(
                    "session-1", payload, conn=object(), current_user=_user(),
                )
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(caught.exception.detail, {"code": "agent_run_provisioning_failed"})


if __name__ == "__main__":
    unittest.main()
