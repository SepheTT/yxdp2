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


class TestDefaultAgentAnswerProjection(unittest.TestCase):
    _DEFAULT_ARTIFACT_ROW = object()

    def _meta(self, **overrides):
        meta = {
            "artifact_id": "art-1",
            "title": "Default Agent 输出",
            "content_type": "text",
            "current_version": 1,
            "editable": True,
            "source_type": "job_run",
        }
        meta.update(overrides)
        return meta

    def _artifact_row(self, **overrides):
        row = {
            "artifact_id": "art-1",
            "session_id": "s1",
            "source_type": "job_run",
            "source_run_id": "run-1",
            "source_artifact_path": "medications.md",
            "content_type": "markdown",
            "current_version": 1,
            "previewable": True,
        }
        row.update(overrides)
        return row

    def _long_markdown(self) -> str:
        return "\n".join(f"| {i} | 药品{i} | 用法 |" for i in range(1, 25))

    def _rich_table_manifest(self, *, fallback_path: str = "medications.md") -> str:
        return json.dumps({
            "schema_version": "yxdp2.rich_artifact.v1",
            "producer": "default_agent",
            "primary_artifact_id": "med-table",
            "artifacts": [{
                "id": "med-table",
                "role": "primary",
                "artifact_type": "table",
                "renderer": "table.v1",
                "title": "药品清单",
                "source": {
                    "kind": "inline",
                    "spec": {
                        "columns": [
                            {"key": "name", "label": "药品", "type": "text"},
                            {"key": "dose", "label": "用法", "type": "text"},
                        ],
                        "rows": [
                            {"name": "阿司匹林", "dose": "100mg qd"},
                            {"name": "阿托伐他汀", "dose": "20mg qn"},
                        ],
                    },
                },
                "fallback": {"kind": "path", "path": fallback_path},
            }],
        }, ensure_ascii=False)

    def _project_file_backed(
        self,
        *,
        tool_result_data: dict | None = None,
        artifact_metas: list[dict] | None = None,
        artifact_row: object = _DEFAULT_ARTIFACT_ROW,
        resolved_content: str | None = None,
        run_status: str = "success",
        error_text: str = "",
        previewable: bool = True,
    ) -> dict:
        from app.api.v1.chat import project_file_backed_default_agent_answer

        output = self._long_markdown()
        payload = tool_result_data or {
            "skill_name": "助手",
            "output": output,
            "output_format": "markdown",
            "run_id": "run-1",
            "artifacts": [{"name": "medications.md", "path": "medications.md"}],
            "artifact_metas": [self._meta(content_type="markdown")],
        }
        metas = artifact_metas if artifact_metas is not None else list(payload.get("artifact_metas") or [])
        row = self._artifact_row() if artifact_row is self._DEFAULT_ARTIFACT_ROW else artifact_row
        content = resolved_content if resolved_content is not None else output

        with patch("app.services.session_artifact_service.get_artifact", return_value=row), \
             patch("app.services.session_artifact_service.is_artifact_previewable", return_value=previewable), \
             patch("app.services.session_artifact_service.get_version_row", return_value={"content_ref": "run:run-1:path:medications.md"}), \
             patch("app.services.session_artifact_service.resolve_content", return_value=content):
            return project_file_backed_default_agent_answer(
                conn=MagicMock(),
                session_id="s1",
                run_id="run-1",
                run_status=run_status,
                error_text=error_text,
                user_visible_output=str(payload.get("output") or ""),
                tool_result_data=payload,
                artifact_metas=metas,
            )

    def test_builds_metadata_only_artifact_preview_for_single_file(self):
        from app.api.v1.chat import build_default_agent_artifact_preview_metadata

        payload = {
            "run_id": "run-1",
            "skill_name": "助手",
            "artifacts": [{"name": "medications.md", "path": "medications.md"}],
        }

        event = build_default_agent_artifact_preview_metadata(
            tool_call_id="tool-1",
            run_id="run-1",
            tool_result_data=payload,
            artifact_metas=[self._meta(content_type="markdown", title="药品清单")],
        )

        self.assertIsNotNone(event)
        assert event is not None
        self.assertTrue(event["preview_id"].startswith("preview-"))
        self.assertEqual(event["artifact_path"], "medications.md")
        self.assertEqual(event["artifact_id"], "art-1")
        self.assertEqual(event["content_type"], "markdown")
        self.assertNotIn("content", event)

    def test_extracts_registered_child_files_for_chat_session_panel(self):
        from app.api.v1.chat import extract_default_agent_session_files

        result = {
            "trace": {
                "terminal_result": {
                    "terminal_reason": "child_skill_success",
                    "status": "success",
                    "child_run_id": "child-run-1",
                    "artifacts": [{
                        "name": "宇宙的意义.pptx",
                        "path": "宇宙的意义.pptx",
                        "size_bytes": 208604,
                    }],
                    "artifact_metas": [{
                        "artifact_id": "art-pptx-1",
                        "title": "宇宙的意义.pptx",
                        "content_type": "code",
                        "source_type": "job_run",
                    }],
                },
            },
        }

        self.assertEqual(extract_default_agent_session_files(result), [{
            "artifact_id": "art-pptx-1",
            "title": "宇宙的意义.pptx",
            "source_run_id": "child-run-1",
            "source_artifact_path": "宇宙的意义.pptx",
            "size_bytes": 208604,
        }])

    def test_child_files_are_not_projected_without_successful_registration(self):
        from app.api.v1.chat import extract_default_agent_session_files

        failed = {
            "trace": {
                "terminal_result": {
                    "terminal_reason": "child_skill_failed",
                    "status": "failed",
                    "child_run_id": "child-run-1",
                    "artifacts": [{"name": "partial.pptx"}],
                    "artifact_metas": [{"artifact_id": "art-partial", "source_type": "job_run"}],
                },
            },
        }
        unregistered = {
            "trace": {
                "terminal_result": {
                    "terminal_reason": "child_skill_success",
                    "status": "success",
                    "child_run_id": "child-run-2",
                    "artifacts": [{"name": "missing.pptx"}],
                    "artifact_metas": [],
                },
            },
        }

        self.assertEqual(extract_default_agent_session_files(failed), [])
        self.assertEqual(extract_default_agent_session_files(unregistered), [])

    def test_child_files_read_from_child_runs_and_fall_back_to_terminal_result(self):
        from app.api.v1.chat import extract_default_agent_session_files

        child_run = {
            "child_run_id": "child-run-9",
            "skill_id": "ppt-skill",
            "skill_name": "PPT Skill",
            "status": "success",
            "capability_outcome": "success",
            "artifacts": [{"name": "deck.pptx", "path": "deck.pptx", "size_bytes": 1024}],
            "artifact_metas": [{
                "artifact_id": "art-deck",
                "title": "deck.pptx",
                "source_type": "job_run",
            }],
        }
        expected = [{
            "artifact_id": "art-deck",
            "title": "deck.pptx",
            "source_run_id": "child-run-9",
            "source_artifact_path": "deck.pptx",
            "size_bytes": 1024,
        }]

        # New contract.
        self.assertEqual(
            extract_default_agent_session_files({"trace": {"child_runs": [child_run]}}),
            expected,
        )
        # Runs recorded before continuous orchestration still project.
        legacy = {
            "trace": {
                "terminal_result": {
                    "terminal_reason": "child_skill_success",
                    "status": "success",
                    "child_run_id": "child-run-9",
                    "artifacts": child_run["artifacts"],
                    "artifact_metas": child_run["artifact_metas"],
                },
            },
        }
        self.assertEqual(extract_default_agent_session_files(legacy), expected)
        # A failed child contributes nothing even when a sibling succeeded.
        mixed = {
            "trace": {
                "child_runs": [
                    {
                        "child_run_id": "child-run-8",
                        "status": "failed",
                        "capability_outcome": "failed",
                        "error_summary": "boom",
                    },
                    child_run,
                ]
            }
        }
        self.assertEqual(extract_default_agent_session_files(mixed), expected)

    def test_default_agent_policy_drops_dead_timeout_and_keeps_child_budget(self):
        from app.services.default_agent_chat_service import DEFAULT_AGENT_POLICY

        # The tool runtime reads `timeout_override`, never `timeout_seconds`.
        self.assertNotIn("timeout_seconds", DEFAULT_AGENT_POLICY)
        self.assertEqual(DEFAULT_AGENT_POLICY["max_child_skill_runs_per_parent"], 2)
        self.assertEqual(DEFAULT_AGENT_POLICY["max_steps"], 300)

    def test_default_agent_prompt_treats_child_result_as_observation(self):
        from app.services import default_agent_chat_service as default_agent

        prompt = default_agent._DEFAULT_AGENT_SKILL_MD
        self.assertIn("A child Skill result is an observation, not the end of the turn", prompt)
        self.assertNotIn("child success, or child failure ends tool execution", prompt)
        self.assertIn("do not reimplement the same capability with native tools", prompt)
        self.assertIn("Do not give a final answer while your own run-local tasks", prompt)

    def test_default_agent_prompt_requires_spreadsheet_continuation_validation(self):
        from app.services import default_agent_chat_service as default_agent

        prompt = default_agent._DEFAULT_AGENT_SKILL_MD
        self.assertIn("Spreadsheet and prescription-table analysis policy", prompt)
        self.assertIn("spreadsheet_profile.py", prompt)
        self.assertIn("Forward-fill", prompt)
        self.assertIn("dropna(subset=['处方号'])", prompt)
        self.assertIn("amount_validation", prompt)

        helper = default_agent._DEFAULT_AGENT_SPREADSHEET_PROFILE_PY
        self.assertIn("first_line_total", helper)
        self.assertIn("all_detail_total", helper)
        self.assertIn("continuation rows contain amounts", helper)

    def test_sidecar_fallback_filter_hides_manifest_from_bridge_payload(self):
        from app.api.v1.chat import _hide_default_agent_rich_sidecar_artifacts

        payload = {
            "artifacts": [
                {"name": "medications.md", "path": "medications.md"},
                {"name": "artifact_manifest.json", "path": "/output/artifact_manifest.json"},
            ],
        }

        hidden = _hide_default_agent_rich_sidecar_artifacts(payload, error_code="sidecar_split_failed")

        self.assertEqual(hidden, ["artifact_manifest.json"])
        self.assertEqual(payload["artifacts"], [{"name": "medications.md", "path": "medications.md"}])
        self.assertEqual(payload["rich_artifact_sidecar"]["paths"], ["artifact_manifest.json"])
        self.assertEqual(payload["rich_artifact_sidecar"]["error_codes"], ["sidecar_split_failed"])

    def test_default_agent_turn_filters_sidecar_when_split_throws_before_bridge(self):
        import asyncio
        from contextlib import nullcontext

        from app.api.v1.chat import _handle_default_agent_turn

        class FakeRequest:
            async def is_disconnected(self) -> bool:
                return False

        output = self._long_markdown()
        tool_result_payload = {
            "skill_name": "Default Agent",
            "output": output,
            "output_format": "markdown",
            "run_id": "run-1",
            "artifacts": [
                {"name": "medications.md", "path": "medications.md"},
                {"name": "artifact_manifest.json", "path": "artifact_manifest.json"},
            ],
        }
        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)

        def fake_fetch_one(_conn, query, _params=()):
            sql = str(query)
            if "MAX(seq)" in sql:
                return {"max_seq": 0}
            if "FROM general_runs" in sql:
                return {"output": output, "status": "success", "error_text": ""}
            return {}

        with patch("app.api.v1.chat.get_conn", return_value=mock_conn), \
             patch("app.api.v1.chat.fetch_all", return_value=[]), \
             patch("app.api.v1.chat.fetch_one", side_effect=fake_fetch_one), \
             patch("app.api.v1.chat.append_message"), \
             patch("app.api.v1.chat.append_tool_result_if_absent"), \
             patch("app.api.v1.chat.list_general_run_events", return_value=[]), \
             patch("app.services.system_settings_service.get_effective_llm_model", return_value="qwen3.6-27b"), \
             patch("app.services.default_agent_chat_service.ensure_default_agent_chat_skill", return_value={
                 "skill_id": "default-agent",
                 "skill_name": "Default Agent Chat",
                 "runtime_mode": "deep_agent",
             }), \
             patch("app.services.general_run_lifecycle_service.run_heartbeat_sync", return_value=nullcontext()), \
             patch("app.services.general_task_service.run_skill_sync", return_value={
                 "run_id": "run-1",
                 "status": "success",
                 "output": output,
                 "artifacts": list(tool_result_payload["artifacts"]),
             }), \
             patch("app.services.chat_inline_artifact_service.build_skill_tool_result", return_value=tool_result_payload), \
             patch("app.services.rich_artifact_manifest.split_rich_artifact_sidecar", side_effect=RuntimeError("boom")), \
             patch("app.services.chat_inline_artifact_service.bridge_run_artifacts_to_session", return_value=[]) as mock_bridge:

            async def collect() -> list[str]:
                chunks: list[str] = []
                async for chunk in _handle_default_agent_turn(
                    session_id="s1",
                    session={"session_id": "s1"},
                    user_message="请输出药品清单",
                    user_id="u1",
                    is_admin=False,
                    request=FakeRequest(),
                ):
                    chunks.append(chunk)
                return chunks

            chunks = asyncio.run(collect())

        self.assertTrue(any('"finishReason": "stop"' in chunk for chunk in chunks))
        bridge_payload = mock_bridge.call_args.kwargs["tool_result_payload"]
        paths = [artifact.get("path") or artifact.get("name") for artifact in bridge_payload.get("artifacts") or []]
        self.assertEqual(paths, ["medications.md"])
        self.assertEqual(bridge_payload["rich_artifact_sidecar"]["paths"], ["artifact_manifest.json"])
        self.assertEqual(bridge_payload["rich_artifact_sidecar"]["error_codes"], ["sidecar_split_failed"])

    def test_default_agent_turn_preserves_kb_audit_trace_in_tool_result(self):
        import asyncio
        from contextlib import nullcontext

        from app.api.v1.chat import _handle_default_agent_turn

        class FakeRequest:
            async def is_disconnected(self) -> bool:
                return False

        output = "依据：《PPI专项处方点评V0参考规则基线（药师需求，待绑定正式指南）》第 1 页"
        kb_trace = {
            "steps": [
                {
                    "step": "kb_citation_audit",
                    "returned": [{"doc_title": "PPI专项处方点评V0参考规则基线（药师需求，待绑定正式指南）", "page_no": 1}],
                    "search_count": 1,
                    "empty_count": 0,
                    "error_count": 0,
                    "cited": [{"doc_title": "PPI专项处方点评V0参考规则基线（药师需求，待绑定正式指南）", "page_no": 1}],
                    "verified": [{"doc_title": "PPI专项处方点评V0参考规则基线（药师需求，待绑定正式指南）", "page_no": 1}],
                    "stripped": [],
                    "ok": True,
                }
            ]
        }
        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)

        def fake_fetch_one(_conn, query, _params=()):
            sql = str(query)
            if "MAX(seq)" in sql:
                return {"max_seq": 0}
            if "FROM general_runs" in sql:
                return {
                    "output": output,
                    "status": "success",
                    "error_text": "",
                    "agent_trace_json": json.dumps(kb_trace, ensure_ascii=False),
                }
            return {}

        grounding = {
            "status": "used",
            "scope": "system_kb",
            "sources": [
                {
                    "source_ref": "src1-run",
                    "source_kind": "kb",
                    "document_id": "doc-1",
                    "document_name": "PPI指南.pdf",
                    "chunk_id": "chunk-1",
                    "page_no": 1,
                    "parse_run_id": "parse-1",
                    "projection_id": "projection-1",
                    "locator_kind": "chunk",
                    "excerpt": "PPI 应在早餐前服用。",
                    "evidence_text_hash": "sha256:" + "e" * 64,
                    "usage": "citation",
                    "runtime_owner": "tool_runtime",
                    "origin_run_id": "run-1",
                    "receipt_seal_version": "hmac-sha256:v1",
                    "receipt_seal": "a" * 64,
                }
            ],
        }
        append_tool_result = MagicMock()
        append_message_mock = MagicMock(return_value={"message_id": "assistant-1"})

        with patch("app.api.v1.chat.get_conn", return_value=mock_conn), \
             patch("app.api.v1.chat.fetch_all", return_value=[]), \
             patch("app.api.v1.chat.fetch_one", side_effect=fake_fetch_one), \
             patch("app.api.v1.chat.append_message", append_message_mock), \
             patch("app.api.v1.chat.append_tool_result_if_absent", append_tool_result), \
             patch("app.api.v1.chat.list_general_run_events", return_value=[]), \
             patch("app.services.system_settings_service.get_effective_llm_model", return_value="qwen3.6-27b"), \
             patch("app.services.default_agent_chat_service.ensure_default_agent_chat_skill", return_value={
                 "skill_id": "default-agent",
                 "skill_name": "Default Agent Chat",
                 "runtime_mode": "deep_agent",
             }), \
             patch("app.services.general_run_lifecycle_service.run_heartbeat_sync", return_value=nullcontext()), \
             patch("app.services.general_task_service.run_skill_sync", return_value={
                 "run_id": "run-1",
                 "status": "success",
                 "output": output,
                 "artifacts": [],
                 "knowledge_grounding": grounding,
             }), \
             patch("app.services.chat_inline_artifact_service.build_skill_tool_result", return_value={
                 "skill_name": "Default Agent",
                 "output": output,
                 "output_format": "markdown",
                 "run_id": "run-1",
                 "artifacts": [],
                 "knowledge_grounding": grounding,
             }), \
             patch("app.services.chat_inline_artifact_service.bridge_run_artifacts_to_session", return_value=[]):

            async def collect() -> list[str]:
                chunks: list[str] = []
                async for chunk in _handle_default_agent_turn(
                    session_id="s1",
                    session={"session_id": "s1"},
                    user_message="请基于知识库回答 PPI",
                    user_id="u1",
                    is_admin=False,
                    request=FakeRequest(),
                ):
                    chunks.append(chunk)
                return chunks

            chunks = asyncio.run(collect())

        self.assertTrue(any('"finishReason": "stop"' in chunk for chunk in chunks))
        tool_result_json = append_tool_result.call_args.kwargs["tool_result_json"]
        payload = json.loads(tool_result_json)
        self.assertEqual(payload["trace"]["steps"][0]["step"], "kb_citation_audit")
        self.assertEqual(payload["trace"]["steps"][0]["returned"], kb_trace["steps"][0]["returned"])
        self.assertEqual(payload["trace"]["steps"][0]["cited"], kb_trace["steps"][0]["cited"])
        assistant_call = next(
            call for call in append_message_mock.call_args_list
            if len(call.args) >= 4
            and call.args[1:3] == ("s1", "assistant")
            and call.args[3] == output
        )
        persisted_artifact = json.loads(assistant_call.kwargs["artifact_json"])
        self.assertEqual(persisted_artifact["knowledge_grounding"], grounding)
        self.assertTrue(
            any(
                '"type": "knowledge_grounding"' in chunk
                and '"message_id": "assistant-1"' in chunk
                for chunk in chunks
            )
        )

    def test_default_agent_turn_bridge_failure_keeps_draft_visible_and_marks_preview_error(self):
        import asyncio
        from contextlib import nullcontext

        from app.api.v1.chat import _handle_default_agent_turn
        from app.services.tool_runtime.rich_document_draft_tools import build_document_preview_id

        class FakeRequest:
            async def is_disconnected(self) -> bool:
                return False

        draft_text = "\n".join(f"第 {i} 段：这是桥接失败时必须保留的长草稿内容。" for i in range(1, 260))
        self.assertGreater(len(draft_text), 5000)
        tool_result_payload = {
            "skill_name": "Default Agent",
            "output": "已生成报告，最终内容见 Artifact。",
            "output_format": "markdown",
            "run_id": "run-1",
            "artifacts": [
                {"name": "medications.md", "path": "medications.md"},
                {"name": "artifact_manifest.json", "path": "artifact_manifest.json"},
            ],
        }
        sidecar_split = {
            "sidecar_artifact": {"name": "artifact_manifest.json", "path": "artifact_manifest.json"},
            "user_artifacts": [{"name": "medications.md", "path": "medications.md"}],
            "hidden_sidecar_paths": ["artifact_manifest.json"],
            "manifest_content": "{}",
            "errors": [],
        }
        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)

        def fake_fetch_one(_conn, query, _params=()):
            sql = str(query)
            if "MAX(seq)" in sql:
                return {"max_seq": 0}
            if "FROM general_runs" in sql:
                return {"output": "已生成报告，最终内容见 Artifact。", "status": "success", "error_text": ""}
            return {}

        def fake_read_artifact(_run_id, artifact):
            path = str((artifact or {}).get("path") or (artifact or {}).get("name") or "")
            if path == "medications.md":
                return draft_text
            return "{}"

        with patch("app.api.v1.chat.get_conn", return_value=mock_conn), \
             patch("app.api.v1.chat.fetch_all", return_value=[]), \
             patch("app.api.v1.chat.fetch_one", side_effect=fake_fetch_one), \
             patch("app.api.v1.chat.append_message"), \
             patch("app.api.v1.chat.append_tool_result_if_absent"), \
             patch("app.api.v1.chat.list_general_run_events", return_value=[]), \
             patch("app.services.system_settings_service.get_effective_llm_model", return_value="qwen3.6-27b"), \
             patch("app.services.default_agent_chat_service.ensure_default_agent_chat_skill", return_value={
                 "skill_id": "default-agent",
                 "skill_name": "Default Agent Chat",
                 "runtime_mode": "deep_agent",
             }), \
             patch("app.services.general_run_lifecycle_service.run_heartbeat_sync", return_value=nullcontext()), \
             patch("app.services.general_task_service.run_skill_sync", return_value={
                 "run_id": "run-1",
                 "status": "success",
                 "output": "已生成报告，最终内容见 Artifact。",
                 "artifacts": list(tool_result_payload["artifacts"]),
             }), \
             patch("app.services.chat_inline_artifact_service.build_skill_tool_result", return_value=tool_result_payload), \
             patch("app.services.rich_artifact_manifest.split_rich_artifact_sidecar", return_value=sidecar_split), \
             patch("app.api.v1.chat._read_default_agent_run_artifact_text", side_effect=fake_read_artifact), \
             patch("app.services.chat_inline_artifact_service.bridge_run_artifacts_to_session", side_effect=RuntimeError("bridge down")):

            async def collect() -> list[str]:
                chunks: list[str] = []
                async for chunk in _handle_default_agent_turn(
                    session_id="s1",
                    session={"session_id": "s1"},
                    user_message="请输出药师交接报告",
                    user_id="u1",
                    is_admin=False,
                    request=FakeRequest(),
                ):
                    chunks.append(chunk)
                return chunks

            chunks = asyncio.run(collect())

        text_chunks = [json.loads(chunk[2:].strip()) for chunk in chunks if chunk.startswith("0:")]
        self.assertTrue(text_chunks)
        final_text = text_chunks[-1]
        self.assertGreater(len(final_text), 5000)
        self.assertIn("第 200 段", final_text)
        self.assertIn("[Artifact 附加失败]", final_text)
        self.assertNotIn("[内容已截断]", final_text)
        self.assertNotIn("请在面板中查看完整内容", final_text)

        data_parts = []
        for chunk in chunks:
            if chunk.startswith("2:"):
                payload = json.loads(chunk[2:].strip())
                if isinstance(payload, list):
                    data_parts.extend(item for item in payload if isinstance(item, dict))
        preview_errors = [
            item for item in data_parts
            if item.get("type") == "artifact_preview" and item.get("phase") == "error"
        ]
        self.assertEqual(len(preview_errors), 1)
        expected_preview_id = build_document_preview_id(
            tool_call_id="default-agent-s1-1",
            run_id="run-1",
            output_path="medications.md",
        )
        self.assertEqual(preview_errors[0]["previewId"], expected_preview_id)
        self.assertEqual(preview_errors[0]["artifactPath"], "medications.md")

        finish_events = [
            item for item in data_parts
            if item.get("type") == "artifact_preview" and item.get("phase") == "finish"
        ]
        self.assertEqual(finish_events, [])

    def test_default_agent_bridge_failure_assistant_text_marks_truncation(self):
        from app.api.v1.chat import (
            _DEFAULT_AGENT_BRIDGE_FAILURE_TEXT_MAX_CHARS,
            _default_agent_bridge_failure_assistant_text,
        )

        draft_text = "甲" * (_DEFAULT_AGENT_BRIDGE_FAILURE_TEXT_MAX_CHARS + 25)

        final_text = _default_agent_bridge_failure_assistant_text(draft_text)

        self.assertIn("[内容已截断]", final_text)
        self.assertIn("[Artifact 附加失败]", final_text)
        self.assertTrue(final_text.startswith("甲" * 100))
        self.assertNotIn("请在面板中查看完整内容", final_text)

    def test_default_agent_bridge_failure_assistant_text_empty_draft(self):
        from app.api.v1.chat import _default_agent_bridge_failure_assistant_text

        final_text = _default_agent_bridge_failure_assistant_text("")

        self.assertIn("服务器未能读取草稿内容", final_text)
        self.assertNotIn("[Artifact 附加失败]", final_text)

    def test_default_agent_cancelled_run_marks_live_document_preview_cancelled(self):
        import asyncio
        from contextlib import nullcontext

        from app.api.v1.chat import _handle_default_agent_turn

        class FakeRequest:
            async def is_disconnected(self) -> bool:
                return False

        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)
        append_message = MagicMock()

        def fake_fetch_one(_conn, query, _params=()):
            sql = str(query)
            if "MAX(seq)" in sql:
                return {"max_seq": 0}
            if "FROM general_runs" in sql:
                return {"output": "", "status": "cancelled", "error_text": "user_stop"}
            return {}

        def fake_run_skill_sync(*_args, **kwargs):
            self.assertEqual(kwargs.get("model_override"), "qwen3.6-27b")
            emit = kwargs.get("transient_event_callback")
            self.assertTrue(callable(emit))
            emit({
                "type": "artifact_preview",
                "phase": "start",
                "source": "default_agent",
                "toolCallId": "default-agent-s1-1",
                "runId": "run-cancelled",
                "previewId": "preview-cancelled",
                "renderer": "document.v1",
                "title": "取消测试草稿",
                "contentType": "markdown",
                "language": "markdown",
                "artifactPath": "cancelled-report.md",
                "canAutoOpen": True,
            })
            return {
                "run_id": "run-cancelled",
                "status": "cancelled",
                "error": "user_stop",
                "output": "",
                "artifacts": [],
            }

        with patch("app.api.v1.chat.get_conn", return_value=mock_conn), \
             patch("app.api.v1.chat.fetch_all", return_value=[]), \
             patch("app.api.v1.chat.fetch_one", side_effect=fake_fetch_one), \
             patch("app.api.v1.chat.append_message", append_message), \
             patch("app.api.v1.chat.append_tool_result_if_absent"), \
             patch("app.api.v1.chat.list_general_run_events", return_value=[]), \
             patch("app.services.system_settings_service.get_effective_llm_model", return_value="qwen3.6-27b"), \
             patch("app.services.default_agent_chat_service.ensure_default_agent_chat_skill", return_value={
                 "skill_id": "default-agent",
                 "skill_name": "Default Agent Chat",
                 "runtime_mode": "deep_agent",
             }), \
             patch("app.services.general_run_lifecycle_service.run_heartbeat_sync", return_value=nullcontext()), \
             patch("app.services.general_task_service.run_skill_sync", side_effect=fake_run_skill_sync), \
             patch("app.services.chat_inline_artifact_service.build_skill_tool_result", return_value={
                "skill_name": "Default Agent",
                "output": "",
                "output_format": "markdown",
                "run_id": "run-cancelled",
                 "artifacts": [],
             }), \
             patch("app.services.chat_inline_artifact_service.bridge_run_artifacts_to_session", return_value=[]):

            async def collect() -> list[str]:
                chunks: list[str] = []
                async for chunk in _handle_default_agent_turn(
                    session_id="s1",
                    session={"session_id": "s1"},
                    user_message="请输出长报告",
                    user_id="u1",
                    is_admin=False,
                    request=FakeRequest(),
                ):
                    chunks.append(chunk)
                return chunks

            chunks = asyncio.run(collect())

        data_parts = []
        for chunk in chunks:
            if chunk.startswith("2:"):
                payload = json.loads(chunk[2:].strip())
                if isinstance(payload, list):
                    data_parts.extend(item for item in payload if isinstance(item, dict))

        cancelled_events = [
            item for item in data_parts
            if item.get("type") == "artifact_preview" and item.get("phase") == "cancelled"
        ]
        self.assertEqual(len(cancelled_events), 1)
        self.assertEqual(cancelled_events[0]["previewId"], "preview-cancelled")
        self.assertEqual(cancelled_events[0]["artifactPath"], "cancelled-report.md")
        self.assertEqual(cancelled_events[0]["status"], "cancelled")
        finish_events = [
            item for item in data_parts
            if item.get("type") == "artifact_preview" and item.get("phase") == "finish"
        ]
        self.assertEqual(finish_events, [])
        text_chunks = [json.loads(chunk[2:].strip()) for chunk in chunks if chunk.startswith("0:")]
        self.assertEqual(text_chunks[-1], "已取消，已停止后续执行。")
        self.assertNotIn("执行完成", text_chunks[-1])
        persisted_assistant_texts = [
            call.args[3]
            for call in append_message.call_args_list
            if len(call.args) >= 4 and call.args[2] == "assistant"
        ]
        self.assertEqual(persisted_assistant_texts[-1], text_chunks[-1])

    def test_artifact_preview_metadata_rejects_ambiguous_or_non_preview_files(self):
        from app.api.v1.chat import build_default_agent_artifact_preview_metadata

        base_payload = {
            "run_id": "run-1",
            "skill_name": "助手",
            "artifacts": [{"name": "medications.md", "path": "medications.md"}],
        }

        self.assertIsNone(build_default_agent_artifact_preview_metadata(
            tool_call_id="tool-1",
            run_id="run-1",
            tool_result_data={**base_payload, "artifacts": [
                {"name": "a.md", "path": "a.md"},
                {"name": "b.md", "path": "b.md"},
            ]},
            artifact_metas=[self._meta(content_type="markdown")],
        ))
        self.assertIsNone(build_default_agent_artifact_preview_metadata(
            tool_call_id="tool-1",
            run_id="run-1",
            tool_result_data={**base_payload, "artifacts": [{"name": "table.csv", "path": "table.csv"}]},
            artifact_metas=[self._meta(content_type="markdown")],
        ))
        self.assertIsNone(build_default_agent_artifact_preview_metadata(
            tool_call_id="tool-1",
            run_id="run-1",
            tool_result_data=base_payload,
            artifact_metas=[
                self._meta(content_type="markdown"),
                self._meta(artifact_id="art-2", content_type="markdown"),
            ],
        ))
        self.assertIsNone(build_default_agent_artifact_preview_metadata(
            tool_call_id="tool-1",
            run_id="run-1",
            tool_result_data={**base_payload, "skill_name": "药学技能"},
            artifact_metas=[self._meta(content_type="markdown")],
        ))

    def test_projects_long_output_with_single_primary_artifact_meta(self):
        from app.api.v1.chat import project_default_agent_answer

        output = "\n".join(f"{i}. 药品行" for i in range(1, 25))
        tool_result_data = {
            "skill_name": "助手",
            "output": output,
            "output_format": "text",
            "run_id": "run-1",
            "artifact_metas": [self._meta()],
        }

        result = project_default_agent_answer(
            user_visible_output=output,
            tool_result_data=tool_result_data,
            artifact_metas=tool_result_data["artifact_metas"],
        )

        self.assertTrue(result["projected"])
        self.assertLess(len(result["assistant_text"]), len(output))
        self.assertEqual(tool_result_data["output"], output)
        self.assertEqual(tool_result_data["answer_projection"]["mode"], "summary_plus_artifact")
        self.assertEqual(tool_result_data["answer_projection"]["artifact_id"], "art-1")
        self.assertTrue(tool_result_data["answer_projection"]["auto_open"])

    def test_answer_surface_keeps_capability_question_inline_even_with_long_artifact_meta(self):
        from app.api.v1.chat import infer_default_agent_answer_surface, project_default_agent_answer

        output = "\n".join(f"{i}. 我可以协助整理、分析、生成内容，也可以说明能力边界。" for i in range(1, 180))
        self.assertGreater(len(output), 2000)
        tool_result_data = {
            "skill_name": "助手",
            "output": output,
            "output_format": "markdown",
            "run_id": "run-1",
            "artifact_metas": [self._meta()],
        }

        surface, reason = infer_default_agent_answer_surface(
            user_message="你还能干啥？",
            tool_result_data=tool_result_data,
        )
        tool_result_data["answer_surface"] = surface
        tool_result_data["surface_reason"] = reason
        result = project_default_agent_answer(
            user_visible_output=output,
            tool_result_data=tool_result_data,
            artifact_metas=tool_result_data["artifact_metas"],
        )

        self.assertEqual(surface, "chat_inline")
        self.assertEqual(reason, "ordinary_answer")
        self.assertFalse(result["projected"])
        self.assertNotIn("answer_projection", tool_result_data)
        self.assertEqual(result["assistant_text"], output)

    def test_answer_surface_keeps_long_ordinary_answer_inline_without_artifacts(self):
        from app.api.v1.chat import infer_default_agent_answer_surface

        output = "\n".join(f"## 第 {i} 个回答角度" for i in range(1, 30))
        surface, reason = infer_default_agent_answer_surface(
            user_message="我在宇宙中的意义是什么",
            tool_result_data={
                "skill_name": "助手",
                "output": output,
                "output_format": "markdown",
                "run_id": "run-1",
                "artifacts": [],
            },
        )

        self.assertEqual(surface, "chat_inline")
        self.assertEqual(reason, "ordinary_answer")

    def test_answer_surface_keeps_long_explicit_report_as_artifact(self):
        from app.api.v1.chat import infer_default_agent_answer_surface

        output = "\n".join(f"## 第 {i} 节" for i in range(1, 30))
        surface, reason = infer_default_agent_answer_surface(
            user_message="请把这些内容整理成一份 Markdown 报告",
            tool_result_data={
                "skill_name": "助手",
                "output": output,
                "output_format": "markdown",
                "run_id": "run-1",
                "artifacts": [],
            },
        )

        self.assertEqual(surface, "artifact")
        self.assertEqual(reason, "explicit_deliverable")

    def test_answer_surface_treats_short_explicit_file_as_deliverable(self):
        from app.api.v1.chat import infer_default_agent_answer_surface

        tool_result_data = {
            "skill_name": "助手",
            "output": "# README\n\n五行说明。",
            "output_format": "markdown",
            "run_id": "run-1",
            "artifacts": [{"name": "README.md", "path": "README.md"}],
        }

        surface, reason = infer_default_agent_answer_surface(
            user_message="生成一个 5 行 README.md",
            tool_result_data=tool_result_data,
        )

        self.assertEqual(surface, "artifact")
        self.assertEqual(reason, "explicit_deliverable")

    def test_answer_surface_treats_capability_phrased_deliverable_as_deliverable(self):
        from app.api.v1.chat import infer_default_agent_answer_surface

        cases = [
            (
                "你能帮我生成10页PPT吗？",
                {
                    "skill_name": "助手",
                    "output": "已生成 PPT。",
                    "output_format": "markdown",
                    "run_id": "run-1",
                    "artifacts": [{"name": "汇报.pptx", "path": "汇报.pptx"}],
                },
                "file_group",
            ),
            (
                "你可以给我写一个README.md吗？",
                {
                    "skill_name": "助手",
                    "output": "# README\n\n五行说明。",
                    "output_format": "markdown",
                    "run_id": "run-1",
                    "artifacts": [{"name": "README.md", "path": "README.md"}],
                },
                "artifact",
            ),
        ]

        for user_message, payload, expected_surface in cases:
            surface, reason = infer_default_agent_answer_surface(
                user_message=user_message,
                tool_result_data=payload,
            )

            self.assertEqual(surface, expected_surface, msg=user_message)
            self.assertIn(reason, {"downloadable_file", "explicit_deliverable"}, msg=user_message)

    def test_answer_surface_keeps_pure_capability_question_inline(self):
        from app.api.v1.chat import infer_default_agent_answer_surface

        surface, reason = infer_default_agent_answer_surface(
            user_message="你现在能做 PPT 了吗？",
            tool_result_data={
                "skill_name": "助手",
                "output": "可以，我能帮你规划和生成 PPT 内容。",
                "output_format": "markdown",
                "run_id": "run-1",
            },
        )

        self.assertEqual(surface, "chat_inline")
        self.assertEqual(reason, "ordinary_answer")

    def test_default_agent_turn_keeps_long_ordinary_answer_inline_without_artifact_bridge(self):
        import asyncio
        from contextlib import nullcontext

        from app.api.v1.chat import _handle_default_agent_turn

        class FakeRequest:
            async def is_disconnected(self) -> bool:
                return False

        output = "\n".join(f"## 第 {i} 个回答角度" for i in range(1, 30))
        tool_result_payload = {
            "skill_name": "Default Agent",
            "output": output,
            "output_format": "markdown",
            "run_id": "run-1",
            "artifacts": [],
        }
        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)

        def fake_fetch_one(_conn, query, _params=()):
            sql = str(query)
            if "MAX(seq)" in sql:
                return {"max_seq": 0}
            if "FROM general_runs" in sql:
                return {"output": output, "status": "success", "error_text": ""}
            return {}

        append_tool_result = MagicMock()

        with patch("app.api.v1.chat.get_conn", return_value=mock_conn), \
             patch("app.api.v1.chat.fetch_all", return_value=[]), \
             patch("app.api.v1.chat.fetch_one", side_effect=fake_fetch_one), \
             patch("app.api.v1.chat.append_message"), \
             patch("app.api.v1.chat.append_tool_result_if_absent", append_tool_result), \
             patch("app.api.v1.chat.list_general_run_events", return_value=[]), \
             patch("app.services.system_settings_service.get_effective_llm_model", return_value="qwen3.6-27b"), \
             patch("app.services.default_agent_chat_service.ensure_default_agent_chat_skill", return_value={
                 "skill_id": "default-agent",
                 "skill_name": "Default Agent Chat",
                 "runtime_mode": "deep_agent",
             }), \
             patch("app.services.general_run_lifecycle_service.run_heartbeat_sync", return_value=nullcontext()), \
             patch("app.services.general_task_service.run_skill_sync", return_value={
                 "run_id": "run-1",
                 "status": "success",
                 "output": output,
                 "artifacts": list(tool_result_payload["artifacts"]),
             }), \
             patch("app.services.chat_inline_artifact_service.build_skill_tool_result", return_value=tool_result_payload), \
             patch("app.services.rich_artifact_manifest.split_rich_artifact_sidecar", return_value={
                 "sidecar_artifact": None,
                 "user_artifacts": list(tool_result_payload["artifacts"]),
                 "hidden_sidecar_paths": [],
                 "errors": [],
             }), \
             patch("app.services.chat_inline_artifact_service.bridge_run_artifacts_to_session", return_value=[self._meta()]) as mock_bridge:

            async def collect() -> list[str]:
                chunks: list[str] = []
                async for chunk in _handle_default_agent_turn(
                    session_id="s1",
                    session={"session_id": "s1"},
                    user_message="我在宇宙中的意义是什么",
                    user_id="u1",
                    is_admin=False,
                    request=FakeRequest(),
                ):
                    chunks.append(chunk)
                return chunks

            chunks = asyncio.run(collect())

        mock_bridge.assert_not_called()
        tool_result_json = append_tool_result.call_args.kwargs["tool_result_json"]
        payload = json.loads(tool_result_json)
        self.assertEqual(payload["answer_surface"], "chat_inline")
        self.assertEqual(payload.get("artifacts"), [])
        self.assertNotIn("artifact_metas", payload)
        text_chunks = [json.loads(chunk[2:].strip()) for chunk in chunks if chunk.startswith("0:")]
        self.assertEqual(text_chunks[-1], output)

    def test_does_not_project_without_exactly_one_artifact_meta(self):
        from app.api.v1.chat import project_default_agent_answer

        output = "x" * 1300
        for metas in ([], [self._meta(), self._meta(artifact_id="art-2")]):
            tool_result_data = {
                "output": output,
                "output_format": "text",
                "artifact_metas": metas,
            }
            result = project_default_agent_answer(
                user_visible_output=output,
                tool_result_data=tool_result_data,
                artifact_metas=metas,
            )

            self.assertFalse(result["projected"])
            self.assertNotIn("answer_projection", tool_result_data)
            self.assertEqual(result["assistant_text"], output[:2000])

    def test_does_not_project_when_meta_or_payload_is_not_primary_output(self):
        from app.api.v1.chat import project_default_agent_answer

        output = "x" * 1300
        cases = [
            {"artifact_metas": [self._meta(artifact_id="")]},
            {"artifact_metas": [self._meta(source_type="ai_generated")]},
            {"artifact_metas": [self._meta(content_type="pdf")]},
            {"artifact_metas": [self._meta(content_type="html")]},
            {"artifact_metas": [self._meta()], "artifacts": [{"name": "report.txt"}]},
            {"artifact_metas": [self._meta()], "warnings": ["warning"]},
        ]
        for payload in cases:
            tool_result_data = {
                "output": output,
                "output_format": "text",
                **payload,
            }
            result = project_default_agent_answer(
                user_visible_output=output,
                tool_result_data=tool_result_data,
                artifact_metas=tool_result_data["artifact_metas"],
            )

            self.assertFalse(result["projected"])
            self.assertNotIn("answer_projection", tool_result_data)

    def test_does_not_project_short_output(self):
        from app.api.v1.chat import project_default_agent_answer

        output = "short answer"
        tool_result_data = {
            "output": output,
            "output_format": "text",
            "artifact_metas": [self._meta()],
        }

        result = project_default_agent_answer(
            user_visible_output=output,
            tool_result_data=tool_result_data,
            artifact_metas=tool_result_data["artifact_metas"],
        )

        self.assertFalse(result["projected"])
        self.assertNotIn("answer_projection", tool_result_data)
        self.assertEqual(result["assistant_text"], output)

    def test_projects_file_backed_long_output_when_artifact_content_is_reachable(self):
        output = self._long_markdown()
        tool_result_data = {
            "skill_name": "助手",
            "output": output,
            "output_format": "markdown",
            "run_id": "run-1",
            "artifacts": [{"name": "medications.md", "path": "medications.md"}],
            "artifact_metas": [self._meta(content_type="markdown")],
        }

        result = self._project_file_backed(tool_result_data=tool_result_data)

        self.assertTrue(result["projected"])
        self.assertLess(len(result["assistant_text"]), len(output))
        self.assertEqual(tool_result_data["output"], output)
        projection = tool_result_data["answer_projection"]
        self.assertEqual(projection["mode"], "file_summary_plus_artifact")
        self.assertEqual(projection["artifact_id"], "art-1")
        self.assertEqual(projection["artifact_path"], "medications.md")
        self.assertFalse(projection["auto_open"])
        self.assertNotIn("primary_artifact", projection)
        self.assertIn("medications.md", result["assistant_text"])

    def test_file_backed_projection_uses_effective_artifact_name_when_path_missing(self):
        output = self._long_markdown()
        tool_result_data = {
            "output": output,
            "output_format": "markdown",
            "run_id": "run-1",
            "artifacts": [{"name": "medications.md"}],
            "artifact_metas": [self._meta(content_type="markdown")],
        }

        result = self._project_file_backed(tool_result_data=tool_result_data)

        self.assertTrue(result["projected"])
        self.assertEqual(tool_result_data["answer_projection"]["artifact_path"], "medications.md")

    def test_file_backed_projection_requires_substantial_resolved_artifact_content(self):
        output = self._long_markdown()
        for artifact_content in ("", "# 药品清单\n\n完整内容见聊天正文。"):
            tool_result_data = {
                "output": output,
                "output_format": "markdown",
                "run_id": "run-1",
                "artifacts": [{"name": "medications.md", "path": "medications.md"}],
                "artifact_metas": [self._meta(content_type="markdown")],
            }

            result = self._project_file_backed(
                tool_result_data=tool_result_data,
                resolved_content=artifact_content,
            )

            self.assertFalse(result["projected"], msg=artifact_content)
            self.assertNotIn("answer_projection", tool_result_data, msg=artifact_content)
            self.assertEqual(result["assistant_text"], output[:2000])

    def test_file_backed_projection_rejects_ambiguous_or_unsupported_payloads(self):
        output = self._long_markdown()
        cases = [
            {"artifacts": [{"name": "a.md"}, {"name": "b.md"}]},
            {"artifact_metas": []},
            {"artifact_metas": [self._meta(source_type="ai_generated", content_type="markdown")]},
            {"artifact_metas": [self._meta(artifact_id="", content_type="markdown")]},
            {"artifact_metas": [self._meta(content_type="code")]},
            {"artifacts": [{"name": "data.csv", "path": "data.csv"}]},
            {"artifacts": [{"name": "report.html", "path": "report.html"}]},
            {"artifacts": [{"name": "report.pdf", "path": "report.pdf"}]},
            {"artifacts": [{"name": "report.bin", "path": "report.bin"}]},
            {"warnings": ["warning"]},
            {"inline_artifact": {"kind": "stored_html"}},
        ]
        for payload in cases:
            tool_result_data = {
                "output": output,
                "output_format": "markdown",
                "run_id": "run-1",
                "artifacts": [{"name": "medications.md", "path": "medications.md"}],
                "artifact_metas": [self._meta(content_type="markdown")],
                **payload,
            }

            result = self._project_file_backed(tool_result_data=tool_result_data)

            self.assertFalse(result["projected"], msg=payload)
            self.assertNotIn("answer_projection", tool_result_data, msg=payload)

    def test_file_backed_projection_rejects_unreachable_artifact_rows(self):
        output = self._long_markdown()
        row_cases = [
            None,
            self._artifact_row(session_id="other-session"),
            self._artifact_row(source_type="ai_generated"),
            self._artifact_row(source_run_id="other-run"),
            self._artifact_row(source_artifact_path="other.md"),
            self._artifact_row(content_type="code"),
        ]
        for row in row_cases:
            tool_result_data = {
                "output": output,
                "output_format": "markdown",
                "run_id": "run-1",
                "artifacts": [{"name": "medications.md", "path": "medications.md"}],
                "artifact_metas": [self._meta(content_type="markdown")],
            }

            result = self._project_file_backed(tool_result_data=tool_result_data, artifact_row=row)

            self.assertFalse(result["projected"], msg=row)
            self.assertNotIn("answer_projection", tool_result_data, msg=row)

    def test_file_backed_projection_rejects_non_previewable_or_failed_runs(self):
        output = self._long_markdown()
        cases = [
            {"previewable": False},
            {"run_status": "failed"},
            {"run_status": "cancelled"},
            {"error_text": "boom"},
        ]
        for kwargs in cases:
            tool_result_data = {
                "output": output,
                "output_format": "markdown",
                "run_id": "run-1",
                "artifacts": [{"name": "medications.md", "path": "medications.md"}],
                "artifact_metas": [self._meta(content_type="markdown")],
            }

            result = self._project_file_backed(tool_result_data=tool_result_data, **kwargs)

            self.assertFalse(result["projected"], msg=kwargs)
            self.assertNotIn("answer_projection", tool_result_data, msg=kwargs)

    def test_file_backed_projection_requires_current_version_row(self):
        from app.api.v1.chat import project_file_backed_default_agent_answer

        output = self._long_markdown()
        tool_result_data = {
            "output": output,
            "output_format": "markdown",
            "run_id": "run-1",
            "artifacts": [{"name": "medications.md", "path": "medications.md"}],
            "artifact_metas": [self._meta(content_type="markdown")],
        }

        with patch("app.services.session_artifact_service.get_artifact", return_value=self._artifact_row()), \
             patch("app.services.session_artifact_service.is_artifact_previewable", return_value=True), \
             patch("app.services.session_artifact_service.get_version_row", return_value=None), \
             patch("app.services.session_artifact_service.resolve_content") as mock_resolve:
            result = project_file_backed_default_agent_answer(
                conn=MagicMock(),
                session_id="s1",
                run_id="run-1",
                run_status="success",
                error_text="",
                user_visible_output=output,
                tool_result_data=tool_result_data,
                artifact_metas=tool_result_data["artifact_metas"],
            )

        self.assertFalse(result["projected"])
        self.assertNotIn("answer_projection", tool_result_data)
        mock_resolve.assert_not_called()

    def test_projects_valid_rich_artifact_manifest(self):
        from app.api.v1.chat import project_rich_default_agent_answer

        output = self._long_markdown()
        tool_result_data = {
            "skill_name": "助手",
            "output": output,
            "output_format": "markdown",
            "run_id": "run-1",
            "artifacts": [{"name": "medications.md", "path": "medications.md"}],
            "artifact_metas": [self._meta(content_type="markdown")],
        }
        sidecar_split = {
            "manifest_content": self._rich_table_manifest(),
            "sidecar_artifact": {"path": "artifact_manifest.json"},
            "user_artifacts": tool_result_data["artifacts"],
            "hidden_sidecar_paths": ["artifact_manifest.json"],
            "errors": [],
        }

        with patch("app.services.session_artifact_service.list_session_artifact_rows", return_value=[self._artifact_row()]), \
             patch("app.services.session_artifact_service.get_version_row", return_value={"content_ref": "run:run-1:path:medications.md"}), \
             patch("app.services.session_artifact_service.resolve_content", return_value=output), \
             patch("app.api.v1.chat._is_default_agent_session_artifact_downloadable", return_value=True):
            result = project_rich_default_agent_answer(
                conn=MagicMock(),
                session_id="s1",
                run_id="run-1",
                run_status="success",
                error_text="",
                user_visible_output=output,
                tool_result_data=tool_result_data,
                artifact_metas=tool_result_data["artifact_metas"],
                sidecar_split=sidecar_split,
            )

        self.assertTrue(result["projected"])
        projection = tool_result_data["answer_projection"]
        self.assertEqual(projection["mode"], "rich_summary_plus_artifact")
        self.assertTrue(projection["primary_artifact"])
        self.assertTrue(projection["auto_open"])
        self.assertEqual(projection["artifact_id"], "art-1")
        self.assertEqual(projection["rich_primary_id"], "med-table")
        self.assertEqual(projection["rich_artifact"]["artifact_type"], "table")
        self.assertEqual(projection["rich_artifact"]["fallback"]["artifact_id"], "art-1")
        self.assertEqual(projection["hidden_sidecar_paths"], ["artifact_manifest.json"])

    def test_rich_projection_fails_closed_when_manifest_invalid(self):
        from app.api.v1.chat import project_rich_default_agent_answer

        output = self._long_markdown()
        tool_result_data = {
            "skill_name": "助手",
            "output": output,
            "output_format": "markdown",
            "run_id": "run-1",
            "artifacts": [{"name": "medications.md", "path": "medications.md"}],
            "artifact_metas": [self._meta(content_type="markdown")],
        }
        sidecar_split = {
            "manifest_content": self._rich_table_manifest(fallback_path="missing.md"),
            "sidecar_artifact": {"path": "artifact_manifest.json"},
            "user_artifacts": tool_result_data["artifacts"],
            "hidden_sidecar_paths": ["artifact_manifest.json"],
            "errors": [],
        }

        with patch("app.services.session_artifact_service.list_session_artifact_rows", return_value=[self._artifact_row()]), \
             patch("app.services.session_artifact_service.get_version_row", return_value={"content_ref": "run:run-1:path:medications.md"}), \
             patch("app.services.session_artifact_service.resolve_content", return_value=output), \
             patch("app.api.v1.chat._is_default_agent_session_artifact_downloadable", return_value=True):
            result = project_rich_default_agent_answer(
                conn=MagicMock(),
                session_id="s1",
                run_id="run-1",
                run_status="success",
                error_text="",
                user_visible_output=output,
                tool_result_data=tool_result_data,
                artifact_metas=tool_result_data["artifact_metas"],
                sidecar_split=sidecar_split,
            )

        self.assertFalse(result["projected"])
        self.assertNotIn("answer_projection", tool_result_data)
        self.assertEqual(result["assistant_text"], output[:2000])
        self.assertEqual(tool_result_data["rich_artifact_validation"]["valid"], False)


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

        req = SendMessageRequest(content="Hello")
        self.assertEqual(req.content, "Hello")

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
        self.assertIn("session_id", result)
        # Verify SQL was executed
        conn.execute.assert_called()
        conn.commit.assert_called()

    def test_create_session_default_title(self):
        from app.services.chat_service import create_session

        conn = self._make_mock_conn()
        result = create_session(conn, user_id="user1")
        self.assertEqual(result["title"], "新对话")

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
             patch("app.api.v1.chat.get_session_messages_core", return_value=[]), \
             patch("app.api.v1.chat._build_session_run_progress_by_tool_call", return_value={
                 "tc-1": {"runId": "run-1", "status": "running", "events": [{"seq": 1}]},
             }), \
             patch("app.api.v1.chat.get_settings", return_value=MagicMock(feature_chat_artifacts=False, chat_orchestration_v2=False)), \
             patch("app.api.v1.chat.core_to_ui_messages", return_value=[]):
            result = api_get_session(
                "s1",
                current_user=CurrentUser(
                    user_id="admin-user",
                    role="admin",
                    display_name="Admin",
                    auth_method="debug",
                ),
            )

        require_access.assert_called_once_with(
            mock_conn,
            "s1",
            user_id="admin-user",
            is_admin=True,
        )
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


if __name__ == "__main__":
    unittest.main()
