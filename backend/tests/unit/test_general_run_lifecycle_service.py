"""Unit tests for general_run_lifecycle_service.mark_run_terminal.

Pure unit tests — mock DB helpers, verify idempotent semantics and
event emission are gated on winning the UPDATE race.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))


class TestMarkRunTerminal(unittest.TestCase):
    def setUp(self):
        from app.services import general_run_lifecycle_service
        self.module = general_run_lifecycle_service
        self.mark = general_run_lifecycle_service.mark_run_terminal

    def _patch_db(self, fetch_one_return):
        """Patch get_conn + fetch_one + append_general_run_event. Returns the mocks."""
        fake_conn = MagicMock()
        cm = MagicMock()
        cm.__enter__.return_value = fake_conn
        cm.__exit__.return_value = None

        get_conn_patch = patch.object(self.module, "get_conn", return_value=cm)
        fetch_one_patch = patch.object(
            self.module, "fetch_one", return_value=fetch_one_return
        )
        event_patch = patch.object(self.module, "append_general_run_event")

        return get_conn_patch, fetch_one_patch, event_patch, fake_conn

    def test_winner_updates_db_and_appends_event(self):
        """First writer: UPDATE returns row → changed=True → event appended."""
        get_conn_p, fetch_one_p, event_p, _ = self._patch_db({"run_id": "r1"})
        with get_conn_p, fetch_one_p as fetch_one_mock, event_p as event_mock:
            changed = self.mark("r1", "failed", error_text="boom")

        self.assertTrue(changed)
        # fetch_one called once with UPDATE ... RETURNING run_id
        self.assertEqual(fetch_one_mock.call_count, 1)
        sql = fetch_one_mock.call_args.args[1]
        self.assertIn("UPDATE general_runs", sql)
        self.assertIn("WHERE run_id = %s AND status = 'running'", sql)
        self.assertIn("RETURNING run_id", sql)
        # Event appended with matching status
        event_mock.assert_called_once()
        kwargs = event_mock.call_args.kwargs
        self.assertEqual(kwargs["event_type"], "run_progress")
        self.assertEqual(kwargs["status"], "failed")
        self.assertEqual(kwargs["detail"], "boom")

    def test_loser_noop(self):
        """Second writer: UPDATE matches 0 rows (already terminal) → changed=False, no event."""
        get_conn_p, fetch_one_p, event_p, _ = self._patch_db(None)
        with get_conn_p, fetch_one_p, event_p as event_mock:
            changed = self.mark("r1", "failed")
        self.assertFalse(changed)
        event_mock.assert_not_called()

    def test_empty_run_id_returns_false(self):
        """Defensive: empty/None run_id short-circuits without DB call."""
        get_conn_p, fetch_one_p, event_p, _ = self._patch_db({"run_id": "x"})
        with get_conn_p, fetch_one_p as fetch_one_mock, event_p as event_mock:
            self.assertFalse(self.mark("", "failed"))
            self.assertFalse(self.mark(None, "failed"))  # type: ignore[arg-type]
        fetch_one_mock.assert_not_called()
        event_mock.assert_not_called()

    def test_cancelled_status_uses_chinese_label(self):
        get_conn_p, fetch_one_p, event_p, _ = self._patch_db({"run_id": "r1"})
        with get_conn_p, fetch_one_p, event_p as event_mock:
            self.mark("r1", "cancelled", error_text="user_stop")
        kwargs = event_mock.call_args.kwargs
        self.assertEqual(kwargs["status"], "cancelled")
        self.assertEqual(kwargs["label"], "已取消")

    def test_event_append_failure_does_not_mask_winner(self):
        """If event append raises, mark_run_terminal still returns True (DB updated)."""
        get_conn_p, fetch_one_p, event_p, _ = self._patch_db({"run_id": "r1"})
        with get_conn_p, fetch_one_p, event_p as event_mock:
            event_mock.side_effect = RuntimeError("event table locked")
            changed = self.mark("r1", "failed")
        self.assertTrue(changed)  # Winner status preserved; event loss is best-effort

    def test_sql_uses_coalesce_on_ended_at(self):
        """ended_at should use COALESCE — don't clobber if already set."""
        get_conn_p, fetch_one_p, event_p, _ = self._patch_db({"run_id": "r1"})
        with get_conn_p, fetch_one_p as fetch_one_mock, event_p:
            self.mark("r1", "failed")
        sql = fetch_one_mock.call_args.args[1]
        self.assertIn("ended_at = COALESCE(ended_at,", sql)


if __name__ == "__main__":
    unittest.main()
