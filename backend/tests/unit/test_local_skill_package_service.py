from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch


_GENERAL_SKILL_MD = """\
---
name: Local Prompt Skill
description: Local package import test
execution_profile: general_flexible
category: general
---

# Local Prompt Skill

Body content here.
"""


class TestLocalSkillPackageService(unittest.TestCase):
    @patch("app.services.local_skill_package_service.get_skill_package")
    @patch("app.services.local_skill_package_service.update_skill_package_materialization")
    @patch("app.services.local_skill_package_service.create_skill_package", return_value="pkg-1")
    def test_import_local_skill_package_registers_package_and_persists_bundle(
        self,
        mock_create_package,
        mock_update_package,
        mock_get_package,
    ) -> None:
        from app.services.local_skill_package_service import LocalPackageUpload, import_local_skill_package

        with tempfile.TemporaryDirectory() as tmp:
            uploads_dir = Path(tmp) / "uploads"
            mock_get_package.return_value = {
                "package_id": "pkg-1",
                "bundle_root_path": str(uploads_dir / "skill_packages" / "pkg-1" / "bundle"),
                "pack_format": "prompt_md",
                "compatibility_status": "compatible",
            }
            with patch(
                "app.services.local_skill_package_service.get_settings",
                return_value=SimpleNamespace(uploads_dir=uploads_dir),
            ):
                result = import_local_skill_package(
                    MagicMock(),
                    owner_user_id="user-1",
                    files=[LocalPackageUpload(filename="SKILL.md", content=_GENERAL_SKILL_MD.encode("utf-8"))],
                )

        self.assertEqual(result["package_id"], "pkg-1")
        self.assertEqual(result["pack_format"], "prompt_md")
        self.assertEqual(result["compatibility_status"], "compatible")
        mock_create_package.assert_called_once()
        self.assertEqual(mock_create_package.call_args.kwargs["source_type"], "local_upload")
        self.assertEqual(mock_create_package.call_args.kwargs["import_status"], "staged")
        mock_update_package.assert_called_once()

    @patch("app.services.local_skill_package_service.update_skill_package_materialization")
    @patch("app.services.local_skill_package_service.execute")
    @patch("app.services.local_skill_package_service.create_skill_from_markdown")
    @patch("app.services.local_skill_package_service.get_skill_package")
    def test_materialize_local_skill_package_updates_version_metadata(
        self,
        mock_get_package,
        mock_create_from_markdown,
        mock_execute,
        mock_update_package,
    ) -> None:
        from app.services.local_skill_package_service import materialize_local_skill_package

        with tempfile.TemporaryDirectory() as tmp:
            bundle_root = Path(tmp) / "bundle"
            bundle_root.mkdir(parents=True, exist_ok=True)
            (bundle_root / "SKILL.md").write_text(_GENERAL_SKILL_MD, encoding="utf-8")

            mock_get_package.side_effect = [
                {
                    "package_id": "pkg-1",
                    "bundle_root_path": str(bundle_root),
                    "pack_format": "prompt_md",
                    "compatibility_status": "compatible",
                    "compatibility_report": {
                        "suggested_runtime_mode": "default",
                        "suggested_execution_protocol": "code_block_v1",
                    },
                    "manifest": {"entry": "SKILL.md"},
                    "materialized_skill_id": None,
                    "materialized_version_id": None,
                    "source_ref": "SKILL.md",
                },
                {
                    "package_id": "pkg-1",
                    "materialized_skill_id": "skill-1",
                    "materialized_version_id": "ver-1",
                },
            ]
            mock_create_from_markdown.return_value = {
                "skill_id": "skill-1",
                "version_id": "ver-1",
                "skill_name": "Local Prompt Skill",
            }

            result = materialize_local_skill_package(
                MagicMock(),
                package_id="pkg-1",
                owner_user_id="user-1",
                is_admin=False,
            )

        self.assertEqual(result["skill_id"], "skill-1")
        self.assertEqual(result["version_id"], "ver-1")
        mock_create_from_markdown.assert_called_once()
        self.assertEqual(mock_create_from_markdown.call_args.kwargs["overrides"]["package_id"], "pkg-1")
        self.assertTrue(mock_create_from_markdown.call_args.kwargs["overrides"]["materialize_package"])
        executed_sql = str(mock_execute.call_args.args[1])
        self.assertIn("UPDATE skill_versions", executed_sql)
        mock_update_package.assert_called_once_with(
            unittest.mock.ANY,
            "pkg-1",
            materialized_skill_id="skill-1",
            materialized_version_id="ver-1",
            import_status="materialized",
        )


if __name__ == "__main__":
    unittest.main()
