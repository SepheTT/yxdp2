"""Offline regressions for result-driven tools and internal error isolation."""
import copy
import json
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.services import deep_agent_tool_runtime_service as svc
from app.services.tool_runtime.registry import ToolBuilder, ToolDispatchResult
from app.services.tool_runtime.run_tool_context import RunToolContext
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext
from tests.unit.test_deep_agent_runtime import _FakeToolRuntimeSession, _NoCancelHostConn, _tool_call


def meta(kind="text"):
    return {"skill_id": "qa", "execution_protocol": "tool_runtime_v1",
            "output_schema_json": json.dumps({"result_contract": {"kind": kind}}),
            "tool_runtime_tools_json": {"schema_version": "tool_runtime_tools_v1",
                                        "enabled_tools": ["search_skill_kb"]}}


class TextSkillDeliveryTests(unittest.TestCase):
    def run_agent(self, version, backend, responses, *, session=None, search_builder=None, max_steps=5):
        seen = []
        def call(messages, tools, **kwargs):
            seen.append((copy.deepcopy(messages), copy.deepcopy(tools)))
            response = responses[len(seen) - 1]
            return response(seen[-1]) if callable(response) else response
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            cfg = SimpleNamespace(sandbox_image="test", sandbox_timeout_seconds=120,
                                  storage_root=Path(tmp), sandbox_staged_dir=Path(tmp),
                                  tool_runtime_evidence_tokens_enabled=True)
            stack.enter_context(patch.object(svc, "get_settings", return_value=cfg))
            stack.enter_context(patch.object(svc, "stage_input_files", return_value=Path(tmp)))
            stack.enter_context(patch.object(svc, "cleanup_staged_dir"))
            create = stack.enter_context(patch("app.services.sandbox_backend_adapter.create_sandbox_session",
                                              return_value=session or _FakeToolRuntimeSession()))
            stack.enter_context(patch("app.services.sandbox_backend_adapter.resolve_effective_backend",
                                      return_value=backend))
            stack.enter_context(patch("app.services.sandbox_build_service.get_active_packages_for_prompt",
                                      return_value={"python": [], "npm": []}))
            stack.enter_context(patch("app.services.general_task_service._call_llm_with_tools", side_effect=call))
            empty_search = ToolBuilder(
                schema={"type": "function", "function": {"name": "search_skill_kb"}},
                build_executor=lambda *_: lambda args: ToolDispatchResult(
                    {"ok": True, "results": [], "total": 0}))
            stack.enter_context(patch.object(svc, "build_search_skill_kb_runtime_tool",
                                      **({"side_effect": search_builder} if search_builder else
                                         {"return_value": empty_search})))
            result = svc.run_tool_runtime_agent(
                run_id="text-delivery", system_prompt="根据资料回答", user_input="question",
                bound_files=[], agent_policy={"max_steps": max_steps}, version_meta=version,
                run_tool_context=RunToolContext.from_run(run_id="text-delivery", user_id="u"),
                host_conn=_NoCancelHostConn())
            return result, seen, create.call_count

    def test_text_delivery_has_only_host_tools_with_or_without_backend(self):
        for backend in ("none", "docker"):
            with self.subTest(backend=backend):
                result, seen, starts = self.run_agent(meta(), backend, [
                    {"tool_calls": [_tool_call("search_skill_kb", {"query": "question"})]},
                    {"content": "资料未提及，需人工核实", "tool_calls": []}])
                names = {s["function"]["name"] for s in seen[0][1]}
                self.assertEqual(names, {"search_skill_kb", "read_skill_kb_section"})
                prompt = seen[0][0][0]["content"]
                self.assertIn("最终回复", prompt)
                self.assertNotIn("/output", prompt)
                self.assertNotIn("write_file", prompt)
                self.assertNotIn("沙箱环境", prompt)
                self.assertIn('缺少原文写“未找到支持该结论的原文，需人工核实”', prompt)
                self.assertNotIn("资料未提及", prompt)
                self.assertEqual(starts, 0)
                self.assertEqual(result["output"], "资料未提及，需人工核实")

    def test_file_delivery_retains_tools_and_artifact(self):
        result, seen, starts = self.run_agent(meta("file"), "docker", [
            {"tool_calls": [_tool_call("write_file", {"path": "/output/answer.txt", "content": "result"})]},
            {"content": "文件已生成", "tool_calls": []}])
        self.assertIn("write_file", {s["function"]["name"] for s in seen[0][1]})
        self.assertIn("必须写到 /output/", seen[0][0][0]["content"])
        self.assertEqual(starts, 1)
        self.assertEqual([a["path"] for a in result["artifacts"]], ["answer.txt"])

    def test_unavailable_backend_removes_file_tools_and_keeps_diagnostics_out_of_body(self):
        result, seen, starts = self.run_agent(meta("file"), "none", [
            {"content": "资料未提及，需人工核实", "tool_calls": []}])
        self.assertEqual({s["function"]["name"] for s in seen[0][1]}, {"search_skill_kb", "read_skill_kb_section"})
        self.assertEqual(starts, 0)
        self.assertIn("tool_runtime_file_operations_unavailable", result["warnings"])
        self.assertNotIn("沙箱", result["output"])
        self.assertNotIn("落盘", result["output"])

    def test_backend_lost_after_advertising_does_not_send_internal_error_to_model(self):
        session = _FakeToolRuntimeSession()
        session.write_text_file = lambda *_a, **_kw: (False, "No sandbox backend available (neither nsjail nor Docker)")
        def finish(observation):
            messages, _ = observation
            payload = json.loads([m for m in messages if m["role"] == "tool"][-1]["content"])
            self.assertFalse(payload["ok"])
            self.assertNotIn("sandbox", payload["error"])
            self.assertNotIn("nsjail", payload["error"])
            self.assertNotIn("Docker", payload["error"])
            self.assertIn("不要", messages[0]["content"])
            return {"content": "资料未提及，需人工核实", "tool_calls": []}
        result, _, _ = self.run_agent(meta("file"), "docker", [
            {"tool_calls": [_tool_call("write_file", {"path": "/output/answer.txt", "content": "result"})]},
            finish], session=session)
        self.assertIn("nsjail", json.dumps(result["trace"]))
        self.assertNotIn("沙箱", result["output"])

    def test_empty_tool_list_never_falls_back_to_file_tools(self):
        self.assertEqual(svc._tool_names_from_schemas([]), [])
        prompt = svc._build_tool_runtime_prompt(base_prompt="system", bound_files=[], runtime_files=None,
            version_meta=meta(), agent_policy={}, tool_schemas=[])
        self.assertNotIn("write_file", prompt)

    def test_shared_general_prompt_constrains_source_based_judgments(self):
        from app.services.general_task_service import _build_system_prompt
        prompt = _build_system_prompt({"logic_notes": "资料问答"})
        for phrase in ("本次检索到的资料原文", "个人知识", "结论或质疑依据", "未找到支持该结论的原文，需人工核实"):
            self.assertIn(phrase, prompt)
        self.assertNotIn("资料未提及", prompt)

    def test_dispatch_rejects_unadvertised_file_call_without_starting_backend(self):
        def finish(observation):
            messages, _ = observation
            payload = json.loads([m for m in messages if m["role"] == "tool"][-1]["content"])
            self.assertFalse(payload["ok"])
            self.assertNotIn("sandbox", payload["error"])
            return {"content": "完整文字结果", "tool_calls": []}
        result, _, starts = self.run_agent(meta(), "none", [
            {"tool_calls": [_tool_call("write_file", {"path": "/output/result.json", "content": "{}"})]},
            finish])
        self.assertEqual(starts, 0)
        self.assertEqual(result["output"], "完整文字结果")

    def test_exact_version_result_declaration_reaches_runtime(self):
        from app.services import general_task_service as tasks
        version = {**meta(), "runtime_mode": "deep_agent", "agent_policy_json": "{}"}
        with patch.object(tasks, "_build_system_prompt", return_value="system"), \
             patch.object(tasks, "_extract_model_config", return_value={}), \
             patch.object(tasks, "_resolve_version_authoring_bundle", return_value=None), \
             patch.object(svc, "run_tool_runtime_agent", return_value={"output": "done"}) as run:
            tasks._execute_deep_agent(run_id="delivery", version=version, input_text="question",
                                      bound_files_snapshot_json=None)
        self.assertEqual(run.call_args.kwargs["version_meta"]["output_schema_json"], version["output_schema_json"])

    def test_text_v3_completion_also_restricts_tools(self):
        version = meta()
        version.pop("output_schema_json")
        version["completion_contract"] = {"status": "valid_v3", "kind": "text"}
        version.pop("tool_runtime_tools_json")
        ctx = SandboxDispatchContext(session=None, warnings=[], trace_steps=[], emit=lambda *_a, **_kw: None,
                                     strategy={}, version_meta=version, agent_policy={})
        tools = svc._build_tool_runtime_tool_set(run_ctx=RunToolContext.from_run(run_id="text", user_id="u"),
                                                dispatch_ctx=ctx)
        self.assertFalse(any(spec.realm.value == "sandbox" for spec in tools.spec_table.values()))
