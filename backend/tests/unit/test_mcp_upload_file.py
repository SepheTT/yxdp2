"""Tests for the MCP upload_file tool."""
from __future__ import annotations

import asyncio
import base64
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class _FakeMCP:
    def __init__(self):
        self.tools: dict[str, object] = {}

    def tool(self, *, name: str, description: str):
        def decorator(fn):
            self.tools[name] = fn
            return fn
        return decorator


class TestUploadFileTool(unittest.TestCase):

    @patch("app.core.config.get_settings")
    @patch("app.core.database.execute")
    @patch("app.mcp.tools.resolve_identity")
    @patch("app.mcp.tools.check_tool_gate", return_value=None)
    @patch("app.mcp.tools._get_conn")
    @patch("app.mcp.tools.write_audit_log_safe")
    @patch("app.core.database.get_pool")
    def test_upload_file_uses_file_size_bytes_and_owner(
        self,
        mock_pool,
        mock_audit,
        mock_get_conn,
        mock_gate,
        mock_resolve_identity,
        mock_db_execute,
        mock_get_settings,
    ):
        from app.mcp.identity import McpIdentity
        from app.mcp.tools import mcp_meta_var, register_tools

        with tempfile.TemporaryDirectory() as tmpdir:
            uploads_dir = Path(tmpdir)
            from app.core.storage import LocalStorageBackend
            self.enterContext(patch("app.core.storage.get_storage", return_value=LocalStorageBackend(uploads_dir)))
            mock_get_settings.return_value = MagicMock(uploads_dir=uploads_dir, storage_root=uploads_dir)
            conn = MagicMock()
            mock_get_conn.return_value = conn
            mock_pool.return_value = MagicMock(putconn=MagicMock())
            mock_resolve_identity.return_value = McpIdentity(
                binding_id="b1",
                im_platform="nanobot",
                im_user_id="gateway",
                platform_user_id="uploader-1",
                role="member",
                display_name="Uploader",
                im_subject="nanobot:gateway",
            )

            fake_mcp = _FakeMCP()
            register_tools(fake_mcp)
            upload_file = fake_mcp.tools["upload_file"]

            token = mcp_meta_var.set({
                "im_platform": "nanobot",
                "im_user_id": "gateway",
                "source_skill": "general-task",
                "tool_name": "upload_file",
            })
            try:
                result = asyncio.run(upload_file(
                    filename="report.txt",
                    content_base64=base64.b64encode(b"hello world").decode("ascii"),
                ))
            finally:
                mcp_meta_var.reset(token)

            sql = mock_db_execute.call_args[0][1]
            params = mock_db_execute.call_args[0][2]
            self.assertIn("file_size_bytes", sql)
            self.assertIn("owner_user_id", sql)
            self.assertNotIn("file_size,", sql)
            self.assertEqual(params[8], "uploader-1")  # uploaded_by after storage fields
            self.assertEqual(params[9], "uploader-1")  # owner_user_id
            self.assertEqual(params[6], 11)
            self.assertEqual(result["size_bytes"], 11)
            self.assertTrue(Path(params[2]).is_file())
            conn.commit.assert_called_once()

    @patch("app.core.config.get_settings")
    @patch("app.core.database.execute", side_effect=RuntimeError("db write failed"))
    @patch("app.mcp.tools.resolve_identity")
    @patch("app.mcp.tools.check_tool_gate", return_value=None)
    @patch("app.mcp.tools._get_conn")
    @patch("app.mcp.tools.write_audit_log_safe")
    @patch("app.core.database.get_pool")
    def test_upload_file_cleans_up_blob_when_insert_fails(
        self,
        mock_pool,
        mock_audit,
        mock_get_conn,
        mock_gate,
        mock_resolve_identity,
        mock_db_execute,
        mock_get_settings,
    ):
        from app.mcp.identity import McpIdentity
        from app.mcp.tools import mcp_meta_var, register_tools

        with tempfile.TemporaryDirectory() as tmpdir:
            uploads_dir = Path(tmpdir)
            from app.core.storage import LocalStorageBackend
            self.enterContext(patch("app.core.storage.get_storage", return_value=LocalStorageBackend(uploads_dir)))
            mock_get_settings.return_value = MagicMock(uploads_dir=uploads_dir, storage_root=uploads_dir)
            conn = MagicMock()
            mock_get_conn.return_value = conn
            mock_pool.return_value = MagicMock(putconn=MagicMock())
            mock_resolve_identity.return_value = McpIdentity(
                binding_id="b1",
                im_platform="nanobot",
                im_user_id="gateway",
                platform_user_id="uploader-1",
                role="member",
                display_name="Uploader",
                im_subject="nanobot:gateway",
            )

            fake_mcp = _FakeMCP()
            register_tools(fake_mcp)
            upload_file = fake_mcp.tools["upload_file"]

            token = mcp_meta_var.set({
                "im_platform": "nanobot",
                "im_user_id": "gateway",
                "source_skill": "general-task",
                "tool_name": "upload_file",
            })
            try:
                with self.assertRaises(ValueError):
                    asyncio.run(upload_file(
                        filename="report.txt",
                        content_base64=base64.b64encode(b"hello world").decode("ascii"),
                    ))
            finally:
                mcp_meta_var.reset(token)

            mcp_dir = uploads_dir / "mcp"
            self.assertTrue(mcp_dir.exists())
            self.assertEqual([p for p in mcp_dir.rglob("*") if p.is_file()], [])


if __name__ == "__main__":
    unittest.main()
