"""Unit tests for the in-process Default Agent task facade."""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from app.services.agent_runtime_chat_adapter import AgentChatAdapterError
from app.services.agent_task_service import get_agent_task_result, submit_agent_task


def _conn_context() -> tuple[MagicMock, MagicMock]:
    conn = MagicMock()
    context = MagicMock()
    context.__enter__.return_value = conn
    context.__exit__.return_value = False
    return conn, context


class AgentTaskServiceTests(unittest.TestCase):
    def test_submit_rejects_empty_content(self) -> None:
        with self.assertRaisesRegex(ValueError, "agent_task_content_required"):
            submit_agent_task(user_id="admin", content="  ")

    def test_submit_rejects_invalid_client_message_id(self) -> None:
        with patch(
            "app.services.agent_task_service.require_default_agent_runtime_ready",
            return_value="pi_v1",
        ):
            with self.assertRaises(AgentChatAdapterError) as ctx:
                submit_agent_task(
                    user_id="admin",
                    content="hello",
                    client_message_id="bad id with spaces",
                )
        self.assertEqual(ctx.exception.code, "client_message_id_invalid")

    def test_submit_returns_session_and_turn_ids(self) -> None:
        conn, context = _conn_context()
        node = MagicMock()
        with patch(
            "app.services.agent_task_service.require_default_agent_runtime_ready",
            return_value="pi_v1",
        ), patch(
            "app.services.agent_task_service.get_conn",
            return_value=context,
        ), patch(
            "app.services.agent_task_service.create_session",
            return_value={"session_id": "sess-1"},
        ) as create, patch(
            "app.services.agent_task_service.AgentRuntimeNodeClient",
            return_value=node,
        ), patch(
            "app.services.agent_task_service.ensure_runtime_session_binding",
            return_value={"session_id": "runtime-sess-1"},
        ) as bind, patch(
            "app.services.agent_task_service.build_content_work_context",
            return_value={"original_request": "奥美拉唑孕妇能用吗"},
        ), patch(
            "app.services.agent_task_service.accept_turn",
            return_value={"turn_id": "turn-1"},
        ) as accept, patch(
            "app.services.agent_task_service.dispatch_turn",
        ) as dispatch:
            task = submit_agent_task(
                user_id="admin",
                content="奥美拉唑孕妇能用吗",
                client_message_id="agent-task:fixed",
            )

        self.assertEqual(task, {"session_id": "sess-1", "turn_id": "turn-1"})
        create.assert_called_once()
        bind.assert_called_once_with(
            chat_session_id="sess-1",
            subject_user_id="admin",
            department_id=None,
            node=node,
        )
        accept.assert_called_once()
        accept_kwargs = accept.call_args.kwargs
        self.assertEqual(accept_kwargs["chat_session_id"], "sess-1")
        self.assertEqual(accept_kwargs["runtime_session_id"], "runtime-sess-1")
        self.assertEqual(accept_kwargs["client_message_id"], "agent-task:fixed")
        self.assertEqual(accept_kwargs["content"], "奥美拉唑孕妇能用吗")
        self.assertEqual(accept_kwargs["dispatch_context"]["answer_mode"], "enhanced")
        dispatch.assert_called_once_with(turn_id="turn-1", node=node)
        node.close.assert_called_once()
        conn.commit.assert_called()

    def test_submit_survives_dispatch_failure_and_records_error(self) -> None:
        _, context = _conn_context()
        node = MagicMock()
        with patch(
            "app.services.agent_task_service.require_default_agent_runtime_ready",
            return_value="pi_v1",
        ), patch(
            "app.services.agent_task_service.get_conn",
            return_value=context,
        ), patch(
            "app.services.agent_task_service.create_session",
            return_value={"session_id": "sess-2"},
        ), patch(
            "app.services.agent_task_service.AgentRuntimeNodeClient",
            return_value=node,
        ), patch(
            "app.services.agent_task_service.ensure_runtime_session_binding",
            return_value={"session_id": "runtime-sess-2"},
        ), patch(
            "app.services.agent_task_service.build_content_work_context",
            return_value={},
        ), patch(
            "app.services.agent_task_service.accept_turn",
            return_value={"turn_id": "turn-2"},
        ), patch(
            "app.services.agent_task_service.dispatch_turn",
            side_effect=RuntimeError("node_unreachable"),
        ), patch(
            "app.services.agent_task_service._record_dispatch_failure",
        ) as record:
            task = submit_agent_task(user_id="admin", content="hello")

        self.assertEqual(task["session_id"], "sess-2")
        self.assertEqual(task["turn_id"], "turn-2")
        self.assertEqual(record.call_args.args[0], "turn-2")
        self.assertIsInstance(record.call_args.args[1], RuntimeError)
        node.close.assert_called_once()

    def test_submit_archives_session_when_accept_fails(self) -> None:
        _, context = _conn_context()
        node = MagicMock()
        with patch(
            "app.services.agent_task_service.require_default_agent_runtime_ready",
            return_value="pi_v1",
        ), patch(
            "app.services.agent_task_service.get_conn",
            return_value=context,
        ), patch(
            "app.services.agent_task_service.create_session",
            return_value={"session_id": "sess-3"},
        ), patch(
            "app.services.agent_task_service.AgentRuntimeNodeClient",
            return_value=node,
        ), patch(
            "app.services.agent_task_service.ensure_runtime_session_binding",
            return_value={"session_id": "runtime-sess-3"},
        ), patch(
            "app.services.agent_task_service.build_content_work_context",
            return_value={},
        ), patch(
            "app.services.agent_task_service.accept_turn",
            side_effect=AgentChatAdapterError("agent_chat_session_not_open"),
        ), patch(
            "app.services.agent_task_service._archive_failed_session",
        ) as archive:
            with self.assertRaises(AgentChatAdapterError):
                submit_agent_task(user_id="admin", content="hello")

        archive.assert_called_once_with("sess-3")
        node.close.assert_called_once()

    def test_get_result_running(self) -> None:
        _, context = _conn_context()
        with patch(
            "app.services.agent_task_service.reconcile_session",
        ) as reconcile, patch(
            "app.services.agent_task_service.get_conn",
            return_value=context,
        ), patch(
            "app.services.agent_task_service.fetch_one",
            return_value={"state": "running", "runtime_run_id": "run-1", "error_code": None},
        ):
            result = get_agent_task_result(session_id="sess-1", turn_id="turn-1")

        reconcile.assert_called_once_with(chat_session_id="sess-1")
        self.assertEqual(
            result,
            {
                "status": "running",
                "state": "running",
                "final_text": None,
                "error_code": None,
            },
        )

    def test_get_result_dead_turn_reports_failed(self) -> None:
        _, context = _conn_context()
        with patch(
            "app.services.agent_task_service.reconcile_session",
        ), patch(
            "app.services.agent_task_service.get_conn",
            return_value=context,
        ), patch(
            "app.services.agent_task_service.fetch_one",
            return_value={
                "state": "projection_failed",
                "runtime_run_id": "run-1",
                "error_code": "agent_chat_reconcile_failed",
            },
        ):
            result = get_agent_task_result(session_id="sess-1", turn_id="turn-1")

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["state"], "projection_failed")
        self.assertEqual(result["error_code"], "agent_chat_reconcile_failed")
        self.assertIsNone(result["final_text"])

    def test_get_result_success(self) -> None:
        _, context = _conn_context()
        turn_row = {
            "state": "terminal",
            "runtime_run_id": "run-1",
            "error_code": None,
        }
        receipt = {
            "status": "success",
            "error_code": None,
            "final_text": "奥美拉唑仅在必要时权衡利弊后使用。",
        }

        with patch(
            "app.services.agent_task_service.reconcile_session",
        ), patch(
            "app.services.agent_task_service.get_conn",
            return_value=context,
        ), patch(
            "app.services.agent_task_service.fetch_one",
            return_value=turn_row,
        ), patch(
            "app.services.agent_task_service.read_terminal_receipt",
            return_value=receipt,
        ) as read_receipt:
            result = get_agent_task_result(session_id="sess-1", turn_id="turn-1")

        read_receipt.assert_called_once()
        self.assertEqual(read_receipt.call_args.kwargs["chat_session_id"], "sess-1")
        self.assertEqual(read_receipt.call_args.kwargs["runtime_run_id"], "run-1")
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["state"], "terminal")
        self.assertEqual(result["final_text"], receipt["final_text"])
        self.assertIsNone(result["error_code"])

    def test_get_result_not_found(self) -> None:
        _, context = _conn_context()
        with patch(
            "app.services.agent_task_service.reconcile_session",
        ), patch(
            "app.services.agent_task_service.get_conn",
            return_value=context,
        ), patch(
            "app.services.agent_task_service.fetch_one",
            return_value=None,
        ):
            with self.assertRaisesRegex(ValueError, "agent_task_not_found"):
                get_agent_task_result(session_id="missing", turn_id="missing")


if __name__ == "__main__":
    unittest.main()
