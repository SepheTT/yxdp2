"""Tests for persisted artifact -> library mappings."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.library_saved_artifact_service import (
    list_saved_artifacts,
    save_artifact_to_library,
)


_SVC = "app.services.library_saved_artifact_service"


def _mock_conn():
    conn = MagicMock()
    conn.commit = MagicMock()
    return conn


class TestListSavedArtifacts(unittest.TestCase):
    @patch(f"{_SVC}.fetch_all")
    @patch(f"{_SVC}.ensure_run_read_access")
    def test_list_saved_artifacts_returns_items(self, mock_access, mock_all):
        conn = _mock_conn()
        mock_all.return_value = [
            {
                "artifact_path": "nested/report.html",
                "file_id": "file-1",
                "original_name": "Report.html",
            }
        ]

        result = list_saved_artifacts(
            conn,
            run_id="run-1",
            user_id="u1",
            role="member",
        )

        mock_access.assert_called_once_with(conn, run_id="run-1", user_id="u1", role="member")
        self.assertEqual(result["items"][0]["artifact_path"], "nested/report.html")
        self.assertEqual(result["items"][0]["file_id"], "file-1")


class TestSaveArtifactToLibrary(unittest.TestCase):
    @patch(f"{_SVC}.register_copied_file")
    @patch(f"{_SVC}.resolve_accessible_artifact_path")
    @patch(f"{_SVC}.fetch_one")
    def test_existing_mapping_returns_already_saved(self, mock_one, mock_resolve, mock_register):
        mock_one.return_value = {
            "saved_artifact_id": "saved-1",
            "file_id": "file-1",
            "original_name": "report.html",
        }

        result = save_artifact_to_library(
            _mock_conn(),
            run_id="run-1",
            artifact_path="report.html",
            artifact_name="report.html",
            user_id="u1",
            role="member",
        )

        mock_resolve.assert_called_once()
        mock_register.assert_not_called()
        self.assertTrue(result["already_saved"])
        self.assertEqual(result["file_id"], "file-1")

    @patch(f"{_SVC}.execute")
    @patch(f"{_SVC}.register_copied_file")
    @patch(f"{_SVC}.resolve_accessible_artifact_path")
    @patch(f"{_SVC}.fetch_one")
    def test_new_mapping_copies_and_inserts(self, mock_one, mock_resolve, mock_register, mock_execute):
        conn = _mock_conn()
        mock_one.side_effect = [None, None]
        mock_resolve.return_value = Path("/tmp/report.html")
        mock_register.return_value = {
            "file_id": "file-2",
            "original_name": "report.html",
            "stored_path": "/tmp/uploads/file-2.html",
            "file_sha256": "abc",
            "file_size_bytes": 12,
            "visibility_scope": "user",
            "owner_user_id": "u1",
            "folder_id": None,
            "source_channel": "chat_artifact",
            "lifecycle_status": "active",
        }

        result = save_artifact_to_library(
            conn,
            run_id="run-1",
            artifact_path="nested/report.html",
            artifact_name="Report.html",
            user_id="u1",
            role="member",
        )

        mock_register.assert_called_once()
        mock_execute.assert_called_once()
        self.assertIn("INSERT INTO library_saved_artifacts", mock_execute.call_args[0][1])
        conn.commit.assert_called_once()
        self.assertFalse(result["already_saved"])
        self.assertEqual(result["file_id"], "file-2")
