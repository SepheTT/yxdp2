from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.api.deps import get_current_user, get_db
from app.schemas.auth import CurrentUser

_VIEWER_USER = CurrentUser(
    user_id="viewer-1",
    role="viewer",
    display_name="Viewer",
    auth_method="test",
)


def _make_client() -> TestClient:
    from fastapi import FastAPI
    from app.api.v1.reviews import router

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_db] = lambda: MagicMock()
    app.dependency_overrides[get_current_user] = lambda: _VIEWER_USER
    return TestClient(app, raise_server_exceptions=False)


class TestReviewEvidencePreviewApi(unittest.TestCase):
    @patch("app.api.v1.reviews.record_review_document_access")
    @patch("app.api.v1.reviews.resolve_review_kb_evidence_chunk")
    def test_kb_chunk_preview_success(self, mock_resolve, mock_audit) -> None:
        client = _make_client()
        mock_resolve.return_value = {
            "evidence_id": "ev-1",
            "source_kind": "kb",
            "source_id": "doc-kb-1",
            "source_chunk_id": "kb-chunk-1",
            "doc_title": "卒中指南",
            "doc_version": "2024",
            "page_no": 12,
            "paragraph_id": "p12_3",
            "quote_text": "引用摘录",
            "chunk_text": "完整 chunk 文本",
            "original_preview_available": True,
        }

        resp = client.get("/reviews/run-1/evidence-links/ev-1/kb-chunk-preview")

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["success"])
        self.assertEqual(body["data"]["source_chunk_id"], "kb-chunk-1")
        mock_audit.assert_called_once()
        self.assertEqual(mock_audit.call_args.kwargs["requested_page_no"], 12)

    @patch("app.api.v1.reviews.resolve_review_kb_evidence_chunk")
    def test_kb_chunk_preview_not_found(self, mock_resolve) -> None:
        from app.services.review_evidence_preview_service import ReviewEvidencePreviewNotFound

        client = _make_client()
        mock_resolve.side_effect = ReviewEvidencePreviewNotFound("chunk_not_found")

        resp = client.get("/reviews/run-1/evidence-links/ev-1/kb-chunk-preview")

        self.assertEqual(resp.status_code, 404)
        self.assertEqual(resp.json()["detail"], "chunk_not_found")

    @patch("app.api.v1.reviews.record_review_document_access")
    @patch("app.api.v1.reviews.resolve_review_document_source")
    def test_document_source_meta_returns_304_when_etag_matches(
        self,
        mock_resolve,
        mock_audit,
    ) -> None:
        client = _make_client()
        mock_resolve.return_value = {
            "source_kind": "kb",
            "source_id": "doc-kb-1",
            "original_name": "guideline.pdf",
            "resolved_path": "/tmp/guideline.pdf",
            "content_type": "application/pdf",
            "preview_supported": "pdf",
            "etag": "\"kb-doc-kb-1-abcdef123456\"",
            "content_length": 1024,
            "file_sha256": "abcdef1234567890",
        }

        resp = client.get(
            "/reviews/run-1/document-sources/kb/doc-kb-1/meta?page_no=7",
            headers={"If-None-Match": "\"kb-doc-kb-1-abcdef123456\""},
        )

        self.assertEqual(resp.status_code, 304)
        self.assertEqual(resp.headers.get("ETag"), "\"kb-doc-kb-1-abcdef123456\"")
        self.assertEqual(resp.headers.get("Cache-Control"), "private, no-cache")
        mock_audit.assert_called_once()
        self.assertEqual(mock_audit.call_args.kwargs["requested_page_no"], 7)

    @patch("app.api.v1.reviews.record_review_document_access")
    @patch("app.api.v1.reviews.resolve_review_document_source")
    def test_table_cell_meta_uses_table_cell_preview_audit(
        self,
        mock_resolve,
        mock_audit,
    ) -> None:
        client = _make_client()
        mock_resolve.return_value = {
            "source_kind": "table_cell",
            "source_id": "file-case-1:U2hlZXQx:C2",
            "file_id": "file-case-1",
            "evidence_id": "ev-cell-1",
            "original_name": "ppi.xlsx",
            "content_type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "preview_supported": "table_cell",
            "etag": "\"table_cell-file-case-1:U2hlZXQx:C2-abcdef123456\"",
            "content_length": 2048,
            "cell": {"sheet_name": "Sheet1", "cell_coord": "C2", "raw_value": "奥美拉唑"},
            "provenance": {"row_idx": 2, "sheet_name": "Sheet1", "col_letter": "C", "raw_value": "奥美拉唑"},
            "preview_window": {"rows": []},
        }

        resp = client.get("/reviews/run-1/document-sources/table_cell/file-case-1%3AU2hlZXQx%3AC2/meta")

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["data"]["preview_supported"], "table_cell")
        self.assertEqual(body["data"]["cell"]["raw_value"], "奥美拉唑")
        mock_audit.assert_called_once()
        self.assertEqual(mock_audit.call_args.kwargs["access_type"], "table_cell_preview")

    @patch("app.api.v1.reviews.record_review_document_access")
    @patch("app.api.v1.reviews.resolve_review_document_source")
    def test_document_source_download_returns_304_when_etag_matches(
        self,
        mock_resolve,
        mock_audit,
    ) -> None:
        client = _make_client()
        mock_resolve.return_value = {
            "source_kind": "case",
            "source_id": "file-case-1",
            "original_name": "case-a.pdf",
            "resolved_path": "/tmp/case-a.pdf",
            "content_type": "application/pdf",
            "preview_supported": "pdf",
            "etag": "\"case-file-case-1-abcdef123456\"",
            "content_length": 2048,
            "file_sha256": "abcdef1234567890",
        }

        resp = client.get(
            "/reviews/run-1/document-sources/case/file-case-1/download?page_no=3",
            headers={"If-None-Match": "\"case-file-case-1-abcdef123456\""},
        )

        self.assertEqual(resp.status_code, 304)
        self.assertEqual(resp.headers.get("ETag"), "\"case-file-case-1-abcdef123456\"")
        self.assertEqual(resp.headers.get("Cache-Control"), "private, no-cache")
        mock_audit.assert_called_once()
        self.assertEqual(mock_audit.call_args.kwargs["requested_page_no"], 3)

    @patch("app.api.v1.reviews.record_review_document_access")
    @patch("app.api.v1.reviews.resolve_review_document_source")
    def test_document_source_download_success_returns_file_response(
        self,
        mock_resolve,
        mock_audit,
    ) -> None:
        client = _make_client()
        with tempfile.TemporaryDirectory() as tmp_dir:
            file_path = Path(tmp_dir) / "case-a.pdf"
            file_path.write_bytes(b"%PDF-1.4 case")
            mock_resolve.return_value = {
                "source_kind": "case",
                "source_id": "file-case-1",
                "original_name": "case-a.pdf",
                "resolved_path": str(file_path),
                "content_type": "application/pdf",
                "preview_supported": "pdf",
                "etag": "\"case-file-case-1-abcdef123456\"",
                "content_length": file_path.stat().st_size,
                "file_sha256": "abcdef1234567890",
            }

            resp = client.get("/reviews/run-1/document-sources/case/file-case-1/download")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("Cache-Control"), "private, no-cache")
        self.assertEqual(resp.headers.get("ETag"), "\"case-file-case-1-abcdef123456\"")
        self.assertIn("attachment;", resp.headers.get("Content-Disposition", ""))
        self.assertTrue(resp.content.startswith(b"%PDF-1.4"))
        mock_audit.assert_called_once()

    def test_table_cell_download_returns_405(self) -> None:
        client = _make_client()
        resp = client.get("/reviews/run-1/document-sources/table_cell/file-case-1%3AU2hlZXQx%3AC2/download")
        self.assertEqual(resp.status_code, 405)
        self.assertEqual(resp.json()["detail"], "table_cell_download_not_available")

    def test_document_source_invalid_kind_returns_422(self) -> None:
        client = _make_client()
        resp = client.get("/reviews/run-1/document-sources/other/id/meta")
        self.assertEqual(resp.status_code, 422)


if __name__ == "__main__":
    unittest.main()
