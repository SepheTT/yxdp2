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

    def test_403_when_other_user(self):
        conn = self._fake_conn()
        run = {"run_id": "r1", "user_id": "other", "status": "running"}
        with patch.object(self.chat_mod, "fetch_one", return_value=run):
            with self.assertRaises(HTTPException) as ctx:
                self.endpoint("r1", conn=conn, user_id="me")
        self.assertEqual(ctx.exception.status_code, 403)

    def test_cancel_running_run(self):
        conn = self._fake_conn()
        run = {"run_id": "r1", "user_id": "me", "status": "running"}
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
        run = {"run_id": "r1", "user_id": "me", "status": "success"}
        with patch.object(self.chat_mod, "fetch_one", return_value=run), \
             patch.object(self.chat_mod, "execute"), \
             patch.object(self.chat_mod, "mark_run_terminal", return_value=False):
            result = self.endpoint("r1", conn=conn, user_id="me")
        self.assertEqual(result, {"ok": True, "run_id": "r1", "changed": False})


if __name__ == "__main__":
    unittest.main()
