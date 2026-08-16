"""KB Document Preview API unit tests (chunks + download).

These tests exercise the endpoint functions directly with mocked DB calls,
isolating from the full import chain to avoid requiring arq/redis.
"""
from __future__ import annotations

import math
import mimetypes
import sys
import tempfile
import types
import unittest
import urllib.parse
from pathlib import Path
from unittest.mock import MagicMock, patch

# ── Ensure backend is on path ──
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

# ── Stub heavy modules that aren't needed for these tests ──
for mod_name in ("arq", "arq.constants", "qdrant_client", "qdrant_client.models"):
    if mod_name not in sys.modules:
        sys.modules[mod_name] = types.ModuleType(mod_name)
# arq.constants needs default_queue_name and health_check_key_suffix
_arq_consts = sys.modules["arq.constants"]
if not hasattr(_arq_consts, "default_queue_name"):
    _arq_consts.default_queue_name = "arq:queue"  # type: ignore[attr-defined]
if not hasattr(_arq_consts, "health_check_key_suffix"):
    _arq_consts.health_check_key_suffix = "health-check"  # type: ignore[attr-defined]


def _mock_admin_user():
    from app.schemas.auth import CurrentUser
    return CurrentUser(user_id="admin1", role="admin", display_name="Admin", auth_method="debug")


class TestGetKbDocumentChunks(unittest.TestCase):
    """Test GET /kb/documents/{doc_id}/chunks."""

    @patch("app.api.v1.kb.fetch_all")
    @patch("app.api.v1.kb.fetch_one")
    def test_success_with_chunks(self, mock_fetch_one, mock_fetch_all):
        """parse_status=success → 200 + chunks."""
        mock_fetch_one.side_effect = [
            {
                "doc_id": "d1", "doc_title": "Test Doc",
                "parse_status": "success", "parse_strategy": "vlm_ocr",
                "index_status": "success", "last_parse_error_text": None,
            },
            {"cnt": 2},
        ]
        mock_fetch_all.return_value = [
            {"chunk_order": 0, "page_no": 1, "chunk_text": "chunk 0"},
            {"chunk_order": 1, "page_no": 1, "chunk_text": "chunk 1"},
        ]

        from app.api.v1.kb import get_kb_document_chunks
        result = get_kb_document_chunks(
            doc_id="d1", page=1, page_size=50,
            conn=MagicMock(), _current_user=_mock_admin_user(),
        )
        data = result["data"]
        self.assertEqual(data["doc_id"], "d1")
        self.assertEqual(data["parse_status"], "success")
        self.assertFalse(data["stale"])
        self.assertEqual(len(data["chunks"]), 2)
        self.assertFalse(data["has_more"])

    @patch("app.api.v1.kb.fetch_all")
    @patch("app.api.v1.kb.fetch_one")
    def test_running_with_old_chunks(self, mock_fetch_one, mock_fetch_all):
        """parse_status=running + old chunks → stale=true."""
        mock_fetch_one.side_effect = [
            {
                "doc_id": "d1", "doc_title": "Test",
                "parse_status": "running", "parse_strategy": "vlm_ocr",
                "index_status": "pending", "last_parse_error_text": None,
            },
            {"cnt": 5},
        ]
        mock_fetch_all.return_value = [
            {"chunk_order": i, "page_no": 1, "chunk_text": f"chunk {i}"}
            for i in range(5)
        ]

        from app.api.v1.kb import get_kb_document_chunks
        result = get_kb_document_chunks(
            doc_id="d1", page=1, page_size=50,
            conn=MagicMock(), _current_user=_mock_admin_user(),
        )
        data = result["data"]
        self.assertTrue(data["stale"])
        self.assertEqual(len(data["chunks"]), 5)

    @patch("app.api.v1.kb.fetch_all")
    @patch("app.api.v1.kb.fetch_one")
    def test_running_no_chunks(self, mock_fetch_one, mock_fetch_all):
        """parse_status=running + no chunks → stale=false, chunks=[]."""
        mock_fetch_one.side_effect = [
            {
                "doc_id": "d1", "doc_title": "Test",
                "parse_status": "running", "parse_strategy": None,
                "index_status": "pending", "last_parse_error_text": None,
            },
            {"cnt": 0},
        ]
        mock_fetch_all.return_value = []

        from app.api.v1.kb import get_kb_document_chunks
        result = get_kb_document_chunks(
            doc_id="d1", page=1, page_size=50,
            conn=MagicMock(), _current_user=_mock_admin_user(),
        )
        data = result["data"]
        self.assertFalse(data["stale"])
        self.assertEqual(data["chunks"], [])

    @patch("app.api.v1.kb.fetch_all")
    @patch("app.api.v1.kb.fetch_one")
    def test_failed_with_error(self, mock_fetch_one, mock_fetch_all):
        """parse_status=failed → 200 + last_parse_error_text + stale flag."""
        mock_fetch_one.side_effect = [
            {
                "doc_id": "d1", "doc_title": "Test",
                "parse_status": "failed", "parse_strategy": "legacy",
                "index_status": "pending", "last_parse_error_text": "OCR timeout",
            },
            {"cnt": 3},
        ]
        mock_fetch_all.return_value = [
            {"chunk_order": i, "page_no": 1, "chunk_text": f"old {i}"}
            for i in range(3)
        ]

        from app.api.v1.kb import get_kb_document_chunks
        result = get_kb_document_chunks(
            doc_id="d1", page=1, page_size=50,
            conn=MagicMock(), _current_user=_mock_admin_user(),
        )
        data = result["data"]
        self.assertTrue(data["stale"])
        self.assertEqual(data["last_parse_error_text"], "OCR timeout")
        self.assertEqual(len(data["chunks"]), 3)

    @patch("app.api.v1.kb.fetch_all")
    @patch("app.api.v1.kb.fetch_one")
    def test_pending_no_old_chunks(self, mock_fetch_one, mock_fetch_all):
        """parse_status=pending + no old chunks → stale=false, chunks=[]."""
        mock_fetch_one.side_effect = [
            {
                "doc_id": "d1", "doc_title": "Test",
                "parse_status": "pending", "parse_strategy": None,
                "index_status": "pending", "last_parse_error_text": None,
            },
            {"cnt": 0},
        ]
        mock_fetch_all.return_value = []

        from app.api.v1.kb import get_kb_document_chunks
        result = get_kb_document_chunks(
            doc_id="d1", page=1, page_size=50,
            conn=MagicMock(), _current_user=_mock_admin_user(),
        )
        data = result["data"]
        self.assertFalse(data["stale"])
        self.assertEqual(data["chunks"], [])

    @patch("app.api.v1.kb.fetch_all")
    @patch("app.api.v1.kb.fetch_one")
    def test_pending_with_old_chunks(self, mock_fetch_one, mock_fetch_all):
        """parse_status=pending + old chunks (reparse scenario) → stale=true."""
        mock_fetch_one.side_effect = [
            {
                "doc_id": "d1", "doc_title": "Test",
                "parse_status": "pending", "parse_strategy": "vlm_ocr",
                "index_status": "success", "last_parse_error_text": None,
            },
            {"cnt": 10},
        ]
        mock_fetch_all.return_value = [
            {"chunk_order": i, "page_no": 1, "chunk_text": f"old {i}"}
            for i in range(10)
        ]

        from app.api.v1.kb import get_kb_document_chunks
        result = get_kb_document_chunks(
            doc_id="d1", page=1, page_size=50,
            conn=MagicMock(), _current_user=_mock_admin_user(),
        )
        data = result["data"]
        self.assertTrue(data["stale"])
        self.assertEqual(len(data["chunks"]), 10)

    @patch("app.api.v1.kb.fetch_one")
    def test_doc_not_found(self, mock_fetch_one):
        """doc not found → 404."""
        mock_fetch_one.return_value = None

        from fastapi import HTTPException
        from app.api.v1.kb import get_kb_document_chunks
        with self.assertRaises(HTTPException) as ctx:
            get_kb_document_chunks(
                doc_id="nonexistent", page=1, page_size=50,
                conn=MagicMock(), _current_user=_mock_admin_user(),
            )
        self.assertEqual(ctx.exception.status_code, 404)

    @patch("app.api.v1.kb.fetch_all")
    @patch("app.api.v1.kb.fetch_one")
    def test_pagination_page1(self, mock_fetch_one, mock_fetch_all):
        """page=1, page_size=10, total=15 → has_more=true, chunk_order ascending."""
        mock_fetch_one.side_effect = [
            {
                "doc_id": "d1", "doc_title": "Test",
                "parse_status": "success", "parse_strategy": None,
                "index_status": "success", "last_parse_error_text": None,
            },
            {"cnt": 15},
        ]
        mock_fetch_all.return_value = [
            {"chunk_order": i, "page_no": 1, "chunk_text": f"c{i}"}
            for i in range(10)
        ]

        from app.api.v1.kb import get_kb_document_chunks
        result = get_kb_document_chunks(
            doc_id="d1", page=1, page_size=10,
            conn=MagicMock(), _current_user=_mock_admin_user(),
        )
        data = result["data"]
        self.assertTrue(data["has_more"])
        self.assertEqual(len(data["chunks"]), 10)
        orders = [c["chunk_order"] for c in data["chunks"]]
        self.assertEqual(orders, list(range(10)))

        # Verify SQL uses ORDER BY chunk_order ASC
        sql_call = mock_fetch_all.call_args
        sql = sql_call[0][1]
        self.assertIn("ORDER BY kc.chunk_order ASC", sql)
        # D14: the preview shows the active parse version only.
        self.assertIn("active_parse_run_id", sql)
        params = sql_call[0][2]
        self.assertEqual(params, ("d1", 10, 0))

    @patch("app.api.v1.kb.fetch_all")
    @patch("app.api.v1.kb.fetch_one")
    def test_pagination_page2(self, mock_fetch_one, mock_fetch_all):
        """page=2, page_size=10, total=15 → has_more=false, offset=10."""
        mock_fetch_one.side_effect = [
            {
                "doc_id": "d1", "doc_title": "Test",
                "parse_status": "success", "parse_strategy": None,
                "index_status": "success", "last_parse_error_text": None,
            },
            {"cnt": 15},
        ]
        mock_fetch_all.return_value = [
            {"chunk_order": 10 + i, "page_no": 2, "chunk_text": f"c{10+i}"}
            for i in range(5)
        ]

        from app.api.v1.kb import get_kb_document_chunks
        result = get_kb_document_chunks(
            doc_id="d1", page=2, page_size=10,
            conn=MagicMock(), _current_user=_mock_admin_user(),
        )
        data = result["data"]
        self.assertFalse(data["has_more"])
        self.assertEqual(len(data["chunks"]), 5)
        params = mock_fetch_all.call_args[0][2]
        self.assertEqual(params, ("d1", 10, 10))


class TestDownloadKbDocument(unittest.TestCase):
    """Test GET /kb/documents/{doc_id}/download."""

    @patch("app.api.v1.kb.fetch_one")
    def test_download_success(self, mock_fetch_one):
        """File exists → FileResponse with Content-Disposition."""
        mock_fetch_one.side_effect = [
            {"doc_id": "d1", "source_file_id": "f1"},
            {"storage_backend": "local", "storage_key": "uploads/test.pdf", "stored_path": "/old/uploads/test.pdf", "original_name": "测试文档.pdf"},
        ]

        from app.api.v1.kb import download_kb_document
        with tempfile.TemporaryDirectory() as tmpdir:
            file_path = Path(tmpdir) / "test.pdf"
            file_path.write_bytes(b"%PDF-1.4")
            with patch("app.api.v1.kb.require_local_path", return_value=file_path):
                response = download_kb_document(
                    doc_id="d1", conn=MagicMock(), _current_user=_mock_admin_user(),
                )
        from fastapi.responses import FileResponse
        self.assertIsInstance(response, FileResponse)
        cd = response.headers.get("Content-Disposition", "")
        self.assertIn("filename*=UTF-8''", cd)
        self.assertIn("document.pdf", cd)

    @patch("app.api.v1.kb.fetch_one")
    def test_download_no_source_file(self, mock_fetch_one):
        """source_file_id is None → 404 '原始文件未关联'."""
        mock_fetch_one.return_value = {"doc_id": "d1", "source_file_id": None}

        from fastapi import HTTPException
        from app.api.v1.kb import download_kb_document
        with self.assertRaises(HTTPException) as ctx:
            download_kb_document(
                doc_id="d1", conn=MagicMock(), _current_user=_mock_admin_user(),
            )
        self.assertEqual(ctx.exception.status_code, 404)
        self.assertIn("原始文件未关联", ctx.exception.detail)

    @patch("app.api.v1.kb.require_local_path", side_effect=FileNotFoundError)
    @patch("app.api.v1.kb.fetch_one")
    def test_download_file_missing_on_disk(self, mock_fetch_one, mock_require_local_path):
        """Disk file does not exist → 404 '原始文件已丢失'."""
        mock_fetch_one.side_effect = [
            {"doc_id": "d1", "source_file_id": "f1"},
            {"storage_backend": "local", "storage_key": "uploads/gone.pdf", "stored_path": "/old/gone.pdf", "original_name": "gone.pdf"},
        ]

        from fastapi import HTTPException
        from app.api.v1.kb import download_kb_document
        with self.assertRaises(HTTPException) as ctx:
            download_kb_document(
                doc_id="d1", conn=MagicMock(), _current_user=_mock_admin_user(),
            )
        self.assertEqual(ctx.exception.status_code, 404)
        self.assertIn("原始文件已丢失", ctx.exception.detail)

    @patch("app.api.v1.kb.fetch_one")
    def test_download_invalid_storage_key_returns_404(self, mock_fetch_one):
        mock_fetch_one.side_effect = [
            {"doc_id": "d1", "source_file_id": "f1"},
            {"storage_backend": "local", "storage_key": "../bad.pdf", "stored_path": None, "original_name": "bad.pdf"},
        ]

        from app.core.storage import StorageKeyError
        from fastapi import HTTPException
        from app.api.v1.kb import download_kb_document

        with patch("app.api.v1.kb.require_local_path", side_effect=StorageKeyError("STORAGE_KEY_PATH_TRAVERSAL")), patch("app.api.v1.kb.logger") as mock_logger:
            with self.assertRaises(HTTPException) as ctx:
                download_kb_document(
                    doc_id="d1", conn=MagicMock(), _current_user=_mock_admin_user(),
                )

        self.assertEqual(ctx.exception.status_code, 404)
        self.assertIn("原始文件已丢失", ctx.exception.detail)
        mock_logger.warning.assert_called_once()

    @patch("app.api.v1.kb.require_local_path", return_value=Path("/tmp/definitely-missing-kb.pdf"))
    @patch("app.api.v1.kb.fetch_one")
    def test_download_file_missing_after_resolution_returns_404(self, mock_fetch_one, mock_require_local_path):
        """Resolver can return a path object for a missing file; handler should still return 404."""
        mock_fetch_one.side_effect = [
            {"doc_id": "d1", "source_file_id": "f1"},
            {"storage_backend": "local", "storage_key": "uploads/gone.pdf", "stored_path": None, "original_name": "gone.pdf"},
        ]

        from fastapi import HTTPException
        from app.api.v1.kb import download_kb_document
        with self.assertRaises(HTTPException) as ctx:
            download_kb_document(
                doc_id="d1", conn=MagicMock(), _current_user=_mock_admin_user(),
            )
        self.assertEqual(ctx.exception.status_code, 404)
        self.assertIn("原始文件已丢失", ctx.exception.detail)

    @patch("app.api.v1.kb.fetch_one")
    def test_download_chinese_filename(self, mock_fetch_one):
        """Chinese filename → filename* correctly URL-encoded."""
        mock_fetch_one.side_effect = [
            {"doc_id": "d1", "source_file_id": "f1"},
            {"storage_backend": "local", "storage_key": "uploads/中文.pdf", "stored_path": "/old/中文.pdf", "original_name": "病历质控规则.pdf"},
        ]

        from app.api.v1.kb import download_kb_document
        with tempfile.TemporaryDirectory() as tmpdir:
            file_path = Path(tmpdir) / "中文.pdf"
            file_path.write_bytes(b"%PDF-1.4")
            with patch("app.api.v1.kb.require_local_path", return_value=file_path):
                response = download_kb_document(
                    doc_id="d1", conn=MagicMock(), _current_user=_mock_admin_user(),
                )
        cd = response.headers.get("Content-Disposition", "")
        encoded = urllib.parse.quote("病历质控规则.pdf")
        self.assertIn(f"filename*=UTF-8''{encoded}", cd)

    @patch("app.api.v1.kb.fetch_one")
    def test_download_uses_storage_key_suffix_when_name_missing(self, mock_fetch_one):
        """Missing original_name should still infer MIME type and filename from storage_key."""
        mock_fetch_one.side_effect = [
            {"doc_id": "d1", "source_file_id": "f1"},
            {
                "storage_backend": "local",
                "storage_key": "uploads/fallback.pdf",
                "stored_path": None,
                "original_name": None,
            },
        ]

        from app.api.v1.kb import download_kb_document
        with tempfile.TemporaryDirectory() as tmpdir:
            file_path = Path(tmpdir) / "fallback.pdf"
            file_path.write_bytes(b"%PDF-1.4")
            with patch("app.api.v1.kb.require_local_path", return_value=file_path):
                response = download_kb_document(
                    doc_id="d1", conn=MagicMock(), _current_user=_mock_admin_user(),
                )
        self.assertEqual(response.media_type, "application/pdf")
        cd = response.headers.get("Content-Disposition", "")
        self.assertIn('filename="fallback.pdf"', cd)
        self.assertIn("filename*=UTF-8''fallback.pdf", cd)

    @patch("app.api.v1.kb.fetch_one")
    def test_download_doc_not_found(self, mock_fetch_one):
        """Doc not found → 404."""
        mock_fetch_one.return_value = None

        from fastapi import HTTPException
        from app.api.v1.kb import download_kb_document
        with self.assertRaises(HTTPException) as ctx:
            download_kb_document(
                doc_id="nonexistent", conn=MagicMock(), _current_user=_mock_admin_user(),
            )
        self.assertEqual(ctx.exception.status_code, 404)
        self.assertIn("文档不存在", ctx.exception.detail)


class TestRetrievalDiagnosticsRoutes(unittest.TestCase):
    def _client(self, role: str):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.deps import get_current_user, get_db
        from app.api.v1.kb import router
        from app.schemas.auth import CurrentUser

        app = FastAPI()
        app.include_router(router, prefix="/api/v1")
        app.dependency_overrides[get_db] = lambda: MagicMock()
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            user_id=f"{role}-1",
            role=role,
            display_name=role,
            auth_method="test",
        )
        return TestClient(app, raise_server_exceptions=False)

    def test_member_cannot_open_admin_diagnostics(self):
        with patch("app.api.v1.kb.get_retrieval_diagnostics") as diagnostics:
            response = self._client("member").get(
                "/api/v1/kb/documents/doc-1/retrieval-diagnostics"
            )
        self.assertEqual(403, response.status_code)
        diagnostics.assert_not_called()

    def test_admin_preview_delegates_to_gateway_service(self):
        payload = {"query": "1.1是什么", "candidates": []}
        with patch(
            "app.api.v1.kb.preview_retrieval", return_value=payload
        ) as preview:
            response = self._client("admin").post(
                "/api/v1/kb/documents/doc-1/retrieval-diagnostics/preview",
                json={"query": "1.1是什么", "display_limit": 8},
            )
        self.assertEqual(200, response.status_code)
        self.assertEqual(payload, response.json()["data"])
        self.assertEqual("admin-1", preview.call_args.kwargs["actor_user_id"])
        self.assertEqual(8, preview.call_args.kwargs["display_limit"])


if __name__ == "__main__":
    unittest.main()
