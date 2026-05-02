from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services.local_skill_package_service import (
    LocalPackageUpload,
    import_local_skill_package,
    materialize_local_skill_package,
)
from app.services.compatibility_scanner import CompatibilityReport
from app.services.portable_method_package_export_service import export_portable_method_package

from backend.tests.unit.test_portable_method_package_export_service import _skill_row, _version_row


class TestPortableMethodPackageRoundTrip(unittest.TestCase):
    @patch("app.services.portable_method_package_export_service.fetch_all")
    @patch("app.services.portable_method_package_export_service.fetch_one")
    def test_export_import_materialize_keeps_target_draft_for_dryrun(self, mock_fetch_one, mock_fetch_all) -> None:
        mock_fetch_one.side_effect = [_skill_row(), _version_row()]
        mock_fetch_all.return_value = []
        exported = export_portable_method_package(MagicMock(), skill_id="skill-1", version_id="ver-1")

        with tempfile.TemporaryDirectory() as tmp:
            uploads_dir = Path(tmp) / "uploads"
            bundle_root = uploads_dir / "skill_packages" / "pkg-roundtrip" / "bundle"

            with patch("app.services.local_skill_package_service.create_skill_package", return_value="pkg-roundtrip"), \
                patch("app.services.local_skill_package_service.update_skill_package_materialization") as mock_update_import, \
                patch("app.services.local_skill_package_service.get_skill_package") as mock_get_import_package, \
                patch("app.services.local_skill_package_service.get_settings", return_value=SimpleNamespace(uploads_dir=uploads_dir)), \
                patch("app.services.local_skill_package_service.scan_bundle") as mock_scan_bundle:
                mock_scan_bundle.return_value = CompatibilityReport(
                    status="compatible",
                    suggested_runtime_mode="default",
                    suggested_execution_protocol="code_block_v1",
                )
                mock_get_import_package.return_value = {
                    "package_id": "pkg-roundtrip",
                    "bundle_root_path": str(bundle_root),
                    "pack_format": "clinical_method_bundle",
                    "compatibility_status": "compatible",
                }
                imported = import_local_skill_package(
                    MagicMock(),
                    owner_user_id="user-1",
                    files=[
                        LocalPackageUpload(filename=Path(path).name, relative_path=path, content=payload)
                        for path, payload in exported.files.items()
                    ],
                )

            self.assertEqual(imported["package_id"], "pkg-roundtrip")
            self.assertTrue((bundle_root / "skill.pkg.json").exists())
            mock_update_import.assert_called_once()

            with patch("app.services.local_skill_package_service.get_skill_package") as mock_get_materialize_package, \
                patch("app.services.local_skill_package_service.create_skill_from_markdown") as mock_create_skill, \
                patch("app.services.local_skill_package_service.execute") as mock_execute, \
                patch("app.services.local_skill_package_service.update_skill_package_materialization") as mock_update_materialized:
                mock_get_materialize_package.side_effect = [
                    {
                        "package_id": "pkg-roundtrip",
                        "bundle_root_path": str(bundle_root),
                        "pack_format": "clinical_method_bundle",
                        "compatibility_status": "compatible",
                        "compatibility_report": {},
                        "manifest": exported.manifest,
                        "materialized_skill_id": None,
                        "materialized_version_id": None,
                        "source_ref": "roundtrip.skill.zip",
                    },
                    {
                        "package_id": "pkg-roundtrip",
                        "materialized_skill_id": "skill-imported",
                        "materialized_version_id": "ver-imported",
                    },
                ]
                mock_create_skill.return_value = {
                    "skill_id": "skill-imported",
                    "version_id": "ver-imported",
                    "skill_name": "Imported",
                }

                materialized = materialize_local_skill_package(
                    MagicMock(),
                    package_id="pkg-roundtrip",
                    owner_user_id="user-1",
                    is_admin=False,
                )

        self.assertEqual(materialized["skill_id"], "skill-imported")
        self.assertEqual(materialized["version_id"], "ver-imported")
        portable_update_sql = " ".join(str(call.args[1]) for call in mock_execute.call_args_list)
        self.assertIn("is_published = 0", portable_update_sql)
        self.assertIn("dryrun_approved_at = NULL", portable_update_sql)
        self.assertIn("last_dryrun_run_id = NULL", portable_update_sql)
        mock_update_materialized.assert_called_once_with(
            unittest.mock.ANY,
            "pkg-roundtrip",
            materialized_skill_id="skill-imported",
            materialized_version_id="ver-imported",
            import_status="materialized",
        )


if __name__ == "__main__":
    unittest.main()
