"""Tests for Chat feature: service, adapter, data stream format, feature flags."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestDataStreamFormat(unittest.TestCase):
    """Test AI SDK v4 Data Stream Protocol formatting."""

    def test_format_text_delta(self):
        from app.llm.data_stream_format import format_text_delta

        result = format_text_delta("Hello")
        self.assertEqual(result, '0:"Hello"\n')

    def test_format_text_delta_with_quotes(self):
        from app.llm.data_stream_format import format_text_delta

        result = format_text_delta('He said "hi"')
        self.assertTrue(result.startswith("0:"))
        self.assertTrue(result.endswith("\n"))
        # Should be valid JSON after prefix
        parsed = json.loads(result[2:].strip())
        self.assertEqual(parsed, 'He said "hi"')

    def test_format_data_part(self):
        from app.llm.data_stream_format import format_data_part

        result = format_data_part([{"type": "keepalive"}])
        self.assertTrue(result.startswith("2:"))
        parsed = json.loads(result[2:].strip())
        self.assertEqual(parsed, [{"type": "keepalive"}])

    def test_run_progress_activity_and_grounding_are_optional_data_parts(self):
        from app.llm.data_stream_format import format_knowledge_grounding, format_run_progress

        legacy = json.loads(format_run_progress("tool-1", "run-1", [])[2:].strip())[0]
        self.assertNotIn("activity", legacy)
        activity = {"contract_version": "pi_chat_activity/v1", "snapshot_seq": 3}
        enriched = json.loads(
            format_run_progress("tool-1", "run-1", [], activity=activity)[2:].strip()
        )[0]
        self.assertEqual(enriched["activity"], activity)

        grounding = {"status": "used", "scope": "skill_kb", "sources": []}
        projected = json.loads(
            format_knowledge_grounding(
                message_id="assistant-message-1",
                knowledge_grounding=grounding,
            )[2:].strip()
        )[0]
        self.assertEqual(projected, {
            "type": "knowledge_grounding",
            "message_id": "assistant-message-1",
            "knowledge_grounding": grounding,
        })

    def test_format_artifact_preview_event_is_metadata_only(self):
        from app.llm.data_stream_format import format_artifact_preview_event

        result = format_artifact_preview_event(
            phase="start",
            tool_call_id="tool-1",
            run_id="run-1",
            preview_id="preview-1",
            title="药品清单",
            content_type="markdown",
            language="markdown",
            artifact_path="medications.md",
            can_auto_open=False,
        )

        self.assertTrue(result.startswith("2:"))
        parsed = json.loads(result[2:].strip())
        self.assertEqual(parsed[0]["type"], "artifact_preview")
        self.assertEqual(parsed[0]["phase"], "start")
        self.assertFalse(parsed[0]["canAutoOpen"])
        self.assertNotIn("content", parsed[0])

    def test_format_artifact_preview_event_supports_delta_and_rich_finish(self):
        from app.llm.data_stream_format import format_artifact_preview_event

        delta = format_artifact_preview_event(
            phase="delta",
            tool_call_id="tool-1",
            run_id="run-1",
            preview_id="preview-1",
            title="报告",
            content_type="markdown",
            language="markdown",
            artifact_path="report.md",
            renderer="document.v1",
            seq=2,
            append_markdown="SECRET_TRANSIENT_BODY",
        )
        parsed_delta = json.loads(delta[2:].strip())[0]
        self.assertEqual(parsed_delta["phase"], "delta")
        self.assertEqual(parsed_delta["appendMarkdown"], "SECRET_TRANSIENT_BODY")
        self.assertEqual(parsed_delta["seq"], 2)

        rich_entries = [{
            "id": "doc",
            "role": "primary",
            "artifact_type": "document",
            "renderer": "document.v1",
            "title": "报告",
            "source": {"kind": "path", "artifact_id": "art-1", "path": "report.md", "content_type": "markdown"},
            "fallback": {"kind": "path", "artifact_id": "art-1", "path": "report.md", "content_type": "markdown"},
        }]
        finish = format_artifact_preview_event(
            phase="finish",
            tool_call_id="tool-1",
            run_id="run-1",
            preview_id="preview-1",
            title="报告",
            content_type="markdown",
            language="markdown",
            artifact_path="report.md",
            artifact_id="art-1",
            status="finalized",
            projection_mode="rich_summary_plus_artifact",
            rich_primary_id="doc",
            rich_artifacts=rich_entries,
        )
        parsed_finish = json.loads(finish[2:].strip())[0]
        self.assertEqual(parsed_finish["projectionMode"], "rich_summary_plus_artifact")
        self.assertEqual(parsed_finish["richPrimaryId"], "doc")
        self.assertEqual(parsed_finish["richArtifacts"], rich_entries)

    def test_format_finish(self):
        from app.llm.data_stream_format import format_finish

        result = format_finish("stop", 10, 20)
        self.assertTrue(result.startswith("d:"))
        parsed = json.loads(result[2:].strip())
        self.assertEqual(parsed["finishReason"], "stop")
        self.assertEqual(parsed["usage"]["promptTokens"], 10)
        self.assertEqual(parsed["usage"]["completionTokens"], 20)

    def test_data_stream_headers(self):
        from app.llm.data_stream_format import data_stream_headers

        headers = data_stream_headers()
        self.assertEqual(headers["x-vercel-ai-data-stream"], "v1")
        self.assertIn("text/plain", headers["Content-Type"])


class TestSessionRunsAccess(unittest.TestCase):
    @staticmethod
    def _user(user_id: str, role: str):
        from app.schemas.auth import CurrentUser

        return CurrentUser(
            user_id=user_id,
            role=role,
            display_name=user_id,
            auth_method="test",
        )

    def _call(self, *, session: dict, current_user):
        from app.api.v1 import chat as chat_api

        conn = MagicMock()
        with patch.object(chat_api, "_require_session_access", return_value=session) as require_access, \
             patch.object(chat_api, "_fetch_runs_for_session", return_value=[]), \
             patch.object(chat_api, "_list_session_run_skill_tool_calls", return_value=[]), \
             patch.object(chat_api, "fetch_all", return_value=[]):
            result = chat_api.api_get_session_runs(
                session["session_id"],
                scope="session",
                limit=50,
                current_user=current_user,
                conn=conn,
            )
        return result, require_access, conn

    def test_session_runs_owner_access_uses_shared_guard(self):
        user = self._user("owner", "member")
        result, require_access, conn = self._call(
            session={"session_id": "s1", "user_id": "owner", "session_type": "default"},
            current_user=user,
        )

        self.assertEqual(result, {"runs": [], "truncated": False})
        require_access.assert_called_once_with(conn, "s1", user_id="owner", is_admin=False)

    def test_session_runs_admin_cross_user_access_uses_shared_guard(self):
        admin = self._user("admin-1", "admin")
        result, require_access, conn = self._call(
            session={"session_id": "s1", "user_id": "owner", "session_type": "default"},
            current_user=admin,
        )

        self.assertEqual(result["runs"], [])
        require_access.assert_called_once_with(conn, "s1", user_id="admin-1", is_admin=True)

    def test_session_runs_member_cross_user_access_is_rejected(self):
        from app.api.v1 import chat as chat_api
        from fastapi import HTTPException

        conn = MagicMock()
        member = self._user("member-2", "member")
        with patch.object(
            chat_api,
            "_require_session_access",
            side_effect=HTTPException(status_code=403, detail="无权访问此会话"),
        ):
            with self.assertRaises(HTTPException) as ctx:
                chat_api.api_get_session_runs("s1", current_user=member, conn=conn)
        self.assertEqual(ctx.exception.status_code, 403)

    def test_session_runs_skill_scope_uses_session_owner_for_admin(self):
        from app.api.v1 import chat as chat_api

        conn = MagicMock()
        admin = self._user("admin-1", "admin")
        session = {
            "session_id": "s1",
            "user_id": "owner",
            "session_type": "pinned_skill",
            "pinned_skill_id": "skill-1",
        }
        with patch.object(chat_api, "_require_session_access", return_value=session), \
             patch.object(chat_api, "_fetch_runs_for_session", return_value=[]), \
             patch.object(chat_api, "_list_session_run_skill_tool_calls", return_value=[]), \
             patch.object(chat_api, "fetch_all", return_value=[]) as fetch_all:
            chat_api.api_get_session_runs(
                "s1",
                scope="skill",
                limit=50,
                current_user=admin,
                conn=conn,
            )

        session_query = next(
            call for call in fetch_all.call_args_list
            if "FROM chat_sessions" in call.args[1]
        )
        self.assertEqual(session_query.args[2][1], "owner")


class TestPinnedSessionResolve(unittest.TestCase):
    def test_resolve_pinned_session_uses_public_run_status_mapping(self):
        from contextlib import nullcontext

        from fastapi import HTTPException

        from app.api.v1.chat import api_resolve_pinned_session
        from app.schemas.auth import CurrentUser
        from app.schemas.chat import ResolvePinnedSessionRequest

        req = ResolvePinnedSessionRequest(skill_id="sk-blocked")
        cases = [
            ("runtime_not_ready", 400, "runtime_not_ready"),
            ("install_required", 422, "install_required"),
            ("not_published", 422, "SKILL_NOT_PUBLISHED_NO_SESSION"),
            ("skill_not_active_published", 409, "skill_not_active_published"),
        ]

        for reason, expected_status, expected_detail in cases:
            target = {
                "skill": {"skill_id": "sk-blocked"},
                "can_run": False,
                "block_reason": reason,
            }
            with self.subTest(reason=reason), \
                patch("app.api.v1.chat.get_conn", return_value=nullcontext(MagicMock())), \
                patch("app.services.skill_run_service.resolve_public_run_target", return_value=target):
                with self.assertRaises(HTTPException) as ctx:
                    api_resolve_pinned_session(
                        req,
                        current_user=CurrentUser(
                            user_id="member-1",
                            role="member",
                            display_name="Member",
                            auth_method="test",
                        ),
                    )

            self.assertEqual(ctx.exception.status_code, expected_status)
            self.assertEqual(ctx.exception.detail, expected_detail)


class TestChatMessageAdapter(unittest.TestCase):
    """Test CoreMessage → UiChatMessageResponse conversion."""

    def test_simple_text_messages(self):
        from app.services.chat_message_adapter import core_to_ui_messages

        core = [
            {"message_id": "m1", "role": "user", "message_type": "text", "content": "Hello", "created_at": "2026-01-01"},
            {"message_id": "m2", "role": "assistant", "message_type": "text", "content": "Hi there", "created_at": "2026-01-01"},
        ]
        ui = core_to_ui_messages(core)
        self.assertEqual(len(ui), 2)
        self.assertEqual(ui[0]["role"], "user")
        self.assertEqual(ui[0]["content"], "Hello")
        self.assertEqual(ui[0]["parts"][0]["type"], "text")
        self.assertEqual(ui[1]["role"], "assistant")
        self.assertEqual(ui[1]["content"], "Hi there")

    def test_tool_call_and_result_merge(self):
        from app.services.chat_message_adapter import core_to_ui_messages

        core = [
            {"message_id": "m1", "role": "user", "message_type": "text", "content": "Search aspirin", "created_at": "t1"},
            {
                "message_id": "tc1", "role": "assistant", "message_type": "tool_call",
                "content": "Calling search_knowledge_base",
                "tool_name": "search_knowledge_base",
                "tool_args_json": '{"query": "aspirin"}',
                "created_at": "t2",
            },
            {
                "message_id": "tr1", "role": "assistant", "message_type": "tool_result",
                "content": "Found 3 results about aspirin",
                "created_at": "t3",
            },
            {"message_id": "m3", "role": "assistant", "message_type": "text", "content": "Based on the results...", "created_at": "t4"},
        ]
        ui = core_to_ui_messages(core)
        # user msg + assistant (tool-invocation) + assistant (text) → could merge
        self.assertEqual(ui[0]["role"], "user")

        # Find the assistant message with tool-invocation
        assistant_msgs = [m for m in ui if m["role"] == "assistant"]
        self.assertTrue(len(assistant_msgs) >= 1)

        # Check tool invocation part exists
        has_tool_part = False
        for msg in assistant_msgs:
            for part in msg["parts"]:
                if part["type"] == "tool-invocation":
                    has_tool_part = True
                    inv = part["toolInvocation"]
                    self.assertEqual(inv["toolName"], "search_knowledge_base")
                    self.assertEqual(inv["state"], "result")
                    self.assertEqual(inv["result"], "Found 3 results about aspirin")
                    self.assertEqual(inv["args"], {"query": "aspirin"})
        self.assertTrue(has_tool_part, "Should have a tool-invocation part")

    def test_consecutive_same_role_merge(self):
        from app.services.chat_message_adapter import core_to_ui_messages

        core = [
            {"message_id": "m1", "role": "assistant", "message_type": "text", "content": "Part 1. ", "created_at": "t1"},
            {"message_id": "m2", "role": "assistant", "message_type": "text", "content": "Part 2.", "created_at": "t2"},
        ]
        ui = core_to_ui_messages(core)
        self.assertEqual(len(ui), 1)
        self.assertEqual(ui[0]["content"], "Part 1. Part 2.")
        self.assertEqual(len(ui[0]["parts"]), 2)

    def test_content_field_always_present(self):
        from app.services.chat_message_adapter import core_to_ui_messages

        core = [
            {"message_id": "m1", "role": "user", "message_type": "text", "content": "Hi", "created_at": "t1"},
        ]
        ui = core_to_ui_messages(core)
        self.assertIn("content", ui[0])
        self.assertIsInstance(ui[0]["content"], str)

    def test_tool_result_falls_back_to_tool_result_json(self):
        from app.services.chat_message_adapter import core_to_ui_messages

        core = [
            {
                "message_id": "tc1",
                "role": "assistant",
                "message_type": "tool_call",
                "content": "",
                "tool_call_id": "call-1",
                "tool_name": "run_skill",
                "tool_args_json": '{"skill_name":"BMI计算"}',
                "created_at": "t1",
            },
            {
                "message_id": "tr1",
                "role": "assistant",
                "message_type": "tool_result",
                "content": "",
                "tool_call_id": "call-1",
                "tool_result_json": '{"output":"BMI=22.9"}',
                "created_at": "t2",
            },
        ]

        ui = core_to_ui_messages(core)
        self.assertEqual(len(ui), 1)
        inv = ui[0]["parts"][0]["toolInvocation"]
        self.assertEqual(inv["state"], "result")
        self.assertEqual(inv["result"], '{"output":"BMI=22.9"}')

    def test_pi_terminal_history_rebuilds_result_tool_before_canonical_text(self):
        from app.services.chat_message_adapter import core_to_ui_messages

        persisted_safe_result = (
            '{"run_id":"agent-run-1","status":"success",'
            '"final_message_ref":"entry:final",'
            '"finalization_receipt_id":"assistant-finalization-1",'
            '"completion_receipt_id":"completion-1","error_code":null}'
        )
        safe_result = (
            '{"contract_version":"pi_default_agent_terminal/v1",'
            '"run_id":"agent-run-1","status":"success","error_code":null}'
        )
        canonical_text = "## 完整回答\n\n| 项目 | 结论 |\n|---|---|\n| A | B |"
        core = [
            {
                "message_id": "call-row",
                "role": "assistant",
                "message_type": "tool_call",
                "content": "",
                "tool_call_id": "default-agent:client-1",
                "tool_name": "default_agent",
                "tool_args_json": '{"mode":"default_agent_chat"}',
                "created_at": "t1",
            },
            {
                "message_id": "final-row",
                "role": "assistant",
                "message_type": "text",
                "content": canonical_text,
                "created_at": "t2",
            },
            {
                "message_id": "terminal-row",
                "role": "assistant",
                "message_type": "tool_result",
                "content": persisted_safe_result,
                "tool_result_json": persisted_safe_result,
                "tool_call_id": "default-agent:client-1",
                "tool_name": "default_agent",
                "created_at": "t3",
            },
        ]

        ui = core_to_ui_messages(core)

        self.assertEqual(len(ui), 1)
        self.assertEqual(ui[0]["content"], canonical_text)
        self.assertEqual([part["type"] for part in ui[0]["parts"]], ["tool-invocation", "text"])
        invocation = ui[0]["parts"][0]["toolInvocation"]
        self.assertEqual(invocation["state"], "result")
        self.assertEqual(invocation["result"], safe_result)
        self.assertEqual(ui[0]["parts"][1]["text"], canonical_text)

    def test_default_agent_legacy_output_is_not_misclassified_as_pi_terminal(self):
        from app.services.chat_message_adapter import core_to_ui_messages

        legacy = '{"run_id":"legacy-run","status":"success","output":"legacy answer"}'
        core = [
            {
                "message_id": "legacy-call",
                "role": "assistant",
                "message_type": "tool_call",
                "tool_call_id": "legacy-default-agent",
                "tool_name": "default_agent",
                "tool_args_json": "{}",
                "created_at": "t1",
            },
            {
                "message_id": "legacy-result",
                "role": "assistant",
                "message_type": "tool_result",
                "tool_call_id": "legacy-default-agent",
                "tool_name": "default_agent",
                "content": legacy,
                "tool_result_json": legacy,
                "created_at": "t2",
            },
        ]

        ui = core_to_ui_messages(core)
        self.assertEqual(ui[0]["parts"][0]["toolInvocation"]["result"], legacy)

    def test_assistant_text_strips_internal_tool_markup(self):
        from app.services.chat_message_adapter import core_to_ui_messages

        core = [
            {
                "message_id": "m1",
                "role": "assistant",
                "message_type": "text",
                "content": (
                    "开始分析\n"
                    "<|tool_calls_section_begin|><|tool_call_begin|>functions.ReadFile:2"
                    '<|tool_call_argument_begin|>{"file_path":"/skill/references/pitfalls.md"}'
                    "<|tool_call_end|><|tool_calls_section_end|>\n"
                    "已完成"
                ),
                "created_at": "t1",
            },
        ]

        ui = core_to_ui_messages(core)
        self.assertEqual(ui[0]["content"], "开始分析\n\n已完成")
        self.assertNotIn("functions.ReadFile", ui[0]["content"])


class TestBuildCoreMessagesForLLM(unittest.TestCase):
    def test_basic_build(self):
        from app.services.chat_message_adapter import build_core_messages_for_llm

        history = [
            {"role": "user", "content": "Hello"},
            {"role": "assistant", "content": "Hi"},
        ]
        messages = build_core_messages_for_llm("You are helpful.", history, "What is aspirin?")
        self.assertEqual(messages[0]["role"], "system")
        self.assertEqual(messages[0]["content"], "You are helpful.")
        self.assertEqual(messages[1]["role"], "user")
        self.assertEqual(messages[1]["content"], "Hello")
        self.assertEqual(messages[2]["role"], "assistant")
        # new_user_text should NOT be appended since it's already in history flow
        self.assertEqual(messages[-1]["role"], "user")
        self.assertEqual(messages[-1]["content"], "What is aspirin?")

    def test_empty_system_prompt(self):
        from app.services.chat_message_adapter import build_core_messages_for_llm

        messages = build_core_messages_for_llm("", [], "Hi")
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]["role"], "user")


class TestChatSchemas(unittest.TestCase):
    def test_send_message_request_requires_content(self):
        from app.schemas.chat import SendMessageRequest

        req = SendMessageRequest(content="Hello", selected_collection_ids=["collection-1"])
        self.assertEqual(req.content, "Hello")
        self.assertEqual(req.selected_collection_ids, ["collection-1"])

    def test_send_message_request_rejects_empty(self):
        from app.schemas.chat import SendMessageRequest
        from pydantic import ValidationError

        # content is required
        with self.assertRaises(ValidationError):
            SendMessageRequest()

    def test_ui_message_response_serialization(self):
        from app.schemas.chat import UiChatMessageResponse, UiMessagePart

        msg = UiChatMessageResponse(
            id="m1",
            role="assistant",
            content="Hello world",
            parts=[UiMessagePart(type="text", text="Hello world")],
            createdAt="2026-01-01T00:00:00Z",
        )
        data = msg.model_dump(by_alias=True)
        self.assertEqual(data["createdAt"], "2026-01-01T00:00:00Z")
        self.assertEqual(data["content"], "Hello world")

    def test_tool_invocation_nested_structure(self):
        from app.schemas.chat import ToolInvocationData, UiMessagePart

        part = UiMessagePart(
            type="tool-invocation",
            toolInvocation=ToolInvocationData(
                toolCallId="tc1",
                toolName="search_kb",
                args={"query": "aspirin"},
                state="result",
                result="Found results",
            ),
        )
        data = part.model_dump(by_alias=True)
        self.assertEqual(data["type"], "tool-invocation")
        self.assertEqual(data["toolInvocation"]["toolName"], "search_kb")
        self.assertEqual(data["toolInvocation"]["state"], "result")


class TestChatRuntimeFiles(unittest.TestCase):
    def test_recent_session_runtime_file_ids_uses_latest_attachment_group(self):
        from app.api.v1.chat import _recent_session_runtime_file_ids

        rows = [
            {
                "attachment_ids_json": '["new-upload", "shared-upload"]',
                "referenced_ids_json": '["new-ref"]',
            },
            {
                "attachment_ids_json": '["old-upload"]',
                "referenced_ids_json": '["shared-upload", "old-ref"]',
            },
        ]

        with patch("app.api.v1.chat.fetch_all", return_value=rows) as mock_fetch_all:
            upload_ids, ref_ids = _recent_session_runtime_file_ids(
                MagicMock(),
                "session-1",
                limit=5,
            )

        self.assertEqual(upload_ids, ["new-upload", "shared-upload"])
        self.assertEqual(ref_ids, ["new-ref"])
        self.assertEqual(mock_fetch_all.call_args.args[2], ("session-1",))

    def test_recent_session_runtime_file_ids_skips_empty_rows_dedupes_and_limits(self):
        from app.api.v1.chat import _recent_session_runtime_file_ids

        rows = [
            {"attachment_ids_json": "[]", "referenced_ids_json": "[]"},
            {
                "attachment_ids_json": '["upload-1", "shared", "upload-2", "upload-3"]',
                "referenced_ids_json": '["shared", "ref-1", "ref-2"]',
            },
            {
                "attachment_ids_json": '["old-upload"]',
                "referenced_ids_json": '["old-ref"]',
            },
        ]

        with patch("app.api.v1.chat.fetch_all", return_value=rows):
            upload_ids, ref_ids = _recent_session_runtime_file_ids(
                MagicMock(),
                "session-1",
                limit=5,
            )

        self.assertEqual(upload_ids, ["upload-1", "shared", "upload-2", "upload-3"])
        self.assertEqual(ref_ids, ["ref-1"])

    def test_recent_session_runtime_file_ids_ignores_bad_json(self):
        from app.api.v1.chat import _recent_session_runtime_file_ids

        rows = [
            {"attachment_ids_json": "not-json", "referenced_ids_json": '{"bad": true}'},
            {"attachment_ids_json": '["file-ok"]', "referenced_ids_json": None},
        ]

        with patch("app.api.v1.chat.fetch_all", return_value=rows):
            upload_ids, ref_ids = _recent_session_runtime_file_ids(MagicMock(), "session-1")

        self.assertEqual(upload_ids, ["file-ok"])
        self.assertEqual(ref_ids, [])

    def test_soft_validate_inherited_runtime_file_ids_keeps_resolvable_group(self):
        from app.api.v1.chat import _soft_validate_inherited_runtime_file_ids

        with patch(
            "app.services.general_task_service._resolve_runtime_files_with_warnings",
            return_value=([], []),
        ) as mock_resolve:
            upload_ids, ref_ids = _soft_validate_inherited_runtime_file_ids(
                MagicMock(),
                upload_ids=["upload-1"],
                ref_ids=["ref-1"],
                user_id="user-1",
                is_admin=False,
                session_id="session-1",
            )

        self.assertEqual(upload_ids, ["upload-1"])
        self.assertEqual(ref_ids, ["ref-1"])
        self.assertEqual(mock_resolve.call_args.args[1], ["upload-1", "ref-1"])

    def test_soft_validate_inherited_runtime_file_ids_drops_unresolvable_group(self):
        from app.api.v1.chat import _soft_validate_inherited_runtime_file_ids

        with patch(
            "app.services.general_task_service._resolve_runtime_files_with_warnings",
            side_effect=ValueError("runtime_file_unreachable"),
        ):
            upload_ids, ref_ids = _soft_validate_inherited_runtime_file_ids(
                MagicMock(),
                upload_ids=["upload-1"],
                ref_ids=["ref-1"],
                user_id="user-1",
                is_admin=False,
                session_id="session-1",
            )

        self.assertEqual(upload_ids, [])
        self.assertEqual(ref_ids, [])


class TestFeatureFlagConfig(unittest.TestCase):
    """Test that feature_chat config is properly loaded."""

    @patch.dict("os.environ", {"FEATURE_CHAT": "true"}, clear=False)
    def test_feature_chat_enabled(self):
        from app.core.config import get_settings
        get_settings.cache_clear()
        try:
            s = get_settings()
            self.assertTrue(s.feature_chat)
        finally:
            get_settings.cache_clear()

    @patch.dict("os.environ", {"FEATURE_CHAT": "false"}, clear=False)
    def test_feature_chat_disabled(self):
        from app.core.config import get_settings
        get_settings.cache_clear()
        try:
            s = get_settings()
            self.assertFalse(s.feature_chat)
        finally:
            get_settings.cache_clear()


class TestChatServiceUnit(unittest.TestCase):
    """Unit tests for chat_service functions using mock DB connection."""

    def _make_mock_conn(self):
        conn = MagicMock()
        cursor = MagicMock()
        conn.execute.return_value = cursor
        cursor.fetchall.return_value = []
        cursor.fetchone.return_value = None
        return conn

    def test_create_session_sql(self):
        from app.services.chat_service import create_session

        conn = self._make_mock_conn()
        result = create_session(conn, user_id="user1", title="Test")
        self.assertEqual(result["title"], "Test")
        self.assertEqual(result["user_id"], "user1")
        self.assertEqual(result["status"], "active")
        self.assertEqual(result["message_count"], 0)
        self.assertEqual(result["session_type"], "chat")
        self.assertIn("session_id", result)
        # Verify SQL was executed
        conn.execute.assert_called()
        conn.commit.assert_called()

    def test_create_session_default_title(self):
        from app.services.chat_service import create_session

        conn = self._make_mock_conn()
        result = create_session(conn, user_id="user1")
        self.assertEqual(result["title"], "新对话")

    def test_create_session_rejects_unknown_execution_owner(self):
        from app.services.chat_service import create_session

        with self.assertRaisesRegex(ValueError, "chat_session_type_invalid"):
            create_session(self._make_mock_conn(), session_type="mixed")

    def test_local_fast_title_is_deterministic_and_bounded(self):
        from app.services.chat_service import derive_local_chat_title

        self.assertEqual(
            derive_local_chat_title("\n  质子泵   抑制剂怎么使用？  \n"),
            "质子泵 抑制剂怎么使用",
        )
        self.assertEqual(derive_local_chat_title("！？  \n..."), "新对话")
        self.assertEqual(
            derive_local_chat_title("abcdefghijklmnopqrstuvwxyz"),
            "abcdefghijklmnopqrst",
        )
        self.assertEqual(len(derive_local_chat_title("测" * 21)), 20)

    def test_controlled_default_agent_turn_does_not_dispatch_title_model(self):
        from app.api.v1.chat import _should_auto_generate_default_agent_title

        self.assertFalse(
            _should_auto_generate_default_agent_title(
                message_count=0,
                content="请引用资料原文",
                controlled_publication_contract={"contract_version": "controlled/v1"},
            )
        )
        self.assertTrue(
            _should_auto_generate_default_agent_title(
                message_count=0,
                content="普通聊天问题",
                controlled_publication_contract=None,
            )
        )
        self.assertFalse(
            _should_auto_generate_default_agent_title(
                message_count=1,
                content="继续",
                controlled_publication_contract=None,
            )
        )

    def test_local_fast_title_update_is_atomic_and_best_effort(self):
        from app.services.chat_service import update_fast_chat_title_if_default

        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)
        with patch(
            "app.services.chat_service.get_conn",
            return_value=mock_conn,
        ), patch("app.services.chat_service.execute") as execute:
            update_fast_chat_title_if_default("session-1", "  新问题？ ")

        sql = execute.call_args.args[1]
        self.assertIn("message_count <= 1", sql)
        self.assertIn("BTRIM(title) IN ('', '新对话')", sql)
        self.assertEqual(execute.call_args.args[2][0], "新问题")
        self.assertEqual(execute.call_args.args[2][2], "session-1")
        mock_conn.commit.assert_called_once()

        with patch(
            "app.services.chat_service.get_conn",
            side_effect=RuntimeError("title write failed"),
        ):
            update_fast_chat_title_if_default("session-1", "不会影响回答")

    def test_auto_title_recovers_from_reasoning_budget_exhaustion(self):
        from app.services.chat_service import auto_generate_title

        first = {
            "choices": [{
                "finish_reason": "length",
                "message": {"content": "", "reasoning_content": "private"},
            }]
        }
        second = {
            "choices": [{
                "finish_reason": "stop",
                "message": {"content": "DeepSeek测试", "reasoning_content": "private"},
            }]
        }
        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)

        with patch(
            "app.llm.client.LLMClient",
            return_value=SimpleNamespace(
                settings=SimpleNamespace(llm_mock_mode=False, llm_enabled=True)
            ),
        ), patch(
            "app.llm.registry_runtime.post_chat_completion",
            side_effect=[first, second],
        ) as post_completion, patch(
            "app.services.chat_service.get_conn",
            return_value=mock_conn,
        ), patch(
            "app.services.chat_service.update_session",
        ) as update_session:
            auto_generate_title("session-1", "测试 DeepSeek 标题")

        self.assertEqual(
            [call.kwargs["max_tokens"] for call in post_completion.call_args_list],
            [128, 256],
        )
        update_session.assert_called_once_with(
            mock_conn,
            "session-1",
            title="DeepSeek测试",
        )

    def test_delete_session_calls_both_deletes(self):
        from app.services.chat_service import delete_session

        conn = self._make_mock_conn()
        delete_session(conn, "sid1")
        # Should have called execute twice (delete messages + delete session)
        calls = conn.execute.call_args_list
        self.assertEqual(len(calls), 2)
        self.assertIn("chat_messages", calls[0][0][0])
        self.assertIn("chat_sessions", calls[1][0][0])

    def test_delete_visible_sessions_is_user_scoped_and_returns_count(self):
        from app.services.chat_service import delete_visible_sessions

        conn = self._make_mock_conn()
        conn.execute.return_value.fetchall.return_value = [
            {"session_id": "sid1"},
            {"session_id": "sid2"},
        ]

        deleted_count = delete_visible_sessions(conn, user_id="user1")

        self.assertEqual(deleted_count, 2)
        query, params = conn.execute.call_args.args
        self.assertIn("DELETE FROM chat_sessions AS cs", query)
        self.assertIn("cs.user_id = %s", query)
        self.assertIn("cs.status IN ('active', 'idle')", query)
        self.assertEqual(params, ("user1",))
        conn.commit.assert_called_once()


class TestReasoningSplitStripping(unittest.TestCase):
    """Test that _THINK_RE + delta logic correctly strips <think> blocks."""

    def test_strip_complete_think_block(self):
        import re
        _THINK_RE = re.compile(r"<think>[\s\S]*?</think>")
        raw = "<think>internal reasoning here</think>Hello world"
        cleaned = _THINK_RE.sub("", raw)
        self.assertEqual(cleaned, "Hello world")

    def test_strip_multiple_think_blocks(self):
        import re
        _THINK_RE = re.compile(r"<think>[\s\S]*?</think>")
        raw = "<think>first</think>Part A<think>second</think>Part B"
        cleaned = _THINK_RE.sub("", raw)
        self.assertEqual(cleaned, "Part APart B")

    def test_unclosed_think_not_stripped(self):
        import re
        _THINK_RE = re.compile(r"<think>[\s\S]*?</think>")
        raw = "Hello<think>still thinking..."
        cleaned = _THINK_RE.sub("", raw)
        # Unclosed tag stays in buffer
        self.assertEqual(cleaned, raw)

    def test_delta_yielding_logic(self):
        """Simulate the delta-yield algorithm from chat_stream._get_safe_text."""
        from app.llm.chat_stream import _get_safe_text

        tokens = ["<think>", "reasoning", "</think>", "Hello", " world"]
        raw_buffer = ""
        yielded_len = 0
        output_parts = []

        for token in tokens:
            raw_buffer += token
            safe = _get_safe_text(raw_buffer)
            if len(safe) > yielded_len:
                output_parts.append(safe[yielded_len:])
                yielded_len = len(safe)

        self.assertEqual("".join(output_parts), "Hello world")

    def test_think_block_between_visible_text(self):
        """Text before and after think block should both be yielded."""
        from app.llm.chat_stream import _get_safe_text

        tokens = ["Hi ", "<think>", "hmm", "</think>", "there"]
        raw_buffer = ""
        yielded_len = 0
        output_parts = []

        for token in tokens:
            raw_buffer += token
            safe = _get_safe_text(raw_buffer)
            if len(safe) > yielded_len:
                output_parts.append(safe[yielded_len:])
                yielded_len = len(safe)

        self.assertEqual("".join(output_parts), "Hi there")

    def test_no_think_block_passes_through(self):
        """Without think blocks, all text should pass through."""
        from app.llm.chat_stream import _get_safe_text

        tokens = ["Hello", " world", "!"]
        raw_buffer = ""
        yielded_len = 0
        output_parts = []

        for token in tokens:
            raw_buffer += token
            safe = _get_safe_text(raw_buffer)
            if len(safe) > yielded_len:
                output_parts.append(safe[yielded_len:])
                yielded_len = len(safe)

        self.assertEqual("".join(output_parts), "Hello world!")

    def test_internal_tool_section_is_hidden_from_stream_output(self):
        from app.llm.chat_stream import _get_safe_text

        tokens = [
            "前文",
            "<|tool_calls_section_begin|>",
            "<|tool_call_begin|>functions.ReadFile:2",
            '<|tool_call_argument_begin|>{"file_path":"/skill/references/pitfalls.md"}',
            "<|tool_call_end|><|tool_calls_section_end|>",
            "后文",
        ]
        raw_buffer = ""
        yielded_len = 0
        output_parts = []

        for token in tokens:
            raw_buffer += token
            safe = _get_safe_text(raw_buffer, strip_think=False)
            if len(safe) > yielded_len:
                output_parts.append(safe[yielded_len:])
                yielded_len = len(safe)

        self.assertEqual("".join(output_parts), "前文后文")

    def test_standalone_tool_call_block_is_hidden_from_stream_output(self):
        from app.llm.chat_stream import _get_safe_text

        tokens = [
            "Alpha",
            "<|tool_call_begin|>functions.ReadFile:2",
            '<|tool_call_argument_begin|>{"file_path":"/tmp/demo.txt"}',
            "<|tool_call_end|>",
            "Omega",
        ]
        raw_buffer = ""
        yielded_len = 0
        output_parts = []

        for token in tokens:
            raw_buffer += token
            safe = _get_safe_text(raw_buffer, strip_think=False)
            if len(safe) > yielded_len:
                output_parts.append(safe[yielded_len:])
                yielded_len = len(safe)

        self.assertEqual("".join(output_parts), "AlphaOmega")


class TestStreamErrorFinishReason(unittest.TestCase):
    """Test that format_finish distinguishes error vs stop."""

    def test_error_finish_reason(self):
        from app.llm.data_stream_format import format_finish
        result = format_finish(finish_reason="error")
        self.assertIn('"finishReason": "error"', result.replace("\\", ""))
        parsed = json.loads(result[2:].strip())
        self.assertEqual(parsed["finishReason"], "error")

    def test_stop_finish_reason(self):
        from app.llm.data_stream_format import format_finish
        result = format_finish(finish_reason="stop")
        parsed = json.loads(result[2:].strip())
        self.assertEqual(parsed["finishReason"], "stop")


class TestPinnedSkillTurn(unittest.TestCase):
    def test_validation_error_persists_assistant_message(self):
        import asyncio
        from app.api.v1.chat import _handle_pinned_skill_turn

        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)

        with patch("app.api.v1.chat.get_conn", return_value=mock_conn), \
             patch("app.services.skill_run_service.resolve_public_run_target", return_value={
                 "skill": {"skill_id": "sk1", "skill_name": "BMI计算"},
                 "version": {"runtime_mode": "default"},
                 "can_run": True,
             }), \
             patch("app.services.skill_run_service.validate_inputs", return_value=["user_input"]), \
             patch("app.api.v1.chat.append_message") as mock_append:

            async def collect() -> list[str]:
                chunks: list[str] = []
                async for chunk in _handle_pinned_skill_turn(
                    session_id="s1",
                    session={"pinned_skill_id": "sk1", "pinned_inputs_json": None},
                    user_message="帮我算一下BMI",
                    pinned_inputs={"user_input": ""},
                    user_id="u1",
                    is_admin=False,
                ):
                    chunks.append(chunk)
                return chunks

            chunks = asyncio.run(collect())

        self.assertEqual(mock_append.call_count, 1)
        call_args = mock_append.call_args
        self.assertEqual(call_args.args[1], "s1")
        self.assertEqual(call_args.args[2], "assistant")
        self.assertEqual(call_args.args[3], "⚠️ 缺少必填字段: user_input")
        self.assertTrue(any(chunk.startswith("0:") for chunk in chunks))
        self.assertTrue(any('"finishReason": "error"' in chunk for chunk in chunks))

    def test_pinned_inputs_snapshot_update_path_executes_without_name_error(self):
        import asyncio
        from app.api.v1.chat import _handle_pinned_skill_turn

        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)

        with patch("app.api.v1.chat.get_conn", return_value=mock_conn), \
             patch("app.api.v1.chat.execute") as mock_execute, \
             patch("app.api.v1.chat.utc_now_iso", return_value="2026-03-23T00:00:00Z"), \
             patch("app.api.v1.chat.fetch_all", return_value=[]), \
             patch("app.api.v1.chat.fetch_one", return_value={"max_seq": 0}), \
             patch("app.api.v1.chat.append_tool_result_if_absent", return_value=True), \
             patch("app.services.skill_run_service.resolve_public_run_target", return_value={
                 "skill": {"skill_id": "sk1", "skill_name": "BMI计算"},
                 "version": {"runtime_mode": "default"},
                 "can_run": True,
             }), \
             patch("app.services.skill_run_service.validate_inputs", return_value=[]), \
             patch("app.services.skill_run_service.build_pinned_skill_input_text", return_value="[CURRENT_USER_MESSAGE]\n帮我算一下BMI\n[/CURRENT_USER_MESSAGE]"), \
             patch("app.services.general_task_service.run_skill_sync", return_value={"output": "BMI=22.9"}), \
             patch("app.services.chat_inline_artifact_service.build_skill_tool_result", return_value={
                 "skill_name": "BMI计算",
                 "output": "BMI=22.9",
                 "output_format": "markdown",
             }), \
             patch("app.api.v1.chat.append_message") as mock_append:

            async def collect() -> list[str]:
                chunks: list[str] = []
                async for chunk in _handle_pinned_skill_turn(
                    session_id="s1",
                    session={"pinned_skill_id": "sk1", "pinned_inputs_json": None},
                    user_message="帮我算一下BMI",
                    pinned_inputs={"user_input": "身高175cm，体重70kg"},
                    user_id="u1",
                    is_admin=False,
                ):
                    chunks.append(chunk)
                return chunks

            chunks = asyncio.run(collect())

        self.assertTrue(mock_execute.called)
        self.assertTrue(mock_conn.commit.called)
        self.assertGreaterEqual(mock_append.call_count, 2)
        self.assertTrue(any('"finishReason": "stop"' in chunk for chunk in chunks))

    def test_pinned_skill_turn_surfaces_maintenance_message(self):
        import asyncio
        from app.api.v1.chat import _handle_pinned_skill_turn

        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)

        with patch("app.api.v1.chat.get_conn", return_value=mock_conn), \
             patch("app.services.skill_run_service.resolve_public_run_target", return_value={
                 "skill": {"skill_id": "sk1", "skill_name": "BMI计算"},
                 "version": {"runtime_mode": "default"},
                 "can_run": True,
             }), \
             patch("app.services.skill_run_service.validate_inputs", return_value=[]), \
             patch("app.services.skill_run_service.build_pinned_skill_input_text", return_value="[CURRENT_USER_MESSAGE]\n帮我算一下BMI\n[/CURRENT_USER_MESSAGE]"), \
             patch("app.services.general_task_service.run_skill_sync", side_effect=ValueError("SERVICE_UNAVAILABLE")), \
             patch("app.api.v1.chat.append_message") as mock_append:

            async def collect() -> list[str]:
                chunks: list[str] = []
                async for chunk in _handle_pinned_skill_turn(
                    session_id="s1",
                    session={"pinned_skill_id": "sk1", "pinned_inputs_json": None},
                    user_message="帮我算一下BMI",
                    pinned_inputs={"user_input": "身高175cm，体重70kg"},
                    user_id="u1",
                    is_admin=False,
                ):
                    chunks.append(chunk)
                return chunks

            chunks = asyncio.run(collect())

        self.assertGreaterEqual(mock_append.call_count, 1)
        self.assertTrue(
            any(
                call.args[3] == "⚠️ 技能执行失败: 技能运行入口正在维护中，请稍后重试。"
                for call in mock_append.call_args_list
            )
        )
        self.assertTrue(any('"finishReason": "error"' in chunk for chunk in chunks))

    def test_pinned_skill_turn_bridges_artifacts_into_tool_result(self):
        import asyncio
        from app.api.v1.chat import _handle_pinned_skill_turn

        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)
        artifact_metas = [{
            "artifact_id": "art-1",
            "title": "BMI 报告",
            "content_type": "markdown",
            "current_version": 1,
            "editable": True,
            "source_type": "job_run",
        }]

        with patch("app.api.v1.chat.get_conn", return_value=mock_conn), \
             patch("app.api.v1.chat.execute"), \
             patch("app.api.v1.chat.fetch_all", return_value=[]), \
             patch("app.api.v1.chat.fetch_one", return_value={"max_seq": 0}), \
             patch("app.api.v1.chat.list_general_run_events", return_value=[]), \
             patch("app.services.skill_run_service.resolve_public_run_target", return_value={
                 "skill": {"skill_id": "sk1", "skill_name": "BMI计算"},
                 "version": {"runtime_mode": "default"},
                 "can_run": True,
             }), \
             patch("app.services.skill_run_service.validate_inputs", return_value=[]), \
             patch("app.services.skill_run_service.build_pinned_skill_input_text", return_value="[CURRENT_USER_MESSAGE]\n帮我算一下BMI\n[/CURRENT_USER_MESSAGE]"), \
             patch("app.services.general_task_service.run_skill_sync", return_value={
                 "run_id": "run-1",
                 "output": "BMI=22.9",
             }), \
             patch("app.services.chat_inline_artifact_service.build_skill_tool_result", return_value={
                 "skill_name": "BMI计算",
                 "output": "BMI=22.9",
                 "output_format": "markdown",
                 "run_id": "run-1",
             }), \
             patch("app.services.chat_inline_artifact_service.bridge_run_artifacts_to_session", return_value=artifact_metas) as mock_bridge, \
             patch("app.api.v1.chat.append_tool_result_if_absent") as mock_append_tool_result, \
             patch("app.api.v1.chat.append_message"):

            async def collect() -> list[str]:
                chunks: list[str] = []
                async for chunk in _handle_pinned_skill_turn(
                    session_id="s1",
                    session={"pinned_skill_id": "sk1", "pinned_inputs_json": None},
                    user_message="帮我算一下BMI",
                    pinned_inputs={"user_input": "身高175cm，体重70kg"},
                    user_id="u1",
                    is_admin=False,
                ):
                    chunks.append(chunk)
                return chunks

            chunks = asyncio.run(collect())

        mock_bridge.assert_called_once()
        bridge_kwargs = mock_bridge.call_args.kwargs
        self.assertEqual(bridge_kwargs["session_id"], "s1")
        self.assertEqual(bridge_kwargs["user_id"], "u1")
        self.assertEqual(bridge_kwargs["run_id"], "run-1")
        self.assertEqual(bridge_kwargs["skill_name"], "BMI计算")

        tool_result_json = mock_append_tool_result.call_args.args[3]
        parsed = json.loads(tool_result_json)
        self.assertEqual(parsed["artifact_metas"], artifact_metas)
        self.assertTrue(any('"finishReason": "stop"' in chunk for chunk in chunks))


class TestPinnedSkillSessionRecovery(unittest.TestCase):
    def test_compute_run_age_seconds_uses_iso_string_timestamps(self):
        from datetime import datetime, timezone

        from app.api.v1.chat import _compute_run_age_seconds

        age_seconds = _compute_run_age_seconds(
            {"started_at": "2026-03-25T00:00:04+00:00", "created_at": "2026-03-25T00:00:00+00:00"},
            now=datetime(2026, 3, 25, 0, 10, 5, tzinfo=timezone.utc),
        )

        self.assertEqual(age_seconds, 601)

    def test_compute_run_idle_seconds_prefers_latest_event_timestamp(self):
        from datetime import datetime, timezone

        from app.api.v1.chat import _compute_run_idle_seconds

        conn = MagicMock()
        with patch(
            "app.api.v1.chat.fetch_one",
            return_value={"created_at": "2026-03-25T00:09:55+00:00"},
        ):
            idle_seconds = _compute_run_idle_seconds(
                conn,
                {
                    "run_id": "run-1",
                    "started_at": "2026-03-25T00:00:04+00:00",
                    "created_at": "2026-03-25T00:00:00+00:00",
                },
                now=datetime(2026, 3, 25, 0, 10, 5, tzinfo=timezone.utc),
            )

        self.assertEqual(idle_seconds, 10)

    def test_build_session_run_progress_by_tool_call_keeps_pending_and_latest_terminal(self):
        from app.api.v1.chat import _build_session_run_progress_by_tool_call

        conn = MagicMock()
        session = {
            "session_id": "s1",
            "user_id": "u1",
        }
        tool_calls = [
            {
                "message_id": "m1",
                "tool_call_id": "tc-old",
                "tool_name": "run_skill",
                "created_at": "2026-03-25T00:00:00+00:00",
                "seq": 1,
                "has_result": True,
            },
            {
                "message_id": "m2",
                "tool_call_id": "tc-latest-terminal",
                "tool_name": "run_skill",
                "created_at": "2026-03-25T00:02:00+00:00",
                "seq": 2,
                "has_result": True,
            },
            {
                "message_id": "m3",
                "tool_call_id": "tc-pending",
                "tool_name": "run_skill",
                "created_at": "2026-03-25T00:04:00+00:00",
                "seq": 3,
                "has_result": False,
            },
        ]
        candidate_runs = [
            {
                "run_id": "run-old",
                "status": "success",
                "runtime_mode": "deep_agent",
                "created_at": "2026-03-25T00:00:01+00:00",
                "started_at": "2026-03-25T00:00:01+00:00",
                "ended_at": "2026-03-25T00:00:30+00:00",
                "duration_ms": 29000,
                "error_text": None,
                "output": "",
                "output_artifacts_json": None,
                "warnings_json": None,
                "options_json": '{"chat_session_id":"s1"}',
            },
            {
                "run_id": "run-latest-terminal",
                "status": "failed",
                "runtime_mode": "deep_agent",
                "created_at": "2026-03-25T00:02:01+00:00",
                "started_at": "2026-03-25T00:02:01+00:00",
                "ended_at": "2026-03-25T00:02:45+00:00",
                "duration_ms": 44000,
                "error_text": "boom",
                "output": "",
                "output_artifacts_json": None,
                "warnings_json": None,
                "options_json": '{"chat_session_id":"s1"}',
            },
            {
                "run_id": "run-pending",
                "status": "running",
                "runtime_mode": "deep_agent",
                "created_at": "2026-03-25T00:04:01+00:00",
                "started_at": "2026-03-25T00:04:01+00:00",
                "ended_at": None,
                "duration_ms": None,
                "error_text": None,
                "output": "",
                "output_artifacts_json": None,
                "warnings_json": None,
                "options_json": '{"chat_session_id":"s1"}',
            },
        ]

        with patch("app.api.v1.chat.fetch_all", side_effect=[tool_calls, candidate_runs]), \
             patch("app.api.v1.chat.list_general_run_events", side_effect=[
                 [{"seq": 10, "label": "旧完成"}],
                 [{"seq": 20, "label": "最近失败"}],
                 [{"seq": 30, "label": "执行中"}],
             ]):
            progress = _build_session_run_progress_by_tool_call(conn, session)

        self.assertEqual(set(progress.keys()), {"tc-latest-terminal", "tc-pending"})
        self.assertEqual(progress["tc-latest-terminal"]["runId"], "run-latest-terminal")
        self.assertEqual(progress["tc-latest-terminal"]["status"], "failed")
        self.assertEqual(progress["tc-latest-terminal"]["events"][0]["seq"], 20)
        self.assertEqual(progress["tc-pending"]["runId"], "run-pending")
        self.assertEqual(progress["tc-pending"]["status"], "running")
        self.assertEqual(progress["tc-pending"]["events"][0]["seq"], 30)

    def test_list_session_run_skill_tool_calls_includes_default_agent(self):
        from app.api.v1.chat import _list_session_run_skill_tool_calls

        row = {
            "message_id": "m1",
            "tool_call_id": "tc-default-agent",
            "tool_name": "default_agent",
            "created_at": "2026-06-24T00:00:00+00:00",
            "seq": 1,
            "has_result": False,
        }
        with patch("app.api.v1.chat.fetch_all", return_value=[row]) as mock_fetch:
            tool_calls = _list_session_run_skill_tool_calls(MagicMock(), "s1")

        query = mock_fetch.call_args.args[1]
        self.assertIn("'default_agent'", query)
        self.assertEqual(tool_calls[0]["tool_call_id"], "tc-default-agent")
        self.assertEqual(tool_calls[0]["tool_name"], "default_agent")

    def test_list_session_general_runs_reads_chat_tool_rows_from_general_runs(self):
        from app.api.v1.chat import _list_session_general_runs

        conn = MagicMock()
        candidate_runs = [
            {
                "run_id": "run-chat",
                "status": "running",
                "runtime_mode": "deep_agent",
                "created_at": "2026-03-25T00:04:01+00:00",
                "started_at": "2026-03-25T00:04:01+00:00",
                "ended_at": None,
                "duration_ms": None,
                "error_text": None,
                "output": "",
                "output_artifacts_json": None,
                "warnings_json": None,
                "options_json": '{"_source":"chat_tool","chat_session_id":"s1"}',
                "last_heartbeat_at": None,
            },
            {
                "run_id": "run-other-session",
                "status": "running",
                "runtime_mode": "deep_agent",
                "created_at": "2026-03-25T00:04:02+00:00",
                "started_at": "2026-03-25T00:04:02+00:00",
                "ended_at": None,
                "duration_ms": None,
                "error_text": None,
                "output": "",
                "output_artifacts_json": None,
                "warnings_json": None,
                "options_json": '{"_source":"chat_tool","chat_session_id":"s2"}',
                "last_heartbeat_at": None,
            },
        ]

        with patch("app.api.v1.chat.fetch_all", return_value=candidate_runs) as mock_fetch_all:
            runs = _list_session_general_runs(
                conn,
                session_id="s1",
                user_id="u1",
                oldest_created_at="2026-03-25T00:04:00+00:00",
            )

        query = mock_fetch_all.call_args[0][1]
        self.assertIn("FROM general_runs gr", query)
        self.assertNotIn("production_skill_runs_view", query)
        self.assertEqual([run["run_id"] for run in runs], ["run-chat"])

    def test_fetch_runs_for_session_reads_chat_tool_rows_from_general_runs(self):
        from app.api.v1.chat import _fetch_runs_for_session

        conn = MagicMock()
        candidate_runs = [
            {
                "run_id": "run-chat",
                "skill_id": "sk-1",
                "status": "success",
                "duration_ms": 1200,
                "output_artifacts_json": "[]",
                "error_text": None,
                "created_at": "2026-03-25T00:04:01+00:00",
                "skill_snapshot_json": None,
                "runtime_mode": "deep_agent",
                "workflow_trace_json": None,
                "options_json": '{"_source":"chat_tool","chat_session_id":"s1"}',
            },
            {
                "run_id": "run-other-session",
                "skill_id": "sk-1",
                "status": "success",
                "duration_ms": 1300,
                "output_artifacts_json": "[]",
                "error_text": None,
                "created_at": "2026-03-25T00:04:02+00:00",
                "skill_snapshot_json": None,
                "runtime_mode": "deep_agent",
                "workflow_trace_json": None,
                "options_json": '{"_source":"chat_tool","chat_session_id":"s2"}',
            },
        ]

        with patch("app.api.v1.chat.fetch_all", return_value=candidate_runs) as mock_fetch_all:
            runs = _fetch_runs_for_session(conn, "s1")

        query = mock_fetch_all.call_args[0][1]
        self.assertIn("FROM general_runs gr", query)
        self.assertNotIn("production_skill_runs_view", query)
        self.assertEqual([run["run_id"] for run in runs], ["run-chat"])

    def test_api_get_session_includes_run_progress_mapping(self):
        from app.api.v1.chat import api_get_session
        from app.schemas.auth import CurrentUser

        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)
        session = {
            "session_id": "s1",
            "title": "T",
            "user_id": "u1",
            "status": "active",
            "message_count": 1,
            "created_at": "2026-03-25T00:00:00+00:00",
            "updated_at": "2026-03-25T00:00:01+00:00",
            "metrics_json": None,
        }

        with patch("app.api.v1.chat.get_conn", return_value=mock_conn), \
             patch("app.api.v1.chat._require_session_access", return_value=session) as require_access, \
             patch("app.api.v1.chat._recover_pinned_skill_pending_tool_results"), \
             patch("app.api.v1.chat.build_session_ui_messages", return_value=[]), \
             patch("app.api.v1.chat._build_session_run_progress_by_tool_call", return_value={
                 "tc-1": {"runId": "run-1", "status": "running", "events": [{"seq": 1}]},
             }), \
             patch("app.api.v1.chat.get_settings", return_value=MagicMock(feature_chat_artifacts=False, chat_orchestration_v2=False)):
            result = api_get_session(
                "s1",
                current_user=CurrentUser(
                    user_id="admin-user",
                    role="admin",
                    display_name="Admin",
                    auth_method="debug",
                ),
            )

        self.assertEqual(require_access.call_count, 2)
        for access_call in require_access.call_args_list:
            self.assertEqual(access_call.args, (mock_conn, "s1"))
            self.assertEqual(access_call.kwargs, {
                "user_id": "admin-user",
                "is_admin": True,
            })
        self.assertEqual(result["runProgressByToolCall"]["tc-1"]["runId"], "run-1")
        self.assertEqual(result["runProgressByToolCall"]["tc-1"]["status"], "running")

    def test_recover_stale_pending_pinned_skill_run(self):
        from types import SimpleNamespace

        from app.api.v1.chat import _recover_pinned_skill_pending_tool_results

        conn = MagicMock()
        session = {
            "session_id": "s1",
            "user_id": "u1",
            "session_type": "pinned_skill",
            "pinned_skill_id": "sk1",
        }

        pending_rows = [
            {
                "message_id": "m1",
                "tool_call_id": "tc-1",
                "tool_name": "run_skill",
                "created_at": "2026-03-25T00:00:00+00:00",
            }
        ]
        candidate_runs = [
            {
                "run_id": "run-1",
                "status": "running",
                "runtime_mode": "deep_agent",
                "created_at": "2026-03-25T00:00:01+00:00",
                "started_at": "2026-03-25T00:00:01+00:00",
                "ended_at": None,
                "duration_ms": None,
                "error_text": None,
                "output": "",
                "output_artifacts_json": None,
                "warnings_json": None,
                "options_json": '{"chat_session_id":"s1"}',
            }
        ]

        with patch("app.api.v1.chat.fetch_all", side_effect=[pending_rows, candidate_runs]), \
             patch("app.api.v1.chat.fetch_one", return_value={"skill_name": "pptx-generator"}), \
             patch("app.api.v1.chat.get_settings", return_value=SimpleNamespace(llm_timeout_seconds=180, sandbox_timeout_seconds=120)), \
             patch("app.api.v1.chat._compute_run_idle_seconds", return_value=601), \
             patch("app.api.v1.chat.execute") as mock_execute, \
             patch("app.api.v1.chat.utc_now_iso", return_value="2026-03-25T00:10:05Z"), \
             patch("app.api.v1.chat.append_tool_result_if_absent", return_value=True) as mock_append, \
             patch("app.services.general_run_event_service.append_general_run_event") as mock_event, \
             patch("app.services.chat_inline_artifact_service.build_skill_tool_result", return_value={
                 "skill_name": "pptx-generator",
                 "output": "⚠️ 技能执行失败: stale pinned skill run auto-recovered after 601s inactivity timeout",
                 "output_format": "text",
                 "run_id": "run-1",
             }):
            recovered = _recover_pinned_skill_pending_tool_results(conn, session)

        self.assertEqual(recovered, 1)
        self.assertTrue(mock_execute.called)
        self.assertTrue(mock_event.called)
        self.assertTrue(mock_append.called)
        self.assertEqual(mock_append.call_args.kwargs["tool_call_id"], "tc-1")
        self.assertIn("stale pinned skill run auto-recovered", mock_append.call_args.args[3])

    def test_recover_stale_pending_pinned_skill_tool_call_without_run(self):
        from types import SimpleNamespace

        from app.api.v1.chat import _recover_pinned_skill_pending_tool_results

        conn = MagicMock()
        session = {
            "session_id": "s1",
            "user_id": "u1",
            "session_type": "pinned_skill",
            "pinned_skill_id": "sk1",
        }
        pending_rows = [
            {
                "message_id": "m1",
                "tool_call_id": "tc-1",
                "tool_name": "run_skill",
                "created_at": "2026-03-25T00:00:00+00:00",
            }
        ]

        with patch("app.api.v1.chat.fetch_all", side_effect=[pending_rows, []]), \
             patch("app.api.v1.chat.fetch_one", return_value={"skill_name": "pptx-generator"}), \
             patch("app.api.v1.chat.get_settings", return_value=SimpleNamespace(llm_timeout_seconds=180, sandbox_timeout_seconds=120)), \
             patch("app.api.v1.chat._compute_run_age_seconds", return_value=601), \
             patch("app.api.v1.chat.append_tool_result_if_absent", return_value=True) as mock_append, \
             patch("app.services.chat_inline_artifact_service.build_skill_tool_result", return_value={
                 "skill_name": "pptx-generator",
                 "output": "⚠️ 技能执行失败: stale pinned skill tool call auto-recovered after 601s without a run record",
                 "output_format": "text",
             }):
            recovered = _recover_pinned_skill_pending_tool_results(conn, session)

        self.assertEqual(recovered, 1)
        self.assertTrue(mock_append.called)
        self.assertEqual(mock_append.call_args.kwargs["tool_call_id"], "tc-1")
        self.assertIn("without a run record", mock_append.call_args.args[3])

    def test_recover_pending_pinned_skill_tool_call_without_run_skips_when_recent(self):
        from types import SimpleNamespace

        from app.api.v1.chat import _recover_pinned_skill_pending_tool_results

        conn = MagicMock()
        session = {
            "session_id": "s1",
            "user_id": "u1",
            "session_type": "pinned_skill",
            "pinned_skill_id": "sk1",
        }
        pending_rows = [
            {
                "message_id": "m1",
                "tool_call_id": "tc-1",
                "tool_name": "run_skill",
                "created_at": "2026-03-25T00:00:00+00:00",
            }
        ]

        with patch("app.api.v1.chat.fetch_all", side_effect=[pending_rows, []]), \
             patch("app.api.v1.chat.fetch_one", return_value={"skill_name": "pptx-generator"}), \
             patch("app.api.v1.chat.get_settings", return_value=SimpleNamespace(llm_timeout_seconds=180, sandbox_timeout_seconds=120)), \
             patch("app.api.v1.chat._compute_run_age_seconds", return_value=10), \
             patch("app.api.v1.chat.append_tool_result_if_absent") as mock_append:
            recovered = _recover_pinned_skill_pending_tool_results(conn, session)

        self.assertEqual(recovered, 0)
        mock_append.assert_not_called()

    def test_recover_running_pinned_skill_run_skips_when_recent_progress_exists(self):
        from types import SimpleNamespace

        from app.api.v1.chat import _recover_pinned_skill_pending_tool_results

        conn = MagicMock()
        session = {
            "session_id": "s1",
            "user_id": "u1",
            "session_type": "pinned_skill",
            "pinned_skill_id": "sk1",
        }

        pending_rows = [
            {
                "message_id": "m1",
                "tool_call_id": "tc-1",
                "tool_name": "run_skill",
                "created_at": "2026-03-25T00:00:00+00:00",
            }
        ]
        candidate_runs = [
            {
                "run_id": "run-1",
                "status": "running",
                "runtime_mode": "deep_agent",
                "created_at": "2026-03-25T00:00:01+00:00",
                "started_at": "2026-03-25T00:00:01+00:00",
                "ended_at": None,
                "duration_ms": None,
                "error_text": None,
                "output": "",
                "output_artifacts_json": None,
                "warnings_json": None,
                "options_json": '{"chat_session_id":"s1"}',
            }
        ]

        with patch("app.api.v1.chat.fetch_all", side_effect=[pending_rows, candidate_runs]), \
             patch("app.api.v1.chat.fetch_one", return_value={"skill_name": "pptx-generator"}), \
             patch("app.api.v1.chat.get_settings", return_value=SimpleNamespace(llm_timeout_seconds=180, sandbox_timeout_seconds=120)), \
             patch("app.api.v1.chat._compute_run_idle_seconds", return_value=10), \
             patch("app.api.v1.chat.execute") as mock_execute, \
             patch("app.api.v1.chat.append_tool_result_if_absent") as mock_append, \
             patch("app.services.general_run_event_service.append_general_run_event") as mock_event:
            recovered = _recover_pinned_skill_pending_tool_results(conn, session)

        self.assertEqual(recovered, 0)
        mock_execute.assert_not_called()
        mock_append.assert_not_called()
        mock_event.assert_not_called()

    def test_controlled_pi_document_context_is_owned_by_native_runtime_only_when_bound(self):
        from app.api.v1.chat import _classify_chat_message_ingress

        base = {
            "runtime_kind": "pi_v1",
            "session_type": "chat",
            "pinned_skill_id": None,
            "document_context_json": '{"context_type":"controlled_document_scope_qa"}',
        }
        self.assertEqual("unsupported", _classify_chat_message_ingress(base))
        bound = {
            **base,
            "controlled_publication_contract_json": {"schema_version": "test"},
            "controlled_publication_contract_hash": "sha256:test",
            "controlled_publication_enrolled_at": "2026-09-07T00:00:00Z",
        }
        self.assertEqual("pi_ordinary", _classify_chat_message_ingress(bound))

    def test_doctor_contract_accepts_bound_explanation_mode(self):
        from app.api.v1.chat import _controlled_output_mode_for_dispatch
        from app.services.agent_controlled_excerpt_contract_service import (
            CONTRACT_VERSION,
            DOCTOR_TEST_CONTRACT_VERSION,
            LEGACY_CONTRACT_VERSION,
        )

        self.assertEqual(
            "explanation",
            _controlled_output_mode_for_dispatch(
                {"contract_version": DOCTOR_TEST_CONTRACT_VERSION}, "explanation"
            ),
        )
        self.assertEqual(
            "excerpt",
            _controlled_output_mode_for_dispatch(
                {"contract_version": CONTRACT_VERSION}, None
            ),
        )
        with self.assertRaisesRegex(
            ValueError, "agent_controlled_delivery_mode_unsupported"
        ):
            _controlled_output_mode_for_dispatch(
                {"contract_version": LEGACY_CONTRACT_VERSION}, "explanation"
            )

    def test_doctor_v13_resolves_the_requested_delivery_mode(self):
        from app.api.v1.chat import _controlled_output_mode_for_dispatch
        from app.services.agent_controlled_excerpt_contract_service import (
            DOCTOR_TEST_CONTRACT_VERSION,
        )

        contract = {"contract_version": DOCTOR_TEST_CONTRACT_VERSION}
        self.assertEqual(
            "explanation",
            _controlled_output_mode_for_dispatch(contract, "explanation"),
        )
        self.assertEqual(
            "excerpt",
            _controlled_output_mode_for_dispatch(contract, None),
        )

    def test_unbound_contract_rejects_a_requested_delivery_mode(self):
        from app.api.v1.chat import _controlled_output_mode_for_dispatch

        with self.assertRaisesRegex(
            ValueError, "agent_controlled_delivery_mode_unsupported"
        ):
            _controlled_output_mode_for_dispatch(
                {"contract_version": "default-agent-document-excerpt/v1"},
                "explanation",
            )


class TestControlledPublicationExport(unittest.TestCase):
    @staticmethod
    def _user():
        from app.schemas.auth import CurrentUser

        return CurrentUser(
            user_id="owner",
            role="member",
            display_name="owner",
            auth_method="test",
        )

    def _call(self, *, persisted_body: str):
        from contextlib import nullcontext

        from app.api.v1 import chat as chat_api

        publication = {
            "schema_version": "document-source-excerpt-publication/v3",
            "mode": "controlled_full_unit_excerpt",
            "status": "published",
            "body_markdown": "已审核的公开正文",
            "publication_hash": "sha256:" + "a" * 64,
            "excerpts": [{"source_ref": "sha256:" + "b" * 64}],
        }
        guarded = {"publication": publication}
        conn = MagicMock()
        with (
            patch.object(chat_api, "get_conn", return_value=nullcontext(conn)),
            patch.object(
                chat_api,
                "_require_session_access",
                return_value={"session_id": "s1", "user_id": "owner"},
            ),
            patch.object(
                chat_api,
                "fetch_one",
                return_value={
                    "content": persisted_body,
                    "artifact_json": json.dumps(
                        {"controlled_excerpt_publication": publication}
                    ),
                },
            ),
            patch(
                "app.services.agent_controlled_excerpt_contract_service.load_controlled_publication_contract",
                return_value={"document_context": {"context_type": "controlled_document_scope_qa"}},
            ),
            patch(
                "app.services.document_source_quote_publication_service.validate_controlled_excerpt_result_for_commit",
                return_value=guarded,
            ) as validate,
            patch(
                "app.services.document_source_quote_publication_service.revalidate_controlled_excerpt_sources_for_commit",
                return_value=guarded,
            ) as revalidate,
        ):
            response = chat_api.api_export_controlled_publication(
                "s1", "m1", current_user=self._user()
            )
        return response, publication, validate, revalidate

    def test_exports_only_the_exact_committed_revalidated_body(self):
        response, publication, validate, revalidate = self._call(
            persisted_body="已审核的公开正文"
        )
        self.assertEqual(publication["body_markdown"].encode(), response.body)
        self.assertEqual(
            publication["publication_hash"], response.headers["x-publication-hash"]
        )
        validate.assert_called_once()
        revalidate.assert_called_once()

    def test_rejects_when_db_message_does_not_match_publication(self):
        from fastapi import HTTPException

        with self.assertRaises(HTTPException) as ctx:
            self._call(persisted_body="被替换的正文")
        self.assertEqual(409, ctx.exception.status_code)
        self.assertEqual("controlled_publication_invalid", ctx.exception.detail)


if __name__ == "__main__":
    unittest.main()
