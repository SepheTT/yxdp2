from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.api.deps import get_current_user, get_db  # noqa: E402
from app.api.v1.kb_submissions import router  # noqa: E402
from app.schemas.auth import CurrentUser  # noqa: E402


def _client_for(user: CurrentUser) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides = {
        get_db: lambda: MagicMock(),
        get_current_user: lambda: user,
    }
    return TestClient(app)


class TestKbSubmissionStructuredRuntimeFiles(unittest.TestCase):
    def test_direct_admin_submission_rejects_sqlite_before_save_or_ingest(self) -> None:
        client = _client_for(CurrentUser(user_id="admin-1", role="admin", display_name="Admin", auth_method="test"))

        with patch("app.services.upload_service.save_uploaded_files") as mock_save, patch(
            "app.services.kb_service.create_kb_document_async"
        ) as mock_create:
            resp = client.post(
                "/kb/submissions",
                files=[("files", ("encounter.sqlite", b"SQLite format 3\x00", "application/vnd.sqlite3"))],
                data={"kb_tier": "system", "doc_type": "guideline"},
            )

        self.assertEqual(resp.status_code, 400)
        self.assertIn("STRUCTURED_RUNTIME_FILE_NOT_DOCUMENT", resp.json()["detail"])
        mock_save.assert_not_called()
        mock_create.assert_not_called()

    def test_pending_member_submission_rejects_db_before_save_or_ingest(self) -> None:
        client = _client_for(CurrentUser(user_id="member-1", role="member", display_name="Member", auth_method="test"))

        with patch("app.services.upload_service.save_uploaded_files") as mock_save, patch(
            "app.services.kb_service.create_kb_document_async"
        ) as mock_create:
            resp = client.post(
                "/kb/submissions",
                files=[("files", ("encounter.db", b"SQLite format 3\x00", "application/vnd.sqlite3"))],
                data={"kb_tier": "personal", "doc_type": "guideline"},
            )

        self.assertEqual(resp.status_code, 400)
        self.assertIn("STRUCTURED_RUNTIME_FILE_NOT_DOCUMENT", resp.json()["detail"])
        mock_save.assert_not_called()
        mock_create.assert_not_called()

    def test_approve_existing_sqlite_submission_rejects_before_ingest(self) -> None:
        client = _client_for(CurrentUser(user_id="admin-1", role="admin", display_name="Admin", auth_method="test"))
        request_row = {
            "request_id": "req-1",
            "source_file_id": "file-1",
            "submitter_user_id": "member-1",
            "approval_status": "pending",
            "approval_mode_snapshot": "admin_review",
            "doc_title": "encounter.sqlite",
            "doc_type": "guideline",
            "version_label": None,
            "effective_date": None,
            "requested_kb_tier": "personal",
            "requested_department_id": None,
        }
        file_row = {"original_name": "encounter.sqlite", "storage_key": None, "stored_path": None}

        with patch("app.api.v1.kb_submissions.fetch_one", side_effect=[request_row, file_row]), patch(
            "app.services.kb_service.create_kb_document_async"
        ) as mock_create:
            resp = client.post("/kb/submissions/req-1/approve")

        self.assertEqual(resp.status_code, 400)
        self.assertIn("STRUCTURED_RUNTIME_FILE_NOT_DOCUMENT", resp.json()["detail"])
        mock_create.assert_not_called()

    def test_approve_existing_submission_rejects_storage_key_sqlite_before_ingest(self) -> None:
        client = _client_for(CurrentUser(user_id="admin-1", role="admin", display_name="Admin", auth_method="test"))
        request_row = {
            "request_id": "req-1",
            "source_file_id": "file-1",
            "submitter_user_id": "member-1",
            "approval_status": "pending",
            "approval_mode_snapshot": "admin_review",
            "doc_title": "encounter",
            "doc_type": "guideline",
            "version_label": None,
            "effective_date": None,
            "requested_kb_tier": "personal",
            "requested_department_id": None,
        }
        file_row = {"original_name": "encounter", "storage_key": "uploads/file-1/encounter.sqlite", "stored_path": None}

        with patch("app.api.v1.kb_submissions.fetch_one", side_effect=[request_row, file_row]), patch(
            "app.services.kb_service.create_kb_document_async"
        ) as mock_create:
            resp = client.post("/kb/submissions/req-1/approve")

        self.assertEqual(resp.status_code, 400)
        self.assertIn("STRUCTURED_RUNTIME_FILE_NOT_DOCUMENT", resp.json()["detail"])
        mock_create.assert_not_called()

    def test_approve_existing_submission_rejects_stored_path_db_before_ingest(self) -> None:
        client = _client_for(CurrentUser(user_id="admin-1", role="admin", display_name="Admin", auth_method="test"))
        request_row = {
            "request_id": "req-1",
            "source_file_id": "file-1",
            "submitter_user_id": "member-1",
            "approval_status": "pending",
            "approval_mode_snapshot": "admin_review",
            "doc_title": "encounter",
            "doc_type": "guideline",
            "version_label": None,
            "effective_date": None,
            "requested_kb_tier": "personal",
            "requested_department_id": None,
        }
        file_row = {"original_name": "encounter", "storage_key": None, "stored_path": "/storage/uploads/encounter.db"}

        with patch("app.api.v1.kb_submissions.fetch_one", side_effect=[request_row, file_row]), patch(
            "app.services.kb_service.create_kb_document_async"
        ) as mock_create:
            resp = client.post("/kb/submissions/req-1/approve")

        self.assertEqual(resp.status_code, 400)
        self.assertIn("STRUCTURED_RUNTIME_FILE_NOT_DOCUMENT", resp.json()["detail"])
        mock_create.assert_not_called()


if __name__ == "__main__":
    unittest.main()
