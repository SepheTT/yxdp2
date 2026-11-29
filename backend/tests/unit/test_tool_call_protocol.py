from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch


def _sse(*chunks: dict, done: bool = True) -> str:
    lines = [f"data: {json.dumps(chunk, ensure_ascii=False)}" for chunk in chunks]
    if done:
        lines.append("data: [DONE]")
    return "\n".join(lines)


class TestToolCallProtocolValidator(unittest.TestCase):
    def test_stream_parser_assembles_fragmented_arguments_and_first_delta_id(self):
        from app.services.general_task_service import _parse_stream_tool_response

        response = _parse_stream_tool_response(
            _sse(
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "call-1",
                                        "type": "function",
                                        "function": {"name": "task_list", "arguments": '{"page":'},
                                    }
                                ]
                            },
                            "finish_reason": None,
                        }
                    ]
                },
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {"index": 0, "function": {"arguments": "1}"}}
                                ]
                            },
                            "finish_reason": None,
                        }
                    ]
                },
                {
                    "choices": [{"delta": {}, "finish_reason": "tool_calls"}],
                },
                {
                    "choices": [],
                    "usage": {"prompt_tokens": 7, "completion_tokens": 3},
                },
            ),
            strip_think=False,
        )

        self.assertEqual(response["tool_calls"][0]["id"], "call-1")
        self.assertEqual(response["tool_calls"][0]["function"]["arguments"], '{"page":1}')
        self.assertEqual(response["parsed_tool_args"], [{"page": 1}])
        self.assertEqual(response["finish_reason"], "tool_calls")
        self.assertTrue(response["sse_done_seen"])
        self.assertEqual(response["usage"]["completion_tokens"], 3)

    def test_empty_null_and_missing_arguments_are_canonicalized(self):
        from app.services.tool_call_protocol import validate_tool_call_response

        for call_index, function in enumerate(
            (
                {"name": "task_list", "arguments": ""},
                {"name": "task_list", "arguments": None},
                {"name": "task_list"},
            )
        ):
            with self.subTest(call_index=call_index):
                response = validate_tool_call_response(
                    {
                        "content": "",
                        "tool_calls": [
                            {"id": f"call-{call_index}", "type": "function", "function": function}
                        ],
                    }
                )
                self.assertEqual(response["tool_calls"][0]["function"]["arguments"], "{}")
                self.assertEqual(response["parsed_tool_args"], [{}])

    def test_whitespace_and_json_null_arguments_are_rejected_differently(self):
        from app.services.tool_call_protocol import ToolCallProtocolError, validate_tool_call_response

        cases = (
            ("   ", "tool_call_arguments_invalid_json"),
            ("null", "tool_call_arguments_not_object"),
            ('["x"]', "tool_call_arguments_not_object"),
            ('"x"', "tool_call_arguments_not_object"),
        )
        for arguments, expected_reason in cases:
            with self.subTest(arguments=arguments):
                with self.assertRaises(ToolCallProtocolError) as ctx:
                    validate_tool_call_response(
                        {
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "call-1",
                                    "type": "function",
                                    "function": {"name": "task_list", "arguments": arguments},
                                }
                            ],
                        }
                    )
                self.assertEqual(ctx.exception.reason_code, expected_reason)

    def test_non_string_arguments_are_rejected(self):
        from app.services.tool_call_protocol import ToolCallProtocolError, validate_tool_call_response

        with self.assertRaises(ToolCallProtocolError) as ctx:
            validate_tool_call_response(
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-1",
                            "function": {"name": "task_list", "arguments": {"unexpected": True}},
                        }
                    ],
                }
            )

        self.assertEqual(ctx.exception.reason_code, "tool_call_arguments_not_string")

    def test_plain_text_final_response_needs_no_tool_protocol_fields(self):
        from app.services.general_task_service import _parse_non_stream_tool_response

        response = _parse_non_stream_tool_response(
            {"choices": [{"message": {"content": "done"}, "finish_reason": "stop"}]},
            strip_think=False,
        )

        self.assertEqual(response["content"], "done")
        self.assertIsNone(response["tool_calls"])
        self.assertEqual(response["parsed_tool_args"], [])
        self.assertEqual(response["finish_reason"], "stop")

    def test_finish_reason_length_rejects_tool_call_even_if_json_is_complete(self):
        from app.services.tool_call_protocol import ToolCallProtocolError, validate_tool_call_response

        with self.assertRaises(ToolCallProtocolError) as ctx:
            validate_tool_call_response(
                {
                    "content": "",
                    "finish_reason": "length",
                    "tool_calls": [
                        {
                            "id": "call-1",
                            "type": "function",
                            "function": {"name": "task_list", "arguments": "{}"},
                        }
                    ],
                }
            )

        self.assertEqual(ctx.exception.reason_code, "tool_call_incomplete_finish_reason")

    def test_batch_is_rejected_when_one_sibling_is_invalid(self):
        from app.services.tool_call_protocol import ToolCallProtocolError, validate_tool_call_response

        with self.assertRaises(ToolCallProtocolError) as ctx:
            validate_tool_call_response(
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-good",
                            "function": {"name": "task_list", "arguments": "{}"},
                        },
                        {
                            "id": "call-bad",
                            "function": {"name": "task_list", "arguments": "{bad"},
                        },
                    ],
                }
            )

        self.assertEqual(ctx.exception.tool_index, 1)
        self.assertEqual(ctx.exception.reason_code, "tool_call_arguments_invalid_json")

    def test_missing_and_duplicate_ids_are_rejected(self):
        from app.services.tool_call_protocol import ToolCallProtocolError, validate_tool_call_response

        for calls, expected_reason in (
            ([{"function": {"name": "task_list", "arguments": "{}"}}], "tool_call_id_missing"),
            (
                [
                    {"id": "same", "function": {"name": "task_list", "arguments": "{}"}},
                    {"id": "same", "function": {"name": "task_list", "arguments": "{}"}},
                ],
                "tool_call_id_duplicate",
            ),
        ):
            with self.subTest(expected_reason=expected_reason):
                with self.assertRaises(ToolCallProtocolError) as ctx:
                    validate_tool_call_response({"content": "", "tool_calls": calls})
                self.assertEqual(ctx.exception.reason_code, expected_reason)

    def test_protocol_error_audit_metadata_never_contains_raw_arguments(self):
        from app.services.tool_call_protocol import ToolCallProtocolError, validate_tool_call_response

        secret_arguments = '{"secret":"do-not-persist"'
        with self.assertRaises(ToolCallProtocolError) as ctx:
            validate_tool_call_response(
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-1",
                            "function": {"name": "write_file", "arguments": secret_arguments},
                        }
                    ],
                }
            )

        serialized = json.dumps(ctx.exception.audit_metadata(), ensure_ascii=False)
        self.assertNotIn("do-not-persist", serialized)
        self.assertEqual(ctx.exception.arguments_length, len(secret_arguments))

    def test_write_file_recovery_nudge_sets_an_explicit_small_chunk_limit(self):
        from app.services.tool_call_protocol import (
            ToolCallProtocolError,
            WRITE_FILE_RECOVERY_MAX_CONTENT_CHARS,
            build_tool_call_protocol_nudge,
        )

        nudge = build_tool_call_protocol_nudge(
            ToolCallProtocolError(
                "tool_call_arguments_invalid_json",
                "invalid JSON",
                tool_name="write_file",
                arguments_length=12_000,
            )
        )

        self.assertIn(str(WRITE_FILE_RECOVERY_MAX_CONTENT_CHARS), nudge)
        self.assertIn("append=false", nudge)
        self.assertIn("append=true", nudge)
        self.assertNotIn("12000", nudge)

    def test_write_file_schema_advertises_the_same_chunk_limit(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_schemas
        from app.services.tool_call_protocol import WRITE_FILE_RECOVERY_MAX_CONTENT_CHARS

        write_file_schema = next(
            item for item in _build_tool_schemas() if item["function"]["name"] == "write_file"
        )

        content_schema = write_file_schema["function"]["parameters"]["properties"]["content"]
        self.assertEqual(content_schema["maxLength"], WRITE_FILE_RECOVERY_MAX_CONTENT_CHARS)


class TestToolCallProtocolAudit(unittest.TestCase):
    def call_with_invalid_arguments(self, offered_tool, returned_tool, arguments):
        from app.services.general_task_service import _call_llm_with_tools
        from app.services.tool_call_protocol import ToolCallProtocolError

        settings = SimpleNamespace(
            llm_enabled=True,
            llm_mock_mode=False,
            llm_api_key="test-key",
            model_registry_enabled="false",
            llm_temperature=0.1,
            llm_top_p=0.9,
            llm_max_tokens=128,
            llm_timeout_seconds=5,
            llm_retry_attempts=0,
            llm_retry_backoff_seconds=0.2,
            llm_reasoning_split=False,
            llm_enable_thinking=False,
        )
        target = SimpleNamespace(
            url="https://provider.invalid/v1/chat/completions",
            api_key="test-key",
            model_name="test-model",
            qwen36_thinking_mode="off",
            qwen36_thinking_source="test",
        )
        response = MagicMock()
        response.status_code = 200
        response.raise_for_status.return_value = None
        response.text = _sse(
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": "call-1",
                                    "function": {"name": returned_tool, "arguments": arguments},
                                }
                            ]
                        },
                        "finish_reason": "tool_calls",
                    }
                ]
            },
            {"choices": [], "usage": {"prompt_tokens": 11, "completion_tokens": 5}},
        )
        client = MagicMock()
        response.iter_lines.return_value = iter(response.text.splitlines())
        client.send.return_value = response
        client_context = MagicMock()
        client_context.__enter__.return_value = client
        client_context.__exit__.return_value = False

        with patch("app.services.general_task_service.get_settings", return_value=settings), \
             patch("app.services.general_task_service.httpx.Client", return_value=client_context), \
             patch("app.llm.registry_runtime.resolve_chat_completion_target", return_value=target), \
             patch("app.llm.registry_runtime.new_logical_call_id", return_value="logical-1"), \
             patch("app.llm.registry_runtime.request_hash", return_value="hash-1"), \
             patch("app.llm.registry_runtime.record_chat_completion_attempt") as record_attempt, \
             patch("app.llm.request_options.apply_llm_request_options"), \
             patch("app.llm.request_options.qwen36_thinking_metadata", return_value={}):
            with self.assertRaises(ToolCallProtocolError):
                _call_llm_with_tools(
                    [{"role": "user", "content": "test"}],
                    [{"type": "function", "function": {"name": offered_tool, "parameters": {}}}],
                )

        record_attempt.assert_called_once()
        return record_attempt.call_args.kwargs

    def test_http_200_protocol_error_is_audited_after_stream_parse(self):
        from app.services.tool_call_protocol import ToolCallProtocolError

        audit_kwargs = self.call_with_invalid_arguments("write_file", "write_file", '{"secret":"never-log"')
        self.assertEqual(audit_kwargs["status_code"], 200)
        self.assertIsInstance(audit_kwargs["error"], ToolCallProtocolError)
        self.assertEqual(audit_kwargs["usage"]["completion_tokens"], 5)
        audit_json = json.dumps(audit_kwargs["generation_params"], ensure_ascii=False)
        self.assertIn("tool_call_arguments_invalid_json", audit_json)
        self.assertNotIn("never-log", audit_json)

    def test_streamed_file_result_arguments_are_captured_only_for_opt_in_file_submission(self):
        raw = '{"rows":[{"cells":'
        with TemporaryDirectory() as directory:
            path = Path(directory) / "logical-1-attempt-00.json"
            with patch.dict(os.environ, {"LLM_EVALUATION_CAPTURE_DIR": ""}):
                self.call_with_invalid_arguments("submit_file_result", "submit_file_result", raw)
                self.assertFalse(path.exists())
            with patch.dict(os.environ, {"LLM_EVALUATION_CAPTURE_DIR": directory}):
                self.call_with_invalid_arguments("write_file", "submit_file_result", raw)
                self.assertFalse(path.exists())
                self.call_with_invalid_arguments("submit_file_result", "write_file", raw)
                self.assertFalse(path.exists())
                audit = self.call_with_invalid_arguments("submit_file_result", "submit_file_result", raw)

            capture = json.loads(path.read_text())
            tool_call, = capture["response"]["tool_calls"]
            self.assertEqual(tool_call["function"], {"name": "submit_file_result", "arguments": raw})
            self.assertEqual(capture["logical_call_id"], audit["logical_call_id"])
            self.assertNotIn("test-key", path.read_text())
            self.assertNotIn(raw, json.dumps(audit["generation_params"]))


if __name__ == "__main__":
    unittest.main()
