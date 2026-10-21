from contextlib import nullcontext
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from app.services import agent_default_tool_executor_service as executor
from app.services import agent_runtime_chat_adapter as adapter
from app.services.agent_controlled_excerpt_tool_service import composable_completion_preflight_context
from app.services.agent_controlled_excerpt_contract_service import DOCTOR_TEST_CONTRACT_VERSION


class ChatFileAnalysisTests(unittest.TestCase):
    def test_current_and_restored_attachments_are_staged_once_with_original_names(self):
        for restored in (False, True):
            with self.subTest(restored=restored), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                source = root / "source.csv"
                source.write_text("value\n10\n20\n")
                invocation = {"run_id": "run", "subject_user_id": "user", "frozen_target_json": {
                    "runtime_file_ids": ["file"], "capability_native_opt_out": restored, "caller_role": "member"}}
                with patch.object(executor, "get_settings", return_value=SimpleNamespace(storage_root=tmp)):
                    _, _, input_dir = executor._workspace("run")
                with patch("app.services.general_task_service._resolve_runtime_files", return_value=[{
                    "file_id": "file", "stored_path": str(source), "original_name": "统计.csv"}]) as resolve, patch(
                    "app.services.general_agent_runtime_service.shutil.copy2", wraps=__import__("shutil").copy2) as copy:
                    first = executor._stage_runtime_inputs(object(), invocation, input_dir)
                    second = executor._stage_runtime_inputs(object(), invocation, input_dir)
                    self.assertEqual(first, [{"file_id": "file", "path": "/input/统计.csv"}])
                    self.assertEqual(first, second)
                    self.assertEqual(copy.call_count, 1)
                    self.assertEqual((input_dir / "统计.csv").read_text(), source.read_text())
                    self.assertEqual(len(list(input_dir.iterdir())), 1)
                    self.assertEqual(resolve.call_args.args[1:], (["file"], "user"))
                    self.assertFalse(resolve.call_args.kwargs["is_admin"])

    def test_unreadable_attachment_returns_warning_before_dispatch(self):
        from app.services.agent_default_policy import synthetic_default_agent_version_metadata
        from app.services.agent_default_tool_spec_service import get_default_agent_tool_specs
        from app.services.agent_runtime_phase6_host_service import (
            default_capability_state, default_orchestration_state, default_runtime_counters)
        specs = get_default_agent_tool_specs(include_web_search=False)
        invocation = {"run_id": "run", "subject_user_id": "user", "tool_name": "execute_command",
            "frozen_target_json": {"runtime_file_ids": ["missing"], "tool_specs": specs,
                "default_agent_version_metadata": synthetic_default_agent_version_metadata(tool_specs=specs)},
            "capability_state_json": default_capability_state(),
            "orchestration_state_json": default_orchestration_state(),
            "runtime_counters_json": default_runtime_counters()}
        with tempfile.TemporaryDirectory() as tmp, patch.object(executor, "get_conn", return_value=nullcontext(MagicMock())), patch(
            "app.services.agent_composable_parent_boundary_service.enforce"), patch.object(executor, "_workspace",
            return_value=("workspace:test", Path(tmp), Path(tmp))), patch(
            "app.services.general_task_service._resolve_runtime_files", side_effect=ValueError("file not visible")), patch.object(
            executor, "build_tool_runtime_tool_set") as build:
            payload, context = executor._dispatch(invocation)
        self.assertFalse(payload["ok"])
        self.assertIn("/input", payload["warning"])
        self.assertIn("file not visible", payload["warning"])
        self.assertIsNone(context)
        build.assert_not_called()

    def test_missing_disk_file_does_not_silently_stage_empty_directory(self):
        with tempfile.TemporaryDirectory() as tmp, patch(
            "app.services.general_task_service._resolve_runtime_files", return_value=[{
                "file_id": "file", "stored_path": str(Path(tmp) / "missing"), "original_name": "missing.csv"}]):
            with self.assertRaisesRegex(ValueError, "required_runtime_input_missing"):
                executor._stage_runtime_inputs(object(), {"subject_user_id": "u", "frozen_target_json": {
                    "runtime_file_ids": ["file"]}}, Path(tmp))

    def test_retry_restores_persisted_native_context_without_consuming_selection(self):
        original = {"capability_native_opt_out": True, "selection_source_turn_id": "selection",
            "execution_request": "统计上传文件", "runtime_file_ids": ["file"], "kb_scope": {"doc_ids": ["doc"]},
            "answer_mode": "enhanced"}
        prior = {"state": "terminal", "retry_content": "都不用，直接处理", "dispatch_context_json": original}
        with patch.object(adapter, "fetch_one", side_effect=[{
            "runtime_kind": "pi_v1", "runtime_lifecycle_state": "open", "message_count": 2}, prior,
            {"turn_id": "retry"}]), patch.object(adapter, "replay_accepted_turn", return_value=None), patch.object(
            adapter, "_insert_message", return_value={"created_at": "2026-10-22T00:00:00Z", "seq": 3}), patch.object(
            adapter, "_resolve_selection_origin") as consume:
            result = adapter.accept_turn(object(), chat_session_id="chat", runtime_session_id="runtime",
                client_message_id="retry", content="都不用，直接处理", dispatch_context={"runtime_file_ids": []},
                retry_source_message_id="original-user")
            inserted = json.loads(adapter.fetch_one.call_args_list[-1].args[2][4])
        self.assertEqual(result["turn_id"], "retry")
        for key, value in original.items():
            self.assertEqual(inserted[key], value)
        from app.services.agent_runtime_phase6_host_service import default_capability_state
        self.assertTrue(default_capability_state(frozen_target=inserted)["native_path_user_selected"])
        consume.assert_not_called()
        body = adapter._default_agent_chat_prepare_body(turn={"runtime_session_id": "runtime",
            "chat_session_id": "chat", "client_message_id": "retry"},
            user={"content": "都不用，直接处理"}, context=inserted)
        self.assertTrue(body["initial_messages"][0]["content"].startswith("统计上传文件"))
        self.assertIn("/input", body["initial_messages"][0]["content"])
        self.assertNotIn("都不用，直接处理", body["initial_messages"][0]["content"])

    def test_retry_rejects_missing_active_or_changed_source(self):
        for prior in (None, {"state": "running", "retry_content": "same"},
                      {"state": "terminal", "retry_content": "different"}):
            with self.subTest(prior=prior), patch.object(adapter, "fetch_one", side_effect=[{
                "runtime_kind": "pi_v1", "runtime_lifecycle_state": "open", "message_count": 2}, prior]), patch.object(
                adapter, "replay_accepted_turn", return_value=None), self.assertRaisesRegex(
                adapter.AgentChatAdapterError, "agent_chat_retry_source_invalid"):
                adapter.accept_turn(object(), chat_session_id="chat", runtime_session_id="runtime",
                    client_message_id="retry", content="same", dispatch_context={}, retry_source_message_id="source")

    def test_sandbox_calculation_receipt_is_available_to_completion_review(self):
        candidate = "用户文件统计：共 2 行，合计 30。"
        execution = {"invocation_id": "execute", "receipt_id": "receipt", "tool_name": "execute_command",
            "status": "succeeded", "effect_committed": True, "result_json": {"ok": True, "exit_code": 0,
                "stdout": "count=2,total=30", "command": "python3 /work/calculate.py",
                "sandbox_input_files": [{"file_id": "file", "path": "/input/统计.csv"}]}}
        with patch("app.services.agent_controlled_excerpt_tool_service.get_settings",
                   return_value=SimpleNamespace(jwt_secret="x" * 64)):
            preflight = composable_completion_preflight_context(run_id="run", attempt_id="attempt",
                frozen_target={"execution_request": "统计上传文件", "runtime_file_ids": ["file"],
                    "composable_qfo_contract": {"chat_session_id": "chat", "actor_user_id": "user",
                        "contract_version": DOCTOR_TEST_CONTRACT_VERSION}},
                candidate_text=candidate, candidate_text_hash=hashlib.sha256(candidate.encode()).hexdigest(),
                current_round=1, tool_rows=[execution])
        self.assertEqual(preflight["review_context"]["sandbox_execution_results"][0]["stdout"], "count=2,total=30")
        from app.services.agent_default_finalizer_service import _compose_composable_final_text
        from app.services.knowledge_source_projection_service import HostReceiptRegistry
        text, ordinary = _compose_composable_final_text(candidate_text=candidate,
            publications=[{"body_markdown": "资料结果：本轮未取得合格原文片段"}],
            registry=HostReceiptRegistry(request_id="test", scope="system_kb", run_id="run"),
            kb_events=[], candidate_preflight_approved=True)
        self.assertIn(candidate, text)
        self.assertEqual(ordinary["text"], candidate)

    def test_failed_or_unbound_execution_is_not_file_evidence(self):
        from app.services.agent_controlled_excerpt_tool_service import sandbox_execution_results
        base = {"invocation_id": "i", "receipt_id": "r", "tool_name": "execute_command", "status": "succeeded",
            "effect_committed": True, "result_json": {"ok": True, "exit_code": 0, "stdout": "30",
                "sandbox_input_files": [{"file_id": "f", "path": "/input/data"}]}}
        self.assertEqual(len(sandbox_execution_results({"runtime_file_ids": ["f"]}, [base])), 1)
        for change in ({"status": "failed"}, {"receipt_id": None}, {"effect_committed": False},
                       {"result_json": {**base["result_json"], "exit_code": 1}},
                       {"result_json": {**base["result_json"], "sandbox_input_files": [{"file_id": "other"}]}}):
            with self.subTest(change=change):
                self.assertEqual(sandbox_execution_results({"runtime_file_ids": ["f"]}, [{**base, **change}]), [])


if __name__ == "__main__":
    unittest.main()
