from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.services.portable_method_package_contract import validate_portable_package_files
from app.services.portable_method_package_export_service import (
    PortablePackageExportError,
    export_portable_method_package,
)
from tests.fixtures.portable_method_package import json_text, skill_row, version_row


class TestPortableMethodPackageExportService(unittest.TestCase):
    @patch("app.services.portable_method_package_export_service.fetch_all")
    @patch("app.services.portable_method_package_export_service.fetch_one")
    def test_export_builds_valid_portable_package_files(self, mock_fetch_one, mock_fetch_all) -> None:
        mock_fetch_one.side_effect = [skill_row(), version_row()]
        mock_fetch_all.return_value = [
            {
                "doc_id": "doc-1",
                "doc_title": "CAP Guideline",
                "doc_type": "guideline",
                "version_label": "2024",
                "kb_tier": "system",
                "visibility_scope": "system",
            }
        ]

        result = export_portable_method_package(MagicMock(), skill_id="skill-1", version_id="ver-1")

        self.assertEqual(result.manifest["schema_version"], "portable-skill-package/v1")
        self.assertEqual(result.manifest["source_skill"]["skill_id"], "skill-1")
        self.assertEqual(result.manifest["source_version"]["skill_version_id"], "ver-1")
        self.assertEqual(result.package_hash, result.manifest["package_hash"])
        self.assertIn("compiled/runtime_bundle.json", result.files)
        self.assertIn("dependencies/kb_dependencies.json", result.files)
        self.assertEqual(validate_portable_package_files(result.files), [])

        kb_deps = json.loads(result.files["dependencies/kb_dependencies.json"].decode("utf-8"))
        self.assertEqual(kb_deps["dependencies"][0]["doc_id"], "doc-1")
        self.assertEqual(kb_deps["dependencies"][0]["doc_title"], "CAP Guideline")
        self.assertEqual(kb_deps["dependencies"][0]["source_scope"], "system")
        runtime_bundle = json.loads(result.files["compiled/runtime_bundle.json"].decode("utf-8"))
        self.assertEqual(runtime_bundle["bundle_type"], "clinical_method_bundle")
        self.assertEqual(runtime_bundle["review_type"], "medication_analysis_case_review")

    @patch("app.services.portable_method_package_export_service.fetch_all")
    @patch("app.services.portable_method_package_export_service.fetch_one")
    def test_export_zip_contains_manifest_and_checksums(self, mock_fetch_one, mock_fetch_all) -> None:
        mock_fetch_one.side_effect = [skill_row(), version_row(source_doc_ids_json=json_text([]))]
        mock_fetch_all.return_value = []

        result = export_portable_method_package(MagicMock(), skill_id="skill-1", version_id="ver-1")

        with zipfile.ZipFile(BytesIO(result.zip_bytes()), "r") as zf:
            names = set(zf.namelist())

        self.assertIn("SKILL.md", names)
        self.assertIn("skill.pkg.json", names)
        self.assertIn("checksums.json", names)
        self.assertIn("source/facts_contract.json", names)

    @patch("app.services.portable_method_package_export_service.fetch_one")
    def test_export_refuses_missing_required_structured_fields(self, mock_fetch_one) -> None:
        mock_fetch_one.side_effect = [
            skill_row(),
            version_row(facts_contract_json=None),
        ]

        with self.assertRaisesRegex(PortablePackageExportError, "facts_contract"):
            export_portable_method_package(MagicMock(), skill_id="skill-1", version_id="ver-1")

    @patch("app.services.portable_method_package_export_service.fetch_all")
    @patch("app.services.portable_method_package_export_service.fetch_one")
    def test_export_preserves_existing_runtime_bundle_when_present(self, mock_fetch_one, mock_fetch_all) -> None:
        existing_bundle = {"bundle_type": "clinical_method_bundle", "bundle_version": "custom", "review_type": "followup_plan"}
        mock_fetch_one.side_effect = [
            skill_row(),
            version_row(runtime_bundle_json=json_text(existing_bundle), source_doc_ids_json=json_text([])),
        ]
        mock_fetch_all.return_value = []

        result = export_portable_method_package(MagicMock(), skill_id="skill-1", version_id="ver-1")

        runtime_bundle = json.loads(result.files["compiled/runtime_bundle.json"].decode("utf-8"))
        self.assertEqual(runtime_bundle, existing_bundle)

    @patch("app.services.portable_method_package_export_service.fetch_all")
    @patch("app.services.portable_method_package_export_service.fetch_one")
    def test_export_includes_enabled_reference_binding_as_kb_dependency(
        self, mock_fetch_one, mock_fetch_all
    ) -> None:
        mock_fetch_one.side_effect = [
            skill_row(),
            version_row(source_doc_ids_json=json_text([])),
        ]
        mock_fetch_all.side_effect = [
            [
                {
                    "doc_id": "doc-bound",
                    "binding_scope": "specific_skill",
                    "enabled": True,
                    "priority": 7,
                    "binding_role": "reference",
                }
            ],
            [
                {
                    "doc_id": "doc-bound",
                    "doc_title": "Bound guideline",
                    "doc_type": "guideline",
                    "version_label": "2025",
                    "kb_tier": "system",
                    "visibility_scope": "system",
                }
            ],
        ]

        result = export_portable_method_package(MagicMock(), skill_id="skill-1", version_id="ver-1")

        kb_deps = json.loads(result.files["dependencies/kb_dependencies.json"].decode("utf-8"))
        self.assertEqual(kb_deps["dependencies"], [
            {
                "binding_role": "reference",
                "binding_scope": "specific_skill",
                "doc_id": "doc-bound",
                "doc_title": "Bound guideline",
                "doc_type": "guideline",
                "kb_tier": "system",
                "priority": 7,
                "reason": "portable_method_bound_knowledge_dependency",
                "required": True,
                "source_scope": "system",
                "version_label": "2025",
            }
        ])

    @patch("app.services.portable_method_package_export_service.fetch_all")
    @patch("app.services.portable_method_package_export_service.fetch_one")
    def test_export_falls_back_to_bundle_source_json_when_db_field_missing(self, mock_fetch_one, mock_fetch_all) -> None:
        reasoning_schema = {
            "schema_version": "reasoning_schema_v0",
            "reasoning_units": [],
            "notes": "bundle-backed method",
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            source_dir = Path(tmpdir) / "source"
            source_dir.mkdir(parents=True)
            (source_dir / "reasoning_schema.json").write_text(
                json.dumps(reasoning_schema, ensure_ascii=False),
                encoding="utf-8",
            )
            mock_fetch_one.side_effect = [
                skill_row(),
                version_row(
                    reasoning_schema_json=None,
                    bundle_root_path=tmpdir,
                    source_doc_ids_json=json_text([]),
                ),
            ]
            mock_fetch_all.return_value = []

            result = export_portable_method_package(MagicMock(), skill_id="skill-1", version_id="ver-1")

        exported_schema = json.loads(result.files["source/reasoning_schema.json"].decode("utf-8"))
        self.assertEqual(exported_schema, reasoning_schema)

    @patch("app.services.portable_method_package_export_service.fetch_all")
    @patch("app.services.portable_method_package_export_service.fetch_one")
    def test_export_accepts_fixed_exported_at_for_stable_hash(self, mock_fetch_one, mock_fetch_all) -> None:
        mock_fetch_one.side_effect = [
            skill_row(),
            version_row(source_doc_ids_json=json_text([])),
            skill_row(),
            version_row(source_doc_ids_json=json_text([])),
        ]
        mock_fetch_all.return_value = []

        first = export_portable_method_package(
            MagicMock(),
            skill_id="skill-1",
            version_id="ver-1",
            exported_at="2026-05-31T00:00:00+00:00",
        )
        second = export_portable_method_package(
            MagicMock(),
            skill_id="skill-1",
            version_id="ver-1",
            exported_at="2026-05-31T00:00:00+00:00",
        )

        self.assertEqual(first.package_hash, second.package_hash)
        self.assertEqual(first.files, second.files)
        self.assertEqual(first.manifest["exported_at"], "2026-05-31T00:00:00+00:00")


if __name__ == "__main__":
    unittest.main()
