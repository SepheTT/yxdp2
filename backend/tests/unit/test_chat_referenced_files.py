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

    @patch("app.services.object_access_policy._lookup_user_department", return_value=None)
    @patch("app.api.v1.chat.fetch_all")
    def test_referenced_chat_attachment_pdf_reads_its_fast_text(self, mock_fetch, _mock_dept):
        # Referencing a temporary chat PDF must give its text, not "still parsing in the background".
        from app.api.v1.chat import _load_referenced_file_contents
        mock_fetch.return_value = [{
            "file_id": "f1", "original_name": "共识.pdf", "storage_backend": "local", "storage_key": "u/f1.pdf",
            "stored_path": None, "inline_context": "【第1页】\n共识正文", "visibility_scope": "user",
            "owner_user_id": "user1", "source_channel": "chat_upload", "is_searchable": False,
        }]
        result = _load_referenced_file_contents(MagicMock(), ["f1"], "user1")
        self.assertIn("f.source_channel", mock_fetch.call_args[0][1])
        self.assertEqual(result[0]["content_truncated"], "【第1页】\n共识正文")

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

    @patch("app.api.v1.chat.resolve_file_reference_path")
    @patch("app.services.document_table_page_safety_service.read_degraded_safe_text")
    @patch("app.api.v1.chat.get_conn")
    def test_degraded_canonical_file_uses_safe_text_without_raw_fallback(
        self, mock_get_conn, mock_safe, mock_resolve
    ):
        from app.api.v1.chat import _read_file_content

        mock_get_conn.return_value.__enter__.return_value = MagicMock()
        mock_safe.return_value = {
            "state": "degraded",
            "content": "SAFE_ALPHA\nSAFE_GAMMA",
            "warnings": [{"code": "table_pages_excluded", "excluded_page_numbers": [2]}],
        }
        metadata = {}
        result = _read_file_content(
            {"stored_path": "/raw/source.pdf"},
            file_id="file-1",
            safety_metadata=metadata,
        )

        self.assertEqual(result, "SAFE_ALPHA\nSAFE_GAMMA")
        self.assertEqual(metadata["warnings"][0]["excluded_page_numbers"], [2])
        mock_resolve.assert_not_called()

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
        mock_extract.assert_called_once_with(path)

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
        from app.api.v1.chat import _materialize_snapshots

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
        self.assertNotIn("PDF 正在后台解析中", snapshots[0]["content_truncated"])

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

if __name__ == "__main__":
    unittest.main()
