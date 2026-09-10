from __future__ import annotations

import asyncio
import httpx
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.llm.chat_stream import _stop_reason, stream_chat_completion_to_target
from app.llm.registry_runtime import ChatCompletionTarget
from app.llm.registry_runtime import AuditWriteFailed


class _Response:
    def __init__(self, lines: list[str], *, status_code: int = 200) -> None:
        self.lines = lines
        self.status_code = status_code

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    def raise_for_status(self) -> None:
        return None

    async def aiter_lines(self):
        for line in self.lines:
            yield line


class _Client:
    response: _Response
    last_stream_kwargs: dict | None = None

    def __init__(self, *_args, **_kwargs) -> None:
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    def stream(self, *_args, **kwargs):
        type(self).last_stream_kwargs = kwargs
        return self.response


def _target() -> ChatCompletionTarget:
    settings = SimpleNamespace(
        llm_temperature=0.1,
        llm_reasoning_split=False,
        llm_enable_thinking=False,
        chat_stream_timeout_seconds=30.0,
    )
    resolved = SimpleNamespace(
        provider_id="provider-1",
        provider_name="Provider 1",
        api_base_fingerprint="fingerprint",
        model_id="model-1",
        model_alias="model-1",
        model_name="model-1",
        capability="chat",
        config_version=7,
    )
    return ChatCompletionTarget(
        settings=settings,
        task_name="general_capability_authoring_v1",
        source_context={"source_kind": "agent_runtime_run", "run_id": "run-1"},
        model_name="model-1",
        api_base="http://127.0.0.1:19001/v1",
        api_key="stub-key",
        registry_mode="true",
        resolved=resolved,
        exact_route=True,
    )


class AgentModelStreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_http_rejection_body_is_available_to_existing_audit(self) -> None:
        class Body(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b'{"error":{"message":"assistant content must not be null"}}'

        response = httpx.Response(400, stream=Body(), request=httpx.Request("POST", "http://local.invalid/v1/chat/completions"))
        class RejectedResponse(_Response):
            async def aread(self):
                return await response.aread()
            def raise_for_status(self):
                response.raise_for_status()

        _Client.response = RejectedResponse([], status_code=400)
        with patch("app.llm.chat_stream.httpx.AsyncClient", _Client), patch(
            "app.llm.chat_stream.record_chat_completion_attempt", return_value="audit-http400"
        ) as audit:
            events = [event async for event in stream_chat_completion_to_target(
                _target(), messages=[{"role": "user", "content": "hi"}], emit_terminal_receipt=True
            )]
        from app.llm.registry_runtime import _audit_error_text
        self.assertEqual(1, audit.call_count)
        error = audit.call_args.kwargs["error"]
        self.assertIsInstance(error, httpx.HTTPStatusError)
        self.assertIn("assistant content must not be null", _audit_error_text(error))
        self.assertEqual("error", events[-1].data["stop_reason"])
        self.assertEqual({}, events[-1].data["usage"])

    async def test_required_tool_choice_reaches_provider_payload(self) -> None:
        _Client.response = _Response([
            'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}',
            "data: [DONE]",
        ])
        with patch("app.llm.chat_stream.httpx.AsyncClient", _Client), patch(
            "app.llm.chat_stream.record_chat_completion_attempt", return_value="audit-required"
        ):
            _events = [
                event
                async for event in stream_chat_completion_to_target(
                    _target(),
                    messages=[{"role": "user", "content": "review"}],
                    tools=[{"type": "function", "function": {"name": "review", "parameters": {"type": "object"}}}],
                    tool_choice="required",
                )
            ]
        self.assertEqual((_Client.last_stream_kwargs or {})["json"]["tool_choice"], "required")

    async def test_terminal_receipt_carries_usage_and_audit_identity(self) -> None:
        _Client.response = _Response([
            'data: {"choices":[{"delta":{"content":"hello"},"finish_reason":null}]}',
            'data: {"choices":[{"delta":{},"finish_reason":"stop"}],"usage":{"prompt_tokens":3,"completion_tokens":2,"total_tokens":5}}',
            "data: [DONE]",
        ])
        with patch("app.llm.chat_stream.httpx.AsyncClient", _Client), patch(
            "app.llm.chat_stream.record_chat_completion_attempt", return_value="audit-1"
        ) as audit:
            events = [
                event
                async for event in stream_chat_completion_to_target(
                    _target(), messages=[{"role": "user", "content": "hi"}], emit_terminal_receipt=True
                )
            ]
        self.assertEqual([event.type for event in events], ["text", "terminal_receipt"])
        self.assertEqual(events[-1].data["audit_call_id"], "audit-1")
        self.assertEqual(events[-1].data["usage"]["total_tokens"], 5)
        self.assertEqual(events[-1].data["stop_reason"], "stop")
        self.assertEqual(audit.call_count, 1)

    async def test_provider_context_error_is_audited_once_and_classified(self) -> None:
        _Client.response = _Response([
            'data: {"error":{"code":"context_length_exceeded","message":"input too long"}}',
        ])
        with patch("app.llm.chat_stream.httpx.AsyncClient", _Client), patch(
            "app.llm.chat_stream.record_chat_completion_attempt", return_value="audit-context"
        ) as audit:
            events = [
                event
                async for event in stream_chat_completion_to_target(
                    _target(), messages=[{"role": "user", "content": "hi"}], emit_terminal_receipt=True
                )
            ]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].data["stop_reason"], "error")
        self.assertEqual(events[0].data["error_code"], "agent_context_overflow_v1")
        self.assertIsNotNone(audit.call_args.kwargs["error"])
        self.assertEqual(audit.call_count, 1)

    async def test_terminal_context_finish_and_output_length_are_distinct(self) -> None:
        self.assertEqual(_stop_reason("context_length_exceeded", None), ("error", "agent_context_overflow_v1"))
        self.assertEqual(_stop_reason("length", None), ("length", None))

    async def test_malformed_upstream_stream_fails_closed_with_audited_error_receipt(self) -> None:
        _Client.response = _Response(["not-sse"])
        with patch("app.llm.chat_stream.httpx.AsyncClient", _Client), patch(
            "app.llm.chat_stream.record_chat_completion_attempt", return_value="audit-malformed"
        ) as audit:
            events = [
                event
                async for event in stream_chat_completion_to_target(
                    _target(), messages=[{"role": "user", "content": "hi"}], emit_terminal_receipt=True
                )
            ]
        self.assertEqual(events[0].data["stop_reason"], "error")
        self.assertEqual(events[0].data["audit_call_id"], "audit-malformed")
        self.assertEqual(audit.call_count, 1)

    async def test_provider_timeout_has_no_retry_and_audit_failure_is_fatal(self) -> None:
        class _TimeoutResponse(_Response):
            async def aiter_lines(self):
                raise httpx.ReadTimeout("stub timeout")
                yield "unreachable"

        _Client.response = _TimeoutResponse([])
        with patch("app.llm.chat_stream.httpx.AsyncClient", _Client), patch(
            "app.llm.chat_stream.record_chat_completion_attempt", side_effect=AuditWriteFailed("audit unavailable")
        ) as audit:
            with self.assertRaises(AuditWriteFailed):
                _events = [
                    event
                    async for event in stream_chat_completion_to_target(
                        _target(), messages=[{"role": "user", "content": "hi"}], emit_terminal_receipt=True
                    )
                ]
        self.assertEqual(audit.call_count, 1)

    async def test_cancelled_stream_reraises_after_single_audit(self) -> None:
        class _WaitingResponse(_Response):
            async def aiter_lines(self):
                yield 'data: {"choices":[{"delta":{"content":"hello"},"finish_reason":null}]}'
                await asyncio.Future()

        _Client.response = _WaitingResponse([])
        with patch("app.llm.chat_stream.httpx.AsyncClient", _Client), patch(
            "app.llm.chat_stream.record_chat_completion_attempt", return_value="audit-cancel"
        ) as audit:
            generator = stream_chat_completion_to_target(
                _target(), messages=[{"role": "user", "content": "hi"}], emit_terminal_receipt=True
            )
            first = await anext(generator)
            self.assertEqual(first.type, "text")
            task = asyncio.create_task(anext(generator))
            await asyncio.sleep(0)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(audit.call_count, 1)
        self.assertIsInstance(audit.call_args.kwargs["error"], asyncio.CancelledError)


if __name__ == "__main__":
    unittest.main()
