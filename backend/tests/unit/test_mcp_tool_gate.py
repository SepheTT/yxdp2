"""MCP Tool Gate tests — AC 1,2,3,4,5,6,7,8,9 + AC25 (ok/forbidden/error audit)."""
from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.mcp.tool_gate import check_tool_gate


class TestToolGate(unittest.TestCase):
    """AC 1,3,4,6,7,8,9: tool gate logic."""

    # AC 1: shell not in whitelist → FORBIDDEN
    def test_ac1_shell_blocked(self):
        result = check_tool_gate(tool_name="shell", role="admin", source_skill="review-assistant")
        self.assertEqual(result, "FORBIDDEN")

    # AC 3: viewer calling create_review → FORBIDDEN (role gate)
    def test_ac3_viewer_create_review_forbidden(self):
        result = check_tool_gate(tool_name="create_review", role="viewer", source_skill="review-assistant")
        self.assertEqual(result, "FORBIDDEN")

    # AC 4: reviewer calling create_review → pass
    def test_ac4_reviewer_create_review_pass(self):
        result = check_tool_gate(tool_name="create_review", role="reviewer", source_skill="review-assistant")
        self.assertIsNone(result)

    # AC 6: unknown source skill → UNKNOWN_SOURCE_SKILL
    def test_ac6_unknown_source_skill(self):
        result = check_tool_gate(tool_name="search_kb", role="reviewer", source_skill="unknown-skill")
        self.assertEqual(result, "UNKNOWN_SOURCE_SKILL")

    # AC 7: missing source skill (None) → UNKNOWN_SOURCE_SKILL
    def test_ac7_missing_source_skill(self):
        result = check_tool_gate(tool_name="search_kb", role="reviewer", source_skill=None)
        self.assertEqual(result, "UNKNOWN_SOURCE_SKILL")

    # AC 8: kb-search calling create_review → SKILL_TOOL_MISMATCH
    def test_ac8_kb_search_create_review_mismatch(self):
        result = check_tool_gate(tool_name="create_review", role="reviewer", source_skill="kb-search")
        self.assertEqual(result, "SKILL_TOOL_MISMATCH")

    # AC 9: general-task calling get_review_report → SKILL_TOOL_MISMATCH
    def test_ac9_general_task_get_review_report_mismatch(self):
        result = check_tool_gate(tool_name="get_review_report", role="reviewer", source_skill="general-task")
        self.assertEqual(result, "SKILL_TOOL_MISMATCH")

    # Additional: admin role passes all valid combinations
    def test_admin_search_kb_pass(self):
        result = check_tool_gate(tool_name="search_kb", role="admin", source_skill="kb-search")
        self.assertIsNone(result)

    # Additional: review-assistant can access list_reviews
    def test_review_assistant_list_reviews_pass(self):
        result = check_tool_gate(tool_name="list_reviews", role="viewer", source_skill="review-assistant")
        self.assertIsNone(result)

    # Additional: list_skills not in whitelist → FORBIDDEN
    def test_list_skills_not_in_whitelist(self):
        result = check_tool_gate(tool_name="list_skills", role="admin", source_skill="review-assistant")
        self.assertEqual(result, "FORBIDDEN")

    # Additional: empty string source skill → UNKNOWN_SOURCE_SKILL
    def test_empty_source_skill(self):
        result = check_tool_gate(tool_name="search_kb", role="reviewer", source_skill="")
        self.assertEqual(result, "UNKNOWN_SOURCE_SKILL")


class TestWrapperIntegration(unittest.TestCase):
    """AC 2, 5, 25: wrapper-level tests for identity + audit."""

    # AC 2: unbound user → IDENTITY_NOT_BOUND
    @patch("app.mcp.tools.write_audit_log_safe")
    @patch("app.mcp.tools._get_conn")
    @patch("app.mcp.tools.resolve_identity", return_value=None)
    def test_ac2_unbound_user(self, mock_resolve, mock_conn, mock_audit):
        from app.mcp.tools import mcp_tool_wrapper, mcp_meta_var

        @mcp_tool_wrapper("search_kb")
        def dummy_tool(conn, identity, **kwargs):
            return {"result": "ok"}

        # Set contextvar
        mcp_meta_var.set({
            "im_platform": "feishu", "im_user_id": "unbound_user",
            "source_skill": "kb-search", "tool_name": "search_kb",
        })
        mock_conn.return_value = MagicMock()

        with self.assertRaises(ValueError) as ctx:
            asyncio.run(dummy_tool())
        import json as _json
        err = _json.loads(str(ctx.exception))
        self.assertTrue(err["_mcp_error"])
        self.assertEqual(err["error_code"], "IDENTITY_NOT_BOUND")
        self.assertEqual(err["result_status"], "forbidden")
        self.assertEqual(err["rpc_code"], -32001)

        # Verify audit was written with forbidden status
        mock_audit.assert_called_once()
        self.assertEqual(mock_audit.call_args.kwargs["result_status"], "forbidden")
        self.assertEqual(mock_audit.call_args.kwargs["error_code"], "IDENTITY_NOT_BOUND")

    # AC 5: audit log completeness — successful call writes ok
    @patch("app.mcp.tools.write_audit_log_safe")
    @patch("app.mcp.tools._get_conn")
    @patch("app.mcp.tools.check_tool_gate", return_value=None)
    @patch("app.mcp.tools.resolve_identity")
    def test_ac5_audit_ok(self, mock_resolve, mock_gate, mock_conn, mock_audit):
        from app.mcp.tools import mcp_tool_wrapper, mcp_meta_var
        from app.mcp.identity import McpIdentity

        mock_resolve.return_value = McpIdentity(
            binding_id="b1", im_platform="feishu", im_user_id="u1",
            platform_user_id="p1", role="reviewer", display_name="Test",
            im_subject="feishu:u1",
        )

        @mcp_tool_wrapper("search_kb")
        def dummy_tool(conn, identity, **kwargs):
            return {"result": "ok"}

        mcp_meta_var.set({
            "im_platform": "feishu", "im_user_id": "u1",
            "source_skill": "kb-search", "tool_name": "search_kb",
        })
        mock_conn.return_value = MagicMock()

        asyncio.run(dummy_tool())

        mock_audit.assert_called_once()
        self.assertEqual(mock_audit.call_args.kwargs["result_status"], "ok")
        self.assertIsNone(mock_audit.call_args.kwargs["error_code"])

    # AC 25 (partial): forbidden audit path
    @patch("app.mcp.tools.write_audit_log_safe")
    @patch("app.mcp.tools._get_conn")
    @patch("app.mcp.tools.check_tool_gate", return_value="FORBIDDEN")
    @patch("app.mcp.tools.resolve_identity")
    def test_ac25_forbidden_audit(self, mock_resolve, mock_gate, mock_conn, mock_audit):
        from app.mcp.tools import mcp_tool_wrapper, mcp_meta_var
        from app.mcp.identity import McpIdentity

        mock_resolve.return_value = McpIdentity(
            binding_id="b1", im_platform="feishu", im_user_id="u1",
            platform_user_id="p1", role="viewer", display_name="Test",
            im_subject="feishu:u1",
        )

        @mcp_tool_wrapper("create_review")
        def dummy_tool(conn, identity, **kwargs):
            return {"result": "ok"}

        mcp_meta_var.set({
            "im_platform": "feishu", "im_user_id": "u1",
            "source_skill": "review-assistant", "tool_name": "create_review",
        })
        mock_conn.return_value = MagicMock()

        with self.assertRaises(ValueError):
            asyncio.run(dummy_tool())

        mock_audit.assert_called_once()
        self.assertEqual(mock_audit.call_args.kwargs["result_status"], "forbidden")

    # AC 25 (partial): error audit path — runtime exception sanitized
    @patch("app.mcp.tools.write_audit_log_safe")
    @patch("app.mcp.tools._get_conn")
    @patch("app.mcp.tools.check_tool_gate", return_value=None)
    @patch("app.mcp.tools.resolve_identity")
    def test_ac25_error_audit(self, mock_resolve, mock_gate, mock_conn, mock_audit):
        from app.mcp.tools import mcp_tool_wrapper, mcp_meta_var
        from app.mcp.identity import McpIdentity

        mock_resolve.return_value = McpIdentity(
            binding_id="b1", im_platform="feishu", im_user_id="u1",
            platform_user_id="p1", role="reviewer", display_name="Test",
            im_subject="feishu:u1",
        )

        @mcp_tool_wrapper("search_kb")
        def dummy_tool(conn, identity, **kwargs):
            raise RuntimeError("SQL column xyz does not exist")

        mcp_meta_var.set({
            "im_platform": "feishu", "im_user_id": "u1",
            "source_skill": "kb-search", "tool_name": "search_kb",
        })
        mock_conn.return_value = MagicMock()

        # Runtime exception is now sanitized to ValueError with INTERNAL_ERROR
        with self.assertRaises(ValueError) as ctx:
            asyncio.run(dummy_tool())

        import json as _json
        err = _json.loads(str(ctx.exception))
        self.assertTrue(err["_mcp_error"])
        self.assertEqual(err["error_code"], "INTERNAL_ERROR")
        self.assertEqual(err["message"], "Internal server error")
        self.assertEqual(err["rpc_code"], -32002)
        # Internal details NOT leaked
        self.assertNotIn("SQL column", str(ctx.exception))

        mock_audit.assert_called_once()
        self.assertEqual(mock_audit.call_args.kwargs["result_status"], "error")
        self.assertEqual(mock_audit.call_args.kwargs["error_code"], "RuntimeError")


if __name__ == "__main__":
    unittest.main()
