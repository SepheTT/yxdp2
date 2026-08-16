from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from fastapi import HTTPException

from app.services.agent_runtime_chat_adapter import finalized_live_text, progress_events


class AgentRuntimePhase6ChatAdapterTests(unittest.TestCase):
    def test_raw_model_candidate_never_becomes_product_text(self) -> None:
        self.assertIsNone(finalized_live_text({
            "kind": "model_delta",
            "payload": {"text": "unsafe model candidate"},
        }))
        self.assertIsNone(finalized_live_text({
            "kind": "tool_progress",
            "payload": {"text": "not assistant text", "final": True},
        }))
        self.assertEqual(finalized_live_text({
            "kind": "model_delta",
            "payload": {"text": "host finalized", "final": True, "ref_id": "entry:1"},
        }), "host finalized")

    def test_progress_projection_is_stable_and_omits_message_content(self) -> None:
        projected = progress_events({"events": [
            {"seq": 1, "event_type": "run.accepted", "payload": {}},
            {"seq": 2, "event_type": "model.started", "payload": {}},
            {"seq": 3, "event_type": "message.committed", "payload": {"text": "secret"}},
            {
                "seq": 4,
                "event_type": "tool.completed",
                "payload": {"tool_label": "检索", "succeeded": False, "error_code": "tool_failed"},
            },
            {"seq": 5, "event_type": "run.completed", "payload": {}},
        ]})
        self.assertEqual([item["event_type"] for item in projected], [
            "announce", "llm_wait", "tool_call_failed", "completed",
        ])
        self.assertEqual(projected[2]["status"], "error")
        self.assertEqual(projected[2]["detail"], "tool_failed")
        self.assertNotIn("secret", repr(projected))

    def test_legacy_retry_reuses_message_and_conflict_is_409(self) -> None:
        from app.api.v1.chat import _accept_legacy_user_message

        replay = {"message_id": "message-1", "_deduplicated": True}
        with patch("app.api.v1.chat.append_message", return_value=replay) as append:
            accepted = _accept_legacy_user_message(
                MagicMock(),
                session_id="chat-1",
                content="retry me",
                client_message_id="client-1",
                message_meta={},
            )
        self.assertEqual(accepted, replay)
        self.assertEqual(append.call_count, 1)

        with patch(
            "app.api.v1.chat.append_message",
            side_effect=ValueError("client_message_id_conflict"),
        ):
            with self.assertRaises(HTTPException) as raised:
                _accept_legacy_user_message(
                    MagicMock(),
                    session_id="chat-1",
                    content="different content",
                    client_message_id="client-1",
                    message_meta={},
                )
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.detail, "client_message_id_conflict")


if __name__ == "__main__":
    unittest.main()
