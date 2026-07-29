"""PR10: Tests for referenced_file_ids in chat request model.

Covers:
- SendMessageRequest schema backward compat + new field
- _load_referenced_file_contents visibility logic
- _materialize_snapshots global budget enforcement
- Dedup rule: same file_id in both fields → treated as upload
- Request-path test: api_send_message stores upload/reference ids separately
  under a single global budget
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch, AsyncMock

from app.schemas.chat import SendMessageRequest


# ─── Schema Tests ─────────────────────────────────────────────────────

class TestSendMessageRequestSchema(unittest.TestCase):

    def test_backward_compat_no_referenced(self):
        req = SendMessageRequest(content="hello")
        self.assertIsNone(req.file_ids)
        self.assertIsNone(req.referenced_file_ids)

    def test_file_ids_only(self):
        req = SendMessageRequest(content="hi", file_ids=["f1", "f2"])
        self.assertEqual(req.file_ids, ["f1", "f2"])
        self.assertIsNone(req.referenced_file_ids)

    def test_referenced_file_ids_only(self):
        req = SendMessageRequest(content="hi", referenced_file_ids=["r1"])
        self.assertIsNone(req.file_ids)
        self.assertEqual(req.referenced_file_ids, ["r1"])

    def test_both_fields(self):
        req = SendMessageRequest(
            content="hi", file_ids=["f1"], referenced_file_ids=["r1"]
        )
        self.assertEqual(req.file_ids, ["f1"])
        self.assertEqual(req.referenced_file_ids, ["r1"])


# ─── Visibility Tests ─────────────────────────────────────────────────

class TestLoadReferencedFileContents(unittest.TestCase):

    @patch("app.api.v1.chat.fetch_all")
    def test_empty_file_ids(self, mock_fetch):
        from app.api.v1.chat import _load_referenced_file_contents
        result = _load_referenced_file_contents(MagicMock(), [], "user1")
        self.assertEqual(result, [])
        mock_fetch.assert_not_called()

    @patch("app.api.v1.chat._read_file_content", return_value="file content here")
    @patch("app.api.v1.chat.fetch_all")
    def test_system_file_visible_to_any_user(self, mock_fetch, mock_read):
        from app.api.v1.chat import _load_referenced_file_contents
        mock_fetch.return_value = [{
            "file_id": "sys1", "original_name": "guide.pdf",
            "stored_path": "/data/guide.pdf", "inline_context": None,
            "visibility_scope": "system", "owner_user_id": None,
            "is_searchable": True,
        }]
        result = _load_referenced_file_contents(MagicMock(), ["sys1"], "any_user")
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["origin"], "reference")

    @patch("app.api.v1.chat.fetch_all")
    def test_unreadable_file_filtered_out(self, mock_fetch):
        from app.api.v1.chat import _load_referenced_file_contents
        mock_fetch.return_value = []
        result = _load_referenced_file_contents(MagicMock(), ["private"], "other")
        self.assertEqual(result, [])

    @patch("app.services.object_access_policy._lookup_user_department", return_value=None)
    @patch("app.api.v1.chat.fetch_all")
    def test_sql_includes_visibility_filter(self, mock_fetch, _mock_dept):
        from app.api.v1.chat import _load_referenced_file_contents
        mock_fetch.return_value = []
        _load_referenced_file_contents(MagicMock(), ["f1"], "user1")
        sql = mock_fetch.call_args[0][1]
        # Phase 2: unified policy — owner + system-owned global objects
        self.assertIn("owner_user_id = %s", sql)
        self.assertIn("department_id IS NULL", sql)
        self.assertIn("lifecycle_status = 'active'", sql)

    @patch("app.api.v1.chat.fetch_all")
    def test_files_remaining_limits_ids(self, mock_fetch):
        from app.api.v1.chat import _load_referenced_file_contents
        mock_fetch.return_value = []
        _load_referenced_file_contents(
            MagicMock(), ["f1", "f2", "f3"], "u1",
            files_remaining=2, chars_used=0,
        )
        params = mock_fetch.call_args[0][2]
        # 2 file_ids + 1 user_id = 3 params
        self.assertEqual(len(params), 3)


class TestChatFileReadHelpers(unittest.TestCase):

    @patch("app.services.ingest_service.extract_inline_context", return_value="resolved text")
    @patch("app.api.v1.chat.resolve_file_reference_path")
    def test_read_file_content_uses_resolved_path_for_storage_backed_non_pdf(self, mock_resolve_file_reference_path, mock_extract):
        from app.api.v1.chat import _read_file_content

        with tempfile.TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "note.txt"
            path.write_text("hello", encoding="utf-8")
            mock_resolve_file_reference_path.return_value = path

            result = _read_file_content(
                {
                    "file_id": "f1",
                    "storage_backend": "local",
                    "storage_key": "uploads/note.txt",
                    "stored_path": "/old/storage/uploads/note.txt",
                    "original_name": "note.txt",
                }
            )

        self.assertEqual(result, "resolved text")
        mock_extract.assert_called_once_with(str(path))

    @patch("app.api.v1.chat.resolve_file_reference_path")
    def test_read_file_content_returns_empty_when_strict_string_ref_is_rejected(self, mock_resolve_file_reference_path):
        from app.core.storage import FileResolverError
        from app.api.v1.chat import _read_file_content

        mock_resolve_file_reference_path.side_effect = FileResolverError("STRICT_MODE_REQUIRES_FILE_ROW")

        result = _read_file_content("/old/storage/uploads/note.txt")

        self.assertEqual(result, "")

    @patch("app.api.v1.chat.fetch_one")
    def test_get_file_parse_status_treats_storage_key_pdf_as_pdf(self, mock_fetch_one):
        from app.api.v1.chat import _get_file_parse_status

        mock_fetch_one.side_effect = [
            {
                "original_name": "case.pdf",
                "storage_backend": "local",
                "storage_key": "uploads/case.pdf",
                "stored_path": None,
                "inline_context": "inline ready text",
            },
            {
                "doc_id": "d1",
                "parse_status": "pending",
                "index_status": "pending",
                "is_searchable": False,
                "parse_failed_pages": 0,
            },
        ]

        result = _get_file_parse_status(MagicMock(), "f1")

        self.assertFalse(result["is_ready"])
        self.assertEqual(result["progress"], 10)

    @patch("app.api.v1.chat.fetch_one")
    def test_get_file_parse_status_keeps_chat_pdf_on_fast_text_path(self, mock_fetch_one):
        from app.api.v1.chat import _get_file_parse_status

        mock_fetch_one.return_value = {
            "original_name": "case.pdf",
            "storage_backend": "local",
            "storage_key": "uploads/case.pdf",
            "stored_path": None,
            "inline_context": "快速读取文本",
            "source_channel": "chat_upload",
        }

        result = _get_file_parse_status(MagicMock(), "f1")

        self.assertTrue(result["is_ready"])
        self.assertEqual(result["parse_status"], "ready")
        self.assertEqual(result["source_kind"], "temporary_chat_pdf")
        self.assertEqual(result["parse_quality"], "text_layer_fast")
        self.assertEqual(mock_fetch_one.call_count, 1)

    @patch("app.api.v1.chat.fetch_one")
    def test_get_file_parse_status_marks_scanned_chat_pdf_unavailable(self, mock_fetch_one):
        from app.api.v1.chat import _get_file_parse_status

        mock_fetch_one.return_value = {
            "original_name": "scan.pdf",
            "storage_backend": "local",
            "storage_key": "uploads/scan.pdf",
            "stored_path": None,
            "inline_context": "",
            "source_channel": "chat_upload",
        }

        result = _get_file_parse_status(MagicMock(), "f1")

        self.assertFalse(result["is_ready"])
        self.assertEqual(result["parse_status"], "fast_text_unavailable")
        self.assertEqual(result["readiness_reason"], "fast_text_unavailable")


# ─── Global Budget Tests ──────────────────────────────────────────────

class TestMaterializeSnapshotsBudget(unittest.TestCase):

    def test_chars_used_respected(self):
        from app.api.v1.chat import _materialize_snapshots, _CHAT_MAX_ATTACHMENT_CHARS
        file_map = {
            "f1": {
                "file_id": "f1", "original_name": "a.txt",
                "stored_path": "/a.txt", "inline_context": "x" * 100,
                "is_searchable": False,
            },
        }
        # Budget almost exhausted
        result = _materialize_snapshots(
            ["f1"], file_map, origin="reference",
            chars_used=_CHAT_MAX_ATTACHMENT_CHARS,
        )
        self.assertEqual(len(result), 1)
        self.assertIn("内容过长已省略", result[0]["content_truncated"])

    def test_origin_tag_preserved(self):
        from app.api.v1.chat import _materialize_snapshots
        file_map = {
            "f1": {
                "file_id": "f1", "original_name": "a.txt",
                "stored_path": "/a.txt", "inline_context": "hello",
                "is_searchable": False,
            },
        }
        result = _materialize_snapshots(["f1"], file_map, origin="upload")
        self.assertEqual(result[0]["origin"], "upload")

    def test_storage_key_only_pdf_pending_uses_pdf_placeholder(self):
        from app.api.v1.chat import _materialize_snapshots

        file_map = {
            "f1": {
                "file_id": "f1",
                "original_name": None,
                "storage_key": "uploads/case.pdf",
                "stored_path": None,
                "inline_context": "partial inline text",
                "is_searchable": False,
            },
        }

        result = _materialize_snapshots(["f1"], file_map, origin="upload")

        self.assertEqual(len(result), 1)
        self.assertIn("PDF 正在后台解析中", result[0]["content_truncated"])

    def test_chat_pdf_uses_persisted_fast_text_before_pdf_pending_fallback(self):
        from app.api.v1.chat import _build_attachment_block, _materialize_snapshots

        file_map = {
            "f1": {
                "file_id": "f1", "original_name": "case.pdf",
                "stored_path": "/uploads/case.pdf", "inline_context": "临时文本",
                "source_channel": "chat_upload", "is_searchable": False,
            },
        }

        snapshots = _materialize_snapshots(["f1"], file_map, origin="upload")

        self.assertEqual(snapshots[0]["content_truncated"], "临时文本")
        self.assertEqual(snapshots[0]["source_kind"], "temporary_chat_pdf")
        self.assertEqual(snapshots[0]["parse_quality"], "text_layer_fast")
        block = _build_attachment_block(snapshots)
        self.assertIn('source_kind="temporary_chat_pdf"', block)
        self.assertIn('parse_quality="text_layer_fast"', block)
        self.assertNotIn("PDF 正在后台解析中", block)

    def test_scanned_chat_pdf_does_not_claim_background_parsing(self):
        from app.api.v1.chat import _materialize_snapshots

        snapshots = _materialize_snapshots(["f1"], {
            "f1": {
                "file_id": "f1", "original_name": "scan.pdf",
                "stored_path": "/uploads/scan.pdf", "inline_context": "",
                "source_channel": "chat_upload", "is_searchable": False,
            },
        }, origin="upload")

        self.assertEqual(snapshots[0]["readiness_reason"], "fast_text_unavailable")
        self.assertIn("快速读取不足", snapshots[0]["content_truncated"])
        self.assertNotIn("正在后台解析", snapshots[0]["content_truncated"])


# ─── Dedup Tests ──────────────────────────────────────────────────────

class TestDedupLogic(unittest.TestCase):

    def test_dedup_removes_overlapping_ids(self):
        upload_ids = ["f1", "f2"]
        referenced = ["f2", "f3"]
        ref_ids = [fid for fid in referenced if fid not in set(upload_ids)]
        self.assertEqual(ref_ids, ["f3"])

    def test_dedup_all_overlap(self):
        upload_ids = ["f1", "f2"]
        referenced = ["f1", "f2"]
        ref_ids = [fid for fid in referenced if fid not in set(upload_ids)]
        self.assertEqual(ref_ids, [])

    def test_dedup_empty_uploads(self):
        upload_ids = []
        referenced = ["r1"]
        ref_ids = [fid for fid in referenced if fid not in set(upload_ids)]
        self.assertEqual(ref_ids, ["r1"])


# ─── Request-Path Integration Tests ───────────────────────────────────

class TestApiSendMessageIntegration(unittest.TestCase):
    """Tests that exercise the actual api_send_message flow for PR10 invariants.

    Patches DB + LLM layers to verify:
    1. Upload vs reference ids stored in separate columns
    2. Global attachment budget holds across both sources
    3. Origin tags survive into snapshot storage
    """

    def _setup_patches(self):
        """Return a dict of started patchers and their mocks."""
        patchers = {}
        mocks = {}

        # DB helpers
        patchers["get_conn"] = patch("app.api.v1.chat.get_conn")
        mocks["get_conn"] = patchers["get_conn"].start()
        mock_conn = MagicMock()
        mock_conn.__enter__ = MagicMock(return_value=mock_conn)
        mock_conn.__exit__ = MagicMock(return_value=False)
        mocks["get_conn"].return_value = mock_conn
        mocks["conn"] = mock_conn

        patchers["get_user_id"] = patch("app.api.v1.chat.get_user_id", return_value="u1")
        mocks["get_user_id"] = patchers["get_user_id"].start()

        patchers["get_settings"] = patch("app.api.v1.chat.get_settings")
        mock_settings = MagicMock()
        mock_settings.chat_max_history_messages = 50
        mock_settings.llm_timeout_seconds = 30
        mock_settings.chat_max_tool_rounds = 3
        mock_settings.llm_model_name = "test-model"
        mocks["get_settings"] = patchers["get_settings"].start()
        mocks["get_settings"].return_value = mock_settings

        patchers["require_owner"] = patch("app.api.v1.chat._require_session_owner")
        mocks["require_owner"] = patchers["require_owner"].start()
        mocks["require_owner"].return_value = {"session_id": "s1", "model_name": None}

        patchers["append_msg"] = patch("app.api.v1.chat.append_message")
        mocks["append_msg"] = patchers["append_msg"].start()

        patchers["get_msgs"] = patch("app.api.v1.chat.get_session_messages_core", return_value=[])
        mocks["get_msgs"] = patchers["get_msgs"].start()

        patchers["build_llm"] = patch("app.api.v1.chat.build_core_messages_for_llm", return_value=[])
        mocks["build_llm"] = patchers["build_llm"].start()

        # Loader patches — return snapshots with origin tags
        patchers["load_upload"] = patch("app.api.v1.chat._load_attachment_contents")
        mocks["load_upload"] = patchers["load_upload"].start()

        patchers["load_ref"] = patch("app.api.v1.chat._load_referenced_file_contents")
        mocks["load_ref"] = patchers["load_ref"].start()

        # stream_chat_completion — return empty async generator
        async def empty_stream(*a, **kw):
            return
            yield  # make it an async generator  # noqa: E501

        patchers["stream"] = patch("app.api.v1.chat.stream_chat_completion", side_effect=empty_stream)
        mocks["stream"] = patchers["stream"].start()

        return patchers, mocks

    def _stop_patches(self, patchers):
        for p in patchers.values():
            p.stop()

    def test_mixed_ids_stored_separately(self):
        """Upload and reference file_ids stored in distinct JSON columns."""
        import asyncio
        from app.api.v1.chat import api_send_message
        from app.schemas.chat import SendMessageRequest

        patchers, mocks = self._setup_patches()
        try:
            mocks["load_upload"].return_value = [
                {"file_id": "up1", "filename": "upload.pdf",
                 "content_truncated": "upload content", "origin": "upload"}
            ]
            mocks["load_ref"].return_value = [
                {"file_id": "ref1", "filename": "ref.pdf",
                 "content_truncated": "ref content", "origin": "reference"}
            ]

            req = SendMessageRequest(
                content="test", file_ids=["up1"], referenced_file_ids=["ref1"]
            )

            # Call the endpoint (returns StreamingResponse, we just need the side effects)
            async def run():
                request = MagicMock()
                request.is_disconnected = AsyncMock(return_value=False)
                resp = await api_send_message("s1", req, request=request, user_id="u1")
                # Drain the stream to trigger the generator
                async for _ in resp.body_iterator:
                    pass

            asyncio.get_event_loop().run_until_complete(run())

            # Verify append_message was called with separate id columns
            call_args = mocks["append_msg"].call_args_list[0]  # first call = user msg
            kwargs = call_args[1] if call_args[1] else {}
            # kwargs are passed as **meta, check positional too
            if not kwargs:
                # append_message(conn, session_id, role, content, **meta)
                # The meta kwargs should be passed
                # Let's check all calls
                pass

            # The user message call should have both attachment_ids_json and referenced_ids_json
            user_msg_call = mocks["append_msg"].call_args_list[0]
            _, call_kwargs = user_msg_call
            self.assertIn("attachment_ids_json", call_kwargs)
            self.assertIn("referenced_ids_json", call_kwargs)

            upload_ids = json.loads(call_kwargs["attachment_ids_json"])
            ref_ids = json.loads(call_kwargs["referenced_ids_json"])
            self.assertEqual(upload_ids, ["up1"])
            self.assertEqual(ref_ids, ["ref1"])

            # Snapshot includes both with origin tags
            snapshot = json.loads(call_kwargs["attachment_snapshot_json"])
            origins = {s["origin"] for s in snapshot}
            self.assertEqual(origins, {"upload", "reference"})
        finally:
            self._stop_patches(patchers)

    def test_global_budget_limits_references(self):
        """References get remaining budget after uploads consume their share."""
        import asyncio
        from app.api.v1.chat import api_send_message, _CHAT_MAX_ATTACHMENTS

        patchers, mocks = self._setup_patches()
        try:
            # Uploads consume all 5 slots
            upload_snaps = [
                {"file_id": f"u{i}", "filename": f"u{i}.pdf",
                 "content_truncated": "x" * 100, "origin": "upload"}
                for i in range(_CHAT_MAX_ATTACHMENTS)
            ]
            mocks["load_upload"].return_value = upload_snaps
            # References should NOT be loaded (no remaining slots)
            mocks["load_ref"].return_value = []

            req = SendMessageRequest(
                content="test",
                file_ids=[f"u{i}" for i in range(_CHAT_MAX_ATTACHMENTS)],
                referenced_file_ids=["r1"],
            )

            async def run():
                request = MagicMock()
                request.is_disconnected = AsyncMock(return_value=False)
                resp = await api_send_message("s1", req, request=request, user_id="u1")
                async for _ in resp.body_iterator:
                    pass

            asyncio.get_event_loop().run_until_complete(run())

            # _load_referenced_file_contents should NOT have been called
            # because files_remaining=0
            mocks["load_ref"].assert_not_called()
        finally:
            self._stop_patches(patchers)

    def test_chars_budget_passed_to_references(self):
        """chars_used from uploads is forwarded to reference loader."""
        import asyncio
        from app.api.v1.chat import api_send_message

        patchers, mocks = self._setup_patches()
        try:
            mocks["load_upload"].return_value = [
                {"file_id": "u1", "filename": "u1.pdf",
                 "content_truncated": "x" * 5000, "origin": "upload"}
            ]
            mocks["load_ref"].return_value = []

            req = SendMessageRequest(
                content="test", file_ids=["u1"], referenced_file_ids=["r1"]
            )

            async def run():
                request = MagicMock()
                request.is_disconnected = AsyncMock(return_value=False)
                resp = await api_send_message("s1", req, request=request, user_id="u1")
                async for _ in resp.body_iterator:
                    pass

            asyncio.get_event_loop().run_until_complete(run())

            # Verify chars_used was passed
            ref_call = mocks["load_ref"].call_args
            self.assertEqual(ref_call[1]["chars_used"], 5000)
            self.assertEqual(ref_call[1]["files_remaining"], 4)
        finally:
            self._stop_patches(patchers)

    def test_backward_compat_no_referenced_field(self):
        """Old clients sending only file_ids still work."""
        import asyncio
        from app.api.v1.chat import api_send_message

        patchers, mocks = self._setup_patches()
        try:
            mocks["load_upload"].return_value = [
                {"file_id": "u1", "filename": "u1.pdf",
                 "content_truncated": "content", "origin": "upload"}
            ]

            req = SendMessageRequest(content="test", file_ids=["u1"])

            async def run():
                request = MagicMock()
                request.is_disconnected = AsyncMock(return_value=False)
                resp = await api_send_message("s1", req, request=request, user_id="u1")
                async for _ in resp.body_iterator:
                    pass

            asyncio.get_event_loop().run_until_complete(run())

            # Reference loader never called
            mocks["load_ref"].assert_not_called()

            # Only attachment_ids_json stored, no referenced_ids_json
            user_msg_call = mocks["append_msg"].call_args_list[0]
            _, call_kwargs = user_msg_call
            self.assertIn("attachment_ids_json", call_kwargs)
            self.assertNotIn("referenced_ids_json", call_kwargs)
        finally:
            self._stop_patches(patchers)

    def test_dedup_in_request_path(self):
        """Same file_id in both fields → only treated as upload."""
        import asyncio
        from app.api.v1.chat import api_send_message

        patchers, mocks = self._setup_patches()
        try:
            mocks["load_upload"].return_value = [
                {"file_id": "dup1", "filename": "dup.pdf",
                 "content_truncated": "content", "origin": "upload"}
            ]
            mocks["load_ref"].return_value = []

            req = SendMessageRequest(
                content="test", file_ids=["dup1"], referenced_file_ids=["dup1"]
            )

            async def run():
                request = MagicMock()
                request.is_disconnected = AsyncMock(return_value=False)
                resp = await api_send_message("s1", req, request=request, user_id="u1")
                async for _ in resp.body_iterator:
                    pass

            asyncio.get_event_loop().run_until_complete(run())

            # ref loader not called because dedup removed dup1
            mocks["load_ref"].assert_not_called()
        finally:
            self._stop_patches(patchers)


if __name__ == "__main__":
    unittest.main()
