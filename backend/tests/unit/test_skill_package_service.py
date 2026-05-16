from __future__ import annotations

import shutil
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from app.core.config import get_settings
from app.services.skill_package_service import (
    get_skill_package,
    list_skill_packages,
    list_skill_package_files,
    read_skill_package_file,
)


class SkillPackageServiceTests(unittest.TestCase):
    def _storage_package_root(self) -> Path:
        root = get_settings().storage_root / "test-skill-package-files" / str(uuid.uuid4())
        root.mkdir(parents=True, exist_ok=True)
        self.addCleanup(lambda: shutil.rmtree(root, ignore_errors=True))
        return root

    def _package_row(self, root: Path) -> dict[str, object]:
        return {
            "package_id": "pkg-test",
            "owner_user_id": "system",
            "bundle_root_path": str(root),
        }

    def test_list_skill_package_files_from_bundle_root(self) -> None:
        root = self._storage_package_root()
        (root / "source" / "clinical_dictionaries").mkdir(parents=True)
        (root / "source" / "clinical_dictionaries" / "indication_concepts.json").write_text(
            '{"schema_version":"v1"}',
            encoding="utf-8",
        )
        (root / "compiled").mkdir()
        (root / "compiled" / "compiled_dsl.json").write_text('{"rules":[]}', encoding="utf-8")

        with patch(
            "app.services.skill_package_service.get_skill_package",
            return_value=self._package_row(root),
        ):
            result = list_skill_package_files(
                object(),
                "pkg-test",
                owner_user_id="doctor-1",
                is_admin=False,
            )

        paths = [item["path"] for item in result["files"]]
        self.assertEqual(result["total"], 2)
        self.assertNotIn("bundle_root_path", result)
        self.assertEqual(
            paths,
            [
                "compiled/compiled_dsl.json",
                "source/clinical_dictionaries/indication_concepts.json",
            ],
        )
        self.assertEqual(result["files"][1]["directory"], "source/clinical_dictionaries")

    def test_read_skill_package_file_rejects_traversal(self) -> None:
        root = self._storage_package_root()
        (root / "source").mkdir()
        (root / "source" / "rule_pack.json").write_text('{"rules":[]}', encoding="utf-8")

        with patch(
            "app.services.skill_package_service.get_skill_package",
            return_value=self._package_row(root),
        ):
            result = read_skill_package_file(
                object(),
                "pkg-test",
                path="source/rule_pack.json",
                owner_user_id="doctor-1",
                is_admin=False,
            )
            self.assertEqual(result["path"], "source/rule_pack.json")
            self.assertEqual(result["content"], '{"rules":[]}')

            with self.assertRaisesRegex(ValueError, "invalid_package_file_path"):
                read_skill_package_file(
                    object(),
                    "pkg-test",
                    path="../secret.txt",
                    owner_user_id="doctor-1",
                    is_admin=False,
                )

            with self.assertRaisesRegex(ValueError, "invalid_package_file_path"):
                read_skill_package_file(
                    object(),
                    "pkg-test",
                    path=".env",
                    owner_user_id="doctor-1",
                    is_admin=False,
                )

    def test_rejects_bundle_root_outside_allowed_roots(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, patch(
            "app.services.skill_package_service.get_skill_package",
            return_value=self._package_row(Path(tmpdir)),
        ):
            with self.assertRaisesRegex(ValueError, "package_bundle_outside_allowed_root"):
                list_skill_package_files(
                    object(),
                    "pkg-test",
                    owner_user_id="doctor-1",
                    is_admin=False,
                )

    def test_get_skill_package_infers_materialized_skill_from_version_usage(self) -> None:
        with patch(
            "app.services.skill_package_service.fetch_one",
            return_value={
                "package_id": "pkg-test",
                "owner_user_id": "system",
                "bundle_root_path": "/srv/private/package",
                "manifest_json": "{}",
                "file_manifest_json": "[]",
                "compatibility_report_json": None,
                "materialized_skill_id": None,
                "materialized_version_id": None,
                "materialized_skill_name": None,
                "inferred_materialized_skill_id": "skill-from-version",
                "inferred_materialized_version_id": "version-from-package",
                "inferred_materialized_skill_name": "PPI 表格批量点评",
            },
        ):
            result = get_skill_package(
                object(),
                "pkg-test",
                owner_user_id="doctor-1",
                is_admin=False,
            )

        assert result is not None
        self.assertEqual(result["materialized_skill_id"], "skill-from-version")
        self.assertEqual(result["materialized_version_id"], "version-from-package")
        self.assertEqual(result["materialized_skill_name"], "PPI 表格批量点评")
        self.assertIsNone(result["bundle_root_path"])
        self.assertNotIn("inferred_materialized_skill_id", result)

    def test_get_skill_package_can_expose_bundle_root_for_internal_file_reads(self) -> None:
        with patch(
            "app.services.skill_package_service.fetch_one",
            return_value={
                "package_id": "pkg-test",
                "owner_user_id": "system",
                "bundle_root_path": "/srv/private/package",
                "manifest_json": "{}",
                "file_manifest_json": "[]",
                "compatibility_report_json": None,
            },
        ):
            result = get_skill_package(
                object(),
                "pkg-test",
                owner_user_id="doctor-1",
                is_admin=False,
                expose_bundle_root_path=True,
            )

        assert result is not None
        self.assertEqual(result["bundle_root_path"], "/srv/private/package")

    def test_list_skill_packages_filters_inferred_only_when_explicit_missing(self) -> None:
        captured: dict[str, object] = {}

        def fake_fetch_all(_conn: object, query: str, params: tuple[object, ...]) -> list[dict[str, object]]:
            captured["query"] = query
            captured["params"] = params
            return []

        with patch("app.services.skill_package_service.fetch_all", side_effect=fake_fetch_all):
            result = list_skill_packages(
                object(),
                owner_user_id="doctor-1",
                is_admin=False,
                materialized_skill_id="skill-b",
            )

        self.assertEqual(result, [])
        self.assertIn(
            "(p.materialized_skill_id = %s OR (p.materialized_skill_id IS NULL AND inferred.skill_id = %s))",
            str(captured["query"]),
        )
        self.assertEqual(captured["params"], (["doctor-1", "system", "default"], "skill-b", "skill-b"))


if __name__ == "__main__":
    unittest.main()
