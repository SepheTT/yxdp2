"""Unit tests for POST /api/v1/chat/runs/{run_id}/cancel."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))


class TestCancelChatRun(unittest.TestCase):
    def setUp(self):
        from app.api.v1 import chat
        self.chat_mod = chat
        self.endpoint = chat.api_cancel_chat_run

    def _fake_conn(self):
        conn = MagicMock()
        conn.commit = MagicMock()
        return conn

    def test_404_on_missing_run(self):
        conn = self._fake_conn()
        with patch.object(self.chat_mod, "fetch_one", return_value=None):
            with self.assertRaises(HTTPException) as ctx:
                self.endpoint("nope", conn=conn, user_id="u1")
        self.assertEqual(ctx.exception.status_code, 404)

    def _chat_run(self, **overrides):
        """Factory: a chat-scoped run row (options_json has chat_session_id)."""
        base = {
            "run_id": "r1",
            "user_id": "me",
            "status": "running",
            "options_json": '{"chat_session_id": "s1"}',
        }
        base.update(overrides)
        return base

    def test_403_when_other_user(self):
        conn = self._fake_conn()
        run = self._chat_run(user_id="other")
        with patch.object(self.chat_mod, "fetch_one", return_value=run):
            with self.assertRaises(HTTPException) as ctx:
                self.endpoint("r1", conn=conn, user_id="me")
        self.assertEqual(ctx.exception.status_code, 403)

    def test_400_when_not_chat_scoped(self):
        """Non-chat run (no chat_session_id in options_json) is rejected."""
        conn = self._fake_conn()
        run = self._chat_run(options_json='{"_source": "sandbox"}')
        with patch.object(self.chat_mod, "fetch_one", return_value=run):
            with self.assertRaises(HTTPException) as ctx:
                self.endpoint("r1", conn=conn, user_id="me")
        self.assertEqual(ctx.exception.status_code, 400)

    def test_400_when_options_json_empty(self):
        """Empty / NULL options_json is treated as non-chat-scoped."""
        conn = self._fake_conn()
        run = self._chat_run(options_json=None)
        with patch.object(self.chat_mod, "fetch_one", return_value=run):
            with self.assertRaises(HTTPException) as ctx:
                self.endpoint("r1", conn=conn, user_id="me")
        self.assertEqual(ctx.exception.status_code, 400)

    def test_cancel_running_run(self):
        conn = self._fake_conn()
        run = self._chat_run()
        with patch.object(self.chat_mod, "fetch_one", return_value=run), \
             patch.object(self.chat_mod, "execute") as exec_mock, \
             patch.object(self.chat_mod, "mark_run_terminal", return_value=True) as mark_mock:
            result = self.endpoint("r1", conn=conn, user_id="me")
        self.assertEqual(result, {"ok": True, "run_id": "r1", "changed": True})
        exec_mock.assert_called_once()
        mark_mock.assert_called_once_with("r1", "cancelled", error_text="user_stop")
        conn.commit.assert_called_once()

    def test_cancel_already_terminal_run_returns_unchanged(self):
        """Idempotent: cancelling a run that already finished is a success no-op."""
        conn = self._fake_conn()
        run = self._chat_run(status="success")
        with patch.object(self.chat_mod, "fetch_one", return_value=run), \
             patch.object(self.chat_mod, "execute"), \
             patch.object(self.chat_mod, "mark_run_terminal", return_value=False):
            result = self.endpoint("r1", conn=conn, user_id="me")
        self.assertEqual(result, {"ok": True, "run_id": "r1", "changed": False})


if __name__ == "__main__":
    unittest.main()
