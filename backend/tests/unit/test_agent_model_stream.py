from __future__ import annotations

import asyncio
import json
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
    async def test_timeout_before_headers_and_midstream_have_distinct_audit_stages(self) -> None:
        class BeforeHeaders(_Response):
            async def __aenter__(self):
                raise httpx.ReadTimeout("headers unavailable")

        class DuringStream(_Response):
            headers = {"x-request-id": "provider-request-1"}

            async def aiter_lines(self):
                yield 'data: {"choices":[{"delta":{"content":"a"}}]}'
                raise httpx.ReadTimeout("stream interrupted")

        for response, expected, chunks in [(BeforeHeaders([]), "before_response_headers", 0),
                                            (DuringStream([]), "streaming", 1)]:
            _Client.response = response
            with patch('app.llm.chat_stream.httpx.AsyncClient', _Client), patch(
                'app.llm.chat_stream.record_chat_completion_attempt', return_value='audit-stage',
            ) as audit:
                events = [e async for e in stream_chat_completion_to_target(
                    _target(), messages=[], emit_terminal_receipt=True)]
            self.assertEqual("error", events[-1].data["stop_reason"])
            outcome = audit.call_args.kwargs['generation_params']['stream_outcome']
            self.assertEqual(expected, outcome["transport_stage"])
            self.assertEqual(chunks, outcome["data_chunks"])
            self.assertEqual("ReadTimeout", outcome["stream_error_type"])
            self.assertEqual(1, audit.call_count, "no retry added")
            self.assertNotIn("stub-key", json.dumps(outcome))
            if chunks:
                self.assertEqual("provider-request-1", outcome["upstream_request_id"])
            else:
                self.assertIsNone(outcome["response_headers_ms"])
                self.assertIsNone(outcome["first_data_ms"])

    async def test_length_retains_provider_cause_and_never_completes_tools(self) -> None:
        for arguments in ('{"action":', '{"action":"stop"}'):
            for capture in (False, True):
                with self.subTest(arguments=arguments, capture=capture):
                    _Client.response = _Response([
                        'data: ' + json.dumps({'choices': [{'delta': {'tool_calls': [{
                            'index': 0, 'id': 'c1', 'function': {'name': 'check', 'arguments': arguments},
                        }]}, 'finish_reason': 'length'}], 'usage': {
                            'completion_tokens': 16384, 'completion_tokens_details': {'reasoning_tokens': 16271},
                        }}), 'data: [DONE]',
                    ])
                    with patch('app.llm.chat_stream.httpx.AsyncClient', _Client), patch(
                        'app.llm.chat_stream.record_chat_completion_attempt', return_value='audit-length',
                    ) as audit:
                        events = [e async for e in stream_chat_completion_to_target(
                            _target(), messages=[], emit_terminal_receipt=True, capture_response_shape=capture)]
                    self.assertEqual('length', events[-1].data['stop_reason'])
                    self.assertIsNone(events[-1].data['error_code'])
                    self.assertNotIn('tool_call_done', [e.type for e in events])
                    outcome = audit.call_args.kwargs['generation_params']['stream_outcome']
                    self.assertEqual('length', outcome['provider_finish_reason'])
                    self.assertIsNone(outcome['stream_error_type'])
                    self.assertEqual('JSONDecodeError' if arguments.endswith(':') else None,
                                     outcome['tool_parse_error_type'])
                    self.assertEqual(16271, outcome['reasoning_tokens'])
                    self.assertTrue(outcome['saw_done'])
                    self.assertIsNotNone(audit.call_args.kwargs['error'])

    async def test_length_does_not_hide_a_later_transport_failure(self) -> None:
        class BrokenResponse(_Response):
            async def aiter_lines(self):
                yield 'data: {"choices":[{"delta":{},"finish_reason":"length"}]}'
                raise httpx.ReadTimeout('connection failed after finish')
        _Client.response = BrokenResponse([])
        with patch('app.llm.chat_stream.httpx.AsyncClient', _Client), patch(
            'app.llm.chat_stream.record_chat_completion_attempt', return_value='audit-transport',
        ) as audit:
            events = [e async for e in stream_chat_completion_to_target(
                _target(), messages=[], emit_terminal_receipt=True)]
        self.assertEqual('error', events[-1].data['stop_reason'])
        outcome = audit.call_args.kwargs['generation_params']['stream_outcome']
        self.assertEqual('length', outcome['provider_finish_reason'])
        self.assertEqual('ReadTimeout', outcome['stream_error_type'])
        self.assertIsNone(outcome['reasoning_tokens'], 'missing usage is not zero')
        self.assertNotIn('tool_call_done', [e.type for e in events])

    async def test_length_without_receipt_raises_instead_of_returning_a_tool(self) -> None:
        _Client.response = _Response([
            'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"c1","function":{"name":"check","arguments":"{}"}}]},"finish_reason":"length"}]}',
            'data: [DONE]',
        ])
        completed = []
        with patch('app.llm.chat_stream.httpx.AsyncClient', _Client), patch(
            'app.llm.chat_stream.record_chat_completion_attempt', return_value='audit-length',
        ):
            with self.assertRaisesRegex(RuntimeError, 'agent_model_output_truncated'):
                async for event in stream_chat_completion_to_target(_target(), messages=[]):
                    if event.type == 'tool_call_done':
                        completed.append(event)
        self.assertEqual([], completed)

    async def test_json_failure_and_missing_terminal_are_not_guessed_as_length(self) -> None:
        for finish, done in [('tool_calls', True), (None, False)]:
            with self.subTest(finish=finish):
                _Client.response = _Response([
                    'data: ' + json.dumps({'choices': [{'delta': {'tool_calls': [{
                        'index': 0, 'id': 'c1', 'function': {'name': 'check', 'arguments': '{'},
                    }]}, 'finish_reason': finish}], 'usage': {'completion_tokens': 16384}}),
                    *(['data: [DONE]'] if done else []),
                ])
                with patch('app.llm.chat_stream.httpx.AsyncClient', _Client), patch(
                    'app.llm.chat_stream.record_chat_completion_attempt', return_value='audit-error',
                ) as audit:
                    events = [e async for e in stream_chat_completion_to_target(
                        _target(), messages=[], emit_terminal_receipt=True)]
                self.assertEqual('error', events[-1].data['stop_reason'])
                self.assertNotIn('tool_call_done', [e.type for e in events])
                outcome = audit.call_args.kwargs['generation_params']['stream_outcome']
                self.assertEqual(finish, outcome['provider_finish_reason'])
                self.assertEqual(None if done else 'StreamProtocolError', outcome['stream_error_type'])
                self.assertEqual('JSONDecodeError' if done else None, outcome['tool_parse_error_type'])

    async def test_absent_tool_argument_field_is_not_counted_as_a_chunk(self) -> None:
        _Client.response = _Response([
            'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"c1","function":{"name":"check"}}]}}]}',
            'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"{}"}}]},"finish_reason":"tool_calls"}]}',
            "data: [DONE]",
        ])
        with patch("app.llm.chat_stream.httpx.AsyncClient", _Client), patch(
            "app.llm.chat_stream.record_chat_completion_attempt", return_value="audit-fields"
        ):
            events = [e async for e in stream_chat_completion_to_target(
                _target(), messages=[], emit_terminal_receipt=True, capture_response_shape=True)]
        self.assertEqual(1, events[-1].data["response_shape"]["tool_arguments_chunks"])
        self.assertEqual(2, events[-1].data["response_shape"]["tool_arguments_utf8_bytes"])
        self.assertEqual({}, next(e.data["args"] for e in events if e.type == "tool_call_done"))

    async def test_opt_in_field_counts_do_not_emit_reasoning_or_change_usage(self) -> None:
        cases = [
            ({"reasoning_content": "仅计数，不记录此内容"}, "length", ["terminal_receipt"]),
            ({"content": "原文"}, "stop", ["text", "terminal_receipt"]),
            ({"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "check", "arguments": '{"action":"stop"}'}}]},
             "tool_calls", ["tool_call_start", "tool_call_delta", "tool_call_done", "terminal_receipt"]),
        ]
        for delta, finish, kinds in cases:
            with self.subTest(finish=finish):
                _Client.response = _Response([
                    "data: " + json.dumps({"choices": [{"delta": delta, "finish_reason": None}]}),
                    "data: " + json.dumps({"choices": [{"delta": {}, "finish_reason": finish}], "usage": {"completion_tokens": 16384}}),
                    "data: [DONE]",
                ])
                with patch("app.llm.chat_stream.httpx.AsyncClient", _Client), patch(
                    "app.llm.chat_stream.record_chat_completion_attempt", return_value="audit-shape"
                ):
                    events = [e async for e in stream_chat_completion_to_target(
                        _target(), messages=[{"role": "user", "content": "check"}], emit_terminal_receipt=True,
                        capture_response_shape=True)]
                self.assertEqual(kinds, [e.type for e in events])
                shape = events[-1].data["response_shape"]
                self.assertEqual(2, shape["parsed_sse_chunks"])
                self.assertEqual(len(delta.get("content", "").encode()), shape["content_utf8_bytes"])
                self.assertEqual(len(delta.get("reasoning_content", "").encode()), shape["reasoning_content_utf8_bytes"])
                self.assertEqual(17 if finish == "tool_calls" else 0, shape["tool_arguments_utf8_bytes"])
                self.assertTrue(shape["measurement_complete"])
                self.assertEqual(finish, shape["provider_finish_reason"])
                self.assertEqual(16384, events[-1].data["usage"]["completion_tokens"])
                self.assertNotIn("仅计数", json.dumps([e.data for e in events], ensure_ascii=False))

    async def test_ignored_reasoning_shapes_and_surrogates_remain_nonfatal(self) -> None:
        for value in ({"unrecognized": "object"}, "\ud800"):
            _Client.response = _Response([
                "data: " + json.dumps({"choices": [{"delta": {"reasoning_content": value}, "finish_reason": "length"}]}),
                "data: [DONE]",
            ])
            with patch("app.llm.chat_stream.httpx.AsyncClient", _Client), patch(
                "app.llm.chat_stream.record_chat_completion_attempt", return_value="audit-ignored"
            ):
                events = [e async for e in stream_chat_completion_to_target(
                    _target(), messages=[], emit_terminal_receipt=True, capture_response_shape=True)]
            self.assertEqual(["terminal_receipt"], [e.type for e in events])
            self.assertEqual("length", events[0].data["stop_reason"])
            shape = events[0].data["response_shape"]
            self.assertFalse(shape["measurement_complete"])
            self.assertEqual(1, shape["unexpected_field_shapes"] + shape["uncountable_string_fields"])

    async def test_opt_in_error_shape_is_partial_and_default_has_no_shape(self) -> None:
        for enabled in (False, True):
            _Client.response = _Response([
                'data: {"choices":[{"delta":{"reasoning_content":"未完成"}}]}', "invalid-sse",
            ])
            with patch("app.llm.chat_stream.httpx.AsyncClient", _Client), patch(
                "app.llm.chat_stream.record_chat_completion_attempt", return_value="audit-partial"
            ):
                events = [e async for e in stream_chat_completion_to_target(
                    _target(), messages=[], emit_terminal_receipt=True, capture_response_shape=enabled)]
            self.assertEqual(["terminal_receipt"], [e.type for e in events])
            self.assertEqual("error", events[0].data["stop_reason"])
            self.assertEqual(enabled, "response_shape" in events[0].data)
            if enabled:
                self.assertFalse(events[0].data["response_shape"]["measurement_complete"])
                self.assertFalse(events[0].data["response_shape"]["stream_completed"])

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
        self.assertEqual("provider_http_error; http_status=400", _audit_error_text(error))
        self.assertNotIn("assistant content", _audit_error_text(error))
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
                _target(), messages=[{"role": "user", "content": "hi"}], emit_terminal_receipt=True,
                capture_response_shape=True,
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

class IncompleteExplainRegression(unittest.IsolatedAsyncioTestCase):
    async def test_observed_46_byte_prefix_cannot_become_an_executable_tool(self):
        # Synthetic segmentation of the observed aggregate, NOT a replay of
        # unavailable original network frames. Exercise ordinary index merging.
        prefix='{"action": "explain", "explanation_segments": '
        self.assertEqual(46,len(prefix.encode()))
        pieces=[prefix[:5],prefix[5:13],prefix[13:20],prefix[20:35],prefix[35:]]
        frames=[]
        for i,part in enumerate(pieces):
            call={'index':0,'function':{'arguments':part}}
            if i==0:call.update(id='observed-call',function={'name':'document_source_quote','arguments':part})
            frames.append('data: '+json.dumps({'choices':[{'delta':{'tool_calls':[call]},'finish_reason':None}]}))
        _Client.response=_Response([*frames,'data: [DONE]'])
        with patch('app.llm.chat_stream.httpx.AsyncClient',_Client),patch(
            'app.llm.chat_stream.record_chat_completion_attempt',return_value='offline-incomplete'):
            events=[e async for e in stream_chat_completion_to_target(_target(),messages=[],emit_terminal_receipt=True,capture_response_shape=True)]
        self.assertNotIn('tool_call_done',[e.type for e in events])
        final=events[-1].data
        self.assertEqual('error',final['stop_reason'])
        self.assertEqual(prefix,final['response_shape']['standard_tool_calls'][0]['arguments'])
        self.assertEqual(46,final['response_shape']['tool_arguments_utf8_bytes'])
        self.assertTrue(final['response_shape']['saw_done'])
