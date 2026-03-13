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

    def test_update_tool_exposes_runtime_fields(self):
        from app.api.v1.skill_studio import STUDIO_TOOLS

        update_tool = next(
            tool for tool in STUDIO_TOOLS
            if tool["function"]["name"] == "update_skill_prompt"
        )
        props = update_tool["function"]["parameters"]["properties"]
        self.assertIn("runtime_mode", props)
        self.assertIn("agent_policy", props)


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

    @patch("app.core.database.utc_now_iso", return_value="2026-03-01T00:00:00Z")
    @patch("app.core.database.execute")
    @patch("app.services.skill_service.publish_version")
    @patch("app.services.skill_service.create_skill_version")
    @patch("app.services.skill_service.create_skill")
    @patch("app.api.v1.skill_studio.get_conn")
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


if __name__ == "__main__":
    unittest.main()
