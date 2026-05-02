from __future__ import annotations

import json
import unittest
import zipfile
from io import BytesIO
from unittest.mock import MagicMock, patch

from app.services.portable_method_package_contract import validate_portable_package_files
from app.services.portable_method_package_export_service import (
    PortablePackageExportError,
    export_portable_method_package,
)


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


def _skill_row() -> dict[str, object]:
    return {
        "skill_id": "skill-1",
        "skill_name": "CAP Review",
        "skill_code": "cap_review",
        "skill_kind": "package",
        "skill_category": "record",
        "applicable_review_type": "medication_analysis_case_review",
        "capability_type": "medication_analysis",
        "execution_profile": "medical_strict",
        "domain_engine": "clinical",
    }


def _version_row(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "skill_version_id": "ver-1",
        "skill_id": "skill-1",
        "version_label": "v1",
        "clinical_intent": "Review medication safety",
        "logic_notes": "Use guideline evidence",
        "input_schema_json": _json({"skill_scope": "case"}),
        "output_schema_json": _json({"result_type": "clinical_review_findings"}),
        "skill_config_json": _json({"pipeline": ["extract_patient_facts", "run_reasoning_units"]}),
        "section_schema_json": _json({"schema_id": "inpatient_cn_base_v1"}),
        "facts_contract_json": _json({"contract_id": "generic_clinical_facts_contract_v1"}),
        "report_template_json": _json({"template_id": "medication_analysis_v1"}),
        "authoring_meta_json": _json({"author": "unit-test"}),
        "reasoning_schema_json": _json({"reasoning_units": [{"unit_id": "u1"}]}),
        "compiled_dsl_json": _json({"source": "compiler"}),
        "runtime_bundle_json": None,
        "authoring_bundle_json": None,
        "launch_contract_json": None,
        "runtime_adapter": "clinical_case",
        "runtime_mode": "default",
        "execution_protocol": "code_block_v1",
        "is_published": 1,
        "method_version": "cap-v1",
        "method_compile_hash": "sha256:compile",
        "snapshot_digest": "sha256:snapshot",
        "source_doc_ids_json": _json(["doc-1"]),
    }
    row.update(overrides)
    return row


class TestPortableMethodPackageExportService(unittest.TestCase):
    @patch("app.services.portable_method_package_export_service.fetch_all")
    @patch("app.services.portable_method_package_export_service.fetch_one")
    def test_export_builds_valid_portable_package_files(self, mock_fetch_one, mock_fetch_all) -> None:
        mock_fetch_one.side_effect = [_skill_row(), _version_row()]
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
        mock_fetch_one.side_effect = [_skill_row(), _version_row(source_doc_ids_json=_json([]))]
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
            _skill_row(),
            _version_row(facts_contract_json=None),
        ]

        with self.assertRaisesRegex(PortablePackageExportError, "facts_contract"):
            export_portable_method_package(MagicMock(), skill_id="skill-1", version_id="ver-1")

    @patch("app.services.portable_method_package_export_service.fetch_all")
    @patch("app.services.portable_method_package_export_service.fetch_one")
    def test_export_preserves_existing_runtime_bundle_when_present(self, mock_fetch_one, mock_fetch_all) -> None:
        existing_bundle = {"bundle_type": "clinical_method_bundle", "bundle_version": "custom", "review_type": "followup_plan"}
        mock_fetch_one.side_effect = [
            _skill_row(),
            _version_row(runtime_bundle_json=_json(existing_bundle), source_doc_ids_json=_json([])),
        ]
        mock_fetch_all.return_value = []

        result = export_portable_method_package(MagicMock(), skill_id="skill-1", version_id="ver-1")

        runtime_bundle = json.loads(result.files["compiled/runtime_bundle.json"].decode("utf-8"))
        self.assertEqual(runtime_bundle, existing_bundle)


if __name__ == "__main__":
    unittest.main()
