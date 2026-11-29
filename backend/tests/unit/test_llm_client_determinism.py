from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from pydantic import BaseModel

_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))


class _SentinelModel(BaseModel):
    ok: bool = False


class _FakeResponse:
    status_code = 200

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return {
            "choices": [{"message": {"content": '{"ok": true}'}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        }


class _FakeHttp:
    def __init__(self) -> None:
        self.payload: dict | None = None

    def post(self, *args, **kwargs):
        self.payload = kwargs.get("json")
        return _FakeResponse()


class _StructuredFakeResponse(_FakeResponse):
    def json(self) -> dict:
        return {
            "choices": [{
                "message": {
                    "content": None,
                    "tool_calls": [{
                        "type": "function",
                        "function": {
                            "name": "submit_structured_result",
                            "arguments": '{"ok": true}',
                        },
                    }],
                },
            }],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        }


class _StructuredFakeHttp(_FakeHttp):
    def post(self, *args, **kwargs):
        self.payload = kwargs.get("json")
        return _StructuredFakeResponse()


class _AuthoringStructuredFakeResponse(_FakeResponse):
    def json(self) -> dict:
        return {
            "choices": [{
                "message": {
                    "content": "",
                    "tool_calls": [{
                        "type": "function",
                        "function": {
                            "name": "submit_general_authoring_draft_v1",
                            "arguments": '{"ok": true}',
                        },
                    }],
                },
            }],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        }


class _AuthoringStructuredFakeHttp(_FakeHttp):
    def post(self, *args, **kwargs):
        self.payload = kwargs.get("json")
        return _AuthoringStructuredFakeResponse()


def _settings() -> SimpleNamespace:
    return SimpleNamespace(
        llm_temperature=0.7,
        llm_top_p=0.8,
        llm_model_name="settings-model",
        llm_api_base="https://example.test/v1",
        llm_api_key="sk-test",
        llm_max_tokens=321,
        llm_retry_attempts=0,
        llm_retry_backoff_seconds=0.2,
        llm_enable_thinking=False,
        llm_reasoning_split=False,
        model_registry_enabled="false",
    )


class TestLLMClientDeterminism(unittest.TestCase):
    def test_qwen36_tool_round_only_honors_explicit_task_thinking(self) -> None:
        from app.llm.client import LLMClient

        for mode, source, expected in (
            ("provider_default", "default", False),
            ("enabled", "system_settings", False),
            ("enabled", "env", False),
            ("enabled", "legacy_env", False),
            ("enabled", "system_settings_task", True),
            ("disabled", "system_settings_task", False),
            ("provider_default", "system_settings_task", None),
        ):
            with self.subTest(mode=mode, source=source):
                client = LLMClient.__new__(LLMClient)
                client.settings = _settings()
                client._http = _StructuredFakeHttp()
                resolved = SimpleNamespace(
                    model_name="qwen3.6-35b-a3b", api_base="https://example.test/v1", api_key="test",
                )
                with patch("app.llm.client.assert_exact_resolved_provider", return_value=resolved), patch(
                    "app.llm.client.get_effective_qwen36_thinking_mode", return_value=(mode, source),
                ), patch.object(client, "_record_attempt_audit") as audit:
                    client.chat_tools_exact(
                        task_name="general_capability_authoring_v1", resolved=resolved,
                        messages=[{"role": "user", "content": "submit"}], tools=[],
                    )
                payload = client._http.payload
                if expected is None:
                    self.assertNotIn("enable_thinking", payload)
                    self.assertNotIn("chat_template_kwargs", payload)
                else:
                    self.assertIs(payload["enable_thinking"], expected)
                    self.assertIs(payload["chat_template_kwargs"]["enable_thinking"], expected)
                self.assertEqual(
                    audit.call_args.kwargs["generation_controls"]["qwen36_thinking_source"],
                    source if source == "system_settings_task" else "authoring_tool_loop",
                )

    def test_qwen36_structured_output_only_honors_explicit_task_thinking(self) -> None:
        from app.llm.client import LLMClient

        schema = {"type": "object", "required": ["ok"], "properties": {"ok": {"type": "boolean"}}}
        for mode, source, expected in (
            ("provider_default", "default", False),
            ("enabled", "system_settings", False),
            ("enabled", "env", False),
            ("enabled", "legacy_env", False),
            ("enabled", "system_settings_task", True),
            ("disabled", "system_settings_task", False),
            ("provider_default", "system_settings_task", None),
        ):
            with self.subTest(mode=mode, source=source):
                client = LLMClient.__new__(LLMClient)
                client.settings = _settings()
                client._http = _AuthoringStructuredFakeHttp()
                with patch("app.llm.client.get_effective_qwen36_thinking_mode", return_value=(mode, source)):
                    parsed, _, _ = client._remote_response(
                        task_name="general_capability_authoring_v1", context={}, output_model=_SentinelModel,
                        response_json_schema=schema, system_prompt="system", task_prompt="task",
                        template_prompt="", allowed_tools=[], model_override="qwen3.6-35b-a3b",
                    )
                self.assertEqual(parsed, {"ok": True})
                payload = client._http.payload
                if expected is None:
                    self.assertNotIn("enable_thinking", payload)
                    self.assertNotIn("chat_template_kwargs", payload)
                else:
                    self.assertIs(payload["enable_thinking"], expected)
                    self.assertIs(payload["chat_template_kwargs"]["enable_thinking"], expected)

    def test_chat_tools_exact_omits_empty_tools_and_preserves_tool_request_bytes(self) -> None:
        from app.llm.client import LLMClient

        tool = {
            "type": "function",
            "function": {"name": "lookup", "parameters": {"type": "object", "properties": {}}},
        }
        # Frozen HTTP body from origin/main before the empty-tools fix.
        expected_with_tools = (
            '{"model":"qwen3.6-35b-a3b","messages":[{"role":"user","content":"答复"}],'
            '"temperature":0.0,"top_p":1.0,"max_tokens":321,'
            '"tools":[{"type":"function","function":{"name":"lookup",'
            '"parameters":{"type":"object","properties":{}}}}],"tool_choice":"auto",'
            '"seed":0,"chat_template_kwargs":{"enable_thinking":false},"enable_thinking":false}'
        ).encode("utf-8")
        for tools in ([], [tool]):
            with self.subTest(has_tools=bool(tools)):
                requests = []

                def respond(request):
                    requests.append(request)
                    return httpx.Response(200, json=_FakeResponse().json())

                client = LLMClient.__new__(LLMClient)
                client.settings = _settings()
                resolved = SimpleNamespace(
                    model_name="qwen3.6-35b-a3b", api_base="https://example.test/v1", api_key="test",
                )
                with httpx.Client(transport=httpx.MockTransport(respond)) as client._http, patch(
                    "app.llm.client.assert_exact_resolved_provider", return_value=resolved,
                ), patch(
                    "app.llm.client.get_effective_qwen36_thinking_mode", return_value=("disabled", "offline"),
                ), patch.object(client, "_record_attempt_audit"):
                    client.chat_tools_exact(
                        task_name="default_agent_turn_v1", resolved=resolved,
                        messages=[{"role": "user", "content": "答复"}], tools=tools,
                    )
                self.assertEqual(len(requests), 1)
                if tools:
                    self.assertEqual(requests[0].content, expected_with_tools)
                else:
                    payload = json.loads(requests[0].content)
                    self.assertNotIn("tools", payload)
                    self.assertNotIn("tool_choice", payload)

    def test_qwen38_structured_request_keeps_task_thinking_and_schema(self) -> None:
        from app.llm.client import LLMClient

        client = LLMClient.__new__(LLMClient)
        client.settings = _settings()
        client._http = _StructuredFakeHttp()
        schema = {"type": "object", "required": ["ok"], "properties": {"ok": {"type": "boolean"}}}
        with patch("app.llm.client.get_effective_qwen36_thinking_mode",
                   return_value=("enabled", "system_settings_task")) as mode:
            parsed, _, _ = client._remote_response(
                task_name="extract_patient_facts", context={}, output_model=_SentinelModel,
                response_json_schema=schema, system_prompt="system", task_prompt="task",
                template_prompt="", allowed_tools=[], model_override="qwen3.8-27b",
            )
        mode.assert_called_once_with(settings=client.settings, task_name="extract_patient_facts")
        self.assertEqual(parsed, {"ok": True})
        self.assertIs(client._http.payload["enable_thinking"], True)
        self.assertNotIn("chat_template_kwargs", client._http.payload)
        self.assertEqual(client._http.payload["tools"][0]["function"]["parameters"], schema)

    def test_qwen38_authoring_tool_round_honors_task_thinking(self) -> None:
        from app.llm.client import LLMClient

        client = LLMClient.__new__(LLMClient)
        client.settings = _settings()
        client._http = _StructuredFakeHttp()
        resolved = SimpleNamespace(model_name="qwen3.8-27b", api_base="https://example.test/v1", api_key="test")
        with patch("app.llm.client.assert_exact_resolved_provider", return_value=resolved), patch(
            "app.llm.client.get_effective_qwen36_thinking_mode", return_value=("enabled", "system_settings_task"),
        ) as mode, patch.object(client, "_record_attempt_audit") as audit:
            result = client.chat_tools_exact(
                task_name="general_capability_authoring_v1", resolved=resolved,
                messages=[{"role": "user", "content": "submit"}], tools=[],
            )
        mode.assert_called_once_with(settings=client.settings, task_name="general_capability_authoring_v1")
        self.assertIs(client._http.payload["enable_thinking"], True)
        self.assertEqual(result["tool_calls"][0]["name"], "submit_structured_result")
        self.assertEqual(audit.call_args.kwargs["generation_controls"]["qwen36_thinking_source"], "system_settings_task")

    def test_remote_payload_uses_deterministic_controls(self) -> None:
        from app.llm.client import LLMClient, _generation_controls

        fake_http = _FakeHttp()
        client = LLMClient.__new__(LLMClient)
        client.settings = _settings()
        client._http = fake_http

        parsed, _, _ = client._remote_response(
            task_name="extract_patient_facts",
            context={"facts_contract_id": "chart_qc_inpatient_v2"},
            system_prompt="system",
            task_prompt="task",
            template_prompt="template",
            allowed_tools=[],
            source_context={"source_kind": "review_run", "run_id": "run-1"},
            generation_controls=_generation_controls(client.settings, deterministic=True),
        )

        self.assertEqual(parsed, {"ok": True})
        self.assertIsNotNone(fake_http.payload)
        assert fake_http.payload is not None
        self.assertEqual(fake_http.payload["temperature"], 0.0)
        self.assertEqual(fake_http.payload["top_p"], 1.0)
        self.assertEqual(fake_http.payload["seed"], 0)



    def test_document_answer_uses_generic_structured_output_function(self) -> None:
        from app.llm.client import LLMClient, _generation_controls

        fake_http = _StructuredFakeHttp()
        client = LLMClient.__new__(LLMClient)
        client.settings = _settings()
        client._http = fake_http
        response_schema = {
            "type": "object",
            "required": ["ok"],
            "properties": {"ok": {"type": "boolean"}},
        }

        with patch(
            "app.llm.client.get_effective_qwen36_thinking_mode",
            return_value=("enabled", "system_settings"),
        ):
            parsed, tool_calls, _ = client._remote_response(
                task_name="document_rag_answerability",
                context={},
                output_model=_SentinelModel,
                response_json_schema=response_schema,
                system_prompt="system",
                task_prompt="task",
                template_prompt="template",
                allowed_tools=[],
                model_override="qwen3.6-27b",
                generation_controls=_generation_controls(
                    client.settings,
                    deterministic=True,
                ),
            )

        self.assertEqual(parsed, {"ok": True})
        self.assertEqual(
            tool_calls,
            [{"name": "submit_structured_result", "source": "remote"}],
        )
        assert fake_http.payload is not None
        self.assertEqual(fake_http.payload["max_tokens"], 321)
        self.assertNotIn("response_format", fake_http.payload)
        self.assertEqual(
            fake_http.payload["tool_choice"]["function"]["name"],
            "submit_structured_result",
        )
        self.assertEqual(
            fake_http.payload["tools"][0]["function"]["parameters"],
            response_schema,
        )
        self.assertFalse(fake_http.payload["enable_thinking"])
        self.assertFalse(
            fake_http.payload["chat_template_kwargs"]["enable_thinking"]
        )

    def test_deepseek_authoring_structured_output_uses_supported_auto_choice(self) -> None:
        from app.llm.client import LLMClient, _generation_controls

        fake_http = _AuthoringStructuredFakeHttp()
        client = LLMClient.__new__(LLMClient)
        client.settings = _settings()
        client._http = fake_http
        response_schema = {
            "type": "object",
            "required": ["ok"],
            "properties": {"ok": {"type": "boolean"}},
        }

        parsed, tool_calls, _ = client._remote_response(
            task_name="general_capability_authoring_v1",
            context={},
            output_model=_SentinelModel,
            response_json_schema=response_schema,
            system_prompt="system",
            task_prompt="task",
            template_prompt="template",
            allowed_tools=[],
            model_override="deepseek-v4-flash",
            generation_controls=_generation_controls(
                client.settings,
                deterministic=True,
            ),
        )

        self.assertEqual(parsed, {"ok": True})
        self.assertEqual(
            tool_calls,
            [{"name": "submit_general_authoring_draft_v1", "source": "remote"}],
        )
        assert fake_http.payload is not None
        self.assertEqual(fake_http.payload["tool_choice"], "auto")
        self.assertEqual(
            fake_http.payload["tools"][0]["function"]["parameters"],
            response_schema,
        )

    def test_workspace_diagnosis_audits_original_before_resolving_separate_submissions(self) -> None:
        from app.llm.client import LLMClient
        from app.schemas.authoring_assist import WorkspaceDiagnosisOutput

        client = LLMClient.__new__(LLMClient)
        client.settings = _settings()
        client._http = _FakeHttp()
        name = "submit_trial_diagnosis_v1"
        good_suggestions = [
            {"mark_id": "M1", "sentence_id": "S1", "replacement": "新句一。"},
            {"mark_id": "M2", "sentence_id": "S2", "replacement": "新句二。"},
        ]
        arguments = [json.dumps({"suggestions": [good_suggestions[0]]}), "invalid-json",
                     json.dumps({"suggestions": [0, good_suggestions[1]]})]
        choices = [{"finish_reason": "tool_calls", "message": {"content": None, "tool_calls": [
            {"function": {"name": name, "arguments": arg}} for arg in arguments
        ]}}]
        response = httpx.Response(200, json={"choices": choices}, request=httpx.Request("POST", "https://example.test"))
        route = SimpleNamespace(model_name="qwen3.6-35b-a3b", api_base="https://example.test/v1", api_key="fake",
            model_id="m", model_alias="m", provider_id="p", config_version=1)
        with patch('app.llm.client.assert_exact_resolved_provider', return_value=route), \
                patch('app.llm.client.guarded_post', return_value=response), \
                patch.object(client, '_record_attempt_audit') as audit:
            result, _ = client.call_structured_exact(task_name="general_capability_authoring_v1", resolved=route,
                output_model=WorkspaceDiagnosisOutput, context={}, max_attempts=1)
        self.assertEqual(result['suggestions'], [good_suggestions[0], 0, good_suggestions[1]])
        self.assertEqual(audit.call_count, 1)
        self.assertEqual(audit.call_args.kwargs['workspace_response'], {'choices': choices})

    def test_remote_payload_can_use_per_call_overrides_without_deterministic_mode(self) -> None:
        from app.llm.client import LLMClient, _generation_controls

        fake_http = _FakeHttp()
        client = LLMClient.__new__(LLMClient)
        client.settings = _settings()
        client._http = fake_http

        client._remote_response(
            task_name="extract_patient_facts",
            context={},
            system_prompt="system",
            task_prompt="task",
            template_prompt="template",
            allowed_tools=[],
            generation_controls=_generation_controls(
                client.settings,
                temperature=0.2,
                top_p=0.95,
                seed=123,
            ),
        )

        self.assertIsNotNone(fake_http.payload)
        assert fake_http.payload is not None
        self.assertEqual(fake_http.payload["temperature"], 0.2)
        self.assertEqual(fake_http.payload["top_p"], 0.95)
        self.assertEqual(fake_http.payload["seed"], 123)

    def test_generation_controls_fall_back_to_settings(self) -> None:
        from app.llm.client import _generation_controls

        controls = _generation_controls(_settings())

        self.assertFalse(controls["deterministic"])
        self.assertEqual(controls["temperature"], 0.7)
        self.assertEqual(controls["top_p"], 0.8)
        self.assertIsNone(controls["seed"])

    def test_deterministic_controls_ignore_relaxing_overrides(self) -> None:
        from app.llm.client import _generation_controls

        controls = _generation_controls(_settings(), deterministic=True, temperature=0.4, top_p=0.7, seed=99)

        self.assertTrue(controls["deterministic"])
        self.assertEqual(controls["temperature"], 0.0)
        self.assertEqual(controls["top_p"], 1.0)
        self.assertEqual(controls["seed"], 0)

    def test_chart_qc_v2_context_enables_deterministic_integration(self) -> None:
        from app.llm.integration import _deterministic_for_context

        self.assertTrue(_deterministic_for_context({"facts_contract_id": "chart_qc_inpatient_v2"}))
        self.assertTrue(_deterministic_for_context({"facts_contract": {"contract_id": "chart_qc_inpatient_v2"}}))
        self.assertTrue(_deterministic_for_context({"method_bundle": {"facts_contract_id": "chart_qc_inpatient_v2"}}))
        self.assertTrue(_deterministic_for_context({"runtime_context": {"facts_contract_id": "chart_qc_inpatient_v2"}}))
        self.assertTrue(
            _deterministic_for_context(
                {
                    "runtime_context": {
                        "authoring_bundle": {
                            "facts_contract": {"contract_id": "chart_qc_inpatient_v2"},
                        }
                    }
                }
            )
        )
        self.assertFalse(_deterministic_for_context({"facts_contract_id": "chart_qc_inpatient_v1"}))

    def test_attempt_audit_persists_generation_controls(self) -> None:
        from app.llm.client import LLMClient
        from app.services.llm_registry_service import ResolvedProvider

        class _ConnCtx:
            def __enter__(self):
                return SimpleNamespace(commit=lambda: None)

            def __exit__(self, exc_type, exc, tb):
                return False

        client = LLMClient.__new__(LLMClient)
        client.settings = SimpleNamespace(model_registry_enabled="true")
        resolved = ResolvedProvider(
            provider_id="provider-1",
            provider_name="Provider",
            api_base="https://example.test/v1",
            api_key="sk-test",
            api_base_fingerprint="fp",
            model_id="model-1",
            model_alias="alias-1",
            model_name="model-name",
            capability="chat",
            task_name="extract_patient_facts",
            config_version=3,
        )

        with (
            patch("app.llm.client.get_conn", return_value=_ConnCtx()),
            patch("app.llm.client.record_llm_call_with_policy") as record_call,
        ):
            client._record_attempt_audit(
                source={"source_kind": "review_run", "run_id": "run-1"},
                resolved=resolved,
                task_name="extract_patient_facts",
                logical_call_id="logical-1",
                retry_index=0,
                request_hash="hash-1",
                status_code=200,
                elapsed_ms=12,
                usage={"prompt_tokens": 1, "completion_tokens": 2},
                error=None,
                api_base="https://example.test/v1",
                model_name="model-name",
                generation_controls={"temperature": 0.0, "top_p": 1.0, "seed": 0, "deterministic": True},
            )

        kwargs = record_call.call_args.kwargs
        self.assertEqual(kwargs["generation_params"]["seed"], 0)
        self.assertTrue(kwargs["generation_params"]["deterministic"])
        self.assertEqual(kwargs["llm_seed_support"], "unknown")


if __name__ == "__main__":
    unittest.main()


class MismatchedCloserRepairTests(unittest.TestCase):
    def test_wrong_kind_closer_is_swapped_strings_and_truncation_untouched(self):
        from app.llm.client import _loads_jsonish_object, _fix_mismatched_closers
        # Real qwen3.8-27b outline typo: a list-closer where the object should close.
        self.assertEqual(_loads_jsonish_object('{"when": {"all": [["a","eq",1],["b","gte",70]]], "x": "a]b}c"}'),
                         {'when': {'all': [['a', 'eq', 1], ['b', 'gte', 70]]}, 'x': 'a]b}c'})
        self.assertIsNone(_fix_mismatched_closers('{"s": "q\\"]x"}'))   # brackets inside strings are text
        self.assertIsNone(_fix_mismatched_closers('{"a": [1, 2'))        # truncated output is not completed
        self.assertIsNone(_fix_mismatched_closers('{"a": [1, 2]}'))      # nothing to fix
