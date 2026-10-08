from __future__ import annotations

import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app.services.agent_runtime_reconciler import (
    _reconcile_projection_failed_chat_turns,
    agent_runtime_reconcile_loop,
    reconcile_agent_runtime_sync,
)


class AgentRuntimeReconcilerTests(unittest.TestCase):
    def test_projection_failed_chat_turn_reuses_native_chat_reconciler(self) -> None:
        node = Mock()
        conn = Mock()
        conn.__enter__ = Mock(return_value=conn)
        conn.__exit__ = Mock(return_value=False)
        with patch(
            "app.services.agent_runtime_reconciler.get_conn", return_value=conn,
        ), patch(
            "app.services.agent_runtime_reconciler.fetch_all",
            return_value=[{"chat_session_id": "chat-1"}],
        ) as fetch, patch(
            "app.services.agent_runtime_reconciler.reconcile_session",
            return_value={"projected": 1, "running": 0, "failed": 0},
        ) as reconcile:
            result = _reconcile_projection_failed_chat_turns(node)
        self.assertEqual(
            {"sessions": 1, "projected": 1, "running": 0, "failed": 0},
            result,
        )
        self.assertIn("error_code='agent_chat_reconcile_failed'", fetch.call_args.args[1])
        reconcile.assert_called_once_with(
            chat_session_id="chat-1", node=node, runtime_projection_only=True,
        )

    def test_sync_owner_uses_durable_default_loader_and_closes_node_client(self) -> None:
        settings = SimpleNamespace(
            agent_runtime_provisioning_timeout_ms=30_000,
            agent_runtime_start_timeout_ms=20_000,
        )
        node = Mock()
        conn = Mock()
        conn.__enter__ = Mock(return_value=conn)
        conn.__exit__ = Mock(return_value=False)
        with patch(
            "app.services.agent_runtime_reconciler.get_settings",
            return_value=settings,
        ), patch(
            "app.services.agent_runtime_reconciler.AgentRuntimeNodeClient",
            return_value=node,
        ) as client_factory, patch(
            "app.services.agent_runtime_reconciler.reconcile_once",
            return_value={"deferred": 0},
        ) as reconcile, patch(
            "app.services.agent_runtime_reconciler.reconcile_lifecycle_operations",
            return_value={"claimed": 0, "advanced": 0, "failed": 0},
        ), patch(
            "app.services.agent_runtime_reconciler._reconcile_projection_failed_chat_turns",
            return_value={"sessions": 0, "projected": 0, "running": 0, "failed": 0},
        ), patch(
            "app.services.agent_runtime_reconciler.reconcile_async_tool_jobs",
            return_value=[],
        ), patch(
            "app.services.agent_runtime_reconciler.purge_lifecycle_tombstones",
            return_value={"lifecycle_purged": 0, "bulk_purged": 0},
        ), patch(
            "app.services.agent_runtime_reconciler.get_conn",
            return_value=conn,
        ), patch(
            "app.services.agent_runtime_reconciler._last_phase6_purge_day",
            None,
        ):
            result = reconcile_agent_runtime_sync()
        self.assertEqual(result, {
            "deferred": 0,
            "lifecycle_claimed": 0,
            "lifecycle_advanced": 0,
            "lifecycle_failed": 0,
            "chat_projection_sessions": 0,
            "chat_projection_projected": 0,
            "chat_projection_running": 0,
            "chat_projection_failed": 0,
            "async_tool_requeue": 0,
            "lifecycle_purged": 0,
            "bulk_purged": 0,
        })
        client_factory.assert_called_once_with(timeout_seconds=20.0)
        reconcile.assert_called_once_with(node=node)
        node.close.assert_called_once_with()


class AgentRuntimeReconcilerAsyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_loop_reconciles_immediately_before_first_interval_sleep(self) -> None:
        settings = SimpleNamespace(agent_runtime_reconcile_interval_ms=5_000)
        calls: list[object] = []

        async def cancel_on_first_call(function):
            calls.append(function)
            raise asyncio.CancelledError

        with patch(
            "app.services.agent_runtime_reconciler.get_settings",
            return_value=settings,
        ), patch(
            "app.services.agent_runtime_reconciler.asyncio.to_thread",
            side_effect=cancel_on_first_call,
        ), patch(
            "app.services.agent_runtime_reconciler.asyncio.sleep"
        ) as sleep:
            with self.assertRaises(asyncio.CancelledError):
                await agent_runtime_reconcile_loop()
        self.assertEqual(len(calls), 1)
        sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
