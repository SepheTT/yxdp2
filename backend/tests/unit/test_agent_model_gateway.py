from __future__ import annotations

from contextlib import nullcontext
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services.agent_model_gateway_service import (
    AgentModelGatewayError,
    _handle_id,
    preflight_model_request,
    stream_model,
)


def _request() -> dict:
    return {
        "schema_version": "agent-runtime.v1",
        "logical_call_id": "logical-1",
        "run_id": "run-1",
        "session_id": "session-1",
        "attempt_id": "attempt-1",
        "task_name": "general_capability_authoring_v1",
        "model": {
            "provider": "yxdp-python-gateway",
            "id": "general_capability_authoring_v1",
            "api": "yxdp-python-gateway-v1",
        },
        "context": {"messages": [{"role": "user", "content": "safe", "timestamp": 1}]},
        "options": {},
        "grant_id": "grant-1",
    }


class AgentModelGatewayTests(unittest.IsolatedAsyncioTestCase):
    async def test_full_route_fingerprint_is_rechecked_before_provider_dispatch(self) -> None:
        request = _request()
        resolved = SimpleNamespace(provider_id="provider-1")
        target = SimpleNamespace(resolved=resolved)
        binding = {
            "route_binding_id": "route-1",
            "binding_epoch": 1,
            "route_fingerprint": "a" * 64,
        }
        prepared = {
            "request_hash": "b" * 64,
            "binding": binding,
            "route": resolved,
        }
        with patch(
            "app.services.agent_model_gateway_service.resolve_exact_chat_completion_target", return_value=target
        ), patch("app.services.agent_model_gateway_service.get_conn", return_value=nullcontext(object())), patch(
            "app.services.agent_model_gateway_service.route_identity",
            return_value={"route_fingerprint": "c" * 64},
        ), patch("app.services.agent_model_gateway_service.stream_chat_completion_to_target") as dispatch:
            with self.assertRaisesRegex(AgentModelGatewayError, "agent_model_route_changed_before_dispatch"):
                _events = [
                    event
                    async for event in stream_model(request, grant_token="transport-token", prepared=prepared)
                ]
        dispatch.assert_not_called()

    async def test_mock_mode_fails_before_contract_or_database_access(self) -> None:
        settings = SimpleNamespace(llm_mock_mode=True, llm_enabled=True)
        with patch("app.services.agent_model_gateway_service.get_settings", return_value=settings), patch(
            "app.services.agent_model_gateway_service.validate_contract"
        ) as validate, patch("app.services.agent_model_gateway_service.get_conn") as connection:
            with self.assertRaisesRegex(AgentModelGatewayError, "agent_runtime_model_mock_mode_forbidden"):
                preflight_model_request(_request(), grant_token="transport-token")
        validate.assert_not_called()
        connection.assert_not_called()

    async def test_deferred_handle_is_stable_for_the_same_generation_identity(self) -> None:
        request = _request()
        self.assertEqual(_handle_id(request), _handle_id(dict(request)))
        changed = {**request, "logical_call_id": "logical-2"}
        self.assertNotEqual(_handle_id(request), _handle_id(changed))


if __name__ == "__main__":
    unittest.main()
