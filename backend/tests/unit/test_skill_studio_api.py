from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestStudioToolSchemas(unittest.TestCase):
    def test_create_tool_exposes_runtime_fields(self):
        from app.api.v1.skill_studio import STUDIO_TOOLS

        create_tool = next(
            tool for tool in STUDIO_TOOLS
            if tool["function"]["name"] == "create_skill_from_chat"
        )
        props = create_tool["function"]["parameters"]["properties"]
        self.assertIn("runtime_mode", props)
        self.assertIn("agent_policy", props)
        self.assertIn("workflow", props["runtime_mode"]["enum"])

    @unittest.skip("Legacy direct Skill creation/edit/eval tool contract retired by 415e98905; current authoring uses transient drafts and separate preview/test tools")
    def test_update_tool_exposes_runtime_fields(self):
        from app.api.v1.skill_studio import STUDIO_TOOLS

        update_tool = next(
            tool for tool in STUDIO_TOOLS
            if tool["function"]["name"] == "update_skill_prompt"
        )
        props = update_tool["function"]["parameters"]["properties"]
        self.assertIn("runtime_mode", props)
        self.assertIn("agent_policy", props)
        self.assertIn("workflow", props["runtime_mode"]["enum"])

    @unittest.skip("Legacy direct Skill creation/edit/eval tool contract retired by 415e98905; current authoring uses transient drafts and separate preview/test tools")
    def test_eval_tool_description_mentions_all_runtime_modes(self):
        from app.api.v1.skill_studio import STUDIO_TOOLS

        eval_tool = next(
            tool for tool in STUDIO_TOOLS
            if tool["function"]["name"] == "eval_skill"
        )
        description = eval_tool["function"]["description"]
        self.assertIn("workflow", description)
        self.assertIn("deep_agent", description)


class TestStudioHistoryRebuild(unittest.TestCase):
    def test_build_llm_messages_replays_tool_history(self):
        from app.api.v1.skill_studio import _build_llm_messages
        from app.schemas.skill_studio import (
            StudioMessage,
            StudioTextPart,
            StudioToolInvocation,
            StudioToolInvocationPart,
        )

        messages = [
            StudioMessage(role="user", content="帮我建一个技能"),
            StudioMessage(
                role="assistant",
                parts=[
                    StudioTextPart(type="text", text="先看预览。"),
                    StudioToolInvocationPart(
                        type="tool-invocation",
                        toolInvocation=StudioToolInvocation(
                            toolCallId="call-1",
                            toolName="preview_skill",
                            args={"skill_name": "翻译"},
                            state="result",
                            result={"ok": True, "preview": {"skill_name": "翻译"}},
                        ),
                    ),
                    StudioTextPart(type="text", text="确认后我再创建。"),
                ],
            ),
        ]

        rebuilt = _build_llm_messages(messages)

        self.assertEqual(rebuilt[0], {"role": "user", "content": "帮我建一个技能"})
        self.assertEqual(rebuilt[1], {"role": "assistant", "content": "先看预览。"})
        self.assertEqual(rebuilt[2]["role"], "assistant")
        self.assertEqual(rebuilt[2]["tool_calls"][0]["function"]["name"], "preview_skill")
        self.assertEqual(rebuilt[3]["role"], "tool")
        self.assertEqual(
            rebuilt[3]["content"],
            json.dumps({"ok": True, "preview": {"skill_name": "翻译"}}, ensure_ascii=False),
        )
        self.assertEqual(rebuilt[4], {"role": "assistant", "content": "确认后我再创建。"})


class TestStudioToolExecutors(unittest.TestCase):
    def test_confirm_requirements_rejects_invalid_runtime_and_unknown_file_id(self):
        from app.api.v1.skill_studio import _execute_confirm_requirements

        result = json.loads(
            _execute_confirm_requirements(
                {
                    "skill_name": "质控技能",
                    "core_function": "根据上传文件生成审查建议",
                    "runtime_mode": "invalid-mode",
                    "trigger_examples": ["怎么查", "帮我查一下"],
                    "expected_output_format": "表格",
                    "data_source": "来自上传文件",
                    "sample_input": "查询医务处人员信息",
                    "file_roles": [{"file_id": "f-missing", "role": "reference"}],
                },
                context={"file_ids": ["f-real"]},
            )
        )

        self.assertEqual(result["status"], "incomplete")
        self.assertTrue(any("runtime_mode" in item for item in result["missing"]))
        self.assertTrue(any("未知 file_id" in item for item in result["missing"]))

    def test_confirm_requirements_blocks_xls_data_source(self):
        from app.api.v1.skill_studio import _execute_confirm_requirements

        result = json.loads(
            _execute_confirm_requirements(
                {
                    "skill_name": "表格查询",
                    "core_function": "查询表格中的数据并返回结果",
                    "runtime_mode": "default",
                    "trigger_examples": ["帮我查表", "查询这个数据"],
                    "expected_output_format": "列表",
                    "data_source": "上传的 Excel",
                    "sample_input": "查询本月数据",
                    "file_roles": [{"file_id": "f-xls", "role": "data_source"}],
                },
                context={
                    "file_ids": ["f-xls"],
                    "file_meta": {"f-xls": {"extension": "xls", "original_name": "legacy.xls"}},
                },
            )
        )

        self.assertEqual(result["status"], "incomplete")
        self.assertTrue(any("不能作为 data_source" in item for item in result["missing"]))

    def test_confirm_requirements_accepts_workflow_runtime(self):
        from app.api.v1.skill_studio import _execute_confirm_requirements

        result = json.loads(
            _execute_confirm_requirements(
                {
                    "skill_name": "流程编排",
                    "core_function": "编排多个子技能完成串行处理",
                    "runtime_mode": "workflow",
                    "trigger_examples": ["帮我串一下流程", "把这套审核流程跑起来"],
                    "expected_output_format": "步骤化结果",
                    "data_source": "已存在的子 Skill 输出",
                    "sample_input": "先摘要，再格式化输出",
                },
                context={},
            )
        )

        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["summary"]["runtime_mode"], "workflow")
        self.assertTrue(any("Flow 编辑器" in item for item in result["warnings"]))

    @patch("app.core.database.utc_now_iso", return_value="2026-03-01T00:00:00Z")
    @patch("app.core.database.execute")
    @patch("app.services.skill_service.publish_version")
    @patch("app.services.skill_service.create_skill_version")
    @patch("app.services.skill_service.create_skill")
    @patch("app.api.v1.skill_studio.get_conn")
    @unittest.skip("Legacy direct Skill creation/edit/eval tool contract retired by 415e98905; current authoring uses transient drafts and separate preview/test tools")
    def test_execute_create_skill_workflow_returns_flow_editor_url(
        self,
        mock_get_conn,
        mock_create_skill,
        mock_create_version,
        mock_publish,
        _mock_execute,
        _mock_now,
    ):
        from app.api.v1.skill_studio import _execute_create_skill

        conn = MagicMock()
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        mock_create_skill.return_value = "skill-workflow"
        mock_create_version.return_value = "version-workflow"
        mock_publish.return_value = []

        result = json.loads(
            _execute_create_skill(
                {
                    "skill_name": "流程技能",
                    "prompt_template": "用这个描述创建 workflow",
                    "runtime_mode": "workflow",
                    "clinical_intent": "串行编排两个子技能",
                },
                context={"user_id": "u-1"},
            )
        )

        self.assertTrue(result["ok"])
        self.assertEqual(result["editor_url"], "/skill-studio/flow/skill-workflow")
        create_payload = mock_create_version.call_args.args[2]
        self.assertEqual(create_payload["runtime_mode"], "workflow")
        self.assertEqual(create_payload["workflow_definition"]["format"], "workflow_v1")
        executed_sql = " ".join(str(call.args[1]) for call in _mock_execute.call_args_list)
        self.assertNotIn("INSERT INTO skill_market_listings", executed_sql)
        self.assertNotIn("INSERT INTO skill_installs", executed_sql)

    @patch("app.core.database.utc_now_iso", return_value="2026-03-01T00:00:00Z")
    @patch("app.core.database.execute")
    @patch("app.services.skill_service.publish_version")
    @patch("app.services.skill_service.create_skill_version")
    @patch("app.services.skill_service.create_skill")
    @patch("app.api.v1.skill_studio.get_conn")
    @unittest.skip("Legacy direct Skill creation/edit/eval tool contract retired by 415e98905; current authoring uses transient drafts and separate preview/test tools")
    def test_execute_create_skill_returns_publish_warnings(
        self,
        mock_get_conn,
        mock_create_skill,
        mock_create_version,
        mock_publish,
        _mock_execute,
        _mock_now,
    ):
        from app.api.v1.skill_studio import _execute_create_skill

        conn = MagicMock()
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        mock_create_skill.return_value = "skill-1"
        mock_create_version.return_value = "version-1"
        mock_publish.return_value = ["缺少 KB 绑定"]

        result = json.loads(
            _execute_create_skill(
                {
                    "skill_name": "翻译技能",
                    "prompt_template": "请翻译 {{text}}",
                },
                context={"user_id": "u-1"},
            )
        )

        self.assertTrue(result["ok"])
        self.assertEqual(result["warnings"], ["缺少 KB 绑定"])

    @patch("app.core.database.utc_now_iso", return_value="2026-03-01T00:00:00Z")
    @patch("app.core.database.execute")
    @patch("app.services.data_table_service.import_csv_as_table", return_value=[{"pg_table_name": "sdt_a"}])
    @patch("app.api.v1.skill_studio._resolve_file_for_preview")
    @patch("app.services.skill_service.publish_version")
    @patch("app.services.skill_service.create_skill_version")
    @patch("app.services.skill_service.create_skill")
    @patch("app.api.v1.skill_studio.get_conn")
    @unittest.skip("Legacy direct Skill creation/edit/eval tool contract retired by 415e98905; current authoring uses transient drafts and separate preview/test tools")
    def test_execute_create_skill_imports_data_source_file(
        self,
        mock_get_conn,
        mock_create_skill,
        mock_create_version,
        mock_publish,
        mock_resolve_file,
        mock_import_csv,
        _mock_execute,
        _mock_now,
    ):
        from app.api.v1.skill_studio import _execute_create_skill

        conn = MagicMock()
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        mock_create_skill.return_value = "skill-1"
        mock_create_version.return_value = "version-1"
        mock_publish.return_value = []
        mock_resolve_file.return_value = {
            "stored_path": "/tmp/source.csv",
            "original_name": "source.csv",
        }

        messages = [
            {
                "role": "assistant",
                "tool_calls": [{
                    "id": "call-1",
                    "type": "function",
                    "function": {"name": "confirm_requirements", "arguments": "{}"},
                }],
            },
            {
                "role": "tool",
                "tool_call_id": "call-1",
                "content": json.dumps(
                    {
                        "status": "complete",
                        "confirmed_args": {
                            "file_roles": [{"file_id": "f-data", "role": "data_source"}],
                        },
                    },
                    ensure_ascii=False,
                ),
            },
        ]

        result = json.loads(
            _execute_create_skill(
                {
                    "skill_name": "查询技能",
                    "prompt_template": "回答用户问题",
                },
                context={"user_id": "u-1", "file_ids": ["f-data"], "_llm_messages": messages},
            )
        )

        self.assertTrue(result["ok"])
        mock_import_csv.assert_called_once()

    @patch("app.core.database.utc_now_iso", return_value="2026-03-01T00:00:00Z")
    @patch("app.core.database.execute")
    @patch("app.services.data_table_service.import_csv_as_table", return_value=[])
    @patch("app.api.v1.skill_studio._resolve_file_for_preview")
    @patch("app.services.skill_service.publish_version")
    @patch("app.services.skill_service.create_skill_version")
    @patch("app.services.skill_service.create_skill")
    @patch("app.api.v1.skill_studio.get_conn")
    @unittest.skip("Legacy direct Skill creation/edit/eval tool contract retired by 415e98905; current authoring uses transient drafts and separate preview/test tools")
    def test_execute_create_skill_fails_closed_when_data_source_import_returns_empty(
        self,
        mock_get_conn,
        mock_create_skill,
        mock_create_version,
        mock_publish,
        mock_resolve_file,
        _mock_import_csv,
        _mock_execute,
        _mock_now,
    ):
        from app.api.v1.skill_studio import _execute_create_skill

        conn = MagicMock()
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        mock_create_skill.return_value = "skill-1"
        mock_create_version.return_value = "version-1"
        mock_publish.return_value = []
        mock_resolve_file.return_value = {
            "stored_path": "/tmp/source.csv",
            "original_name": "source.csv",
        }
        messages = [
            {
                "role": "assistant",
                "tool_calls": [{
                    "id": "call-1",
                    "type": "function",
                    "function": {"name": "confirm_requirements", "arguments": "{}"},
                }],
            },
            {
                "role": "tool",
                "tool_call_id": "call-1",
                "content": json.dumps(
                    {
                        "status": "complete",
                        "confirmed_args": {
                            "file_roles": [{"file_id": "f-data", "role": "data_source"}],
                        },
                    },
                    ensure_ascii=False,
                ),
            },
        ]

        result = json.loads(
            _execute_create_skill(
                {
                    "skill_name": "查询技能",
                    "prompt_template": "回答用户问题",
                },
                context={"user_id": "u-1", "file_ids": ["f-data"], "_llm_messages": messages},
            )
        )

        self.assertFalse(result["ok"])
        self.assertIn("未导入任何数据表", result["error"])

    @patch("app.core.database.utc_now_iso", return_value="2026-03-01T00:00:00Z")
    @patch("app.core.database.fetch_one")
    @patch("app.services.skill_service.publish_version")
    @patch("app.services.skill_service.create_skill_version")
    @patch("app.api.v1.skill_studio.get_conn")
    def test_execute_update_skill_returns_warnings_and_preserves_runtime(
        self,
        mock_get_conn,
        mock_create_version,
        mock_publish,
        mock_fetch_one,
        _mock_now,
    ):
        from app.api.v1.skill_studio import _execute_update_skill_prompt

        conn = MagicMock()
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        mock_fetch_one.side_effect = [
            {"execution_profile": "general_flexible"},
            {
                "logic_notes": "old prompt",
                "clinical_intent": "old intent",
                "input_schema_json": json.dumps({"fields": []}, ensure_ascii=False),
                "output_schema_json": json.dumps({"model_config": {"model": "gpt"}}, ensure_ascii=False),
                "rule_templates_json": "[]",
                "risk_mapping_rules_json": "[]",
                "runtime_mode": "deep_agent",
                "agent_policy_json": json.dumps(
                    {
                        "sandbox_image": "sandbox:latest",
                        "allow_code_execution": True,
                        "max_steps": 12,
                    },
                    ensure_ascii=False,
                ),
            },
        ]
        mock_create_version.return_value = "version-2"
        mock_publish.return_value = ["deep_agent preflight 失败"]

        result = json.loads(
            _execute_update_skill_prompt(
                {"prompt_template": "new prompt"},
                context={"created_skill_id": "skill-1"},
            )
        )

        self.assertTrue(result["ok"])
        self.assertEqual(result["warnings"], ["deep_agent preflight 失败"])

        payload = mock_create_version.call_args.args[2]
        self.assertEqual(payload["runtime_mode"], "deep_agent")
        self.assertEqual(payload["agent_policy"]["sandbox_image"], "sandbox:latest")


class TestEvalSkillExecutor(unittest.TestCase):
    """Tests for _execute_eval_skill executor function."""

    def test_eval_no_skill(self):
        from app.api.v1.skill_studio import _execute_eval_skill
        result = json.loads(_execute_eval_skill(
            {"test_input": "hello"}, context={"user_id": "u-1"},
        ))
        self.assertFalse(result["ok"])
        self.assertIn("请先创建技能", result["error"])

    def test_eval_empty_input(self):
        from app.api.v1.skill_studio import _execute_eval_skill
        result = json.loads(_execute_eval_skill(
            {"test_input": ""}, context={"created_skill_id": "sk-1", "user_id": "u-1"},
        ))
        self.assertFalse(result["ok"])
        self.assertIn("不能为空", result["error"])

    @patch("app.services.general_task_service.run_skill_sync")
    @patch("app.services.skill_runtime_policy.resolve_runtime_policy")
    @patch("app.api.v1.skill_studio.get_conn")
    def test_eval_deep_agent(self, mock_get_conn, mock_policy, mock_run):
        from app.api.v1.skill_studio import _execute_eval_skill

        conn = MagicMock()
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        mock_policy.return_value = {
            "can_run": True,
            "version": {"runtime_mode": "deep_agent", "skill_id": "sk-1", "skill_version_id": "v-1"},
        }
        mock_run.return_value = {
            "output": "deep agent ok",
            "warnings": ["artifact generated"],
            "runtime_mode": "deep_agent",
            "run_id": "run-da-1",
        }

        result = json.loads(_execute_eval_skill(
            {"test_input": "test"},
            context={"created_skill_id": "sk-1", "user_id": "u-1"},
        ))
        self.assertTrue(result["ok"])
        self.assertEqual(result["runtime_mode"], "deep_agent")
        self.assertEqual(result["run_id"], "run-da-1")
        self.assertEqual(mock_run.call_args.kwargs["lifecycle_enforcement"], "active_published")

    @patch("app.services.general_task_service.run_skill_sync")
    @patch("app.services.skill_runtime_policy.resolve_runtime_policy")
    @patch("app.api.v1.skill_studio.get_conn")
    def test_eval_success(self, mock_get_conn, mock_policy, mock_run):
        from app.api.v1.skill_studio import _execute_eval_skill

        conn = MagicMock()
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        mock_policy.return_value = {
            "can_run": True,
            "version": {"runtime_mode": "default", "skill_id": "sk-1", "skill_version_id": "v-1"},
        }
        mock_run.return_value = {
            "output": "查询结果：张三",
            "warnings": [],
            "runtime_mode": "default",
            "run_id": "run-1",
        }

        result = json.loads(_execute_eval_skill(
            {"test_input": "查张三"},
            context={"created_skill_id": "sk-1", "user_id": "u-1"},
        ))
        self.assertTrue(result["ok"])
        self.assertEqual(result["output"], "查询结果：张三")
        self.assertEqual(result["run_id"], "run-1")
        self.assertFalse(result["truncated"])

    @patch("app.services.general_task_service.run_skill_sync")
    @patch("app.services.skill_runtime_policy.resolve_runtime_policy")
    @patch("app.api.v1.skill_studio.get_conn")
    def test_eval_truncation(self, mock_get_conn, mock_policy, mock_run):
        from app.api.v1.skill_studio import _execute_eval_skill

        conn = MagicMock()
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        mock_policy.return_value = {
            "can_run": True,
            "version": {"runtime_mode": "default", "skill_id": "sk-1", "skill_version_id": "v-1"},
        }
        long_output = "x" * 5000
        mock_run.return_value = {
            "output": long_output, "warnings": [], "runtime_mode": "default", "run_id": "run-2",
        }

        result = json.loads(_execute_eval_skill(
            {"test_input": "test"},
            context={"created_skill_id": "sk-1", "user_id": "u-1"},
        ))
        self.assertTrue(result["ok"])
        self.assertTrue(result["truncated"])
        self.assertEqual(result["output_chars"], 5000)
        self.assertEqual(len(result["output"]), 4000)

    @patch("app.services.general_task_service.run_skill_sync")
    @patch("app.services.skill_runtime_policy.resolve_runtime_policy")
    @patch("app.api.v1.skill_studio.get_conn")
    def test_eval_rejects_policy_denied_skill(self, mock_get_conn, mock_policy, mock_run):
        from app.api.v1.skill_studio import _execute_eval_skill

        conn = MagicMock()
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        mock_policy.return_value = {"can_run": False, "reason": "install_required"}

        result = json.loads(_execute_eval_skill(
            {"test_input": "test"},
            context={"created_skill_id": "sk-1", "user_id": "u-1"},
        ))

        self.assertFalse(result["ok"])
        self.assertIn("未安装", result["error"])
        mock_run.assert_not_called()

    @patch("app.api.v1.skill_studio.get_settings")
    def test_eval_disabled(self, mock_settings):
        from app.api.v1.skill_studio import _execute_eval_skill

        settings = MagicMock()
        settings.studio_eval_skill_enabled = False
        mock_settings.return_value = settings

        result = json.loads(_execute_eval_skill(
            {"test_input": "test"},
            context={"created_skill_id": "sk-1", "user_id": "u-1"},
        ))
        self.assertFalse(result["ok"])
        self.assertIn("已临时禁用", result["error"])

    @patch("app.services.general_task_service.run_skill_sync", side_effect=RuntimeError("db down"))
    @patch("app.services.skill_runtime_policy.resolve_runtime_policy")
    @patch("app.api.v1.skill_studio.get_conn")
    def test_eval_exception(self, mock_get_conn, mock_policy, mock_run):
        from app.api.v1.skill_studio import _execute_eval_skill

        conn = MagicMock()
        mock_get_conn.return_value.__enter__ = MagicMock(return_value=conn)
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)
        mock_policy.return_value = {
            "can_run": True,
            "version": {"runtime_mode": "default", "skill_id": "sk-1", "skill_version_id": "v-1"},
        }

        result = json.loads(_execute_eval_skill(
            {"test_input": "test"},
            context={"created_skill_id": "sk-1", "user_id": "u-1"},
        ))
        self.assertFalse(result["ok"])
        self.assertIn("db down", result["error"])


class TestRunToolWithTimeout(unittest.IsolatedAsyncioTestCase):
    """Tests for _run_tool_with_timeout helper — terminal-state logging."""

    async def test_success_logs_terminal_state(self):
        from concurrent.futures import ThreadPoolExecutor
        from app.api.v1.skill_studio import _run_tool_with_timeout

        def ok_executor(args, *, context=None):
            return json.dumps({"ok": True, "output": "hello"})

        pool = ThreadPoolExecutor(max_workers=1)
        with self.assertLogs("app.api.v1.skill_studio", level="INFO") as cm:
            result = await _run_tool_with_timeout(
                ok_executor, "eval_skill", "call-ok1", {}, {"created_skill_id": "sk-1"},
                timeout_seconds=5, pool=pool,
            )
        self.assertEqual(json.loads(result)["ok"], True)
        self.assertTrue(any("studio_tool_ok" in line for line in cm.output))
        pool.shutdown(wait=False)

    async def test_fail_logs_terminal_state(self):
        from concurrent.futures import ThreadPoolExecutor
        from app.api.v1.skill_studio import _run_tool_with_timeout

        def fail_executor(args, *, context=None):
            return json.dumps({"ok": False, "error": "no version"})

        pool = ThreadPoolExecutor(max_workers=1)
        with self.assertLogs("app.api.v1.skill_studio", level="WARNING") as cm:
            result = await _run_tool_with_timeout(
                fail_executor, "eval_skill", "call-f1", {}, {},
                timeout_seconds=5, pool=pool,
            )
        self.assertEqual(json.loads(result)["ok"], False)
        self.assertTrue(any("studio_tool_fail" in line for line in cm.output))
        pool.shutdown(wait=False)

    async def test_timeout_returns_error_and_logs(self):
        from concurrent.futures import ThreadPoolExecutor
        from app.api.v1.skill_studio import _run_tool_with_timeout

        def slow_executor(args, *, context=None):
            import time; time.sleep(1)
            return json.dumps({"ok": True})

        pool = ThreadPoolExecutor(max_workers=1)
        with self.assertLogs("app.api.v1.skill_studio", level="WARNING") as cm:
            result = await _run_tool_with_timeout(
                slow_executor, "eval_skill", "call-t1", {}, {"created_skill_id": "sk-test"},
                timeout_seconds=0.2, pool=pool,
            )
        parsed = json.loads(result)
        self.assertIn("error", parsed)
        self.assertIn("超时", parsed["error"])
        self.assertTrue(any("studio_tool_timeout" in line for line in cm.output))
        self.assertTrue(any("call-t1" in line for line in cm.output))
        self.assertTrue(any("sk-test" in line for line in cm.output))
        pool.shutdown(wait=False)

    async def test_exception_returns_error_and_logs(self):
        from concurrent.futures import ThreadPoolExecutor
        from app.api.v1.skill_studio import _run_tool_with_timeout

        def bad_executor(args, *, context=None):
            raise RuntimeError("boom")

        pool = ThreadPoolExecutor(max_workers=1)
        with self.assertLogs("app.api.v1.skill_studio", level="ERROR") as cm:
            result = await _run_tool_with_timeout(
                bad_executor, "eval_skill", "call-e1", {}, {},
                timeout_seconds=5, pool=pool,
            )
        parsed = json.loads(result)
        self.assertIn("error", parsed)
        self.assertIn("RuntimeError", parsed["error"])
        self.assertTrue(any("studio_tool_error" in line for line in cm.output))
        pool.shutdown(wait=False)


class TestBuildCallContext(unittest.TestCase):
    """Tests for _build_call_context — call-scoped isolation."""

    def test_isolates_tool_call_id_without_mutating_base(self):
        from app.api.v1.skill_studio import _build_call_context

        base = {"created_skill_id": "sk-1", "user_id": "u-1"}
        ctx1 = _build_call_context(base, "call-1")
        ctx2 = _build_call_context(base, "call-2")

        self.assertEqual(ctx1["_tool_call_id"], "call-1")
        self.assertEqual(ctx2["_tool_call_id"], "call-2")
        self.assertNotIn("_tool_call_id", base)
        self.assertEqual(ctx1["created_skill_id"], "sk-1")


class TestCallContextIsolationE2E(unittest.IsolatedAsyncioTestCase):
    """End-to-end test: timeout + subsequent call preserves original tcid."""

    async def test_timeout_then_next_call_preserves_original_tcid(self):
        import asyncio
        from concurrent.futures import ThreadPoolExecutor
        from app.api.v1.skill_studio import _build_call_context, _run_tool_with_timeout

        captured_tcids = []

        def capturing_executor(args, *, context=None):
            import time; time.sleep(0.5)
            captured_tcids.append(context.get("_tool_call_id"))
            return json.dumps({"ok": True})

        def fast_executor(args, *, context=None):
            captured_tcids.append(context.get("_tool_call_id"))
            return json.dumps({"ok": True})

        pool = ThreadPoolExecutor(max_workers=2)
        base_context = {"created_skill_id": "sk-1"}

        ctx1 = _build_call_context(base_context, "call-FIRST")
        await _run_tool_with_timeout(
            capturing_executor, "eval_skill", "call-FIRST", {}, ctx1,
            timeout_seconds=0.1, pool=pool,
        )

        ctx2 = _build_call_context(base_context, "call-SECOND")
        await _run_tool_with_timeout(
            fast_executor, "eval_skill", "call-SECOND", {}, ctx2,
            timeout_seconds=5, pool=pool,
        )

        await asyncio.sleep(0.8)
        self.assertIn("call-FIRST", captured_tcids)
        self.assertIn("call-SECOND", captured_tcids)
        pool.shutdown(wait=True)


class TestProposePlanTool(unittest.TestCase):
    def test_propose_plan_tool_is_registered(self):
        from app.api.v1.skill_studio import (
            STUDIO_TOOLS,
            STUDIO_TOOL_EXECUTORS,
            TOOL_TIMEOUTS,
        )

        names = [t["function"]["name"] for t in STUDIO_TOOLS]
        self.assertIn("propose_plan", names)
        self.assertIn("propose_plan", STUDIO_TOOL_EXECUTORS)
        self.assertEqual(TOOL_TIMEOUTS["propose_plan"], 5)

        propose = next(
            t for t in STUDIO_TOOLS if t["function"]["name"] == "propose_plan"
        )
        params = propose["function"]["parameters"]
        required = set(params["required"])
        self.assertEqual(required, {"understood_intent", "proposed_runtime_mode"})

        props = params["properties"]
        self.assertIn("file_role_judgements", props)
        self.assertEqual(
            set(
                props["file_role_judgements"]["items"]["properties"]
                ["proposed_role"]["enum"]
            ),
            {"reference", "data_source", "sample"},
        )
        self.assertIn("questions_for_user", props)

    def test_execute_propose_plan_echoes_plan(self):
        from app.api.v1.skill_studio import _execute_propose_plan

        result = json.loads(
            _execute_propose_plan(
                {
                    "understood_intent": "做一个通讯录查询",
                    "proposed_runtime_mode": "default",
                    "file_role_judgements": [
                        {
                            "file_id": "f-1",
                            "proposed_role": "data_source",
                            "reason": "CSV 含联系人列",
                        }
                    ],
                    "questions_for_user": ["要不要支持模糊匹配？"],
                },
                context={"user_id": "u-1"},
            )
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["plan"]["understood_intent"], "做一个通讯录查询")
        self.assertEqual(result["plan"]["proposed_runtime_mode"], "default")
        self.assertEqual(len(result["plan"]["file_role_judgements"]), 1)
        self.assertEqual(result["plan"]["questions_for_user"], ["要不要支持模糊匹配？"])

    def test_execute_propose_plan_rejects_empty_intent(self):
        from app.api.v1.skill_studio import _execute_propose_plan

        result = json.loads(
            _execute_propose_plan(
                {"understood_intent": "", "proposed_runtime_mode": "default"},
                context={"user_id": "u-1"},
            )
        )
        self.assertFalse(result["ok"])
        self.assertIn("understood_intent", result["error"])

    def test_execute_propose_plan_rejects_invalid_runtime_mode(self):
        from app.api.v1.skill_studio import _execute_propose_plan

        result = json.loads(
            _execute_propose_plan(
                {"understood_intent": "做个 skill", "proposed_runtime_mode": "magic"},
                context={"user_id": "u-1"},
            )
        )
        self.assertFalse(result["ok"])
        self.assertIn("proposed_runtime_mode", result["error"])


class TestProposePlanGate(unittest.TestCase):
    @staticmethod
    def _propose_call(call_id: str = "p-1") -> dict:
        return {
            "role": "assistant",
            "tool_calls": [{
                "id": call_id,
                "type": "function",
                "function": {"name": "propose_plan", "arguments": "{}"},
            }],
        }

    @staticmethod
    def _propose_result(call_id: str = "p-1", ok: bool = True) -> dict:
        return {
            "role": "tool",
            "tool_call_id": call_id,
            "content": json.dumps(
                {"ok": ok, "plan": {}} if ok else {"ok": False, "error": "x"},
                ensure_ascii=False,
            ),
        }

    def test_blocked_without_propose_plan(self):
        from app.api.v1.skill_studio import _has_proposed_and_acked

        messages = [
            {"role": "user", "content": "做个查询 skill"},
        ]
        self.assertFalse(_has_proposed_and_acked(messages))

    def test_blocked_when_propose_failed(self):
        """propose_plan 返回 ok=False 不算成功提议。"""
        from app.api.v1.skill_studio import _has_proposed_and_acked

        messages = [
            {"role": "user", "content": "做个查询"},
            self._propose_call(),
            self._propose_result(ok=False),
            {"role": "user", "content": "再来"},
        ]
        self.assertFalse(_has_proposed_and_acked(messages))

    def test_blocked_when_no_user_ack_after_propose(self):
        from app.api.v1.skill_studio import _has_proposed_and_acked

        messages = [
            {"role": "user", "content": "做个查询 skill"},
            self._propose_call(),
            self._propose_result(),
            # 没有后续 user 消息
        ]
        self.assertFalse(_has_proposed_and_acked(messages))

    def test_allowed_after_propose_and_user_ack(self):
        from app.api.v1.skill_studio import _has_proposed_and_acked

        messages = [
            {"role": "user", "content": "做个查询 skill"},
            self._propose_call(),
            self._propose_result(),
            {"role": "user", "content": "好的，确认"},
        ]
        self.assertTrue(_has_proposed_and_acked(messages))

    def test_corrective_user_reply_counts_as_ack(self):
        """任意用户消息都算 ack（即使是『不对，改成 X』），LLM 会重新 propose。"""
        from app.api.v1.skill_studio import _has_proposed_and_acked

        messages = [
            {"role": "user", "content": "做个查询 skill"},
            self._propose_call(),
            self._propose_result(),
            {"role": "user", "content": "不对，把 a.csv 改成 sample"},
        ]
        self.assertTrue(_has_proposed_and_acked(messages))

    def test_uses_latest_propose_when_multiple(self):
        """多次 propose_plan 时，看最新一次结果之后是否有 user 消息。"""
        from app.api.v1.skill_studio import _has_proposed_and_acked

        messages = [
            {"role": "user", "content": "做个 skill"},
            self._propose_call("p-1"),
            self._propose_result("p-1"),
            {"role": "user", "content": "改改"},
            self._propose_call("p-2"),
            self._propose_result("p-2"),
            # 第二次 propose 后没有 user 消息
        ]
        self.assertFalse(_has_proposed_and_acked(messages))

    def test_system_prompt_mentions_propose_plan_gate(self):
        """system prompt 包含硬门禁 0 段落和"快速创建模式（在硬门禁 0 内仍适用）"。

        "快速创建模式" 段落允许 LLM 在用户输入完整时合并步骤，但仍强制 propose_plan +
        user ack + confirm_requirements 三步不能省。
        """
        from app.api.v1.skill_studio import _STUDIO_SYSTEM_PROMPT

        self.assertIn("硬门禁 0", _STUDIO_SYSTEM_PROMPT)
        self.assertIn("propose_plan", _STUDIO_SYSTEM_PROMPT)
        # 新版"快速创建模式"段落明确依赖硬门禁 0
        self.assertIn("快速创建模式（在硬门禁 0 内仍适用）", _STUDIO_SYSTEM_PROMPT)


class TestFreshConfirmedRequirementsGate(unittest.TestCase):
    """Major #1: confirm_requirements must be newer than the latest propose_plan.

    Without this, the LLM could: propose1 → ack → confirm1 → propose2 →
    (skip user ack) → create_skill_from_chat, reusing the stale confirm1
    even though propose2 represents a revision.
    """

    @staticmethod
    def _propose_pair(call_id: str) -> list[dict]:
        return [
            {
                "role": "assistant",
                "tool_calls": [{
                    "id": call_id,
                    "type": "function",
                    "function": {"name": "propose_plan", "arguments": "{}"},
                }],
            },
            {
                "role": "tool",
                "tool_call_id": call_id,
                "content": json.dumps({"ok": True, "plan": {}}, ensure_ascii=False),
            },
        ]

    @staticmethod
    def _confirm_pair(call_id: str, complete: bool = True) -> list[dict]:
        return [
            {
                "role": "assistant",
                "tool_calls": [{
                    "id": call_id,
                    "type": "function",
                    "function": {"name": "confirm_requirements", "arguments": "{}"},
                }],
            },
            {
                "role": "tool",
                "tool_call_id": call_id,
                "content": json.dumps(
                    {"status": "complete" if complete else "incomplete",
                     "confirmed_args": {"file_roles": []}},
                    ensure_ascii=False,
                ),
            },
        ]

    def test_fresh_when_only_one_propose_and_one_confirm(self):
        from app.api.v1.skill_studio import _has_fresh_confirmed_requirements

        messages = [
            {"role": "user", "content": "做个 skill"},
            *self._propose_pair("p-1"),
            {"role": "user", "content": "确认"},
            *self._confirm_pair("c-1"),
        ]
        self.assertTrue(_has_fresh_confirmed_requirements(messages))

    def test_stale_when_new_propose_after_confirm(self):
        """propose1 → ack → confirm1 → propose2 → 旧 confirm1 失效。"""
        from app.api.v1.skill_studio import _has_fresh_confirmed_requirements

        messages = [
            {"role": "user", "content": "做个 skill"},
            *self._propose_pair("p-1"),
            {"role": "user", "content": "确认"},
            *self._confirm_pair("c-1"),
            *self._propose_pair("p-2"),
        ]
        self.assertFalse(_has_fresh_confirmed_requirements(messages))

    def test_fresh_when_new_confirm_after_new_propose(self):
        """propose1 → confirm1 → propose2 → confirm2 → confirm2 有效。"""
        from app.api.v1.skill_studio import _has_fresh_confirmed_requirements

        messages = [
            {"role": "user", "content": "做个 skill"},
            *self._propose_pair("p-1"),
            {"role": "user", "content": "确认"},
            *self._confirm_pair("c-1"),
            *self._propose_pair("p-2"),
            {"role": "user", "content": "好"},
            *self._confirm_pair("c-2"),
        ]
        self.assertTrue(_has_fresh_confirmed_requirements(messages))

    def test_no_confirm_means_not_fresh(self):
        from app.api.v1.skill_studio import _has_fresh_confirmed_requirements

        messages = [
            {"role": "user", "content": "做个 skill"},
            *self._propose_pair("p-1"),
        ]
        self.assertFalse(_has_fresh_confirmed_requirements(messages))

    def test_incomplete_confirm_does_not_count(self):
        from app.api.v1.skill_studio import _has_fresh_confirmed_requirements

        messages = [
            {"role": "user", "content": "做个 skill"},
            *self._propose_pair("p-1"),
            {"role": "user", "content": "确认"},
            *self._confirm_pair("c-1", complete=False),
        ]
        self.assertFalse(_has_fresh_confirmed_requirements(messages))


if __name__ == "__main__":
    unittest.main()
