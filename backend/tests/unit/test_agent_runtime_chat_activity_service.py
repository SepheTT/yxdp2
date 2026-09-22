from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from unittest import TestCase
from unittest.mock import MagicMock, patch

from app.services.agent_runtime_chat_activity_service import _tool_action, project_pi_chat_activity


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
    def test_terminal_revision_failure_explains_cause_without_changing_completion(self):
        for kind, pub_status, specific in [
            ("agent_controlled_revision_no_progress", "selection_invalid", True),
            ("agent_controlled_revision_no_progress", "published", False),
            ("source_version_changed", "selection_invalid", False),
            (None, "selection_invalid", False),
        ]:
            with self.subTest(kind=kind, status=pub_status):
                row = invocation("revision", "")
                row.update(tool_name="document_source_quote", args_json={"action": "revise"},
                    result_json={"publication_result": {"publication": {"status": pub_status, "publication_hash": "bound-publication"},
                        "retrieval_meta": {"failure_kind": kind}}})
                final = {"created_at": NOW, "artifact_projection_json": {
                    "composable_response_parts": {"answer_outcome": "execution_failed", "publication_hashes": ["bound-publication"]}}}
                original = json.dumps(row, default=str, sort_keys=True)
                with patch("app.services.agent_runtime_chat_activity_service.fetch_one",
                    side_effect=[host(state="terminal"), final, {"qualified": True, "created_at": NOW}]), patch(
                    "app.services.agent_runtime_chat_activity_service.fetch_all", return_value=[row]):
                    result = project_pi_chat_activity(MagicMock(), run_id="run-1")
                self.assertEqual(specific, "修订未形成有效" in result["actions"][-1]["summary"])
                self.assertEqual("failed", result["run_status"])
                self.assertEqual("passed", result["summary"]["verification"])
                self.assertEqual(original, json.dumps(row, default=str, sort_keys=True))

    def test_legacy_internal_failure_is_not_a_successful_source_search(self):
        row = invocation("bad-history", "")
        row.update(tool_name="document_source_quote", args_json={"action": "query"},
                   result_json={"phase": "invalid", "publication_result": {
                       "retrieval_meta": {"failure_kind": "agent_controlled_local_model_identity_invalid"}}})
        result = _tool_action(row)
        self.assertEqual("failed", result["status"])
        self.assertEqual("资料核验执行失败", result["summary"])

    def test_qualified_failure_receipt_does_not_mean_answer_succeeded(self):
        final = {"receipt_id": "final", "created_at": NOW,
                 "artifact_projection_json": {"composable_response_parts": {"answer_outcome": "execution_failed"}}}
        with patch("app.services.agent_runtime_chat_activity_service.fetch_one",
                   side_effect=[host(state="terminal"), final, {"qualified": True, "created_at": NOW}]), patch(
                   "app.services.agent_runtime_chat_activity_service.fetch_all", return_value=[]):
            result = project_pi_chat_activity(MagicMock(), run_id="run-1")
        self.assertEqual("failed", result["run_status"])
        self.assertEqual("failed", result["actions"][-1]["status"])
        self.assertEqual("资料处理执行失败，未取得可发布答案", result["actions"][-1]["summary"])
        self.assertEqual("passed", result["summary"]["verification"])

    def test_completed_receipt_does_not_hide_invalid_revision_or_rejected_review(self):
        for status in ("protocol_error_recoverable", "candidate_rejected_revision_available"):
            row = invocation("invalid", "")
            row.update(tool_name="document_source_quote", result_json={"status": status})
            projected = _tool_action(row)
            self.assertEqual("failed", projected["status"])
            self.assertIn("summary", projected)

    def test_document_actions_have_safe_titles_without_changing_lifecycle(self) -> None:
        titles = [
            ("query", "搜索授权文档"), ("find", "定位原文"),
            ("read", "阅读证据"), ("read", "阅读证据"),
            ("explain", "整理资料解释"), ("review", "核验结论与引用"),
            ("completion_review", "检查任务完成情况"),
            ("open", "阅读证据"), ("select", "整理原文摘录"),
            ("revise", "修订资料解释"), ("stop", "结束本次资料查阅"),
        ]
        rows = []
        for index, (action, _) in enumerate(titles):
            row = invocation(f"inv-{index}", "", offset=index * 3)
            row.update(tool_name="document_source_quote", args_json={
                "action": action, "query": "private-query", "unit_refs": ["private-ref"],
                "claim_text": "private-claim", "title": "untrusted-title",
            })
            rows.append(row)
        with patch(
            "app.services.agent_runtime_chat_activity_service.fetch_one",
            side_effect=[host(), None, None],
        ), patch(
            "app.services.agent_runtime_chat_activity_service.fetch_all", return_value=rows,
        ):
            result = project_pi_chat_activity(MagicMock(), run_id="run-1", now=NOW)
        self.assertEqual([item["title"] for item in result["actions"]], [t for _, t in titles])
        for row, item in zip(rows, result["actions"]):
            generic = _tool_action({**row, "tool_name": "unknown_tool"})
            self.assertEqual({**item, "title": generic["title"]}, generic)
        for secret in ("private-query", "private-ref", "private-claim", "untrusted-title", "must not leak"):
            self.assertNotIn(secret, json.dumps(result))

    def test_document_titles_preserve_receipt_and_running_statuses(self) -> None:
        for receipt, job, expected in (
            ("succeeded", "terminal", "success"), ("failed", "terminal", "failed"),
            ("rejected", "terminal", "failed"), ("cancelled", "terminal", "cancelled"),
            (None, "accepted", "running"), (None, "suspended_manual", "failed"),
        ):
            with self.subTest(receipt=receipt, job=job):
                row = invocation("inv-1", "")
                row.update(tool_name="document_source_quote", args_json={"action": "review"},
                           receipt_status=receipt, job_state=job)
                if receipt is None:
                    row.update(receipt_id=None, receipt_created_at=None, terminal_at=None)
                action = _tool_action(row)
                self.assertEqual(action["title"], "核验结论与引用")
                self.assertEqual(action["status"], expected)
                if receipt is None:
                    self.assertNotIn("duration_ms", action)

    def test_unknown_or_malformed_document_action_never_echoes_payload(self) -> None:
        for args in (None, [], {}, {"action": []}, {"action": {}}, {"action": True},
                     {"action": "private-unknown-action"}):
            with self.subTest(args=args):
                row = invocation("inv-1", "")
                row.update(tool_name="document_source_quote", args_json=args,
                           result_json={"action": "review", "title": "untrusted-title"})
                action = _tool_action(row)
                self.assertEqual(action["title"], "执行工具")
                self.assertNotIn("summary", action)
                self.assertNotIn("private", repr(action))
                self.assertNotIn("untrusted-title", repr(action))
        row.update(tool_name="unknown_tool", args_json={"action": "review"})
        self.assertEqual(_tool_action(row)["title"], "执行工具")

    def test_ended_without_completion_is_not_pending_or_a_failed_review_verdict(self) -> None:
        for state, requested in [("terminal", None), ("active", "failed"), ("active", "cancelled")]:
            with patch("app.services.agent_runtime_chat_activity_service.fetch_one",
                side_effect=[host(state=state), None, None, {"count": 16}]), patch(
                "app.services.agent_runtime_chat_activity_service.fetch_all", return_value=[]):
                result = project_pi_chat_activity(MagicMock(), run_id="run-1", run_status=requested, is_admin=True)
            self.assertEqual("not_completed", result["summary"]["verification"])
            self.assertEqual("not_completed", result["admin"]["verification"])
            self.assertNotEqual("running", result["run_status"])
            self.assertIsNone(result["admin"]["completion_receipt_id"])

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
            "artifact_projection_json": {"knowledge_grounding": grounding},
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
        self.assertEqual(result["actions"][-1]["summary"], "采用 1 份文献 · 来源与发布校验完成")
        self.assertEqual(result["admin"]["run_id"], "run-1")
        self.assertEqual(result["admin"]["model_calls"], 3)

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
