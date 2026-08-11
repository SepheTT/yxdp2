"""Tests for unified upload service and library upload endpoint.

Tests:
1. upload_service.save_uploaded_files — core file persistence logic
2. upload_service.build_upload_response — response contract builder
3. POST /library/files/upload — endpoint contract
4. POST /files — legacy compat facade
5. POST /kb/documents — KB compat path
"""
from __future__ import annotations

import io
import hashlib
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

for mod_name in ("arq", "arq.constants", "qdrant_client", "qdrant_client.models"):
    if mod_name not in sys.modules:
        sys.modules[mod_name] = types.ModuleType(mod_name)
_arq_consts = sys.modules["arq.constants"]
if not hasattr(_arq_consts, "default_queue_name"):
    _arq_consts.default_queue_name = "arq:queue"  # type: ignore[attr-defined]
if not hasattr(_arq_consts, "health_check_key_suffix"):
    _arq_consts.health_check_key_suffix = "health-check"  # type: ignore[attr-defined]

from fastapi import UploadFile


def _make_upload_file(filename: str = "test.pdf", content: bytes = b"PDF content") -> UploadFile:
    """Create a mock UploadFile."""
    return UploadFile(filename=filename, file=io.BytesIO(content))


def _make_empty_upload_file(filename: str = "empty.pdf") -> UploadFile:
    return UploadFile(filename=filename, file=io.BytesIO(b""))


def _mock_batch_result(records: list[dict]):
    """Create a mock UploadBatchResult from a list of file records."""
    from app.services.upload_service import UploadBatchResult
    return UploadBatchResult(uploaded=records, skipped=[], failed=[])


def _mock_skipped_duplicate(existing_file_id: str, original_name: str = "dup.pdf"):
    from app.services.upload_service import UploadBatchResult
    return UploadBatchResult(
        uploaded=[],
        skipped=[{
            "original_name": original_name,
            "relative_path": None,
            "reason": "skipped_duplicate",
            "existing_file_id": existing_file_id,
        }],
        failed=[],
    )


class TestSaveUploadedFiles(unittest.TestCase):
    """Test upload_service.save_uploaded_files."""

    def setUp(self):
        self.execute_calls = []
        self.conn = MagicMock()
        self.tmpdir = tempfile.TemporaryDirectory()
        from app.core.storage import LocalStorageBackend
        self.storage = LocalStorageBackend(Path(self.tmpdir.name))

        self.patcher_execute = patch(
            "app.services.upload_service.execute",
            side_effect=lambda conn, sql, params: self.execute_calls.append((sql, params)),
        )
        self.patcher_storage = patch(
            "app.services.upload_service.get_storage",
            return_value=self.storage,
        )

        self.patcher_execute.start()
        self.patcher_storage.start()

    def tearDown(self):
        self.patcher_execute.stop()
        self.patcher_storage.stop()
        self.tmpdir.cleanup()

    def test_single_file_returns_metadata(self):
        from app.services.upload_service import save_uploaded_files

        files = [_make_upload_file("report.pdf", b"hello")]
        result = save_uploaded_files(
            self.conn, files=files, user_id="alice", source_channel="library_upload",
        )

        self.assertEqual(len(result.uploaded), 1)
        rec = result.uploaded[0]
        self.assertEqual(rec["original_name"], "report.pdf")
        self.assertEqual(rec["visibility_scope"], "user")
        self.assertEqual(rec["owner_user_id"], "alice")
        self.assertEqual(rec["source_channel"], "library_upload")
        self.assertEqual(rec["lifecycle_status"], "active")
        self.assertEqual(rec["storage_backend"], "local")
        self.assertEqual(rec["storage_status"], "available")
        self.assertIsNotNone(rec["storage_last_checked_at"])
        self.assertTrue(rec["storage_key"].startswith("uploads/"))
        self.assertIsNotNone(rec["file_id"])
        self.assertIsNotNone(rec["file_sha256"])
        self.assertEqual(rec["file_size_bytes"], 5)

    def test_empty_file_skipped_default(self):
        """Without skip_dedup, empty file raises ValueError."""
        from app.services.upload_service import save_uploaded_files

        files = [_make_empty_upload_file()]
        # Default skip_dedup=False — empty file should raise
        # But in the new code, empty files are only skipped when skip_dedup=True
        # With skip_dedup=False, they raise ValueError
        with self.assertRaises(ValueError):
            save_uploaded_files(
                self.conn, files=files, user_id="alice", source_channel="legacy",
            )

    def test_empty_file_skipped_with_dedup(self):
        """With skip_dedup=True, empty file is skipped."""
        from app.services.upload_service import save_uploaded_files

        files = [_make_empty_upload_file(), _make_upload_file("valid.pdf")]
        result = save_uploaded_files(
            self.conn, files=files, user_id="alice", source_channel="legacy",
            skip_dedup=True,
        )

        self.assertEqual(len(result.uploaded), 1)
        self.assertEqual(result.uploaded[0]["original_name"], "valid.pdf")
        self.assertEqual(len(result.skipped), 1)
        self.assertEqual(result.skipped[0]["reason"], "skipped_empty")

    def test_multiple_files(self):
        from app.services.upload_service import save_uploaded_files

        files = [_make_upload_file(f"file{i}.pdf", f"content{i}".encode()) for i in range(3)]
        result = save_uploaded_files(
            self.conn, files=files, user_id="bob", source_channel="library_upload",
        )

        self.assertEqual(len(result.uploaded), 3)
        file_ids = [r["file_id"] for r in result.uploaded]
        self.assertEqual(len(set(file_ids)), 3)  # all unique

    def test_source_channel_preserved(self):
        from app.services.upload_service import save_uploaded_files

        for channel in ["legacy", "library_upload", "kb_upload"]:
            files = [_make_upload_file(content=f"ch_{channel}".encode())]
            result = save_uploaded_files(
                self.conn, files=files, user_id="alice", source_channel=channel,
            )
            self.assertEqual(result.uploaded[0]["source_channel"], channel)

    def test_folder_id_passed_through(self):
        from app.services.upload_service import save_uploaded_files

        files = [_make_upload_file()]
        result = save_uploaded_files(
            self.conn, files=files, user_id="alice",
            source_channel="library_upload", folder_id="folder-123",
        )
        self.assertEqual(result.uploaded[0]["folder_id"], "folder-123")

    def test_db_insert_called(self):
        from app.services.upload_service import save_uploaded_files

        files = [_make_upload_file()]
        save_uploaded_files(self.conn, files=files, user_id="alice", source_channel="legacy")

        self.assertEqual(len(self.execute_calls), 1)
        sql = self.execute_calls[0][0]
        self.assertIn("INSERT INTO files", sql)
        self.assertIn("visibility_scope", sql)
        self.assertIn("source_channel", sql)

    def test_skip_dedup_skips_same_sha256(self):
        """With skip_dedup=True, duplicate SHA256 files are skipped."""
        from app.services.upload_service import save_uploaded_files

        files = [
            _make_upload_file("a.pdf", b"same content"),
            _make_upload_file("b.pdf", b"same content"),
        ]
        result = save_uploaded_files(
            self.conn, files=files, user_id="alice",
            source_channel="library_upload", skip_dedup=True,
        )
        self.assertEqual(len(result.uploaded), 1)
        self.assertEqual(len(result.skipped), 1)
        self.assertEqual(result.skipped[0]["reason"], "skipped_duplicate")

    def test_dedup_as_success_returns_existing_file(self):
        from app.services.upload_service import save_uploaded_files

        files = [
            _make_upload_file("a.pdf", b"same content"),
            _make_upload_file("b.pdf", b"same content"),
        ]
        result = save_uploaded_files(
            self.conn,
            files=files,
            user_id="admin",
            source_channel="system_kb_upload",
            visibility_scope="system",
            owner_user_id="system",
            skip_dedup=True,
            dedup_as_success=True,
        )

        self.assertEqual(len(result.uploaded), 1)
        self.assertEqual(len(result.deduped), 1)
        self.assertEqual(result.deduped[0]["file_id"], result.uploaded[0]["file_id"])
        self.assertTrue(result.deduped[0]["dedup_hit"])
        self.assertEqual(result.skipped, [])

    @patch("app.services.upload_service._find_existing_file")
    def test_skip_dedup_passes_source_channel_for_user_scope(self, mock_find):
        from app.services.upload_service import save_uploaded_files

        mock_find.return_value = None
        result = save_uploaded_files(
            self.conn,
            files=[_make_upload_file("chat.pdf", b"chat content")],
            user_id="alice",
            source_channel="chat_upload",
            visibility_scope="user",
            skip_dedup=True,
        )

        self.assertEqual(len(result.uploaded), 1)
        self.assertEqual(mock_find.call_args.kwargs["visibility_scope"], "user")
        self.assertEqual(mock_find.call_args.kwargs["owner_user_id"], "alice")
        self.assertEqual(mock_find.call_args.kwargs["source_channel"], "chat_upload")

    @patch("app.services.upload_service.fetch_all")
    def test_skip_dedup_restores_missing_existing_file_from_reupload(self, mock_fetch_all):
        from app.services.upload_service import save_uploaded_files

        content = b"restored duplicate bytes"
        sha256 = hashlib.sha256(content).hexdigest()
        existing_key = "uploads/existing-restored.pdf"
        existing_path = self.storage.local_path(existing_key)
        mock_fetch_all.return_value = [
            {
                "file_id": "f-existing",
                "original_name": "existing.pdf",
                "stored_path": str(existing_path),
                "file_sha256": sha256,
                "file_size_bytes": len(content),
                "visibility_scope": "user",
                "owner_user_id": "alice",
                "folder_id": None,
                "source_channel": "chat_upload",
                "lifecycle_status": "active",
                "storage_backend": "local",
                "storage_key": existing_key,
                "storage_status": "missing",
                "storage_last_checked_at": "2026-04-18T00:00:00+00:00",
            }
        ]

        result = save_uploaded_files(
            self.conn,
            files=[_make_upload_file("existing.pdf", content)],
            user_id="alice",
            source_channel="chat_upload",
            visibility_scope="user",
            skip_dedup=True,
        )

        self.assertEqual(result.uploaded, [])
        self.assertEqual(len(result.skipped), 1)
        self.assertEqual(result.skipped[0]["reason"], "skipped_duplicate")
        self.assertEqual(result.skipped[0]["existing_file_id"], "f-existing")
        self.assertTrue(result.skipped[0]["restored_from_upload"])
        self.assertTrue(existing_path.is_file())
        self.assertEqual(existing_path.read_bytes(), content)
        self.assertEqual(len(self.execute_calls), 1)
        sql, params = self.execute_calls[0]
        self.assertIn("UPDATE files", sql)
        self.assertNotIn("INSERT INTO files", sql)
        self.assertEqual(params[0], str(existing_path))
        self.assertEqual(params[2], existing_key)
        self.assertEqual(params[-1], "f-existing")

    @patch("app.services.upload_service.require_local_path")
    @patch("app.services.upload_service.fetch_all")
    def test_find_existing_file_ignores_malformed_storage_key_and_falls_back_to_metadata(
        self,
        mock_fetch_all,
        mock_require_local_path,
    ):
        from app.core.storage import StorageKeyError
        from app.services.upload_service import _find_existing_file

        mock_fetch_all.return_value = [
            {
                "file_id": "f-existing",
                "storage_backend": "local",
                "storage_key": "../escape.pdf",
                "stored_path": None,
            }
        ]
        mock_require_local_path.side_effect = StorageKeyError("STORAGE_KEY_PATH_TRAVERSAL")

        result = _find_existing_file(
            self.conn,
            sha256="a" * 64,
            visibility_scope="user",
            owner_user_id="alice",
        )

        self.assertEqual(result["file_id"], "f-existing")

    @patch("app.services.upload_service.require_local_path")
    @patch("app.services.upload_service.fetch_all")
    def test_find_existing_file_scopes_system_dedup_by_source_channel(
        self,
        mock_fetch_all,
        mock_require_local_path,
    ):
        from app.services.upload_service import _find_existing_file

        mock_fetch_all.return_value = []

        _find_existing_file(
            self.conn,
            sha256="b" * 64,
            visibility_scope="system",
            owner_user_id="system",
            source_channel="system_kb_upload",
        )

        sql = mock_fetch_all.call_args.args[1]
        params = mock_fetch_all.call_args.args[2]
        self.assertIn("f.source_channel = %s", sql)
        self.assertEqual(params, ("b" * 64, "system_kb_upload"))

    @patch("app.services.upload_service.fetch_all")
    def test_find_existing_file_scopes_user_dedup_by_source_channel(self, mock_fetch_all):
        from app.services.upload_service import _find_existing_file

        mock_fetch_all.return_value = []

        _find_existing_file(
            self.conn,
            sha256="c" * 64,
            visibility_scope="user",
            owner_user_id="alice",
            source_channel="chat_upload",
        )

        sql = mock_fetch_all.call_args.args[1]
        params = mock_fetch_all.call_args.args[2]
        self.assertIn("f.visibility_scope = 'user' AND f.owner_user_id = %s", sql)
        self.assertIn("f.source_channel = %s", sql)
        self.assertEqual(params, ("c" * 64, "alice", "chat_upload"))

    @patch("app.services.upload_service.fetch_all")
    def test_find_existing_file_without_source_channel_preserves_legacy_fallback(self, mock_fetch_all):
        from app.services.upload_service import _find_existing_file

        mock_fetch_all.return_value = []

        _find_existing_file(
            self.conn,
            sha256="d" * 64,
            visibility_scope="system",
            owner_user_id="system",
        )

        sql = mock_fetch_all.call_args.args[1]
        params = mock_fetch_all.call_args.args[2]
        self.assertNotIn("f.source_channel = %s", sql)
        self.assertIn("COALESCE(f.source_channel, '') <> 'external_facade'", sql)
        self.assertEqual(params, ("d" * 64,))

    def test_no_dedup_mints_new_ids_for_same_content(self):
        """Without skip_dedup, same content gets separate file_ids."""
        from app.services.upload_service import save_uploaded_files

        files = [
            _make_upload_file("a.pdf", b"same content"),
            _make_upload_file("b.pdf", b"same content"),
        ]
        result = save_uploaded_files(
            self.conn, files=files, user_id="alice",
            source_channel="library_upload", skip_dedup=False,
        )
        self.assertEqual(len(result.uploaded), 2)
        self.assertNotEqual(result.uploaded[0]["file_id"], result.uploaded[1]["file_id"])

    def test_extension_check_rejects_unsupported(self):
        """With check_extension=True, unsupported extensions are rejected."""
        from app.services.upload_service import save_uploaded_files

        files = [_make_upload_file("script.py", b"print('hi')")]
        result = save_uploaded_files(
            self.conn, files=files, user_id="alice",
            source_channel="library_upload", skip_dedup=True, check_extension=True,
        )
        self.assertEqual(len(result.uploaded), 0)
        self.assertEqual(len(result.skipped), 1)
        self.assertEqual(result.skipped[0]["reason"], "skipped_unsupported")

    def test_extension_check_accepts_structured_text_files(self):
        """Structured text files accepted by chat/library preview are uploadable."""
        from app.services.upload_service import save_uploaded_files

        files = [
            _make_upload_file("data.json", b'{"ok": true}'),
            _make_upload_file("rows.jsonl", b'{"row": 1}\n{"row": 2}\n'),
            _make_upload_file("payload.xml", b"<root>ok</root>"),
            _make_upload_file("page.html", b"<html><body>ok</body></html>"),
        ]

        result = save_uploaded_files(
            self.conn,
            files=files,
            user_id="alice",
            source_channel="library_upload",
            check_extension=True,
        )

        self.assertEqual(len(result.uploaded), 4)
        self.assertEqual([rec["original_name"] for rec in result.uploaded], [
            "data.json",
            "rows.jsonl",
            "payload.xml",
            "page.html",
        ])
        self.assertEqual(result.skipped, [])

    def test_sqlite_runtime_input_allowed_when_extension_check_is_disabled(self):
        """Case/sandbox runtime uploads can carry SQLite without global doc allowlisting."""
        from app.services.upload_service import save_uploaded_files

        files = [_make_upload_file("encounter.sqlite", b"SQLite payload")]
        result = save_uploaded_files(
            self.conn,
            files=files,
            user_id="alice",
            source_channel="legacy",
            skip_dedup=True,
            check_extension=False,
        )

        self.assertEqual(len(result.uploaded), 1)
        self.assertEqual(result.uploaded[0]["original_name"], "encounter.sqlite")

    def test_sqlite_still_rejected_by_checked_library_upload(self):
        """Ordinary checked library/chat uploads must not treat SQLite as a document."""
        from app.services.upload_service import save_uploaded_files

        files = [_make_upload_file("encounter.sqlite", b"SQLite payload")]
        result = save_uploaded_files(
            self.conn,
            files=files,
            user_id="alice",
            source_channel="library_upload",
            skip_dedup=True,
            check_extension=True,
        )

        self.assertEqual(len(result.uploaded), 0)
        self.assertEqual(len(result.skipped), 1)
        self.assertEqual(result.skipped[0]["reason"], "skipped_unsupported")

    def test_extension_check_raises_without_dedup(self):
        """With check_extension=True and skip_dedup=False, unsupported raises."""
        from app.services.upload_service import save_uploaded_files

        files = [_make_upload_file("script.py", b"print('hi')")]
        with self.assertRaises(ValueError):
            save_uploaded_files(
                self.conn, files=files, user_id="alice",
                source_channel="library_upload", skip_dedup=False, check_extension=True,
            )


class TestCleanupStaleUploads(unittest.TestCase):
    def test_cleanup_stale_uploads_keeps_storage_key_and_legacy_path_rows(self):
        from app.services.upload_service import cleanup_stale_uploads

        with tempfile.TemporaryDirectory() as tmp_dir:
            uploads_dir = Path(tmp_dir)
            keep_key = uploads_dir / "11111111-1111-1111-1111-111111111111.pdf"
            keep_legacy = uploads_dir / "22222222-2222-2222-2222-222222222222.pdf"
            orphan = uploads_dir / "33333333-3333-3333-3333-333333333333.pdf"
            for path in (keep_key, keep_legacy, orphan):
                path.write_bytes(b"pdf")
                old_time = 0
                os.utime(path, (old_time, old_time))

            mock_settings = MagicMock(uploads_dir=uploads_dir)
            mock_conn = MagicMock()
            mock_get_conn = MagicMock()
            mock_get_conn.return_value.__enter__ = MagicMock(return_value=mock_conn)
            mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)

            with patch("app.services.upload_service.get_settings", return_value=mock_settings), \
                 patch("app.core.database.get_conn", mock_get_conn), \
                 patch("app.core.database.fetch_all", return_value=[
                     {"storage_key": f"uploads/{keep_key.name}", "stored_path": None},
                     {"storage_key": None, "stored_path": str(keep_legacy)},
                 ]):
                cleanup_stale_uploads()

            self.assertTrue(keep_key.exists())
            self.assertTrue(keep_legacy.exists())
            self.assertFalse(orphan.exists())


class TestReconcileDbAgainstDisk(unittest.TestCase):
    """Storage 1: startup reconcile flags records whose local file is gone."""

    def _mock_conn(self):
        conn = MagicMock()
        get_conn = MagicMock()
        get_conn.return_value.__enter__ = MagicMock(return_value=conn)
        get_conn.return_value.__exit__ = MagicMock(return_value=False)
        return conn, get_conn

    def test_flags_missing_file_via_storage_key(self):
        from app.services.upload_service import reconcile_db_against_disk

        with tempfile.TemporaryDirectory() as tmp_dir:
            storage_root = Path(tmp_dir)
            uploads_dir = storage_root / "uploads"
            uploads_dir.mkdir()
            present = uploads_dir / "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa.pdf"
            present.write_bytes(b"pdf")
            # Don't create the other file — it should be flagged.

            mock_settings = MagicMock(storage_root=str(storage_root))
            conn, get_conn = self._mock_conn()
            rows_first_batch = [
                {
                    "file_id": "f-present",
                    "storage_key": f"uploads/{present.name}",
                    "stored_path": None,
                    "storage_status": "available",
                    "storage_missing_detected_at": None,
                },
                {
                    "file_id": "f-missing",
                    "storage_key": "uploads/bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb.pdf",
                    "stored_path": None,
                    "storage_status": "available",
                    "storage_missing_detected_at": None,
                },
            ]
            update_calls: list[tuple] = []

            def fake_execute(c, sql, params):
                update_calls.append((sql, params))

            with patch("app.services.upload_service.get_settings", return_value=mock_settings), \
                 patch("app.core.database.get_conn", get_conn), \
                 patch("app.core.database.fetch_all", side_effect=[rows_first_batch, []]), \
                 patch("app.services.upload_service.execute", side_effect=fake_execute):
                stats = reconcile_db_against_disk(batch_size=500)

        self.assertEqual(stats["scanned"], 2)
        self.assertEqual(stats["flagged_missing"], 1)
        self.assertEqual(stats["errors"], 0)
        self.assertEqual(len(update_calls), 1)
        sql, params = update_calls[0]
        self.assertIn("storage_status = 'missing'", sql)
        self.assertEqual(list(params[2]), ["f-missing"])

    def test_no_updates_when_all_present(self):
        from app.services.upload_service import reconcile_db_against_disk

        with tempfile.TemporaryDirectory() as tmp_dir:
            storage_root = Path(tmp_dir)
            uploads_dir = storage_root / "uploads"
            uploads_dir.mkdir()
            for uuid in ("cccccccc-cccc-cccc-cccc-cccccccccccc", "dddddddd-dddd-dddd-dddd-dddddddddddd"):
                (uploads_dir / f"{uuid}.pdf").write_bytes(b"pdf")

            mock_settings = MagicMock(storage_root=str(storage_root))
            conn, get_conn = self._mock_conn()
            rows = [
                {
                    "file_id": "f1",
                    "storage_key": "uploads/cccccccc-cccc-cccc-cccc-cccccccccccc.pdf",
                    "stored_path": None,
                    "storage_status": "available",
                    "storage_missing_detected_at": None,
                },
                {
                    "file_id": "f2",
                    "storage_key": "uploads/dddddddd-dddd-dddd-dddd-dddddddddddd.pdf",
                    "stored_path": None,
                    "storage_status": "available",
                    "storage_missing_detected_at": None,
                },
            ]
            update_calls: list[tuple] = []

            def fake_execute(c, sql, params):
                update_calls.append((sql, params))

            with patch("app.services.upload_service.get_settings", return_value=mock_settings), \
                 patch("app.core.database.get_conn", get_conn), \
                 patch("app.core.database.fetch_all", side_effect=[rows, []]), \
                 patch("app.services.upload_service.execute", side_effect=fake_execute):
                stats = reconcile_db_against_disk(batch_size=500)

        self.assertEqual(stats["scanned"], 2)
        self.assertEqual(stats["flagged_missing"], 0)
        self.assertEqual(update_calls, [])

    def test_falls_back_to_stored_path_rebasing_when_no_storage_key(self):
        from app.services.upload_service import reconcile_db_against_disk

        with tempfile.TemporaryDirectory() as tmp_dir:
            storage_root = Path(tmp_dir)
            uploads_dir = storage_root / "uploads"
            uploads_dir.mkdir()
            # Present file — row will reference a legacy absolute path from
            # another environment. normalize_stored_path rebases to current root.
            present = uploads_dir / "eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee.pdf"
            present.write_bytes(b"pdf")

            mock_settings = MagicMock(storage_root=str(storage_root))
            conn, get_conn = self._mock_conn()
            rows = [
                {
                    "file_id": "f-legacy",
                    "storage_key": None,
                    # Path from a different environment — anchor is /storage/
                    "stored_path": f"/some/other/env/storage/uploads/{present.name}",
                    "storage_status": "available",
                    "storage_missing_detected_at": None,
                },
            ]
            update_calls: list[tuple] = []

            def fake_execute(c, sql, params):
                update_calls.append((sql, params))

            with patch("app.services.upload_service.get_settings", return_value=mock_settings), \
                 patch("app.core.database.get_conn", get_conn), \
                 patch("app.core.database.fetch_all", side_effect=[rows, []]), \
                 patch("app.services.upload_service.execute", side_effect=fake_execute), \
                 patch("app.core.config.get_settings", return_value=mock_settings):
                stats = reconcile_db_against_disk(batch_size=500)

        self.assertEqual(stats["scanned"], 1)
        self.assertEqual(stats["flagged_missing"], 0)
        self.assertEqual(update_calls, [])

    def test_restores_missing_status_when_file_reappears(self):
        from app.services.upload_service import reconcile_db_against_disk

        with tempfile.TemporaryDirectory() as tmp_dir:
            storage_root = Path(tmp_dir)
            uploads_dir = storage_root / "uploads"
            uploads_dir.mkdir()
            present = uploads_dir / "ffffffff-ffff-ffff-ffff-ffffffffffff.pdf"
            present.write_bytes(b"pdf")

            mock_settings = MagicMock(storage_root=str(storage_root))
            conn, get_conn = self._mock_conn()
            rows = [
                {
                    "file_id": "f-restored",
                    "storage_key": f"uploads/{present.name}",
                    "stored_path": None,
                    "storage_status": "missing",
                    "storage_missing_detected_at": "2026-04-18T00:00:00+00:00",
                },
            ]
            update_calls: list[tuple] = []

            def fake_execute(c, sql, params):
                update_calls.append((sql, params))

            with patch("app.services.upload_service.get_settings", return_value=mock_settings), \
                 patch("app.core.database.get_conn", get_conn), \
                 patch("app.core.database.fetch_all", side_effect=[rows, []]), \
                 patch("app.services.upload_service.execute", side_effect=fake_execute):
                stats = reconcile_db_against_disk(batch_size=500)

        self.assertEqual(stats["scanned"], 1)
        self.assertEqual(stats["flagged_missing"], 0)
        self.assertEqual(stats["restored_available"], 1)
        self.assertEqual(len(update_calls), 1)
        sql, params = update_calls[0]
        self.assertIn("storage_status = 'available'", sql)
        self.assertEqual(list(params[1]), ["f-restored"])


class TestRegisterCopiedFile(unittest.TestCase):
    def test_copies_file_and_records_metadata(self):
        from app.services.upload_service import register_copied_file

        execute_calls = []
        source_bytes = b"artifact output"

        with tempfile.TemporaryDirectory() as tmpdir:
            temp_root = Path(tmpdir)
            source_path = temp_root / "report.html"
            source_path.write_bytes(source_bytes)
            from app.core.storage import LocalStorageBackend
            storage = LocalStorageBackend(temp_root)

            with patch(
                "app.services.upload_service.execute",
                side_effect=lambda conn, sql, params: execute_calls.append((sql, params)),
            ), patch(
                "app.services.upload_service.get_storage",
                return_value=storage,
            ):
                result = register_copied_file(
                    MagicMock(),
                    source_path=source_path,
                    original_name="saved-report.html",
                    user_id="alice",
                    owner_user_id="alice",
                    visibility_scope="user",
                    source_channel="chat_artifact",
                )

            stored_path = Path(result["stored_path"])
            self.assertTrue(stored_path.is_file())
            self.assertEqual(stored_path.read_bytes(), source_bytes)
            self.assertEqual(result["original_name"], "saved-report.html")
            self.assertEqual(result["file_size_bytes"], len(source_bytes))
            self.assertEqual(result["file_sha256"], hashlib.sha256(source_bytes).hexdigest())
            self.assertEqual(result["source_channel"], "chat_artifact")
            self.assertIsNotNone(result["storage_last_checked_at"])
            self.assertEqual(len(execute_calls), 1)


class TestBuildUploadResponse(unittest.TestCase):
    """Test upload_service.build_upload_response contract."""

    def setUp(self):
        self.patcher = patch("app.services.upload_service.fetch_one")
        self.mock_fetch = self.patcher.start()

    def tearDown(self):
        self.patcher.stop()

    def test_no_kb_doc_returns_null_doc_fields(self):
        from app.services.upload_service import build_upload_response

        self.mock_fetch.return_value = None
        conn = MagicMock()

        records = [{
            "file_id": "f1",
            "original_name": "test.pdf",
            "visibility_scope": "user",
            "folder_id": None,
            "source_channel": "library_upload",
        }]

        result = build_upload_response(conn, records)

        self.assertEqual(len(result), 1)
        entry = result[0]
        self.assertEqual(entry["file_id"], "f1")
        self.assertIsNone(entry["doc_id"])
        self.assertIsNone(entry["parse_status"])
        self.assertIsNone(entry["index_status"])
        self.assertFalse(entry["is_searchable"])

    def test_with_kb_doc_returns_status(self):
        from app.services.upload_service import build_upload_response

        self.mock_fetch.return_value = {
            "doc_id": "d1",
            "doc_type": "other",
            "parse_status": "success",
            "index_status": "success",
            "is_searchable": True,
        }
        conn = MagicMock()

        records = [{
            "file_id": "f1",
            "original_name": "test.pdf",
            "visibility_scope": "user",
            "folder_id": None,
            "source_channel": "library_upload",
        }]

        result = build_upload_response(conn, records)

        entry = result[0]
        self.assertEqual(entry["doc_id"], "d1")
        self.assertEqual(entry["parse_status"], "success")
        self.assertTrue(entry["is_searchable"])

    def test_response_contract_fields(self):
        """All required fields must be present in response."""
        from app.services.upload_service import build_upload_response

        self.mock_fetch.return_value = None
        conn = MagicMock()

        records = [{
            "file_id": "f1",
            "original_name": "test.pdf",
            "visibility_scope": "user",
            "folder_id": "folder-1",
            "source_channel": "library_upload",
        }]

        result = build_upload_response(conn, records)
        entry = result[0]

        required_fields = [
            "file_id", "original_name", "visibility_scope", "folder_id",
            "source_channel", "doc_id", "doc_type", "parse_status", "index_status", "is_searchable",
            "dedup_hit", "existing_file_id",
        ]
        for field in required_fields:
            self.assertIn(field, entry, f"Missing required field: {field}")

    def test_dedup_response_contract_fields(self):
        from app.services.upload_service import build_upload_response

        self.mock_fetch.return_value = {
            "doc_id": "d-existing",
            "doc_type": "other",
            "parse_status": "success",
            "index_status": "success",
            "is_searchable": True,
        }
        conn = MagicMock()

        result = build_upload_response(conn, [{
            "file_id": "f-existing",
            "original_name": "dup.pdf",
            "visibility_scope": "system",
            "folder_id": None,
            "source_channel": "system_kb_upload",
            "dedup_hit": True,
            "existing_file_id": "f-existing",
        }])

        entry = result[0]
        self.assertTrue(entry["dedup_hit"])
        self.assertEqual(entry["existing_file_id"], "f-existing")
        self.assertEqual(entry["doc_id"], "d-existing")


class TestLibraryUploadEndpoint(unittest.TestCase):
    """Test POST /api/v1/library/files/upload endpoint."""

    def setUp(self):
        self.patcher_save = patch(
            "app.api.v1.library.save_uploaded_files",
            return_value=_mock_batch_result([{
                "file_id": "f-new",
                "original_name": "uploaded.pdf",
                "stored_path": "/tmp/uploads/f-new.pdf",
                "visibility_scope": "user",
                "owner_user_id": "test-user",
                "folder_id": None,
                "source_channel": "library_upload",
            }]),
        )
        self.patcher_pending = patch(
            "app.api.v1.library.create_pending_kb_document",
            return_value={
                "doc_id": "d-new",
                "doc_type": "other",
                "parse_status": "pending",
                "index_status": "pending",
                "is_searchable": False,
            },
        )
        self.patcher_response = patch(
            "app.api.v1.library.build_upload_response",
            return_value=[{
                "file_id": "f-new",
                "original_name": "uploaded.pdf",
                "visibility_scope": "user",
                "folder_id": None,
                "source_channel": "library_upload",
                "doc_id": "d-new",
                "doc_type": "other",
                "parse_status": "pending",
                "index_status": "pending",
                "is_searchable": False,
            }],
        )
        self.patcher_ingest = patch(
            "app.api.v1.library.enqueue_library_ingest",
            return_value="queued",
        )
        self.patcher_extract = patch(
            "app.api.v1.library.extract_inline_context",
            return_value="extracted text",
        )
        self.patcher_store = patch(
            "app.api.v1.library.store_inline_context",
        )
        self.patcher_worker = patch(
            "app.services.ingest_service._is_worker_alive",
            return_value=True,
        )
        self.mock_save = self.patcher_save.start()
        self.mock_pending = self.patcher_pending.start()
        self.mock_response = self.patcher_response.start()
        self.mock_ingest = self.patcher_ingest.start()
        self.mock_extract = self.patcher_extract.start()
        self.mock_store = self.patcher_store.start()
        self.mock_worker = self.patcher_worker.start()

    def tearDown(self):
        self.patcher_save.stop()
        self.patcher_pending.stop()
        self.patcher_response.stop()
        self.patcher_ingest.stop()
        self.patcher_extract.stop()
        self.patcher_store.stop()
        self.patcher_worker.stop()

    def test_endpoint_returns_files_array(self):
        from fastapi.testclient import TestClient
        from app.api.v1.library import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        app = FastAPI()
        app.include_router(router)

        # Override dependencies
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="test-user", role="member", display_name="Test", auth_method="test"),
        }

        client = TestClient(app)
        resp = client.post(
            "/library/files/upload",
            files=[("files", ("test.pdf", b"content", "application/pdf"))],
        )

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["success"])
        self.assertIn("files", body["data"])
        self.assertEqual(len(body["data"]["files"]), 1)
        self.assertIn("summary", body["data"])
        self.assertIn("skipped", body["data"])
        self.assertIn("failed", body["data"])

        entry = body["data"]["files"][0]
        self.assertEqual(entry["file_id"], "f-new")
        self.assertEqual(entry["source_channel"], "library_upload")
        self.assertEqual(self.mock_pending.call_args.kwargs.get("kb_tier"), "personal")

    def test_endpoint_rejects_empty_files(self):
        from fastapi.testclient import TestClient
        from app.api.v1.library import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="test-user", role="member", display_name="Test", auth_method="test"),
        }

        client = TestClient(app)
        resp = client.post("/library/files/upload")
        self.assertEqual(resp.status_code, 422)

    def test_system_scope_requires_admin(self):
        """System scope upload without admin role should fail."""
        from fastapi.testclient import TestClient
        from app.api.v1.library import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="test-user", role="member", display_name="Test", auth_method="test"),
        }

        client = TestClient(app)
        resp = client.post(
            "/library/files/upload",
            files=[("files", ("test.pdf", b"content", "application/pdf"))],
            data={"visibility_scope": "system"},
        )
        self.assertEqual(resp.status_code, 403)

    def test_chat_upload_uses_chat_source_channel(self):
        from fastapi.testclient import TestClient
        from app.api.v1.library import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="test-user", role="member", display_name="Test", auth_method="test"),
        }

        client = TestClient(app)
        resp = client.post(
            "/library/files/upload",
            files=[("files", ("test.pdf", b"content", "application/pdf"))],
            data={"upload_origin": "chat"},
        )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.mock_save.call_args.kwargs.get("source_channel"), "chat_upload")
        # Chat attachments are a session-only PyMuPDF fast path. They must not
        # manufacture a KB document or an async ingest job.
        self.mock_pending.assert_not_called()
        self.mock_ingest.assert_not_called()
        self.mock_worker.assert_not_called()
        self.mock_extract.assert_called_once_with(
            unittest.mock.ANY,
            pdf_mode="text_layer_only",
        )
        attachment = resp.json()["data"]["files"][0]
        self.assertTrue(attachment["is_ready"])
        self.assertEqual(attachment["source_kind"], "temporary_chat_pdf")
        self.assertEqual(attachment["parse_quality"], "text_layer_fast")

    def test_scanned_chat_pdf_returns_terminal_fast_text_unavailable(self):
        from fastapi.testclient import TestClient
        from app.api.v1.library import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        self.mock_extract.return_value = ""
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="test-user", role="member", display_name="Test", auth_method="test"),
        }

        resp = TestClient(app).post(
            "/library/files/upload",
            files=[("files", ("scan.pdf", b"content", "application/pdf"))],
            data={"upload_origin": "chat"},
        )

        self.assertEqual(resp.status_code, 200)
        attachment = resp.json()["data"]["files"][0]
        self.assertFalse(attachment["is_ready"])
        self.assertEqual(attachment["parse_status"], "fast_text_unavailable")
        self.assertEqual(attachment["readiness_reason"], "fast_text_unavailable")
        self.mock_pending.assert_not_called()
        self.mock_ingest.assert_not_called()

    def test_chat_duplicate_stays_in_skipped_contract(self):
        from fastapi.testclient import TestClient
        from app.api.v1.library import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        self.mock_save.return_value = _mock_skipped_duplicate("f-existing", "dup.pdf")
        self.mock_response.return_value = []

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="test-user", role="member", display_name="Test", auth_method="test"),
        }

        client = TestClient(app)
        resp = client.post(
            "/library/files/upload",
            files=[("files", ("dup.pdf", b"same", "application/pdf"))],
            data={"upload_origin": "chat"},
        )

        self.assertEqual(resp.status_code, 200)
        body = resp.json()["data"]
        self.assertEqual(body["summary"]["deduped"], 0)
        self.assertEqual(body["summary"]["skipped_duplicate"], 1)
        self.assertEqual(body["skipped"][0]["existing_file_id"], "f-existing")
        self.mock_pending.assert_not_called()
        self.assertFalse(self.mock_save.call_args.kwargs.get("dedup_as_success"))

    def test_system_kb_dedup_returns_success_contract(self):
        from app.services.upload_service import UploadBatchResult
        from fastapi.testclient import TestClient
        from app.api.v1.library import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        dedup_record = {
            "file_id": "f-existing",
            "original_name": "dup.pdf",
            "stored_path": "/tmp/uploads/f-existing.pdf",
            "visibility_scope": "system",
            "owner_user_id": "system",
            "folder_id": None,
            "source_channel": "system_kb_upload",
            "dedup_hit": True,
            "existing_file_id": "f-existing",
        }
        self.mock_save.return_value = UploadBatchResult(uploaded=[], deduped=[dedup_record], skipped=[], failed=[])
        self.mock_response.return_value = [{
            "file_id": "f-existing",
            "original_name": "dup.pdf",
            "visibility_scope": "system",
            "folder_id": None,
            "source_channel": "system_kb_upload",
            "doc_id": "d-existing",
            "doc_type": "other",
            "parse_status": "success",
            "index_status": "success",
            "is_searchable": True,
            "dedup_hit": True,
            "existing_file_id": "f-existing",
        }]

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="admin-1", role="admin", display_name="Admin", auth_method="test"),
        }

        client = TestClient(app)
        with patch("app.api.v1.library._system_kb_enabled", return_value=True):
            resp = client.post(
                "/library/files/upload",
                files=[("files", ("dup.pdf", b"same", "application/pdf"))],
                data={"library_category": "system_knowledge_base"},
            )

        self.assertEqual(resp.status_code, 200)
        body = resp.json()["data"]
        self.assertEqual(body["summary"]["accepted"], 1)
        self.assertEqual(body["summary"]["uploaded"], 0)
        self.assertEqual(body["summary"]["deduped"], 1)
        self.assertEqual(body["summary"]["skipped_duplicate"], 0)
        self.assertEqual(body["files"][0]["file_id"], "f-existing")
        self.assertTrue(body["files"][0]["dedup_hit"])
        self.assertEqual(body["files"][0]["existing_file_id"], "f-existing")
        self.mock_pending.assert_not_called()
        self.assertTrue(self.mock_save.call_args.kwargs["dedup_as_success"])
        self.assertEqual(self.mock_save.call_args.kwargs["source_channel"], "system_kb_upload")

    def test_kb_origin_forces_admin_system_scope_and_old_kb_flags(self):
        from fastapi.testclient import TestClient
        from app.api.v1.library import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="admin-1", role="admin", display_name="Admin", auth_method="test"),
        }

        client = TestClient(app)
        resp = client.post(
            "/library/files/upload",
            files=[("files", ("guideline.bin", b"content", "application/octet-stream"))],
            data={
                "upload_origin": "kb",
                "version_label": "2026",
                "effective_date": "2026-05-22",
            },
        )

        self.assertEqual(resp.status_code, 201)
        save_kwargs = self.mock_save.call_args.kwargs
        self.assertEqual(save_kwargs["source_channel"], "kb_upload")
        self.assertEqual(save_kwargs["visibility_scope"], "system")
        self.assertEqual(save_kwargs["owner_user_id"], "system")
        self.assertFalse(save_kwargs["skip_dedup"])
        self.assertFalse(save_kwargs["dedup_as_success"])
        self.assertFalse(save_kwargs["check_extension"])

        pending_kwargs = self.mock_pending.call_args.kwargs
        self.assertEqual(pending_kwargs["doc_type"], "guideline")
        self.assertEqual(pending_kwargs["kb_tier"], "system")
        self.assertEqual(pending_kwargs["version_label"], "2026")
        self.assertEqual(pending_kwargs["effective_date"], "2026-05-22")

    def test_kb_origin_rejects_sqlite_before_saving(self):
        from fastapi.testclient import TestClient
        from app.api.v1.library import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="admin-1", role="admin", display_name="Admin", auth_method="test"),
        }

        client = TestClient(app)
        resp = client.post(
            "/library/files/upload",
            files=[("files", ("encounter.sqlite", b"SQLite format 3\x00", "application/vnd.sqlite3"))],
            data={"upload_origin": "kb"},
        )

        self.assertEqual(resp.status_code, 400)
        self.assertIn("STRUCTURED_RUNTIME_FILE_NOT_DOCUMENT", resp.json()["detail"])
        self.mock_save.assert_not_called()
        self.mock_pending.assert_not_called()

    def test_kb_origin_rejects_member_before_saving(self):
        from fastapi.testclient import TestClient
        from app.api.v1.library import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="test-user", role="member", display_name="Test", auth_method="test"),
        }

        client = TestClient(app)
        resp = client.post(
            "/library/files/upload",
            files=[("files", ("guideline.pdf", b"content", "application/pdf"))],
            data={"upload_origin": "kb"},
        )

        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.json()["detail"], "ADMIN_REQUIRED_FOR_KB_UPLOAD")
        self.mock_save.assert_not_called()

    def test_kb_origin_rejects_nl_authoring_source_types_as_doc_type(self):
        from fastapi.testclient import TestClient
        from app.api.v1.library import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="admin-1", role="admin", display_name="Admin", auth_method="test"),
        }

        client = TestClient(app)
        resp = client.post(
            "/library/files/upload",
            files=[("files", ("protocol.pdf", b"content", "application/pdf"))],
            data={"upload_origin": "kb", "doc_type": "hospital_protocol"},
        )

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["detail"], "invalid doc_type")
        self.mock_save.assert_not_called()

    def test_kb_origin_rejects_invalid_effective_date_before_saving(self):
        from fastapi.testclient import TestClient
        from app.api.v1.library import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="admin-1", role="admin", display_name="Admin", auth_method="test"),
        }

        client = TestClient(app)
        resp = client.post(
            "/library/files/upload",
            files=[("files", ("guideline.pdf", b"content", "application/pdf"))],
            data={"upload_origin": "kb", "effective_date": "not-a-date"},
        )

        self.assertEqual(resp.status_code, 422)
        self.mock_save.assert_not_called()

    def test_kb_origin_rejects_system_kb_category_mix(self):
        from fastapi.testclient import TestClient
        from app.api.v1.library import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="admin-1", role="admin", display_name="Admin", auth_method="test"),
        }

        client = TestClient(app)
        resp = client.post(
            "/library/files/upload",
            files=[("files", ("guideline.pdf", b"content", "application/pdf"))],
            data={"upload_origin": "kb", "library_category": "system_knowledge_base"},
        )

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["detail"], "KB_UPLOAD_CATEGORY_CONFLICT")
        self.mock_save.assert_not_called()

    def test_kb_origin_rejects_folder_id(self):
        from fastapi.testclient import TestClient
        from app.api.v1.library import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="admin-1", role="admin", display_name="Admin", auth_method="test"),
        }

        client = TestClient(app)
        resp = client.post(
            "/library/files/upload",
            files=[("files", ("guideline.pdf", b"content", "application/pdf"))],
            data={"upload_origin": "kb", "folder_id": "user-folder"},
        )

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["detail"], "KB_UPLOAD_FOLDER_NOT_SUPPORTED")
        self.mock_save.assert_not_called()

    def test_kb_origin_rejects_user_visibility_scope(self):
        from fastapi.testclient import TestClient
        from app.api.v1.library import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="admin-1", role="admin", display_name="Admin", auth_method="test"),
        }

        client = TestClient(app)
        resp = client.post(
            "/library/files/upload",
            files=[("files", ("guideline.pdf", b"content", "application/pdf"))],
            data={"upload_origin": "kb", "visibility_scope": "user"},
        )

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["detail"], "KB_UPLOAD_VISIBILITY_SCOPE_MUST_BE_SYSTEM")
        self.mock_save.assert_not_called()

    def test_kb_origin_rejects_relative_paths(self):
        from fastapi.testclient import TestClient
        from app.api.v1.library import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="admin-1", role="admin", display_name="Admin", auth_method="test"),
        }

        client = TestClient(app)
        resp = client.post(
            "/library/files/upload",
            files=[("files", ("guideline.pdf", b"content", "application/pdf"))],
            data={"upload_origin": "kb", "relative_paths[]": "nested/guideline.pdf"},
        )

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["detail"], "KB_UPLOAD_RELATIVE_PATHS_NOT_SUPPORTED")
        self.mock_save.assert_not_called()

    def test_kb_origin_returns_207_for_partial_enqueue_failure(self):
        from app.services.kb_service import IngestEnqueueError
        from fastapi.testclient import TestClient
        from app.api.v1.library import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        self.mock_save.return_value = _mock_batch_result([
            {
                "file_id": "f-kb-1",
                "original_name": "a.pdf",
                "stored_path": "/tmp/uploads/f-kb-1.pdf",
                "visibility_scope": "system",
                "owner_user_id": "system",
                "source_channel": "kb_upload",
            },
            {
                "file_id": "f-kb-2",
                "original_name": "b.pdf",
                "stored_path": "/tmp/uploads/f-kb-2.pdf",
                "visibility_scope": "system",
                "owner_user_id": "system",
                "source_channel": "kb_upload",
            },
        ])
        self.mock_pending.side_effect = [
            {"doc_id": "d-kb-1", "doc_type": "guideline", "parse_status": "pending", "index_status": "pending", "is_searchable": False},
            {"doc_id": "d-kb-2", "doc_type": "guideline", "parse_status": "pending", "index_status": "pending", "is_searchable": False},
        ]
        self.mock_ingest.side_effect = [IngestEnqueueError("d-kb-1", "redis down"), "queued"]
        self.mock_response.return_value = [
            {
                "file_id": "f-kb-1",
                "original_name": "a.pdf",
                "visibility_scope": "system",
                "folder_id": None,
                "source_channel": "kb_upload",
                "doc_id": "d-kb-1",
                "doc_type": "guideline",
                "parse_status": "pending",
                "index_status": "pending",
                "is_searchable": False,
            },
            {
                "file_id": "f-kb-2",
                "original_name": "b.pdf",
                "visibility_scope": "system",
                "folder_id": None,
                "source_channel": "kb_upload",
                "doc_id": "d-kb-2",
                "doc_type": "guideline",
                "parse_status": "pending",
                "index_status": "pending",
                "is_searchable": False,
            },
        ]

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="admin-1", role="admin", display_name="Admin", auth_method="test"),
        }

        client = TestClient(app)
        resp = client.post(
            "/library/files/upload",
            files=[
                ("files", ("a.pdf", b"a", "application/pdf")),
                ("files", ("b.pdf", b"b", "application/pdf")),
            ],
            data={"upload_origin": "kb"},
        )

        self.assertEqual(resp.status_code, 207)
        body = resp.json()["data"]
        self.assertTrue(body["partial_success"])
        self.assertEqual([file["file_id"] for file in body["files"]], ["f-kb-2"])
        self.assertEqual(body["failed"][0]["reason"], "queue_unavailable")
        self.assertEqual(body["failed"][0]["doc_id"], "d-kb-1")
        self.assertEqual(body["failed"][0]["file_name"], "a.pdf")
        self.assertEqual(body["failed"][0]["error"], "任务队列不可用")

    def test_kb_origin_full_enqueue_failure_returns_503(self):
        from app.services.kb_service import IngestEnqueueError
        from fastapi.testclient import TestClient
        from app.api.v1.library import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        self.mock_save.return_value = _mock_batch_result([
            {
                "file_id": "f-kb-1",
                "original_name": "a.pdf",
                "stored_path": "/tmp/uploads/f-kb-1.pdf",
                "visibility_scope": "system",
                "owner_user_id": "system",
                "source_channel": "kb_upload",
            },
        ])
        self.mock_pending.return_value = {
            "doc_id": "d-kb-1",
            "doc_type": "guideline",
            "parse_status": "pending",
            "index_status": "pending",
            "is_searchable": False,
        }
        self.mock_ingest.side_effect = IngestEnqueueError("d-kb-1", "redis down")
        self.mock_response.return_value = [
            {
                "file_id": "f-kb-1",
                "original_name": "a.pdf",
                "visibility_scope": "system",
                "folder_id": None,
                "source_channel": "kb_upload",
                "doc_id": "d-kb-1",
                "doc_type": "guideline",
                "parse_status": "pending",
                "index_status": "pending",
                "is_searchable": False,
            },
        ]

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="admin-1", role="admin", display_name="Admin", auth_method="test"),
        }

        client = TestClient(app)
        resp = client.post(
            "/library/files/upload",
            files=[("files", ("a.pdf", b"a", "application/pdf"))],
            data={"upload_origin": "kb"},
        )

        self.assertEqual(resp.status_code, 503)
        body = resp.json()
        self.assertFalse(body["success"])
        self.assertEqual(body["error"]["code"], "queue_unavailable")
        self.assertEqual(body["data"]["failed"][0]["doc_id"], "d-kb-1")
        self.assertEqual(body["data"]["failed"][0]["file_name"], "a.pdf")
        self.assertEqual(body["data"]["failed"][0]["error"], "任务队列不可用")

    def test_case_origin_returns_flat_file_ids_and_preserves_input_order(self):
        from fastapi.testclient import TestClient
        from app.api.v1.library import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        self.mock_save.side_effect = [
            _mock_batch_result([{"file_id": "f-new-1", "original_name": "a.pdf", "source_channel": "legacy"}]),
            _mock_skipped_duplicate("f-existing-2", "b.pdf"),
            _mock_batch_result([{"file_id": "f-new-3", "original_name": "c.pdf", "source_channel": "legacy"}]),
            _mock_skipped_duplicate("f-existing-4", "d.pdf"),
            _mock_batch_result([{"file_id": "f-new-5", "original_name": "e.pdf", "source_channel": "legacy"}]),
        ]

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="test-user", role="member", display_name="Test", auth_method="test"),
        }

        client = TestClient(app)
        resp = client.post(
            "/library/files/upload",
            files=[
                ("files", ("a.pdf", b"a", "application/pdf")),
                ("files", ("b.pdf", b"b", "application/pdf")),
                ("files", ("c.pdf", b"c", "application/pdf")),
                ("files", ("d.pdf", b"d", "application/pdf")),
                ("files", ("e.pdf", b"e", "application/pdf")),
            ],
            data={"upload_origin": "case"},
        )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            resp.json()["data"]["file_ids"],
            ["f-new-1", "f-existing-2", "f-new-3", "f-existing-4", "f-new-5"],
        )
        self.assertEqual(self.mock_save.call_count, 5)
        for call in self.mock_save.call_args_list:
            self.assertEqual(call.kwargs["source_channel"], "legacy")
            self.assertTrue(call.kwargs["skip_dedup"])
            self.assertNotIn("dedup_as_success", call.kwargs)
            self.assertNotIn("check_extension", call.kwargs)
        self.mock_pending.assert_not_called()
        self.mock_ingest.assert_not_called()
        self.mock_extract.assert_not_called()

    def test_sandbox_origin_matches_legacy_file_upload_contract(self):
        from fastapi.testclient import TestClient
        from app.api.v1.library import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="test-user", role="member", display_name="Test", auth_method="test"),
        }

        client = TestClient(app)
        resp = client.post(
            "/library/files/upload",
            files=[("files", ("sandbox.exe", b"content", "application/octet-stream"))],
            data={"upload_origin": "sandbox"},
        )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["data"]["file_ids"], ["f-new"])
        self.assertEqual(self.mock_save.call_args.kwargs["source_channel"], "legacy")
        self.assertTrue(self.mock_save.call_args.kwargs["skip_dedup"])
        self.mock_pending.assert_not_called()
        self.mock_extract.assert_not_called()

    def test_system_kb_relative_path_dedup_kept_in_success_contract(self):
        from app.services.upload_service import UploadBatchResult
        from fastapi.testclient import TestClient
        from app.api.v1.library import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        self.mock_save.return_value = UploadBatchResult(uploaded=[], deduped=[{
            "file_id": "f-existing",
            "original_name": "dup.pdf",
            "stored_path": "/tmp/uploads/f-existing.pdf",
            "visibility_scope": "system",
            "owner_user_id": "system",
            "folder_id": None,
            "source_channel": "system_kb_upload",
            "dedup_hit": True,
            "existing_file_id": "f-existing",
        }], skipped=[], failed=[])
        self.mock_response.return_value = [{
            "file_id": "f-existing",
            "original_name": "dup.pdf",
            "visibility_scope": "system",
            "folder_id": None,
            "source_channel": "system_kb_upload",
            "doc_id": "d-existing",
            "doc_type": "other",
            "parse_status": "success",
            "index_status": "success",
            "is_searchable": True,
            "dedup_hit": True,
            "existing_file_id": "f-existing",
        }]

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="admin-1", role="admin", display_name="Admin", auth_method="test"),
        }

        client = TestClient(app)
        with patch("app.api.v1.library._system_kb_enabled", return_value=True):
            resp = client.post(
                "/library/files/upload",
                files=[("files", ("dup.pdf", b"same", "application/pdf"))],
                data={
                    "library_category": "system_knowledge_base",
                    "relative_paths[]": "folder/dup.pdf",
                },
            )

        self.assertEqual(resp.status_code, 200)
        body = resp.json()["data"]
        self.assertEqual(body["summary"]["accepted"], 1)
        self.assertEqual(body["summary"]["uploaded"], 0)
        self.assertEqual(body["summary"]["deduped"], 1)
        self.assertTrue(body["files"][0]["dedup_hit"])
        self.mock_pending.assert_not_called()


class TestLegacyFilesEndpoint(unittest.TestCase):
    """Test POST /api/v1/files — pure file save, no ingest."""

    def setUp(self):
        self.patcher_save = patch(
            "app.api.v1.files.save_uploaded_files",
            return_value=_mock_batch_result([
                {"file_id": "f-legacy-1", "original_name": "a.pdf",
                 "stored_path": "/tmp/uploads/f-legacy-1.pdf",
                 "visibility_scope": "user", "source_channel": "legacy"},
            ]),
        )
        self.mock_save = self.patcher_save.start()

    def tearDown(self):
        self.patcher_save.stop()

    def test_returns_file_ids_array(self):
        from fastapi.testclient import TestClient
        from app.api.v1.files import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="test-user", role="member", display_name="Test", auth_method="test"),
        }

        client = TestClient(app)
        resp = client.post(
            "/files",
            files=[("files", ("test.pdf", b"content", "application/pdf"))],
        )

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["success"])
        self.assertEqual(body["data"]["file_ids"], ["f-legacy-1"])

    def test_save_called_with_legacy_channel(self):
        from fastapi.testclient import TestClient
        from app.api.v1.files import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="test-user", role="member", display_name="Test", auth_method="test"),
        }

        client = TestClient(app)
        client.post(
            "/files",
            files=[("files", ("test.pdf", b"content", "application/pdf"))],
        )

        call_kwargs = self.mock_save.call_args
        self.assertEqual(call_kwargs.kwargs.get("source_channel") or call_kwargs[1].get("source_channel"), "legacy")
        self.assertTrue(call_kwargs.kwargs.get("skip_dedup") or call_kwargs[1].get("skip_dedup"))

    def test_duplicate_upload_reuses_existing_file_id(self):
        from fastapi.testclient import TestClient
        from app.api.v1.files import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        self.mock_save.side_effect = [_mock_skipped_duplicate("f-existing-1", "test.pdf")]

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="test-user", role="member", display_name="Test", auth_method="test"),
        }

        client = TestClient(app)
        resp = client.post(
            "/files",
            files=[("files", ("test.pdf", b"content", "application/pdf"))],
        )

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["data"]["file_ids"], ["f-existing-1"])

    def test_mixed_uploads_preserve_input_order(self):
        from fastapi.testclient import TestClient
        from app.api.v1.files import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        self.mock_save.side_effect = [
            _mock_batch_result([
                {"file_id": "f-new-1", "original_name": "a.pdf",
                 "stored_path": "/tmp/uploads/f-new-1.pdf",
                 "visibility_scope": "user", "source_channel": "legacy"},
            ]),
            _mock_skipped_duplicate("f-existing-2", "b.pdf"),
        ]

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="test-user", role="member", display_name="Test", auth_method="test"),
        }

        client = TestClient(app)
        resp = client.post(
            "/files",
            files=[
                ("files", ("a.pdf", b"a-content", "application/pdf")),
                ("files", ("b.pdf", b"b-content", "application/pdf")),
            ],
        )

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["data"]["file_ids"], ["f-new-1", "f-existing-2"])
        self.assertEqual(self.mock_save.call_count, 2)


class TestKbDocumentsEndpoint(unittest.TestCase):
    """Test POST /api/v1/kb/documents uses upload service."""

    def setUp(self):
        self.patcher_save = patch(
            "app.api.v1.kb.save_uploaded_files",
            return_value=_mock_batch_result([
                {"file_id": "f-kb-1", "original_name": "guideline.pdf",
                 "visibility_scope": "user", "source_channel": "kb_upload"},
            ]),
        )
        self.patcher_async = patch(
            "app.api.v1.kb.create_kb_document_async",
            return_value=("doc-kb-1", "queued"),
        )
        self.mock_save = self.patcher_save.start()
        self.mock_async = self.patcher_async.start()

    def tearDown(self):
        self.patcher_save.stop()
        self.patcher_async.stop()

    def test_returns_doc_ids_and_statuses(self):
        from fastapi.testclient import TestClient
        from app.api.v1.kb import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="test-user", role="admin", display_name="Admin", auth_method="test"),
        }

        client = TestClient(app)
        resp = client.post(
            "/kb/documents",
            files=[("files", ("guideline.pdf", b"content", "application/pdf"))],
            data={"doc_type": "guideline"},
        )

        self.assertIn(resp.status_code, (200, 201))  # 201 after KB PDF engine upgrade
        body = resp.json()
        self.assertTrue(body["success"])
        self.assertEqual(body["data"]["doc_ids"], ["doc-kb-1"])
        self.assertEqual(body["data"]["index_statuses"], ["queued"])

    def test_rejects_sqlite_before_saving(self):
        from fastapi.testclient import TestClient
        from app.api.v1.kb import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="test-user", role="admin", display_name="Admin", auth_method="test"),
        }

        client = TestClient(app)
        resp = client.post(
            "/kb/documents",
            files=[("files", ("encounter.db", b"SQLite format 3\x00", "application/vnd.sqlite3"))],
            data={"doc_type": "guideline"},
        )

        self.assertEqual(resp.status_code, 400)
        self.assertIn("STRUCTURED_RUNTIME_FILE_NOT_DOCUMENT", resp.json()["detail"])
        self.mock_save.assert_not_called()
        self.mock_async.assert_not_called()

    def test_save_called_with_kb_upload_channel(self):
        from fastapi.testclient import TestClient
        from app.api.v1.kb import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="test-user", role="admin", display_name="Admin", auth_method="test"),
        }

        client = TestClient(app)
        client.post(
            "/kb/documents",
            files=[("files", ("g.pdf", b"content", "application/pdf"))],
            data={"doc_type": "guideline"},
        )

        call_kwargs = self.mock_save.call_args
        self.assertEqual(call_kwargs.kwargs.get("source_channel") or call_kwargs[1].get("source_channel"), "kb_upload")

    def test_save_called_with_system_visibility(self):
        """KB upload must write files as system-scoped, not user-private."""
        from fastapi.testclient import TestClient
        from app.api.v1.kb import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="test-user", role="admin", display_name="Admin", auth_method="test"),
        }

        client = TestClient(app)
        client.post(
            "/kb/documents",
            files=[("files", ("g.pdf", b"content", "application/pdf"))],
            data={"doc_type": "guideline"},
        )

        call_kwargs = self.mock_save.call_args
        self.assertEqual(
            call_kwargs.kwargs.get("visibility_scope") or call_kwargs[1].get("visibility_scope"),
            "system",
        )
        self.assertEqual(
            call_kwargs.kwargs.get("owner_user_id") or call_kwargs[1].get("owner_user_id"),
            "system",
        )

    def test_rejects_without_admin_role(self):
        """Non-admin users should get 403 on KB upload."""
        from fastapi.testclient import TestClient
        from app.api.v1.kb import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="test-user", role="member", display_name="Test", auth_method="test"),
            # member role → require_role("admin") will reject with 403
        }

        client = TestClient(app)
        resp = client.post(
            "/kb/documents",
            files=[("files", ("g.pdf", b"content", "application/pdf"))],
            data={"doc_type": "guideline"},
        )
        self.assertEqual(resp.status_code, 403)


class TestCreatePendingKbDocument(unittest.TestCase):
    """Test upload_service.create_pending_kb_document."""

    def setUp(self):
        self.execute_calls = []
        self.patcher_execute = patch(
            "app.services.upload_service.execute",
            side_effect=lambda conn, sql, params: self.execute_calls.append((sql, params)),
        )
        self.patcher_execute.start()

    def tearDown(self):
        self.patcher_execute.stop()

    def test_creates_doc_with_pending_status(self):
        from app.services.upload_service import create_pending_kb_document

        rec = {
            "file_id": "f-1",
            "original_name": "test.pdf",
            "visibility_scope": "user",
            "owner_user_id": "alice",
            "source_channel": "library_upload",
        }
        result = create_pending_kb_document(MagicMock(), file_record=rec)

        self.assertIsNotNone(result["doc_id"])
        self.assertEqual(result["parse_status"], "pending")
        self.assertEqual(result["index_status"], "pending")
        self.assertFalse(result["is_searchable"])
        self.assertIn("mineru_table_first", self.execute_calls[0][1])

    def test_all_library_pdf_channels_ignore_global_case_default(self):
        from app.services.upload_service import create_pending_kb_document

        for source_channel in (
            "library_upload",
            "system_kb_upload",
            "kb_upload",
            "kb_submission",
        ):
            with self.subTest(source_channel=source_channel):
                self.execute_calls.clear()
                rec = {
                    "file_id": f"f-{source_channel}",
                    "original_name": "test.pdf",
                    "visibility_scope": "user",
                    "owner_user_id": "alice",
                    "source_channel": source_channel,
                }
                with patch(
                    "app.services.system_settings_service.get_kb_default_pdf_parse_strategy",
                    return_value="fast",
                ) as global_default:
                    create_pending_kb_document(MagicMock(), file_record=rec)
                self.assertIn("mineru_table_first", self.execute_calls[0][1])
                global_default.assert_not_called()

    def test_non_library_pdf_keeps_global_case_default(self):
        from app.services.upload_service import create_pending_kb_document

        rec = {
            "file_id": "f-review", "original_name": "case.pdf",
            "visibility_scope": "user", "owner_user_id": "alice",
            "source_channel": "case_review_upload",
        }
        with patch(
            "app.services.system_settings_service.get_kb_default_pdf_parse_strategy",
            return_value="force_vlm_ocr",
        ) as global_default:
            create_pending_kb_document(MagicMock(), file_record=rec)
        global_default.assert_called_once()
        self.assertIn("force_vlm_ocr", self.execute_calls[0][1])

    def test_doc_type_passthrough(self):
        """doc_type parameter should be passed through to kb_documents."""
        from app.services.upload_service import create_pending_kb_document

        rec = {
            "file_id": "f-1",
            "original_name": "test.pdf",
            "visibility_scope": "user",
            "owner_user_id": "alice",
            "source_channel": "library_upload",
        }
        result = create_pending_kb_document(MagicMock(), file_record=rec, doc_type="paper")

        self.assertEqual(result["doc_type"], "paper")
        # Verify the SQL params include "paper" as doc_type
        params = self.execute_calls[0][1]
        self.assertIn("paper", params)

    def test_inserts_into_kb_documents(self):
        from app.services.upload_service import create_pending_kb_document

        rec = {
            "file_id": "f-1",
            "original_name": "test.pdf",
            "visibility_scope": "user",
            "owner_user_id": "alice",
            "source_channel": "library_upload",
        }
        create_pending_kb_document(MagicMock(), file_record=rec)

        self.assertEqual(len(self.execute_calls), 1)
        sql = self.execute_calls[0][0]
        self.assertIn("INSERT INTO kb_documents", sql)
        self.assertIn("source_file_id", sql)

    def test_inherits_visibility_from_file(self):
        from app.services.upload_service import create_pending_kb_document

        rec = {
            "file_id": "f-sys",
            "original_name": "system.pdf",
            "visibility_scope": "system",
            "owner_user_id": "system",
            "source_channel": "kb_upload",
        }
        create_pending_kb_document(MagicMock(), file_record=rec)

        params = self.execute_calls[0][1]
        # visibility_scope and owner_user_id should be system
        self.assertIn("system", params)

    def test_kb_tier_and_department_passthrough(self):
        from app.services.upload_service import create_pending_kb_document

        rec = {
            "file_id": "f-1",
            "original_name": "test.pdf",
            "visibility_scope": "user",
            "owner_user_id": "alice",
            "source_channel": "library_upload",
        }
        result = create_pending_kb_document(
            MagicMock(),
            file_record=rec,
            kb_tier="personal",
            department_id="dept-1",
        )

        params = self.execute_calls[0][1]
        self.assertIn("personal", params)
        self.assertIn("dept-1", params)
        self.assertEqual(result["kb_tier"], "personal")


class TestLibraryUploadReturnsRealStatuses(unittest.TestCase):
    """Library upload should return real initial statuses, not nulls."""

    def setUp(self):
        self.patcher_save = patch(
            "app.api.v1.library.save_uploaded_files",
            return_value=_mock_batch_result([{
                "file_id": "f-new",
                "original_name": "uploaded.pdf",
                "stored_path": "/tmp/uploads/f-new.pdf",
                "visibility_scope": "user",
                "owner_user_id": "test-user",
                "folder_id": None,
                "source_channel": "library_upload",
            }]),
        )
        self.patcher_pending = patch(
            "app.api.v1.library.create_pending_kb_document",
            return_value={
                "doc_id": "d-pending",
                "doc_type": "other",
                "parse_status": "pending",
                "index_status": "pending",
                "is_searchable": False,
            },
        )
        self.patcher_response = patch(
            "app.api.v1.library.build_upload_response",
            return_value=[{
                "file_id": "f-new",
                "original_name": "uploaded.pdf",
                "visibility_scope": "user",
                "folder_id": None,
                "source_channel": "library_upload",
                "doc_id": "d-pending",
                "doc_type": "other",
                "parse_status": "pending",
                "index_status": "pending",
                "is_searchable": False,
            }],
        )
        self.patcher_ingest = patch(
            "app.api.v1.library.enqueue_library_ingest",
            return_value="queued",
        )
        self.patcher_extract = patch(
            "app.api.v1.library.extract_inline_context",
            return_value="extracted text",
        )
        self.patcher_store = patch(
            "app.api.v1.library.store_inline_context",
        )
        self.patcher_worker = patch(
            "app.services.ingest_service._is_worker_alive",
            return_value=True,
        )
        self.mock_save = self.patcher_save.start()
        self.mock_pending = self.patcher_pending.start()
        self.mock_response = self.patcher_response.start()
        self.mock_ingest = self.patcher_ingest.start()
        self.mock_extract = self.patcher_extract.start()
        self.mock_store = self.patcher_store.start()
        self.mock_worker = self.patcher_worker.start()

    def tearDown(self):
        self.patcher_save.stop()
        self.patcher_pending.stop()
        self.patcher_response.stop()
        self.patcher_ingest.stop()
        self.patcher_extract.stop()
        self.patcher_store.stop()
        self.patcher_worker.stop()

    def test_response_has_real_statuses_not_null(self):
        from fastapi.testclient import TestClient
        from app.api.v1.library import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="test-user", role="member", display_name="Test", auth_method="test"),
        }

        client = TestClient(app)
        resp = client.post(
            "/library/files/upload",
            files=[("files", ("test.pdf", b"content", "application/pdf"))],
        )

        self.assertEqual(resp.status_code, 200)
        entry = resp.json()["data"]["files"][0]
        self.assertEqual(entry["doc_id"], "d-pending")
        self.assertEqual(entry["parse_status"], "pending")
        self.assertEqual(entry["index_status"], "pending")
        self.assertFalse(entry["is_searchable"])

    def test_create_pending_called_for_each_file(self):
        from fastapi.testclient import TestClient
        from app.api.v1.library import router
        from fastapi import FastAPI
        from app.api.deps import get_db, get_current_user
        from app.schemas.auth import CurrentUser

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides = {
            get_db: lambda: MagicMock(),
            get_current_user: lambda: CurrentUser(user_id="test-user", role="member", display_name="Test", auth_method="test"),
        }

        client = TestClient(app)
        client.post(
            "/library/files/upload",
            files=[("files", ("test.pdf", b"content", "application/pdf"))],
        )

        self.mock_pending.assert_called_once()


class TestOwnerUserIdOverride(unittest.TestCase):
    """Test that save_uploaded_files supports owner_user_id override."""

    def setUp(self):
        self.execute_calls = []
        self.tmpdir = tempfile.TemporaryDirectory()
        from app.core.storage import LocalStorageBackend
        self.storage = LocalStorageBackend(Path(self.tmpdir.name))
        self.patcher_execute = patch(
            "app.services.upload_service.execute",
            side_effect=lambda conn, sql, params: self.execute_calls.append((sql, params)),
        )
        self.patcher_storage = patch(
            "app.services.upload_service.get_storage",
            return_value=self.storage,
        )
        self.patcher_execute.start()
        self.patcher_storage.start()

    def tearDown(self):
        self.patcher_execute.stop()
        self.patcher_storage.stop()
        self.tmpdir.cleanup()

    def test_default_owner_is_user_id(self):
        from app.services.upload_service import save_uploaded_files

        files = [_make_upload_file()]
        result = save_uploaded_files(
            MagicMock(), files=files, user_id="alice", source_channel="legacy",
        )
        self.assertEqual(result.uploaded[0]["owner_user_id"], "alice")

    def test_override_owner_to_system(self):
        from app.services.upload_service import save_uploaded_files

        files = [_make_upload_file()]
        result = save_uploaded_files(
            MagicMock(), files=files, user_id="admin-user",
            source_channel="kb_upload", visibility_scope="system", owner_user_id="system",
        )
        self.assertEqual(result.uploaded[0]["owner_user_id"], "system")
        self.assertEqual(result.uploaded[0]["visibility_scope"], "system")


class TestPathValidation(unittest.TestCase):
    """Test relative_path validation in library upload."""

    def test_rejects_absolute_path(self):
        from app.api.v1.library import _validate_relative_path
        with self.assertRaises(ValueError):
            _validate_relative_path("/etc/passwd")

    def test_rejects_parent_traversal(self):
        from app.api.v1.library import _validate_relative_path
        with self.assertRaises(ValueError):
            _validate_relative_path("foo/../../../etc/passwd")

    def test_rejects_null_bytes(self):
        from app.api.v1.library import _validate_relative_path
        with self.assertRaises(ValueError):
            _validate_relative_path("foo\x00bar")

    def test_accepts_simple_relative(self):
        from app.api.v1.library import _validate_relative_path
        result = _validate_relative_path("subdir/file.pdf")
        self.assertEqual(result, "subdir/file.pdf")

    def test_accepts_plain_filename(self):
        from app.api.v1.library import _validate_relative_path
        result = _validate_relative_path("report.pdf")
        self.assertEqual(result, "report.pdf")


if __name__ == "__main__":
    unittest.main()
