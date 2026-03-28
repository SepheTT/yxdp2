"""Tests for run_progress_display_service — sanitizer, formatter, mode resolution."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.run_progress_display_service import (
    is_rounds_visible,
    resolve_effective_mode,
    sanitize_progress_event,
)


class TestResolveEffectiveMode(unittest.TestCase):
    """Test detail mode permission resolution."""

    def test_admin_default_no_mode_returns_rounds(self):
        self.assertEqual(resolve_effective_mode(requested_mode="", is_admin=True), "rounds")

    def test_admin_default_rounds_returns_rounds(self):
        self.assertEqual(resolve_effective_mode(requested_mode="rounds", is_admin=True), "rounds")

    def test_admin_requests_detailed_returns_detailed(self):
        self.assertEqual(resolve_effective_mode(requested_mode="detailed", is_admin=True), "detailed")

    def test_non_admin_requests_detailed_forced_rounds(self):
        self.assertEqual(resolve_effective_mode(requested_mode="detailed", is_admin=False), "rounds")

    def test_non_admin_default_returns_rounds(self):
        self.assertEqual(resolve_effective_mode(requested_mode="", is_admin=False), "rounds")

    def test_non_admin_requests_garbage_returns_rounds(self):
        self.assertEqual(resolve_effective_mode(requested_mode="foobar", is_admin=False), "rounds")

    def test_admin_requests_garbage_returns_rounds(self):
        self.assertEqual(resolve_effective_mode(requested_mode="foobar", is_admin=True), "rounds")


class TestRoundsFiltering(unittest.TestCase):
    """Test that rounds mode strictly limits to round-level / terminal events."""

    def test_rounds_visible_events(self):
        for et in ("queued", "started", "llm_round_started", "llm_wait", "completed", "failed", "final_answer"):
            self.assertTrue(is_rounds_visible(et), f"{et} should be visible in rounds")

    def test_rounds_hidden_events(self):
        for et in (
            "sandbox_ready",
            "tool_call_started",
            "tool_call_finished",
            "tool_call_failed",
            "execute",
            "execute_done",
            "execute_failed",
            "artifact_collected",
            "plan",
        ):
            self.assertFalse(is_rounds_visible(et), f"{et} should NOT be visible in rounds")


class TestExecuteCommandFailedSanitization(unittest.TestCase):
    """Test that execute_command failed events have command sanitized."""

    def test_failed_command_token_redacted(self):
        event = {
            "event_type": "tool_call_failed",
            "status": "error",
            "label": "execute_command",
            "detail": "command timed out",
            "payload": {
                "tool": "execute_command",
                "command_preview": "python run.py --token=sk-secret-123 --api_key=abc456",
            },
        }
        result = sanitize_progress_event(event)
        self.assertNotIn("sk-secret", result["detail"])
        self.assertNotIn("abc456", result["detail"])
        self.assertIn("token=***", result["detail"])
        self.assertIn("api_key=***", result["detail"])

    def test_failed_read_file_uses_path_not_command(self):
        event = {
            "event_type": "tool_call_failed",
            "status": "error",
            "label": "read_file",
            "detail": "file not found",
            "payload": {"tool": "read_file", "path": "/input/missing.pdf"},
        }
        result = sanitize_progress_event(event)
        self.assertIn("/input/missing.pdf", result["detail"])
        self.assertIn("file not found", result["detail"])


class TestPayloadAllowlist(unittest.TestCase):
    """Test that payload is stripped to allowlist fields only."""

    def test_write_file_content_stripped(self):
        event = {
            "event_type": "tool_call_started",
            "status": "running",
            "label": "write_file",
            "payload": {"tool": "write_file", "path": "/output/x.html", "content": "A" * 50000, "append": True},
        }
        result = sanitize_progress_event(event)
        self.assertNotIn("content", json.dumps(result["payload"]))
        self.assertIn("path", result["payload"])

    def test_stats_fields_allowed(self):
        event = {
            "event_type": "tool_call_finished",
            "status": "done",
            "label": "read_file",
            "payload": {"tool": "read_file", "path": "/input/x.pdf", "chars_read": 8240},
        }
        result = sanitize_progress_event(event)
        self.assertEqual(result["payload"].get("chars_read"), 8240)

    def test_execute_command_exit_code_allowed(self):
        event = {
            "event_type": "tool_call_finished",
            "status": "done",
            "label": "execute_command",
            "payload": {"tool": "execute_command", "command_preview": "python run.py", "exit_code": 0},
        }
        result = sanitize_progress_event(event)
        self.assertEqual(result["payload"].get("exit_code"), 0)


class TestHydrationAndSSEConsistency(unittest.TestCase):
    """Test that rounds mode filtering works consistently for both paths."""

    def _make_events(self):
        return [
            {"seq": 1, "event_type": "queued", "status": "running", "label": "排队中"},
            {"seq": 2, "event_type": "started", "status": "running", "label": "开始执行"},
            {"seq": 3, "event_type": "sandbox_ready", "status": "running", "label": "沙箱已启动"},
            {"seq": 4, "event_type": "llm_round_started", "status": "running", "label": "第 1 轮"},
            {"seq": 5, "event_type": "tool_call_started", "status": "running", "label": "读取文件"},
            {"seq": 6, "event_type": "tool_call_finished", "status": "done", "label": "读取完成"},
            {"seq": 7, "event_type": "execute_failed", "status": "error", "label": "执行失败"},
            {"seq": 8, "event_type": "completed", "status": "done", "label": "完成"},
        ]

    def test_rounds_filters_correctly(self):
        events = self._make_events()
        from app.api.v1.chat import _filter_progress_events
        filtered = _filter_progress_events(events, detailed=False)
        types = {e["event_type"] for e in filtered}
        # Rounds should include
        self.assertIn("queued", types)
        self.assertIn("llm_round_started", types)
        self.assertIn("completed", types)
        # Rounds should NOT include
        self.assertNotIn("sandbox_ready", types)
        self.assertNotIn("tool_call_started", types)
        self.assertNotIn("tool_call_finished", types)
        self.assertNotIn("execute_failed", types)

    def test_detailed_returns_all(self):
        events = self._make_events()
        from app.api.v1.chat import _filter_progress_events
        filtered = _filter_progress_events(events, detailed=True)
        self.assertEqual(len(filtered), len(events))


if __name__ == "__main__":
    unittest.main()
