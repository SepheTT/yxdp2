from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


class CaseReviewFileBoundaryTests(unittest.TestCase):
    @patch("app.services.review_service.fetch_one")
    def test_internal_review_file_loader_excludes_external_facade_files(self, mock_fetch_one):
        from app.services.review_service import _load_files

        mock_fetch_one.return_value = None

        with self.assertRaisesRegex(ValueError, "file_id not found"):
            _load_files(MagicMock(), ["file-ext"])

        sql = mock_fetch_one.call_args.args[1]
        self.assertIn("COALESCE(source_channel, '') <> 'external_facade'", sql)
        self.assertIn("COALESCE(lifecycle_status, 'active') = 'active'", sql)

    @patch("app.services.review_service.require_local_path")
    @patch("app.services.review_service.fetch_one")
    def test_submit_external_review_artifact_loader_requires_external_run_owner_and_active_lifecycle(
        self,
        mock_fetch_one,
        mock_require_local_path,
    ):
        from app.services.review_service import _load_external_facade_artifact_file

        with tempfile.TemporaryDirectory() as tmpdir:
            source = Path(tmpdir) / "case.pdf"
            source.write_bytes(b"%PDF-1")
            mock_require_local_path.return_value = source
            mock_fetch_one.return_value = {
                "file_id": "file-1",
                "owner_user_id": "external_facade:hospital-a",
                "source_channel": "external_facade",
                "lifecycle_status": "active",
                "storage_backend": "local",
                "stored_path": str(source),
                "original_name": "case.pdf",
            }

            row = _load_external_facade_artifact_file(
                MagicMock(),
                file_id="file-1",
                external_run_id="ext-1",
                artifact_id="artifact-1",
                facade_user_id="external_facade:hospital-a",
            )

        self.assertEqual(row["file_id"], "file-1")
        sql = mock_fetch_one.call_args.args[1]
        self.assertIn("JOIN external_run_artifacts a ON a.imported_file_id = f.file_id", sql)
        self.assertIn("a.external_run_id = %s", sql)
        self.assertIn("a.artifact_id = %s", sql)
        self.assertIn("f.owner_user_id = %s", sql)
        self.assertIn("f.source_channel = 'external_facade'", sql)
        self.assertIn("f.lifecycle_status = 'active'", sql)

    @patch("app.services.review_service.fetch_one")
    def test_external_artifact_loader_rejects_soft_deleted_or_cross_run_files(self, mock_fetch_one):
        from app.services.review_service import _load_external_facade_artifact_file

        mock_fetch_one.return_value = None

        with self.assertRaisesRegex(ValueError, "external facade artifact file not found"):
            _load_external_facade_artifact_file(
                MagicMock(),
                file_id="file-1",
                external_run_id="other-ext",
                artifact_id="artifact-1",
                facade_user_id="external_facade:hospital-a",
            )

        sql = mock_fetch_one.call_args.args[1]
        self.assertIn("f.lifecycle_status = 'active'", sql)
        self.assertIn("a.external_run_id = %s", sql)

    @patch("app.services.review_service.fetch_all")
    def test_runtime_kb_binding_query_uses_reference_bindings_only(self, mock_fetch_all):
        from app.services.review_service import _bound_reference_doc_ids

        mock_fetch_all.return_value = [{"doc_id": "doc-1"}, {"doc_id": "doc-2"}]

        result = _bound_reference_doc_ids(MagicMock(), ["skill-1"])

        self.assertEqual(result, {"doc-1", "doc-2"})
        sql = mock_fetch_all.call_args.args[1]
        self.assertIn("skill_kb_bindings", sql)
        self.assertIn("binding_role = 'reference'", sql)
        self.assertEqual(mock_fetch_all.call_args.args[2], ("skill-1",))


if __name__ == "__main__":
    unittest.main()
