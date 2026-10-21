from copy import deepcopy
from contextlib import nullcontext
import hashlib
import unittest
from unittest.mock import patch
from app.api.internal import agent_runtime as api
from app.services import agent_default_finalizer_service as finalizer
from app.services.knowledge_source_projection_service import HostReceiptRegistry

class ChatSkillSelectionRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.row = {"run_id": "run-1", "attempt_id": "attempt-1", "receipt_id": "receipt-1", "invocation_id": "inv-1", "tool_name": "list_skills", "status": "succeeded", "effect_committed": True, "termination_eligible": False, "result_json": {"ok": True, "skills": [{"skill_id": "a", "resolved_version_id": "v1", "name": "能力甲"}, {"skill_id": "b", "resolved_version_id": "v2", "name": "能力乙"}], "total": 2, "truncated": False}}
        self.host = {"attempt_id": "attempt-1", "state": "active", "current_round": 6, "frozen_target_json": {"composable_qfo_contract": {"document_context": {}}}, "capability_state_json": {"capability_executed": False}}

    def status(self, rows=None):
        return finalizer.capability_status_for_finalization(object(), rows=[self.row] if rows is None else rows, run_id="run-1", attempt_id="attempt-1", capability_executed=False)

    def test_native_opt_out_never_emits_selection_unresolved(self):
        for result in (self.row["result_json"], {"ok": False, "truncated": True}):
            row = {**self.row, "result_json": result}
            self.assertIsNone(finalizer.capability_status_for_finalization(
                object(), rows=[row], run_id="run-1", attempt_id="attempt-1",
                capability_executed=False, native_path_user_selected=True,
            ))

    def test_failed_local_selection_has_no_receipt_but_discovery_still_yields_host_candidates(self):
        status = self.status()
        self.assertEqual(status["kind"], "selection_unresolved")
        text, _ = finalizer._compose_composable_final_text(candidate_text="未经验证的医学建议", publications=[], registry=HostReceiptRegistry(request_id="test", scope="system_kb", run_id="run-1"), kb_events=[], candidate_preflight_approved=True, capability_status=status)
        for value in ["能力甲", "能力乙", "a", "b", "尚未完成", "请选择"]: self.assertIn(value, text)
        self.assertNotIn("原文片段", text)
        self.assertNotIn("未经验证", text)

    def test_both_recovery_endpoints_do_not_redirect_unresolved_discovery(self):
        candidate = "draft"
        with patch.object(api, "_service_auth"), patch.object(api, "get_conn", return_value=nullcontext(object())), patch.object(api, "fetch_one", return_value=self.host), patch.object(api, "_tool_rows", return_value=[self.row]), patch.object(api, "composable_completion_preflight_context") as preflight, patch.object(api, "controlled_no_tool_recovery_context") as recovery:
            result = api.composable_completion_preflight("run-1", {"attempt_id": "attempt-1", "candidate_text": candidate, "candidate_text_hash": hashlib.sha256(candidate.encode()).hexdigest()})
            self.assertIsNone(result["composable_completion_preflight"])
            self.assertIsNone(api.controlled_no_tool_recovery("run-1", "attempt-1")["controlled_no_tool_recovery"])
            preflight.assert_not_called(); recovery.assert_not_called()

    def test_ordinary_qa_and_complete_empty_discovery_preserve_existing_fallback(self):
        self.assertIsNone(self.status([]))
        self.row["result_json"].update(skills=[], total=0)
        self.assertIsNone(self.status())
        with patch.object(api, "_service_auth"), patch.object(api, "get_conn", return_value=nullcontext(object())), patch.object(api, "fetch_one", return_value=self.host), patch.object(api, "_tool_rows", return_value=[]), patch.object(api, "controlled_no_tool_recovery_context", return_value={"allowed_actions": ["query"]}) as recovery:
            result = api.controlled_no_tool_recovery("run-1", "attempt-1")
            self.assertEqual(result["controlled_no_tool_recovery"]["allowed_actions"], ["query"]); recovery.assert_called_once()

    def test_stale_failed_and_missing_discovery_cannot_supply_candidates(self):
        for key, value in [("attempt_id", "old"), ("run_id", "old"), ("receipt_id", None), ("status", "failed"), ("effect_committed", False)]:
            with self.subTest(key=key): self.assertIsNone(self.status([{**self.row, key: value}]))

    def test_most_recent_discovery_wins_and_an_executed_capability_is_not_pending(self):
        empty = deepcopy(self.row); empty["result_json"].update(skills=[], total=0)
        self.assertIsNone(self.status([self.row, empty]))
        self.assertIsNone(finalizer.capability_status_for_finalization(object(), rows=[self.row], run_id="run-1", attempt_id="attempt-1", capability_executed=True))

    def test_incomplete_discovery_with_no_candidates_explains_the_gap(self):
        self.row["result_json"].update(skills=[], truncated=True)
        status = self.status()
        self.assertEqual(status["kind"], "selection_unresolved")
        self.assertIn("重新", status["text"])
        self.assertNotIn("资料结果", status["text"])

    def test_request_input_uses_the_frozen_original_request(self):
        from app.services.chat_content_work_context_service import resolve_content_source
        text = "合成住院记录医嘱" * 1800 + "点评PPI"
        result = resolve_content_source(object(), context={"schema_version": 1, "original_request": text}, content_source={"kind": "request"}, input_text="点评PPI", session_id="s", user_id="u", role="admin", launch_contract=None)
        self.assertEqual(result["input_text"], text)
        self.assertEqual(result["persisted_context"]["input_source"], "host_frozen_request")

if __name__ == "__main__": unittest.main()
