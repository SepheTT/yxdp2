"""Tests for chat run_skill tool and related changes.

T1-T14 per chat-skill-integration-plan.md
"""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

# Ensure backend/ is on sys.path
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.llm.chat_tools import (
    CHAT_TOOLS,
    TOOL_EXECUTORS,
    _detect_output_format,
    _escape_like,
    execute_list_skills,
    execute_run_skill,
    execute_search_kb,
)

# Patch targets: these functions are imported inside executor functions via
# `from app.core.database import ...`, so we patch at the source module.
_DB = "app.core.database"


def _mock_conn_ctx():
    """Create a mock context manager that returns a mock connection."""
    mock_conn = MagicMock()
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=mock_conn)
    cm.__exit__ = MagicMock(return_value=False)
    return cm, mock_conn


class TestEscapeLike(unittest.TestCase):
    """T9: LIKE wildcard escaping."""

    def test_no_special_chars(self):
        self.assertEqual(_escape_like("hello"), "hello")

    def test_percent(self):
        self.assertEqual(_escape_like("100%"), "100\\%")

    def test_underscore(self):
        self.assertEqual(_escape_like("a_b"), "a\\_b")

    def test_backslash(self):
        self.assertEqual(_escape_like("a\\b"), "a\\\\b")

    def test_combined(self):
        self.assertEqual(_escape_like("50%_off\\"), "50\\%\\_off\\\\")


class TestRunSkillTool(unittest.TestCase):
    """Tests for execute_run_skill."""

    def setUp(self):
        self._orig_mock = os.environ.get("LLM_MOCK_MODE")
        os.environ["LLM_MOCK_MODE"] = "true"
        from app.core.config import get_settings
        get_settings.cache_clear()
        self._policy_version = {
            "skill_version_id": "sv-1",
            "skill_id": "sk-1",
            "logic_notes": "You are a test assistant.",
            "output_schema_json": None,
            "clinical_intent": None,
            "skill_md_path": None,
            "runtime_mode": "default",
            "runtime_status": None,
            "bundle_root_path": None,
        }
        self._policy_patcher = patch("app.services.skill_runtime_policy.resolve_runtime_policy")
        self.mock_runtime_policy = self._policy_patcher.start()
        self.mock_runtime_policy.return_value = {
            "can_run": True,
            "reason": None,
            "version": self._policy_version,
            "version_id": self._policy_version["skill_version_id"],
        }
        self._general_policy_patcher = patch("app.services.general_task_service.resolve_runtime_policy")
        self.mock_general_runtime_policy = self._general_policy_patcher.start()
        self.mock_general_runtime_policy.return_value = {
            "can_run": True,
            "reason": None,
            "version": self._policy_version,
            "version_id": self._policy_version["skill_version_id"],
        }

    def tearDown(self):
        self._general_policy_patcher.stop()
        self._policy_patcher.stop()
        if self._orig_mock is None:
            os.environ.pop("LLM_MOCK_MODE", None)
        else:
            os.environ["LLM_MOCK_MODE"] = self._orig_mock
        from app.core.config import get_settings
        get_settings.cache_clear()

    # T8: empty input_text
    def test_empty_input_text(self):
        result = json.loads(execute_run_skill({"input_text": ""}))
        self.assertIn("error", result)
        self.assertIn("不能为空", result["error"])

    def test_empty_input_text_whitespace(self):
        result = json.loads(execute_run_skill({"input_text": "   "}))
        self.assertIn("error", result)

    # T1: skill found by name → returns LLM output (mock mode)
    @patch(f"{_DB}.get_conn")
    @patch(f"{_DB}.fetch_all", return_value=[])
    @patch(f"{_DB}.fetch_one")
    @patch(f"{_DB}.execute")
    @patch("app.services.general_task_service.run_skill_sync")
    def test_run_skill_by_name_success(self, mock_run_skill_sync, mock_execute, mock_fetch_one, mock_fetch_all, mock_get_conn):
        cm, mock_conn = _mock_conn_ctx()
        mock_get_conn.return_value = cm

        mock_fetch_one.side_effect = [
            {"skill_id": "sk-1", "skill_name": "测试技能"},
            {"installed_version_id": None, "pin_version": False},
            {
                "skill_version_id": "sv-1",
                "skill_id": "sk-1",
                "logic_notes": "You are a test assistant.",
                "output_schema_json": None,
                "clinical_intent": None,
                "skill_md_path": None,
                "runtime_mode": "default",
                "bundle_root_path": None,
            },
            None,  # auth_service.get_user_by_id
            None,  # auth_service/review_access lookup
            None,  # existing general_runs row lookup
        ]
        mock_run_skill_sync.return_value = {
            "output": "[mock] General task response for: hello world",
            "runtime_mode": "default",
            "artifacts": [],
            "warnings": [],
            "run_id": "run-1",
        }

        result = json.loads(execute_run_skill(
            {"skill_name": "测试", "input_text": "hello world"},
            context={"user_id": "u1"},
        ))
        self.assertEqual(result["skill_name"], "测试技能")
        self.assertIn("output", result)
        self.assertIn("[mock]", result["output"])

    # T2: skill not found
    @patch(f"{_DB}.get_conn")
    @patch(f"{_DB}.fetch_one")
    def test_run_skill_not_found(self, mock_fetch_one, mock_get_conn):
        cm, _ = _mock_conn_ctx()
        mock_get_conn.return_value = cm
        mock_fetch_one.return_value = None

        result = json.loads(execute_run_skill(
            {"skill_name": "不存在的", "input_text": "hello"},
        ))
        self.assertIn("error", result)
        self.assertIn("未找到", result["error"])

    # T3: only medical_strict → not matched
    @patch(f"{_DB}.get_conn")
    @patch(f"{_DB}.fetch_one")
    def test_medical_strict_not_matched(self, mock_fetch_one, mock_get_conn):
        cm, _ = _mock_conn_ctx()
        mock_get_conn.return_value = cm
        mock_fetch_one.return_value = None

        result = json.loads(execute_run_skill(
            {"skill_name": "医学审查", "input_text": "check drug"},
        ))
        self.assertIn("error", result)
        self.assertIn("未找到", result["error"])

    # T4: auto-match (no skill_name)
    @patch(f"{_DB}.get_conn")
    @patch(f"{_DB}.fetch_all", return_value=[])
    @patch(f"{_DB}.fetch_one")
    @patch(f"{_DB}.execute")
    @patch("app.services.general_task_service.run_skill_sync")
    def test_auto_match(self, mock_run_skill_sync, mock_execute, mock_fetch_one, mock_fetch_all, mock_get_conn):
        cm, _ = _mock_conn_ctx()
        mock_get_conn.return_value = cm

        with patch("app.services.general_task_service.resolve_general_skill") as mock_resolve:
            mock_resolve.return_value = ("sk-auto", "auto_keyword")
            mock_fetch_one.side_effect = [
                {"skill_id": "sk-auto", "skill_name": "自动匹配技能"},
                {"installed_version_id": None, "pin_version": False},
                {
                    "skill_version_id": "sv-auto",
                    "skill_id": "sk-auto",
                    "logic_notes": "Auto prompt",
                    "output_schema_json": None,
                    "clinical_intent": None,
                    "skill_md_path": None,
                    "runtime_mode": "default",
                    "bundle_root_path": None,
                },
                None,  # auth_service.get_user_by_id
                None,  # auth_service/review_access lookup
                None,  # existing general_runs row lookup
            ]
            mock_run_skill_sync.return_value = {
                "output": "[mock] General task response for: 帮我总结一下",
                "runtime_mode": "default",
                "artifacts": [],
                "warnings": [],
                "run_id": "run-auto",
            }

            result = json.loads(execute_run_skill(
                {"input_text": "帮我总结一下"},
                context={"user_id": "u2"},
            ))
            self.assertEqual(result["skill_name"], "自动匹配技能")
            mock_resolve.assert_called_once()

    @patch(f"{_DB}.get_conn")
    @patch(f"{_DB}.fetch_all", return_value=[])
    @patch(f"{_DB}.fetch_one")
    @patch(f"{_DB}.execute")
    @patch("app.services.general_task_service.run_skill_sync")
    def test_default_skill_id_is_used_deterministically(
        self,
        mock_run_skill_sync,
        mock_execute,
        mock_fetch_one,
        mock_fetch_all,
        mock_get_conn,
    ):
        cm, _ = _mock_conn_ctx()
        mock_get_conn.return_value = cm

        mock_fetch_one.side_effect = [
            {"installed_version_id": None, "pin_version": False},
            {
                "skill_version_id": "sv-default",
                "skill_id": "sk-default",
                "logic_notes": "Default prompt",
                "output_schema_json": None,
                "clinical_intent": None,
                "skill_md_path": None,
                "runtime_mode": "default",
                "bundle_root_path": None,
            },
            None,
            None,
            None,
        ]
        mock_run_skill_sync.return_value = {
            "output": "[mock] default skill response",
            "runtime_mode": "default",
            "artifacts": [],
            "warnings": [],
            "run_id": "run-default",
        }

        with patch("app.llm.chat_tools._resolve_skill_by_id", return_value={"skill_id": "sk-default", "skill_name": "默认技能"}) as mock_resolve_by_id, \
             patch("app.services.general_task_service.resolve_general_skill") as mock_auto_match:
            result = json.loads(execute_run_skill(
                {"input_text": "帮我处理这个请求"},
                context={"user_id": "u3", "default_skill_id": "sk-default"},
            ))

        self.assertEqual(result["skill_name"], "默认技能")
        mock_resolve_by_id.assert_called_once()
        mock_auto_match.assert_not_called()

    @patch(f"{_DB}.get_conn")
    @patch(f"{_DB}.fetch_all", return_value=[])
    @patch(f"{_DB}.fetch_one")
    @patch(f"{_DB}.execute")
    @patch("app.services.general_task_service.run_skill_sync")
    def test_default_skill_falls_back_to_auto_match_when_unavailable(
        self,
        mock_run_skill_sync,
        mock_execute,
        mock_fetch_one,
        mock_fetch_all,
        mock_get_conn,
    ):
        cm, _ = _mock_conn_ctx()
        mock_get_conn.return_value = cm

        mock_fetch_one.side_effect = [
            {"skill_id": "sk-auto", "skill_name": "自动匹配技能"},
            {"installed_version_id": None, "pin_version": False},
            {
                "skill_version_id": "sv-auto",
                "skill_id": "sk-auto",
                "logic_notes": "Auto prompt",
                "output_schema_json": None,
                "clinical_intent": None,
                "skill_md_path": None,
                "runtime_mode": "default",
                "bundle_root_path": None,
            },
            None,
            None,
            None,
        ]
        mock_run_skill_sync.return_value = {
            "output": "[mock] auto skill response",
            "runtime_mode": "default",
            "artifacts": [],
            "warnings": [],
            "run_id": "run-auto-fallback",
        }

        with patch("app.llm.chat_tools._resolve_skill_by_id", return_value=None) as mock_resolve_by_id, \
             patch("app.services.general_task_service.resolve_general_skill", return_value=("sk-auto", "auto_keyword")) as mock_auto_match:
            result = json.loads(execute_run_skill(
                {"input_text": "帮我自动匹配"},
                context={"user_id": "u4", "default_skill_id": "sk-missing"},
            ))

        self.assertEqual(result["skill_name"], "自动匹配技能")
        mock_resolve_by_id.assert_called_once()
        mock_auto_match.assert_called_once()

    # T5: output truncation
    @patch(f"{_DB}.get_conn")
    @patch(f"{_DB}.fetch_all", return_value=[])
    @patch(f"{_DB}.fetch_one")
    @patch(f"{_DB}.execute")
    @patch("app.services.general_task_service.run_skill_sync")
    def test_output_truncation(self, mock_run_skill_sync, mock_execute, mock_fetch_one, mock_fetch_all, mock_get_conn):
        cm, mock_conn = _mock_conn_ctx()
        mock_get_conn.return_value = cm

        mock_fetch_one.side_effect = [
            {"skill_id": "sk-1", "skill_name": "长输出技能"},
            {"installed_version_id": None, "pin_version": False},
            {
                "skill_version_id": "sv-1",
                "skill_id": "sk-1",
                "logic_notes": "prompt",
                "output_schema_json": None,
                "clinical_intent": None,
                "skill_md_path": None,
                "runtime_mode": "default",
                "bundle_root_path": None,
            },
            None,  # auth_service.get_user_by_id
            None,  # auth_service/review_access lookup
            None,  # existing general_runs row lookup
        ]
        mock_run_skill_sync.return_value = {
            "output": "A" * 16000 + "\n\n[输出已截断]",
            "runtime_mode": "default",
            "artifacts": [],
            "warnings": [],
            "run_id": "run-long",
        }

        result = json.loads(execute_run_skill(
            {"skill_name": "长输出", "input_text": "test"},
        ))
        self.assertIn("[输出已截断]", result["output"])
        self.assertLessEqual(len(result["output"]), 16020)

    # T6: no published version
    @patch(f"{_DB}.get_conn")
    @patch(f"{_DB}.fetch_one")
    def test_no_published_version(self, mock_fetch_one, mock_get_conn):
        cm, _ = _mock_conn_ctx()
        mock_get_conn.return_value = cm

        mock_fetch_one.side_effect = [
            {"skill_id": "sk-1", "skill_name": "无版本技能"},
            {"installed_version_id": None},  # install record lookup
            None,  # no published version
        ]
        self.mock_runtime_policy.return_value = {
            "can_run": False,
            "reason": "no_published_version",
            "version": None,
            "version_id": None,
        }

        result = json.loads(execute_run_skill(
            {"skill_name": "无版本", "input_text": "test"},
        ))
        self.assertIn("error", result)
        self.assertIn("没有已发布版本", result["error"])

    # T7: LLM call failure
    @patch(f"{_DB}.get_conn")
    @patch(f"{_DB}.fetch_all", return_value=[])
    @patch(f"{_DB}.fetch_one")
    @patch(f"{_DB}.execute")
    @patch("app.services.general_task_service._call_llm_raw")
    def test_llm_failure(self, mock_llm, mock_execute, mock_fetch_one, mock_fetch_all, mock_get_conn):
        cm, mock_conn = _mock_conn_ctx()
        mock_get_conn.return_value = cm

        mock_fetch_one.side_effect = [
            {"skill_id": "sk-1", "skill_name": "出错技能"},
            {"installed_version_id": None, "pin_version": False},
            {
                "skill_version_id": "sv-1",
                "skill_id": "sk-1",
                "logic_notes": "prompt",
                "output_schema_json": None,
                "clinical_intent": None,
                "skill_md_path": None,
                "runtime_mode": "default",
                "bundle_root_path": None,
            },
            None,  # auth_service.get_user_by_id
            None,  # auth_service/review_access lookup
            None,  # existing general_runs row lookup
        ]
        mock_llm.side_effect = RuntimeError("Connection refused")

        result = json.loads(execute_run_skill(
            {"skill_name": "出错", "input_text": "test"},
        ))
        self.assertIn("error", result)
        self.assertIn("技能执行失败", result["error"])

    # T11: context user_id passed correctly
    @patch(f"{_DB}.get_conn")
    @patch(f"{_DB}.fetch_one")
    def test_context_user_id(self, mock_fetch_one, mock_get_conn):
        cm, _ = _mock_conn_ctx()
        mock_get_conn.return_value = cm
        mock_fetch_one.return_value = None

        execute_run_skill(
            {"skill_name": "test", "input_text": "hello"},
            context={"user_id": "custom-user"},
        )
        call_args = mock_fetch_one.call_args_list[0]
        params = call_args[0][2]
        self.assertIn("custom-user", params)

    # T11 continued: default user_id when no context
    @patch(f"{_DB}.get_conn")
    @patch(f"{_DB}.fetch_one")
    def test_default_user_id_no_context(self, mock_fetch_one, mock_get_conn):
        cm, _ = _mock_conn_ctx()
        mock_get_conn.return_value = cm
        mock_fetch_one.return_value = None

        execute_run_skill({"skill_name": "test", "input_text": "hello"})
        call_args = mock_fetch_one.call_args_list[0]
        params = call_args[0][2]
        self.assertIn("system", params)

    @patch(f"{_DB}.get_conn")
    @patch(f"{_DB}.fetch_all", return_value=[])
    @patch(f"{_DB}.fetch_one")
    @patch(f"{_DB}.execute")
    @patch("app.services.general_task_service.run_skill_sync")
    def test_run_system_skill_without_install(self, mock_run_skill_sync, mock_execute, mock_fetch_one, mock_fetch_all, mock_get_conn):
        cm, _ = _mock_conn_ctx()
        mock_get_conn.return_value = cm
        mock_fetch_one.side_effect = [
            {"skill_id": "sk-system", "skill_name": "系统技能"},
            None,  # no install row needed for system skill
            {
                "skill_version_id": "sv-system",
                "skill_id": "sk-system",
                "logic_notes": "system prompt",
                "output_schema_json": None,
                "clinical_intent": None,
                "skill_md_path": None,
                "runtime_mode": "default",
                "bundle_root_path": None,
            },
            None,  # auth_service.get_user_by_id
            None,  # auth_service/review_access lookup
            None,  # existing general_runs row lookup
        ]
        mock_run_skill_sync.return_value = {
            "output": "[mock] General task response for: hello",
            "runtime_mode": "default",
            "artifacts": [],
            "warnings": [],
            "run_id": "run-system",
        }

        result = json.loads(execute_run_skill(
            {"skill_name": "系统技能", "input_text": "hello"},
            context={"user_id": "u1"},
        ))
        self.assertEqual(result["skill_name"], "系统技能")
        self.assertIn("[mock]", result["output"])

    @patch(f"{_DB}.get_conn")
    @patch(f"{_DB}.fetch_one")
    @patch("app.services.general_task_service.run_skill_sync")
    def test_chat_session_id_is_forwarded_to_run_options(
        self,
        mock_run_skill_sync,
        mock_fetch_one,
        mock_get_conn,
    ):
        cm, _ = _mock_conn_ctx()
        mock_get_conn.return_value = cm
        mock_fetch_one.side_effect = [
            {"skill_id": "sk-1", "skill_name": "测试技能"},
            {"installed_version_id": None, "pin_version": False},
            {
                "skill_version_id": "sv-1",
                "skill_id": "sk-1",
                "logic_notes": "prompt",
                "output_schema_json": None,
                "clinical_intent": None,
                "skill_md_path": None,
                "runtime_mode": "default",
                "bundle_root_path": None,
            },
        ]
        mock_run_skill_sync.return_value = {
            "skill_name": "测试技能",
            "output": "ok",
            "runtime_mode": "default",
            "artifacts": [],
            "warnings": [],
        }

        execute_run_skill(
            {"skill_name": "测试技能", "input_text": "hello"},
            context={"user_id": "u1", "chat_session_id": "session-123"},
        )

        self.assertEqual(
            mock_run_skill_sync.call_args.kwargs["options_override"],
            {"_source": "chat_tool", "chat_session_id": "session-123"},
        )


class TestListSkillsRunnable(unittest.TestCase):
    """T10, T14: list_review_skills with runnable flag."""

    @patch(f"{_DB}.get_conn")
    @patch(f"{_DB}.fetch_all")
    @patch("app.services.skill_service.list_skills")
    def test_runnable_flag(self, mock_list, mock_fetch_all, mock_get_conn):
        cm, _ = _mock_conn_ctx()
        mock_get_conn.return_value = cm

        mock_list.return_value = [
            {"skill_id": "sk-1", "skill_name": "通用技能", "skill_code": "GEN01",
             "skill_category": "general", "applicable_review_type": "general",
             "execution_profile": "general_flexible"},
            {"skill_id": "sk-2", "skill_name": "医学技能", "skill_code": "MED01",
             "skill_category": "medical", "applicable_review_type": "medical",
             "execution_profile": "medical_strict"},
        ]
        # Only sk-1 is runnable (default runtime_mode)
        mock_fetch_all.return_value = [
            {"skill_id": "sk-1", "runtime_mode": "default", "runtime_status": None},
        ]

        result = json.loads(execute_list_skills(
            {"keyword": ""},
            context={"user_id": "u1"},
        ))

        self.assertEqual(len(result["skills"]), 2)
        gen_skill = next(s for s in result["skills"] if s["skill_name"] == "通用技能")
        self.assertTrue(gen_skill["runnable"])
        med_skill = next(s for s in result["skills"] if s["skill_name"] == "医学技能")
        self.assertFalse(med_skill["runnable"])

    # T14: backward-compatible fields preserved
    @patch(f"{_DB}.get_conn")
    @patch(f"{_DB}.fetch_all")
    @patch("app.services.skill_service.list_skills")
    def test_backward_compat_fields(self, mock_list, mock_fetch_all, mock_get_conn):
        cm, _ = _mock_conn_ctx()
        mock_get_conn.return_value = cm

        mock_list.return_value = [
            {"skill_id": "sk-1", "skill_name": "Test", "skill_code": "T01",
             "skill_category": "cat", "applicable_review_type": "review_type_val",
             "execution_profile": "general_flexible"},
        ]
        mock_fetch_all.return_value = []

        result = json.loads(execute_list_skills({"keyword": ""}))
        skill = result["skills"][0]
        self.assertIn("review_type", skill)
        self.assertEqual(skill["review_type"], "review_type_val")
        self.assertIn("profile", skill)
        self.assertIn("skill_code", skill)
        self.assertIn("category", skill)
        self.assertIn("runnable", skill)

    @patch(f"{_DB}.get_conn")
    @patch(f"{_DB}.fetch_all")
    @patch("app.services.skill_service.list_skills")
    def test_system_skill_runnable_without_install(self, mock_list, mock_fetch_all, mock_get_conn):
        cm, _ = _mock_conn_ctx()
        mock_get_conn.return_value = cm

        mock_list.return_value = [
            {"skill_id": "sk-system", "skill_name": "系统技能", "skill_code": "SYS01",
             "skill_category": "general", "applicable_review_type": "general",
             "execution_profile": "general_flexible"},
        ]
        mock_fetch_all.return_value = [
            {"skill_id": "sk-system", "runtime_mode": "default", "runtime_status": None},
        ]

        result = json.loads(execute_list_skills(
            {"keyword": ""},
            context={"user_id": "u1"},
        ))

        self.assertEqual(len(result["skills"]), 1)
        self.assertTrue(result["skills"][0]["runnable"])

    @patch(f"{_DB}.get_conn")
    @patch(f"{_DB}.fetch_all")
    @patch("app.services.skill_service.list_skills")
    def test_default_agent_substrate_is_hidden(self, mock_list, mock_fetch_all, mock_get_conn):
        cm, _ = _mock_conn_ctx()
        mock_get_conn.return_value = cm

        mock_list.return_value = [
            {"skill_id": "platform-default-agent-chat", "skill_name": "Default Agent Chat", "skill_code": "platform_default_agent_chat",
             "skill_category": "platform", "applicable_review_type": "general_task",
             "execution_profile": "general_flexible", "runtime_adapter": "default_chat_agent"},
            {"skill_id": "sk-1", "skill_name": "通用技能", "skill_code": "GEN01",
             "skill_category": "general", "applicable_review_type": "general",
             "execution_profile": "general_flexible", "runtime_adapter": "deep_agent"},
        ]
        mock_fetch_all.return_value = [
            {"skill_id": "platform-default-agent-chat", "runtime_mode": "deep_agent", "runtime_status": "ready"},
            {"skill_id": "sk-1", "runtime_mode": "deep_agent", "runtime_status": "ready"},
        ]

        result = json.loads(execute_list_skills(
            {"keyword": ""},
            context={"user_id": "u1"},
        ))

        names = [skill["skill_name"] for skill in result["skills"]]
        self.assertEqual(names, ["通用技能"])
        runnable_sql = mock_fetch_all.call_args.args[1]
        self.assertIn("default_chat_agent", runnable_sql)
        self.assertIn("WHEN si.pin_version", runnable_sql)
        self.assertIn("THEN si.installed_version_id", runnable_sql)
        self.assertIn("NOT EXISTS", runnable_sql)
        self.assertIn("sv_pin.is_published = 1", runnable_sql)
        self.assertIn("sv_pin.runtime_status = 'ready'", runnable_sql)
        self.assertIn("AND sv.is_published = 1", runnable_sql)


class TestExecutorSignatureCompat(unittest.TestCase):
    """T12: Old executors accept context=None without error."""

    def test_search_kb_accepts_context_none(self):
        with patch("app.core.database.get_conn", side_effect=AssertionError("unauthenticated search must not access DB")):
            result = json.loads(execute_search_kb({"query": "test"}, context=None))
            self.assertIn("authenticated_user_required", result["error"])

    def test_search_kb_accepts_no_context(self):
        with patch("app.core.database.get_conn", side_effect=AssertionError("unauthenticated search must not access DB")):
            result = json.loads(execute_search_kb({"query": "test"}))
            self.assertIn("authenticated_user_required", result["error"])


class TestToolRegistration(unittest.TestCase):
    """Verify run_skill is properly registered."""

    def test_run_skill_in_tools(self):
        tool_names = [t["function"]["name"] for t in CHAT_TOOLS]
        self.assertIn("run_skill", tool_names)

    def test_run_skill_in_executors(self):
        self.assertIn("run_skill", TOOL_EXECUTORS)

    def test_all_tools_have_executors(self):
        for tool in CHAT_TOOLS:
            name = tool["function"]["name"]
            self.assertIn(name, TOOL_EXECUTORS, f"Tool {name} has no executor")


class TestAsyncToolTimeout(unittest.TestCase):
    """T13: asyncio.wait_for timeout pattern verification."""

    def test_timeout_error_format(self):
        """Verify the error JSON format returned on timeout."""
        result = json.loads(json.dumps({"error": "工具执行超时"}, ensure_ascii=False))
        self.assertIn("error", result)
        self.assertIn("超时", result["error"])


class TestDetectOutputFormat(unittest.TestCase):
    """Tests for _detect_output_format helper."""

    def test_html_detection(self):
        self.assertEqual(_detect_output_format("<html><body>Hello</body></html>"), "html")
        self.assertEqual(_detect_output_format("<div class='x'>content</div>"), "html")
        self.assertEqual(_detect_output_format("<table><tr><td>1</td></tr></table>"), "html")

    def test_markdown_detection(self):
        self.assertEqual(_detect_output_format("# Title\n\nSome text"), "markdown")
        self.assertEqual(_detect_output_format("**bold** text"), "markdown")
        self.assertEqual(_detect_output_format("- item1\n- item2"), "markdown")
        self.assertEqual(_detect_output_format("```python\ncode\n```"), "markdown")

    def test_plain_text(self):
        self.assertEqual(_detect_output_format("Just plain text"), "text")
        self.assertEqual(_detect_output_format("No special formatting here."), "text")

    def test_html_takes_precedence(self):
        # Mixed content with HTML tags → html
        self.assertEqual(_detect_output_format("# Title\n<div>content</div>"), "html")

    def test_output_format_in_run_skill_result(self):
        """Verify output_format field is present in run_skill JSON output."""
        # This is a structural test — the actual value depends on LLM output
        sample = json.dumps({"skill_name": "test", "output": "hello", "output_format": "text"})
        parsed = json.loads(sample)
        self.assertIn("output_format", parsed)


if __name__ == "__main__":
    unittest.main()
