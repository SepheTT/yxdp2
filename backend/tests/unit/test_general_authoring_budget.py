from __future__ import annotations

import os
import unittest
from unittest.mock import MagicMock, patch

from app.services.general_authoring_agent_service import (
    AuthoringToolLoop, AuthoringTurnError, skill_max_tool_calls,
)


class TestAuthoringBudget(unittest.TestCase):
    def test_skill_budget_covers_all_files_and_one_repair(self):
        self.assertEqual(skill_max_tool_calls(), 5 + 32 + 4)
        names = (["set"] * 5 + ["put"] * 32
                 + ["validate", "put", "validate", "finalize"])
        model = MagicMock()
        model.chat_tools_exact.side_effect = [
            {"tool_calls": [{"name": name, "arguments": {}}]} for name in names
        ]
        checks = []

        def execute(name, _args):
            if name == "validate":
                checks.append(True)
                return {"ok": True, "valid": len(checks) == 2}
            return {"ok": True}

        result = AuthoringToolLoop(llm_client=model, resolved=MagicMock(), source_context={}).run(
            system_prompt="", user_message="", tool_names=list(set(names)),
            schemas={name: {"properties": {}} for name in names},
            executor=execute, finalize_tool="finalize",
        )
        self.assertEqual(len(result["trace"]), 41)
        self.assertEqual(model.chat_tools_exact.call_count, 41)
        self.assertEqual(len(checks), 2)

    def test_wall_clock_setting_is_loaded_at_loop_creation(self):
        from app.core.config import _get_settings_cached, get_settings

        for value, expected in (("17.5", 17.5), ("nan", 240.0), ("-1", 1.0)):
            with self.subTest(value=value), patch.dict(os.environ, {
                "YXDP2_TEST_MODE": "1", "GENERAL_AUTHORING_TURN_BUDGET_SECONDS": value,
            }):
                _get_settings_cached.cache_clear()
                try:
                    self.assertEqual(get_settings().general_authoring_turn_budget_seconds, expected)
                    loop = AuthoringToolLoop(llm_client=MagicMock(), resolved=MagicMock(), source_context={})
                    self.assertEqual(loop._budget_seconds, expected)
                finally:
                    _get_settings_cached.cache_clear()

    def test_late_finalize_is_rejected_and_remaining_time_is_forwarded(self):
        now = [0.0]
        model = MagicMock()

        def respond(**kwargs):
            self.assertEqual(kwargs["budget_seconds"], 10.0)
            now[0] = 11.0
            return {"tool_calls": [{"name": "finalize", "arguments": {}}]}

        model.chat_tools_exact.side_effect = respond
        executor = MagicMock()
        loop = AuthoringToolLoop(llm_client=model, resolved=MagicMock(), source_context={},
                                 budget_seconds=10, clock=lambda: now[0])
        with self.assertRaises(AuthoringTurnError) as error:
            loop.run(system_prompt="", user_message="", tool_names=["finalize"],
                     schemas={"finalize": {}}, executor=executor, finalize_tool="finalize")
        self.assertEqual(error.exception.detail, "time budget")
        executor.assert_not_called()

    def test_batch_cannot_exceed_total_tool_limit(self):
        model = MagicMock()
        model.chat_tools_exact.return_value = {
            "tool_calls": [{"name": "set", "arguments": {}}] * 4,
        }
        execute = MagicMock(return_value={"ok": True})
        loop = AuthoringToolLoop(llm_client=model, resolved=MagicMock(), source_context={}, max_tool_calls=3)
        with self.assertRaises(AuthoringTurnError) as error:
            loop.run(system_prompt="", user_message="", tool_names=["set"],
                     schemas={"set": {}}, executor=execute, finalize_tool="finalize")
        self.assertEqual(error.exception.detail, "tool call budget")
        self.assertEqual(execute.call_count, 3)

    def test_transport_retries_share_the_remaining_budget(self):
        import httpx
        from app.llm.client import LLMClient

        now = [0.0]
        client = object.__new__(LLMClient)
        client.settings = MagicMock(llm_max_tokens=8000, llm_timeout_seconds=180,
                                    llm_retry_attempts=2, llm_retry_backoff_seconds=1.0)
        client._record_attempt_audit = MagicMock()
        client._http = MagicMock()
        resolved = MagicMock(model_name="test-model", api_base="https://example.invalid/v1", api_key="test-only")

        def timeout(*_args, **kwargs):
            self.assertLessEqual(kwargs["timeout"].read, 5.0)
            now[0] = 5.0
            raise httpx.ReadTimeout("timed out")

        client._http.post.side_effect = timeout
        with patch("app.llm.client.time.monotonic", side_effect=lambda: now[0]), \
             patch("app.llm.client.assert_exact_resolved_provider", return_value=resolved), \
             patch("app.llm.client.get_effective_qwen36_thinking_mode", return_value=("disabled", "test")), \
             patch("app.llm.client.apply_llm_request_options"):
            with self.assertRaises(httpx.TimeoutException):
                client.chat_tools_exact(task_name="general_capability_authoring_v1", resolved=resolved,
                                        messages=[], tools=[], budget_seconds=5.0)
        self.assertEqual(client._http.post.call_count, 1)

    def test_preflight_correction_is_once_and_never_executes_rejected_input(self):
        from app.services.general_authoring_agent_service import workflow_v2_tool_schemas

        good = {"type": "start_input", "client_ref": "start", "label": "输入", "config": {"fields": []}}
        for bad in ('{"unfinished":', {**good, "config": {"fields": [], "secret-text": True}}):
            with self.subTest(bad=type(bad).__name__):
                model = MagicMock()
                model.chat_tools_exact.side_effect = [
                    {"tool_calls": [{"name": "add_workflow_node", "arguments": bad}]},
                    {"tool_calls": [{"name": "add_workflow_node", "arguments": good}]},
                ]
                execute = MagicMock(return_value={"ok": True})
                loop = AuthoringToolLoop(llm_client=model, resolved=MagicMock(), source_context={})
                result = loop.run(system_prompt="", user_message="", tool_names=["add_workflow_node"],
                    schemas=workflow_v2_tool_schemas(), executor=execute,
                    finalize_tool="add_workflow_node", strict_tool_failures=True, argument_correction=True)
                self.assertEqual([item["ok"] for item in result["trace"]], [False, True])
                execute.assert_called_once_with("add_workflow_node", good)

        model = MagicMock()
        model.chat_tools_exact.return_value = {"tool_calls": [{"name": "add_workflow_node", "arguments": "{"}]}
        execute = MagicMock()
        with self.assertRaises(AuthoringTurnError) as error:
            AuthoringToolLoop(llm_client=model, resolved=MagicMock(), source_context={}).run(
                system_prompt="", user_message="", tool_names=["add_workflow_node"],
                schemas=workflow_v2_tool_schemas(), executor=execute,
                finalize_tool="finalize", strict_tool_failures=True, argument_correction=True)
        self.assertEqual(model.chat_tools_exact.call_count, 2)
        self.assertIn("JSON", error.exception.tool_failure["message"])
        execute.assert_not_called()


class TestToolFailurePublication(unittest.TestCase):
    def test_iteration_child_can_be_repaired_without_cross_scope_edges(self):
        from app.services.general_authoring_agent_service import WorkflowV2GraphTools

        graph = WorkflowV2GraphTools({})
        graph.execute("add_workflow_node", {"type": "start_input", "client_ref": "s", "label": "输入",
            "config": {"fields": [{"key": "items", "label": "列表", "type": "list<text>"}]}})
        graph.execute("add_workflow_node", {"type": "iteration", "client_ref": "batch", "label": "逐项",
            "config": {"items_ref": {"scope": "node", "node_id": "s", "output_key": "items", "path": []},
                "max_concurrency": 1, "body": {"nodes": [{"type": "template_transform", "client_ref": "child",
                    "label": "文本", "config": {"template": "{{item}}", "inputs": {
                        "item": {"scope": "iteration", "output_key": "item", "path": []}}}}],
                    "edges": [], "output_ref": {"scope": "node", "node_id": "child", "output_key": "text", "path": []}}}})
        replacement = {"template": "结果：{{item}}", "inputs": {
            "item": {"scope": "iteration", "output_key": "item", "path": []}}}
        graph.execute("update_workflow_node", {"node_ref": "child", "config": replacement})
        child = graph.definition["nodes"][1]["config"]["body"]["nodes"][0]
        self.assertEqual(child["config"], replacement)
        with self.assertRaises(ValueError):
            graph.execute("update_workflow_node", {"node_ref": child["id"], "config": {"unknown": True}})
        self.assertEqual(child["config"], replacement)
        with self.assertRaises(ValueError):
            graph.execute("connect_workflow_nodes", {"source_ref": "child", "target_ref": "s"})
        self.assertEqual(graph.definition["edges"], [])
        # Replacing the entire body may legitimately retain its client_ref.
        body_config = {
            "items_ref": {"scope": "node", "node_id": "s", "output_key": "items", "path": []},
            "max_concurrency": 1,
            "body": {"nodes": [{"type": "template_transform", "client_ref": "child", "label": "文本",
                                "config": replacement}], "edges": [],
                     "output_ref": {"scope": "node", "node_id": "child", "output_key": "text", "path": []}},
        }
        graph.execute("update_workflow_node", {"node_ref": "batch", "config": body_config})
        graph.execute("update_workflow_node", {"node_ref": "batch", "config": body_config})
        body = graph.definition["nodes"][1]["config"]["body"]
        self.assertEqual(len(body["nodes"]), 1)
        self.assertEqual(body["output_ref"]["node_id"], body["nodes"][0]["id"])
        from copy import deepcopy

        before, refs = deepcopy(graph.definition), dict(graph._refs)
        invalid = deepcopy(body_config)
        invalid["body"]["nodes"][0]["config"] = {"unknown": True}
        with self.assertRaises(ValueError):
            graph.execute("update_workflow_node", {"node_ref": "batch", "config": invalid})
        self.assertEqual(graph.definition, before)
        self.assertEqual(graph._refs, refs)

    def test_json_error_and_schema_error_are_persisted_without_input(self):
        from tests.unit.test_general_authoring_workflow_v2 import (
            _store, _session, _TurnHarness, _run_turn,
        )
        secret = "patient-original-text-https://private.invalid/secret"
        for arguments, expected in ((secret, "JSON"), ({"config": {}}, "缺少必填参数")):
            with self.subTest(expected=expected):
                store = _store()
                _session(store)
                with patch("app.services.authoring_model_governance.qualification_model_configuration_fingerprint", return_value="isolated-test-model-fingerprint"), _TurnHarness([[{"name": "add_workflow_node", "arguments": arguments}]]) as harness:
                    updated = _run_turn(store, harness)
                blocking = updated["active_turn"]["validation"]["blocking"]
                self.assertIn("add_workflow_node", blocking[0]["message"])
                self.assertIn(expected, blocking[0]["message"])
                self.assertNotIn(secret, str(blocking))
                persisted = store.get_session(user_id="u1", session_id="gas_v2")
                self.assertEqual(persisted["active_turn"]["validation"]["blocking"], blocking)


if __name__ == "__main__":
    unittest.main()
