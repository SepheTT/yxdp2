from __future__ import annotations

from contextlib import nullcontext
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from fastapi import HTTPException

from app.api.internal.agent_runtime import completion_verify, tool_invoke, tool_receipt_lookup


class AgentRuntimePhase4ApiTests(unittest.IsolatedAsyncioTestCase):
    token = "python-service-token-at-least-32-characters"

    def settings(self):
        return SimpleNamespace(agent_runtime_python_service_token=self.token)

    async def test_tool_endpoint_keeps_grant_in_transport_and_commits_the_receipt_transaction(self) -> None:
        conn = MagicMock()
        receipt = {"receipt_id": "tool-receipt-1"}
        with patch("app.api.internal.agent_runtime.get_settings", return_value=self.settings()), patch(
            "app.api.internal.agent_runtime.get_conn", return_value=nullcontext(conn)
        ), patch("app.api.internal.agent_runtime.invoke_tool", return_value=receipt) as invoke:
            result = await tool_invoke(
                body={"schema_version": "agent-runtime.v1"},
                authorization=f"Bearer {self.token}",
                x_agent_grant_token="opaque-grant-token",
            )
        self.assertEqual(result, receipt)
        invoke.assert_called_once_with(
            conn,
            body={"schema_version": "agent-runtime.v1"},
            grant_token="opaque-grant-token",
        )
        conn.commit.assert_called_once_with()

    async def test_tool_endpoint_preserves_missing_grant_as_403(self) -> None:
        with patch("app.api.internal.agent_runtime.get_settings", return_value=self.settings()), patch(
            "app.api.internal.agent_runtime.get_conn", return_value=nullcontext(MagicMock())
        ):
            with self.assertRaises(HTTPException) as raised:
                await tool_invoke(
                    body={},
                    authorization=f"Bearer {self.token}",
                    x_agent_grant_token=None,
                )
        self.assertEqual(raised.exception.status_code, 403)

    def test_receipt_lookup_is_service_only_and_returns_404_without_fabrication(self) -> None:
        conn = MagicMock()
        with patch("app.api.internal.agent_runtime.get_settings", return_value=self.settings()), patch(
            "app.api.internal.agent_runtime.get_conn", return_value=nullcontext(conn)
        ), patch("app.api.internal.agent_runtime.get_tool_receipt", return_value=None):
            with self.assertRaises(HTTPException) as raised:
                tool_receipt_lookup(
                    "invocation-1",
                    run_id="run-1",
                    attempt_id="attempt-1",
                    authorization=f"Bearer {self.token}",
                )
        self.assertEqual(raised.exception.status_code, 404)

    def test_completion_endpoint_commits_only_the_verifier_result(self) -> None:
        conn = MagicMock()
        receipt = {"completion_receipt_id": "completion-receipt-1"}
        with patch("app.api.internal.agent_runtime.get_settings", return_value=self.settings()), patch(
            "app.api.internal.agent_runtime.get_conn", return_value=nullcontext(conn)
        ), patch("app.api.internal.agent_runtime.verify_completion", return_value=receipt) as verify:
            result = completion_verify(
                body={"schema_version": "agent-runtime.v1"},
                authorization=f"Bearer {self.token}",
            )
        self.assertEqual(result, receipt)
        verify.assert_called_once_with(conn, body={"schema_version": "agent-runtime.v1"})
        conn.commit.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
