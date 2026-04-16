"""Tests for MCP create_review tool queue-first path."""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class _FakeMCP:
    def __init__(self):
        self.tools: dict[str, object] = {}

    def tool(self, *, name: str, description: str):
        def decorator(fn):
            self.tools[name] = fn
            return fn

        return decorator


class TestCreateReviewTool(unittest.TestCase):
    @patch("app.services.review_service.create_review_queued", new_callable=AsyncMock)
    @patch("app.core.config.get_settings")
    @patch("app.mcp.tools.resolve_identity")
    @patch("app.mcp.tools.check_tool_gate", return_value=None)
    @patch("app.mcp.tools._get_conn")
    @patch("app.mcp.tools.write_audit_log_safe")
    @patch("app.core.database.get_pool")
    def test_create_review_uses_queue_first_path(
        self,
        mock_pool,
        mock_audit,
        mock_get_conn,
        mock_gate,
        mock_resolve_identity,
        mock_get_settings,
        mock_create_review_queued,
    ):
        from app.mcp.identity import McpIdentity
        from app.mcp.tools import mcp_meta_var, register_tools

        conn = MagicMock()
        mock_get_conn.return_value = conn
        mock_pool.return_value = MagicMock(putconn=MagicMock())
        mock_create_review_queued.return_value = ("run-mcp-1", "queued")
        mock_get_settings.return_value = MagicMock(skill_runs_create_accept=True)
        mock_resolve_identity.return_value = McpIdentity(
            binding_id="b1",
            im_platform="nanobot",
            im_user_id="gateway",
            platform_user_id="alice",
            role="member",
            display_name="Alice",
            im_subject="nanobot:alice",
        )

        fake_mcp = _FakeMCP()
        register_tools(fake_mcp)
        create_review = fake_mcp.tools["create_review"]

        token = mcp_meta_var.set(
            {
                "im_platform": "nanobot",
                "im_user_id": "gateway",
                "source_skill": "review-assistant",
                "tool_name": "create_review",
            }
        )
        try:
            result = asyncio.run(
                create_review(
                    case_name="test-case",
                    file_ids=["file-1"],
                    review_types=["stroke_medication_review"],
                    runtime_options={"strict_mode": True},
                )
            )
        finally:
            mcp_meta_var.reset(token)

        mock_create_review_queued.assert_awaited_once()
        self.assertEqual(mock_create_review_queued.call_args.kwargs["user_id"], "alice")
        self.assertEqual(mock_create_review_queued.call_args.kwargs["role"], "member")
        conn.execute.assert_called_once()
        conn.commit.assert_called_once()
        self.assertEqual(result, {"run_id": "run-mcp-1", "status": "queued"})

    @patch("app.services.review_service.create_review_queued", new_callable=AsyncMock)
    @patch("app.core.config.get_settings")
    @patch("app.mcp.tools.resolve_identity")
    @patch("app.mcp.tools.check_tool_gate", return_value=None)
    @patch("app.mcp.tools._get_conn")
    @patch("app.mcp.tools.write_audit_log_safe")
    @patch("app.core.database.get_pool")
    def test_create_review_respects_maintenance_gate(
        self,
        mock_pool,
        mock_audit,
        mock_get_conn,
        mock_gate,
        mock_resolve_identity,
        mock_get_settings,
        mock_create_review_queued,
    ):
        from app.mcp.identity import McpIdentity
        from app.mcp.tools import mcp_meta_var, register_tools

        conn = MagicMock()
        mock_get_conn.return_value = conn
        mock_pool.return_value = MagicMock(putconn=MagicMock())
        mock_get_settings.return_value = MagicMock(skill_runs_create_accept=False)
        mock_resolve_identity.return_value = McpIdentity(
            binding_id="b1",
            im_platform="nanobot",
            im_user_id="gateway",
            platform_user_id="alice",
            role="member",
            display_name="Alice",
            im_subject="nanobot:alice",
        )

        fake_mcp = _FakeMCP()
        register_tools(fake_mcp)
        create_review = fake_mcp.tools["create_review"]

        token = mcp_meta_var.set(
            {
                "im_platform": "nanobot",
                "im_user_id": "gateway",
                "source_skill": "review-assistant",
                "tool_name": "create_review",
            }
        )
        try:
            with self.assertRaises(ValueError) as ctx:
                asyncio.run(
                    create_review(
                        case_name="test-case",
                        file_ids=["file-1"],
                        review_types=["stroke_medication_review"],
                    )
                )
        finally:
            mcp_meta_var.reset(token)

        self.assertIn("SERVICE_UNAVAILABLE", str(ctx.exception))
        mock_create_review_queued.assert_not_awaited()

    @patch("app.services.general_task_service.create_general_task")
    @patch("app.core.config.get_settings")
    @patch("app.mcp.tools.resolve_identity")
    @patch("app.mcp.tools.check_tool_gate", return_value=None)
    @patch("app.mcp.tools._get_conn")
    @patch("app.mcp.tools.write_audit_log_safe")
    @patch("app.core.database.get_pool")
    def test_run_general_task_respects_maintenance_gate(
        self,
        mock_pool,
        mock_audit,
        mock_get_conn,
        mock_gate,
        mock_resolve_identity,
        mock_get_settings,
        mock_create_general_task,
    ):
        from app.mcp.identity import McpIdentity
        from app.mcp.tools import mcp_meta_var, register_tools

        conn = MagicMock()
        mock_get_conn.return_value = conn
        mock_pool.return_value = MagicMock(putconn=MagicMock())
        mock_get_settings.return_value = MagicMock(skill_runs_create_accept=False)
        mock_resolve_identity.return_value = McpIdentity(
            binding_id="b1",
            im_platform="nanobot",
            im_user_id="gateway",
            platform_user_id="alice",
            role="member",
            display_name="Alice",
            im_subject="nanobot:alice",
        )

        fake_mcp = _FakeMCP()
        register_tools(fake_mcp)
        run_general_task = fake_mcp.tools["run_general_task"]

        token = mcp_meta_var.set(
            {
                "im_platform": "nanobot",
                "im_user_id": "gateway",
                "source_skill": "general-task",
                "tool_name": "run_general_task",
            }
        )
        try:
            with self.assertRaises(ValueError) as ctx:
                asyncio.run(
                    run_general_task(
                        input_text="hello world",
                    )
                )
        finally:
            mcp_meta_var.reset(token)

        self.assertIn("SERVICE_UNAVAILABLE", str(ctx.exception))
        mock_create_general_task.assert_not_called()


if __name__ == "__main__":
    unittest.main()
