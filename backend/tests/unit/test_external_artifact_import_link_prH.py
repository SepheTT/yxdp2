from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


class ExternalArtifactImportLinkTests(unittest.TestCase):
    def _run_row(self) -> dict:
        return {
            "external_run_id": "ext-1",
            "facade_user_id": "external_facade:hospital-a",
        }

    def _artifact(self, **overrides) -> dict:
        artifact = {
            "artifact_id": "artifact-1",
            "storage_key": "runs/hospital-a/ext-1/artifact-1.pdf",
            "original_name": "case.pdf",
            "content_type": "application/pdf",
        }
        artifact.update(overrides)
        return artifact

    @patch("app.services.upload_service.register_copied_file")
    @patch("app.services.external_skill_facade_service._resolve_artifact_path")
    @patch("app.services.external_skill_facade_service._external_artifact_root")
    @patch("app.external.adapters.fetch_one")
    def test_import_external_artifact_records_imported_file_reverse_link(
        self,
        mock_fetch_one,
        mock_root,
        mock_resolve_path,
        mock_register,
    ):
        from app.external.adapters import _import_external_artifact_as_file

        with tempfile.TemporaryDirectory() as tmpdir:
            source = Path(tmpdir) / "artifact.pdf"
            imported_path = Path(tmpdir) / "imported.pdf"
            source.write_bytes(b"%PDF-1")
            imported_path.write_bytes(b"%PDF-1")
            mock_root.return_value = Path(tmpdir)
            mock_resolve_path.return_value = source
            mock_register.return_value = {"file_id": "file-1", "stored_path": str(imported_path)}
            mock_fetch_one.return_value = {"artifact_id": "artifact-1"}

            result = _import_external_artifact_as_file(MagicMock(), self._run_row(), self._artifact())

        self.assertEqual(result["file_id"], "file-1")
        update_sql = mock_fetch_one.call_args.args[1]
        self.assertIn("UPDATE external_run_artifacts", update_sql)
        self.assertIn("SET imported_file_id = %s", update_sql)
        self.assertIn("external_run_id = %s", update_sql)

    @patch("app.services.upload_service.register_copied_file")
    @patch("app.external.adapters.fetch_one")
    def test_retry_reuses_existing_imported_file_without_registering_a_new_file(
        self,
        mock_fetch_one,
        mock_register,
    ):
        from app.external.adapters import _import_external_artifact_as_file

        with tempfile.TemporaryDirectory() as tmpdir:
            stored = Path(tmpdir) / "existing.pdf"
            stored.write_bytes(b"%PDF-1")
            mock_fetch_one.return_value = {
                "file_id": "file-existing",
                "original_name": "case.pdf",
                "stored_path": str(stored),
                "storage_backend": "local",
                "storage_key": "uploads/existing.pdf",
                "source_channel": "external_facade",
                "lifecycle_status": "active",
            }

            result = _import_external_artifact_as_file(
                MagicMock(),
                self._run_row(),
                self._artifact(imported_file_id="file-existing"),
            )

        self.assertEqual(result["file_id"], "file-existing")
        mock_register.assert_not_called()
        sql = mock_fetch_one.call_args.args[1]
        self.assertIn("JOIN external_run_artifacts a ON a.imported_file_id = f.file_id", sql)
        self.assertIn("f.lifecycle_status = 'active'", sql)

    @patch("app.external.adapters.execute")
    @patch("app.services.upload_service.register_copied_file")
    @patch("app.services.external_skill_facade_service._resolve_artifact_path")
    @patch("app.services.external_skill_facade_service._external_artifact_root")
    @patch("app.external.adapters.fetch_one")
    def test_import_link_failure_soft_deletes_and_unlinks_new_file(
        self,
        mock_fetch_one,
        mock_root,
        mock_resolve_path,
        mock_register,
        mock_execute,
    ):
        from app.external.adapters import _import_external_artifact_as_file

        with tempfile.TemporaryDirectory() as tmpdir:
            source = Path(tmpdir) / "artifact.pdf"
            imported_path = Path(tmpdir) / "imported.pdf"
            source.write_bytes(b"%PDF-1")
            imported_path.write_bytes(b"%PDF-1")
            mock_root.return_value = Path(tmpdir)
            mock_resolve_path.return_value = source
            mock_register.return_value = {"file_id": "file-1", "stored_path": str(imported_path)}
            mock_fetch_one.return_value = None

            with self.assertRaisesRegex(ValueError, "import link could not be recorded"):
                _import_external_artifact_as_file(MagicMock(), self._run_row(), self._artifact())

            self.assertFalse(imported_path.exists())

        soft_delete_sql = mock_execute.call_args.args[1]
        self.assertIn("UPDATE files", soft_delete_sql)
        self.assertIn("source_channel = 'external_facade'", soft_delete_sql)


if __name__ == "__main__":
    unittest.main()
