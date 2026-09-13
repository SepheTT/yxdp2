from __future__ import annotations

from contextlib import nullcontext
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services.agent_model_gateway_service import (
    AgentModelGatewayError,
    _handle_id,
    _openai_messages,
    _request_max_tokens,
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
    async def test_transport_shape_stays_in_opt_in_capture_not_public_stream(self) -> None:
        from app.llm.chat_stream import StreamEvent
        shape = {"schema_version": "decoded-stream-response-shape/v1", "reasoning_content_utf8_bytes": 123,
                 "content_utf8_bytes": 0, "provider_finish_reason": "length"}
        resolved = SimpleNamespace(provider_id="provider-1", model_id="model-1", config_version=7,
            model_name="model-1", api_base="https://provider.invalid/v1", api_key="test-key")
        binding = {"route_binding_id": "route-1", "binding_epoch": 1, "route_fingerprint": "a" * 64}
        for enabled in (False, True):
            async def transport(*args, **kwargs):
                self.assertEqual(enabled, kwargs["capture_response_shape"])
                yield StreamEvent("terminal_receipt", {"audit_call_id": "audit-1", "stop_reason": "length",
                    "usage": {"completion_tokens": 16384}, "elapsed_ms": 10, "error_code": None,
                    **({"response_shape": shape} if enabled else {})})
            with tempfile.TemporaryDirectory() as directory:
                destination = Path(directory) / "capture.json"
                with patch("app.services.agent_model_gateway_service.get_conn", return_value=nullcontext(object())), patch(
                    "app.services.agent_model_gateway_service._resolve_current", return_value=(resolved, {"route_fingerprint": "a" * 64}, True)
                ), patch("app.services.system_settings_service.get_effective_qwen36_thinking_mode", return_value=("provider_default", "test")), patch(
                    "app.services.agent_model_gateway_service.get_settings", return_value=SimpleNamespace()
                ), patch("app.services.agent_model_gateway_service._evaluation_capture_path", return_value=destination if enabled else None), patch(
                    "app.services.agent_model_gateway_service.stream_chat_completion_to_target", transport
                ), patch("app.services.agent_model_gateway_service.validate_contract"):
                    events = [e async for e in stream_model(_request(), grant_token="local", prepared={
                        "request_hash": "b" * 64, "binding": binding, "route": resolved})]
                self.assertEqual(1, len(events))
                self.assertEqual("model.terminal", events[0]["event"])
                self.assertEqual("length", events[0]["stop_reason"])
                self.assertEqual("failed", events[0]["receipt"]["status"])
                self.assertNotIn("response_shape", json.dumps(events))
                self.assertNotIn("reasoning_content_utf8_bytes", json.dumps(events))
                self.assertEqual(enabled, destination.exists())
                if enabled:
                    capture = json.loads(destination.read_text())
                    self.assertEqual(shape, capture["transport_response_shape"])
                    self.assertNotIn("test-key", json.dumps(capture))

    def test_host_rejected_empty_assistant_is_not_a_provider_message(self) -> None:
        context = {"messages": [
            {"role": "user", "content": "查资料"},
            {"role": "assistant", "content": []},
            {"role": "user", "content": "[HOST_QFO_ACTION_BATCH_REJECTED_V1] 只提交一个动作"},
        ]}
        messages = _openai_messages(context)
        self.assertEqual(["user", "user"], [row["role"] for row in messages])
        self.assertEqual(context["messages"][2]["content"], messages[-1]["content"])
        self.assertEqual(3, len(context["messages"]), "durable context must not be mutated")

    def test_projection_preserves_tool_pairs_and_real_assistant_text(self) -> None:
        context = {"messages": [
            {"role": "assistant", "content": [{"type": "toolCall", "id": "call-1",
              "name": "document_source_quote", "arguments": {"action": "query"}}]},
            {"role": "toolResult", "toolCallId": "call-1", "content": [{"type": "text", "text": ""}]},
            {"role": "assistant", "content": [{"type": "text", "text": "完成"}]},
        ]}
        messages = _openai_messages(context)
        self.assertEqual(["assistant", "tool", "assistant"], [row["role"] for row in messages])
        self.assertEqual(messages[0]["tool_calls"][0]["id"], messages[1]["tool_call_id"])
        self.assertEqual("完成", messages[2]["content"])

    async def test_default_agent_uses_full_synthetic_output_budget_when_unspecified(self) -> None:
        request = _request()
        request["task_name"] = "default_agent_turn_v1"
        request["model"]["id"] = "default_agent_turn_v1"
        self.assertEqual(_request_max_tokens(request), 16_384)
        request["options"] = {"maxTokens": 4096}
        self.assertEqual(_request_max_tokens(request), 4096)
        self.assertEqual(_request_max_tokens(_request()), 2000)

    async def test_full_route_fingerprint_is_rechecked_before_provider_dispatch(self) -> None:
        request = _request()
        resolved = SimpleNamespace(
            provider_id="provider-1",
            model_name="model-1",
            api_base="https://provider.invalid/v1",
            api_key="test-key",
        )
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
        with patch("app.services.agent_model_gateway_service.get_conn", return_value=nullcontext(object())), patch(
            "app.services.agent_model_gateway_service._resolve_current",
            return_value=(resolved, {"route_fingerprint": "c" * 64}, True),
        ), patch(
            "app.services.agent_model_gateway_service.get_settings",
            return_value=SimpleNamespace(),
        ), patch(
            "app.services.system_settings_service.get_effective_qwen36_thinking_mode",
            return_value=("disabled", "test"),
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
