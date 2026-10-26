"""A tool call refused by the capability-decision gate is shown as "not run, and why".

Reproduces the observed Chat turn: with an attached spreadsheet, the Default
Agent first asked to list ``/input``; the Host refused it with
``capability_discovery_required`` (sandbox tools stay closed until a capability
decision) and the activity rail then showed "查看文件" as a failed step.
Synthetic rows only; no database, sandbox or model.
"""
from tests.support import test_env  # noqa: F401
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest.mock import MagicMock, patch

from app.services.agent_runtime_chat_activity_service import _tool_action, project_pi_chat_activity
from app.services.tool_runtime.capability_decision_state import CapabilityDecisionState

NOW = datetime(2026, 10, 15, 16, 21, tzinfo=timezone.utc)
REASON = "需先确定使用哪个能力，确定前平台不执行这一步"


def _row(invocation_id, tool_name, result, *, receipt_status="failed", offset=0):
    at = NOW + timedelta(seconds=offset)
    return {
        "invocation_id": invocation_id, "tool_name": tool_name, "args_json": {"path": "/input"},
        "tool_batch_id": f"b{offset}", "tool_batch_index": 0, "invocation_created_at": at,
        "job_state": "terminal", "started_at": at, "job_updated_at": at + timedelta(seconds=1),
        "terminal_at": at + timedelta(seconds=1), "receipt_id": f"r{offset}", "receipt_status": receipt_status,
        "result_json": result, "receipt_created_at": at + timedelta(seconds=1),
    }


def _gate_payloads():
    """Every payload the real gate returns before an execution path exists."""
    undiscovered = CapabilityDecisionState(enabled=True)
    failed = CapabilityDecisionState(enabled=True)
    failed.record_discovery_failure()
    delivered = CapabilityDecisionState(enabled=True)
    delivered.set_current_round(1)
    delivered.record_pending([{"skill_id": "s1", "resolved_version_id": "v1"}])
    delivered.deliver_pending_for_round(2)
    return {
        "before_discovery": undiscovered.execution_path_guard_payload(),
        "discovery_incomplete": failed.execution_path_guard_payload(),
        "delivered_not_chosen": delivered.execution_path_guard_payload(),
        "native_with_candidates": delivered.native_path_guard_payload(),
    }


class CapabilityGateStepTests(unittest.TestCase):
    def test_every_gate_refusal_reads_as_not_run_with_its_reason(self):
        for name, payload in _gate_payloads().items():
            with self.subTest(name):
                self.assertEqual(payload["code"], "capability_discovery_required")
                action = _tool_action(_row("i1", "list_files", {**payload, "control": "continue"}))
                self.assertEqual(action["title"], "查看文件")
                self.assertEqual(action["status"], "skipped")
                self.assertEqual(action["summary"], REASON)

    def test_a_real_tool_failure_is_still_a_failure(self):
        for tool, result in (
            ("list_files", {"ok": False, "path": "/input", "error": "directory not found"}),
            ("read_file", {"ok": False, "path": "/input/a.xlsx", "error": "file not found"}),
            ("write_file", {"ok": False, "code": "capability_execution_failed_native_locked"}),
        ):
            with self.subTest(tool):
                action = _tool_action(_row("i1", tool, result))
                self.assertEqual(action["status"], "failed")
                self.assertNotIn("summary", action)

    def test_observed_turn_projects_one_skipped_step_and_a_successful_run(self):
        gate = {**_gate_payloads()["before_discovery"], "control": "continue"}
        rows = [
            _row("i1", "list_files", gate, offset=0),
            _row("i2", "list_skills", {"ok": True, "total": 2}, receipt_status="succeeded", offset=2),
            _row("i3", "request_skill_selection", {"ok": True, "code": "skill_selection_required"},
                 receipt_status="succeeded", offset=4),
        ]
        host = {"runtime_run_id": "run-1", "attempt_id": "a1", "state": "terminal", "state_version": 5,
                "created_at": NOW, "updated_at": NOW + timedelta(seconds=10), "terminal_at": NOW + timedelta(seconds=10)}
        final = {"receipt_id": "f1", "created_at": NOW + timedelta(seconds=8),
                 "artifact_projection_json": {"capability_status": {"kind": "selection_required"}}}
        completion = {"completion_receipt_id": "c1", "qualified": True, "created_at": NOW + timedelta(seconds=9)}
        with patch("app.services.agent_runtime_chat_activity_service.fetch_one", side_effect=[host, final, completion]), \
                patch("app.services.agent_runtime_chat_activity_service.fetch_all", return_value=rows):
            snapshot = project_pi_chat_activity(MagicMock(), run_id="run-1")
        self.assertEqual("success", snapshot["run_status"])
        self.assertEqual(
            [(a["title"], a["status"]) for a in snapshot["actions"]],
            [("查看文件", "skipped"), ("查找可用能力", "success"), ("等待选择能力", "success"),
             ("整理依据并生成答案", "success")],
        )
        self.assertEqual(REASON, snapshot["actions"][0]["summary"])
        # The refused step is shown but is not counted as an action taken.
        tool_rows = sum(1 for a in snapshot["actions"] if a["kind"] != "finalization")
        self.assertEqual(tool_rows - 1, snapshot["summary"]["tool_calls"])


class ChatRailDomTests(unittest.TestCase):
    def test_rail_shows_not_run_and_reason_instead_of_failure(self):
        root = Path(__file__).resolve().parents[3]
        node = shutil.which("node")
        self.assertTrue(node, "Node is required; this acceptance cannot skip")
        result = subprocess.run(
            [node, "node_modules/tsx/dist/cli.mjs", "src/components/chat/PiChatExecutionRail.skipped.dom.test.tsx"],
            cwd=root / "frontend", env={**os.environ, "NODE_OPTIONS": ""},
            capture_output=True, text=True, timeout=180,
        )
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
