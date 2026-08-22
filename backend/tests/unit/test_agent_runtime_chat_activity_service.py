from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from unittest import TestCase
from unittest.mock import MagicMock, patch

from app.services.agent_runtime_chat_activity_service import project_pi_chat_activity


NOW = datetime(2026, 8, 19, 8, 0, tzinfo=timezone.utc)


def host(**overrides):
    return {
        "runtime_run_id": "run-1",
        "attempt_id": "attempt-1",
        "state": "active",
        "state_version": 7,
        "created_at": NOW,
        "updated_at": NOW + timedelta(seconds=3),
        "terminal_at": None,
        **overrides,
    }


def invocation(invocation_id: str, query: object, *, total: object = 5, offset: int = 1):
    started = NOW + timedelta(seconds=offset)
    return {
        "invocation_id": invocation_id,
        "tool_name": "search_skill_kb",
        "args_json": {"query": query},
        "tool_batch_id": f"batch-{offset}",
        "tool_batch_index": 0,
        "invocation_created_at": started,
        "job_state": "terminal",
        "started_at": started,
        "job_updated_at": started + timedelta(seconds=2),
        "terminal_at": started + timedelta(seconds=2),
        "receipt_id": f"receipt-{offset}",
        "receipt_status": "succeeded",
        "result_json": {"total": total, "results": [{"content": "must not leak"}]},
        "receipt_created_at": started + timedelta(seconds=2),
    }


class PiChatActivityProjectionTests(TestCase):
    def test_projects_exact_run_actions_and_revision_ignores_live_clock(self) -> None:
        rows = [
            invocation("inv-1", "奥美拉唑\x00 适应证", offset=1),
            invocation("inv-2", "注射剂适应证", total=3, offset=4),
        ]
        with patch(
            "app.services.agent_runtime_chat_activity_service.fetch_one",
            side_effect=[host(), None, None, host(), None, None],
        ), patch(
            "app.services.agent_runtime_chat_activity_service.fetch_all",
            side_effect=[rows, rows],
        ):
            first = project_pi_chat_activity(MagicMock(), run_id="run-1", now=NOW + timedelta(seconds=10))
            second = project_pi_chat_activity(MagicMock(), run_id="run-1", now=NOW + timedelta(seconds=20))

        self.assertIsNotNone(first)
        self.assertEqual(first["snapshot_seq"], 7)
        self.assertEqual([item["title"] for item in first["actions"]], [
            "检索：奥美拉唑 适应证", "检索：注射剂适应证",
        ])
        self.assertEqual(first["actions"][0]["summary"], "知识库检索 · 5 条结果")
        self.assertEqual(first["revision"], second["revision"])
        self.assertNotEqual(first["duration_ms"], second["duration_ms"])
        self.assertNotIn("admin", first)
        self.assertNotIn("must not leak", repr(first))

    def test_invalid_query_and_total_are_omitted_not_invented(self) -> None:
        row = invocation("inv-1", {"unexpected": True}, total="5")
        with patch(
            "app.services.agent_runtime_chat_activity_service.fetch_one",
            side_effect=[host(), None, None],
        ), patch(
            "app.services.agent_runtime_chat_activity_service.fetch_all",
            return_value=[row],
        ):
            result = project_pi_chat_activity(MagicMock(), run_id="run-1")

        self.assertEqual(result["actions"][0]["title"], "检索知识库")
        self.assertEqual(result["actions"][0]["summary"], "知识库检索")
        self.assertNotIn("0 条", repr(result))

    def test_retrieval_status_overrides_successful_receipt_transport(self) -> None:
        degraded = invocation("inv-degraded", "玛巴洛沙韦 用法用量", total=1)
        degraded["result_json"].update({"ok": True, "retrieval_status": "degraded"})
        failed = invocation("inv-failed", "玛巴洛沙韦 体重 剂量", total=0, offset=4)
        failed["result_json"] = {
            "ok": False,
            "retrieval_status": "failed",
            "error_code": "retrieval_deadline_exceeded",
        }
        with patch(
            "app.services.agent_runtime_chat_activity_service.fetch_one",
            side_effect=[host(), None, None],
        ), patch(
            "app.services.agent_runtime_chat_activity_service.fetch_all",
            return_value=[degraded, failed],
        ):
            result = project_pi_chat_activity(MagicMock(), run_id="run-1")

        self.assertEqual(result["actions"][0]["status"], "degraded")
        self.assertIn("已使用词法结果", result["actions"][0]["summary"])
        self.assertEqual(result["actions"][1]["status"], "failed")
        self.assertEqual(result["actions"][1]["summary"], "知识库检索超时")
        self.assertNotIn("0 条结果", result["actions"][1]["summary"])

    def test_admin_projection_is_server_selected_and_completion_is_terminal(self) -> None:
        grounding = {
            "status": "used",
            "scope": "skill_kb",
            "sources": [
                {
                    "source_ref": "src1-a",
                    "source_kind": "kb",
                    "document_id": "doc-1",
                    "document_name": "说明书",
                    "chunk_id": None,
                    "page_no": 3,
                    "locator_kind": "page",
                    "excerpt": "适应证原文",
                    "usage": "citation",
                    "runtime_owner": "tool_runtime",
                    "origin_run_id": "run-1",
                }
            ],
        }
        finalization = {
            "receipt_id": "final-1",
            "artifact_projection_json": {
                "knowledge_grounding": grounding,
                "citation_validation_summary": {
                    "status": "verified",
                    "verified_source_count": 1,
                    "removed_citation_count": 0,
                    "answerability": "direct",
                },
            },
            "created_at": NOW + timedelta(seconds=5),
        }
        completion = {
            "completion_receipt_id": "completion-1",
            "qualified": True,
            "created_at": NOW + timedelta(seconds=6),
        }
        with patch(
            "app.services.agent_runtime_chat_activity_service.fetch_one",
            side_effect=[
                host(state="terminal", state_version=9, terminal_at=NOW + timedelta(seconds=6)),
                finalization,
                completion,
                {"count": 3},
            ],
        ), patch(
            "app.services.agent_runtime_chat_activity_service.fetch_all",
            return_value=[invocation("inv-1", "适应证")],
        ):
            result = project_pi_chat_activity(MagicMock(), run_id="run-1", is_admin=True)

        self.assertEqual(result["run_status"], "success")
        self.assertEqual(result["summary"]["adopted_documents"], 1)
        self.assertEqual(result["actions"][-1]["summary"], "采用 1 份文献 · 引用验证通过")
        self.assertEqual(result["admin"]["run_id"], "run-1")
        self.assertEqual(result["admin"]["model_calls"], 3)

    def test_legacy_grounding_does_not_claim_validation_without_host_summary(self) -> None:
        grounding = {
            "status": "used",
            "scope": "skill_kb",
            "sources": [{
                "source_ref": "src1-a", "source_kind": "kb", "document_id": "doc-1",
                "document_name": "说明书", "chunk_id": None, "page_no": 3,
                "locator_kind": "page", "excerpt": "适应证原文", "usage": "citation",
                "runtime_owner": "tool_runtime", "origin_run_id": "run-1",
            }],
        }
        finalization = {
            "receipt_id": "final-legacy",
            "artifact_projection_json": {"knowledge_grounding": grounding},
            "created_at": NOW + timedelta(seconds=5),
        }
        completion = {
            "completion_receipt_id": "completion-legacy", "qualified": True,
            "created_at": NOW + timedelta(seconds=6),
        }
        with patch(
            "app.services.agent_runtime_chat_activity_service.fetch_one",
            side_effect=[host(state="terminal"), finalization, completion],
        ), patch(
            "app.services.agent_runtime_chat_activity_service.fetch_all", return_value=[],
        ):
            result = project_pi_chat_activity(MagicMock(), run_id="run-1")

        self.assertEqual(result["actions"][-1]["summary"], "已绑定 1 份来源")

    def test_member_terminal_activity_omits_all_receipt_identifiers(self) -> None:
        finalization = {
            "receipt_id": "final-member-secret",
            "artifact_projection_json": {},
            "created_at": NOW + timedelta(seconds=5),
        }
        completion = {
            "completion_receipt_id": "completion-member-secret",
            "qualified": True,
            "created_at": NOW + timedelta(seconds=6),
        }
        with patch(
            "app.services.agent_runtime_chat_activity_service.fetch_one",
            side_effect=[
                host(state="terminal", state_version=9, terminal_at=NOW + timedelta(seconds=6)),
                finalization,
                completion,
            ],
        ), patch(
            "app.services.agent_runtime_chat_activity_service.fetch_all",
            return_value=[],
        ):
            result = project_pi_chat_activity(MagicMock(), run_id="run-1", is_admin=False)

        serialized = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("admin", result)
        self.assertNotIn("final-member-secret", serialized)
        self.assertNotIn("completion-member-secret", serialized)
        self.assertNotIn("finalization_receipt_id", serialized)
        self.assertNotIn("completion_receipt_id", serialized)

    def test_missing_host_has_no_guessable_snapshot(self) -> None:
        with patch("app.services.agent_runtime_chat_activity_service.fetch_one", return_value=None):
            self.assertIsNone(project_pi_chat_activity(MagicMock(), run_id="run-missing"))
