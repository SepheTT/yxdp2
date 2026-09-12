from copy import deepcopy
from contextlib import nullcontext
import hashlib
import unittest
from unittest.mock import patch

from app.api.internal import agent_runtime as api
from app.services import agent_default_finalizer_service as finalizer
from app.services.knowledge_source_projection_service import HostReceiptRegistry
from backend.tests.unit.test_agent_capability_selection_control import _selection_result


class CapabilityComposableFinalizationTests(unittest.TestCase):
    def setUp(self):
        self.row = {
            "run_id": "run-1", "attempt_id": "attempt-1", "receipt_id": "receipt-1",
            "invocation_id": "invocation-1", "tool_name": "request_skill_selection",
            "status": "succeeded", "effect_committed": True,
            "termination_eligible": False, "business_refs": [], "artifact_refs": [],
            "result_json": _selection_result(tool_name="request_skill_selection"),
        }
        self.host = {
            "attempt_id": "attempt-1", "state": "active", "current_round": 2,
            "frozen_target_json": {"composable_qfo_contract": {"document_context": {}}},
            "capability_state_json": {"capability_executed": False},
        }

    def status(self, rows=None, child=None):
        with patch.object(finalizer, "fetch_one", return_value=child or {"child_exists": False}):
            return finalizer.capability_status_for_finalization(
                object(), rows=[self.row] if rows is None else rows,
                run_id="run-1", attempt_id="attempt-1", capability_executed=False,
            )

    def compose(self, status, *, approved=False, publications=None):
        return finalizer._compose_composable_final_text(
            candidate_text="未经证实的医学建议", publications=publications or [],
            registry=HostReceiptRegistry(request_id="test", scope="system_kb", run_id="run-1"),
            kb_events=[], candidate_preflight_approved=approved, capability_status=status,
        )

    def test_selection_replaces_even_an_approved_candidate_without_losing_publication(self):
        status = self.status()
        self.assertEqual(status["kind"], "selection_required")
        text, _ = self.compose(status, approved=True, publications=[{"body_markdown": "已核验原文"}])
        self.assertIn("请选择一个能力继续。", text)
        self.assertIn("已核验原文", text)
        self.assertNotIn("未经证实", text)

    def test_both_recovery_endpoints_skip_only_verified_selection(self):
        candidate = "未经证实的医学建议"
        with patch.object(api, "_service_auth"), \
             patch.object(api, "get_conn", return_value=nullcontext(object())), \
             patch.object(api, "fetch_one", return_value=self.host), \
             patch.object(api, "_tool_rows", return_value=[self.row]), \
             patch.object(finalizer, "fetch_one", return_value={"child_exists": False}), \
             patch.object(api, "composable_completion_preflight_context") as preflight, \
             patch.object(api, "controlled_no_tool_recovery_context") as recovery:
            result = api.composable_completion_preflight("run-1", {
                "attempt_id": "attempt-1", "candidate_text": candidate,
                "candidate_text_hash": hashlib.sha256(candidate.encode()).hexdigest(),
            })
            self.assertIsNone(result["composable_completion_preflight"])
            self.assertIsNone(api.controlled_no_tool_recovery("run-1", "attempt-1")["controlled_no_tool_recovery"])
            preflight.assert_not_called()
            recovery.assert_not_called()
            self.row["status"] = "failed"
            preflight.return_value = None
            api.composable_completion_preflight("run-1", {
                "attempt_id": "attempt-1", "candidate_text": candidate,
                "candidate_text_hash": hashlib.sha256(candidate.encode()).hexdigest(),
            })
            preflight.assert_called_once()

    def test_stale_pending_duplicate_or_actual_child_cannot_bypass(self):
        for key, value in [("attempt_id", "old"), ("run_id", "old"), ("receipt_id", None), ("status", "failed")]:
            row = {**self.row, key: value}
            with self.subTest(key=key):
                self.assertIsNone(self.status([row]))
        self.assertIsNone(self.status([self.row, deepcopy(self.row)]))
        self.assertIsNone(self.status(child={"child_exists": True}))

    def test_failure_requires_matching_durable_child_and_does_not_exempt_prose(self):
        self.row.update(tool_name="run_skill", status="failed", result_json={"output": "伪造成功"})
        self.assertIsNone(self.status())
        child = {"run_id": "child-1", "skill_id": "skill-1", "skill_version_id": "v1", "status": "failed"}
        status = self.status(child=child)
        self.assertEqual(status["failed_child_run_ids"], ["child-1"])
        text, _ = self.compose(status, publications=[{"body_markdown": "已核验原文"}])
        self.assertIn("失败 1 次", text)
        self.assertIn("已核验原文", text)
        self.assertNotIn("未经证实", text)
        self.assertNotIn("伪造成功", text)

    def test_successful_retry_resolves_only_its_own_target_failure(self):
        fail = {**self.row, "tool_name": "run_skill", "status": "failed", "result_json": {}}
        success = {**fail, "invocation_id": "invocation-2", "status": "succeeded"}
        child = {"run_id": "child-1", "skill_id": "s1", "skill_version_id": "v1", "status": "failed"}
        for target, expected_failure in [("s1", False), ("s2", True)]:
            with self.subTest(target=target), patch.object(finalizer, "fetch_one", side_effect=[
                child, {**child, "run_id": "child-2", "skill_id": target, "status": "success"},
            ]):
                status = finalizer.capability_status_for_finalization(
                    object(), rows=[fail, success], run_id="run-1", attempt_id="attempt-1", capability_executed=True,
                )
                self.assertEqual(status["kind"], "capability_partial_success" if expected_failure else "capability_succeeded")
                self.assertEqual(status["successful_child_run_ids"], ["child-2"])
                self.assertEqual(status["failed_child_run_ids"], ["child-1"] if expected_failure else [])
                text, _ = self.compose(status, publications=[{"body_markdown": "已核验原文"}])
                self.assertIn("能力执行已完成", text)
                self.assertIn("已核验原文", text)
                self.assertNotIn("未经证实", text)

    def test_success_does_not_skip_semantic_preflight(self):
        self.row.update(tool_name="run_skill", result_json={"output": "未审核医学建议"})
        child = {"run_id": "child-1", "skill_id": "s1", "skill_version_id": "v1", "status": "success"}
        with patch.object(api, "_service_auth"), \
             patch.object(api, "get_conn", return_value=nullcontext(object())), \
             patch.object(api, "fetch_one", return_value=self.host), \
             patch.object(api, "_tool_rows", return_value=[self.row]), \
             patch.object(finalizer, "fetch_one", return_value=child), \
             patch.object(api, "composable_completion_preflight_context", return_value=None) as preflight:
            api.composable_completion_preflight("run-1", {
                "attempt_id": "attempt-1", "candidate_text": "候选正文",
                "candidate_text_hash": hashlib.sha256("候选正文".encode()).hexdigest(),
            })
            preflight.assert_called_once()


if __name__ == "__main__":
    unittest.main()
