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
