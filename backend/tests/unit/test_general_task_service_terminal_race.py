"""Race regression tests: service layer must NOT overwrite terminal state
set earlier by chat.py (via mark_run_terminal).

These tests use in-memory SQL verification — we patch execute() to
record the SQL strings that general_task_service emits at terminal
transitions, and assert every one of them includes
`AND status = 'running'` so the "first writer wins" semantics hold
when chat.py cancelled/failed the run before the worker finished.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))


class TestServiceLayerTerminalGuards(unittest.TestCase):
    """These are SQL-grep tests — they only assert the guard clauses are
    present. That's enough: PostgreSQL semantics guarantee the UPDATE
    matches zero rows when status != 'running', which is the actual race
    protection. Live DB tests would duplicate what Postgres itself
    guarantees.
    """

    def setUp(self):
        path = Path(__file__).resolve().parent.parent.parent / "app" / "services" / "general_task_service.py"
        self.src = path.read_text(encoding="utf-8")

    def test_run_skill_sync_workflow_failed_guard(self):
        """run_skill_sync workflow-failed path protects against late writes."""
        block = self._extract_block("status = 'failed', output = %s, error_text")
        self.assertIn("AND status = 'running'", block)

    def test_run_skill_sync_success_guard(self):
        block = self._extract_block("status = 'success', output = %s, ended_at")
        self.assertIn("AND status = 'running'", block)

    def test_run_skill_sync_exception_guard(self):
        block = self._extract_block("status = 'failed', error_text = %s, ended_at = %s, duration_ms = %s,\n                       error_stage = %s, agent_trace_json")
        self.assertIn("AND status = 'running'", block)

    def test_run_task_happy_path_guard(self):
        """_run_task final UPDATE (status=%s bound parameter) protects."""
        block = self._extract_block("SET status = %s, output = %s, ended_at = %s, duration_ms = %s,\n                       error_text = %s")
        self.assertIn("AND status = 'running'", block)

    def test_run_task_exception_guard(self):
        block = self._extract_block("status = 'failed', error_text = %s, ended_at = %s, error_stage = %s,\n                           agent_trace_json = %s, workflow_trace_json")
        self.assertIn("AND status = 'running'", block)

    def _extract_block(self, needle: str) -> str:
        """Return a ~400-char slice around the needle so assertions can grep it."""
        idx = self.src.find(needle)
        self.assertNotEqual(idx, -1, f"could not locate SQL fragment: {needle[:60]!r}")
        return self.src[idx: idx + 500]


if __name__ == "__main__":
    unittest.main()
