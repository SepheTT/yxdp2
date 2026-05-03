from __future__ import annotations

import json
import unittest

from app.services.portable_method_package_contract import (
    PORTABLE_PACKAGE_REQUIRED_FILES,
    build_checksums_manifest,
    compute_package_hash,
    normalize_package_path,
    portable_contract_payload,
    sha256_uri,
    validate_checksums_manifest,
    validate_portable_package_files,
    validate_portable_manifest,
)


def _minimal_files() -> dict[str, bytes]:
    files: dict[str, bytes] = {
        "SKILL.md": b"# Demo method\n",
        "compiled/runtime_bundle.json": b'{"bundle_type":"clinical_method_bundle"}',
        "compiled/authoring_bundle.json": b'{"source":"authoring"}',
        "source/facts_contract.json": b'{"schema_version":"facts-contract/v1"}',
        "source/report_template.json": b'{"template_id":"demo"}',
        "source/reasoning_schema.json": b'{"reasoning_units":[]}',
        "source/skill_config.json": b'{"finding_type":"demo_issue"}',
        "dependencies/capabilities.json": b'{"schema_version":"capability-dependencies/v1","capabilities":[]}',
        "dependencies/kb_dependencies.json": b'{"schema_version":"kb-dependencies/v1","dependencies":[]}',
        "dependencies/runtime_dependencies.json": b'{"schema_version":"runtime-dependencies/v1","dependencies":[]}',
        "dependencies/package_dependency_report.json": b'{"schema_version":"package-dependency-report/v1","blocking":[]}',
    }
    manifest = _minimal_manifest(files)
    files["skill.pkg.json"] = json.dumps(manifest, sort_keys=True).encode("utf-8")
    files["checksums.json"] = json.dumps(build_checksums_manifest(files), sort_keys=True).encode("utf-8")
    manifest["package_hash"] = compute_package_hash(files)
    files["skill.pkg.json"] = json.dumps(manifest, sort_keys=True).encode("utf-8")
    return files


def _minimal_manifest(files: dict[str, bytes]) -> dict[str, object]:
    file_entries = [
        {"path": path, "sha256": sha256_uri(payload)}
        for path, payload in sorted(files.items())
        if path != "checksums.json"
    ]
    return {
        "schema_version": "portable-skill-package/v1",
        "export_kind": "portable_method_package",
        "pack_format": "clinical_method_bundle",
        "export_mode": "portable",
        "exported_at": "2026-05-02T00:00:00Z",
        "source_environment": {"app": "yxdp2", "runtime_contract_version": "v1"},
        "source_skill": {"skill_id": "skill-1", "skill_name": "Demo"},
        "source_version": {"skill_version_id": "ver-1", "method_compile_hash": "sha256:abc"},
        "method": {"method_type": "medication_analysis_case_review", "runtime_adapter": "clinical_case"},
        "dependencies": {
            "capabilities_file": "dependencies/capabilities.json",
            "kb_dependencies_file": "dependencies/kb_dependencies.json",
            "runtime_dependencies_file": "dependencies/runtime_dependencies.json",
            "package_dependency_report_file": "dependencies/package_dependency_report.json",
        },
        "files": file_entries,
        "package_hash": "sha256:placeholder",
    }


class TestPortableMethodPackageContract(unittest.TestCase):
    def test_contract_payload_exposes_required_files(self) -> None:
        payload = portable_contract_payload()

        self.assertEqual(payload["schema_version"], "portable-skill-package/v1")
        self.assertIn("compiled/runtime_bundle.json", payload["required_files"])
        self.assertEqual(set(payload["required_files"]), PORTABLE_PACKAGE_REQUIRED_FILES)

    def test_valid_manifest_and_checksums_pass(self) -> None:
        files = _minimal_files()
        manifest = json.loads(files["skill.pkg.json"].decode("utf-8"))
        checksums = json.loads(files["checksums.json"].decode("utf-8"))

        self.assertEqual(validate_portable_manifest(manifest, file_paths=set(files)), [])
        self.assertEqual(validate_checksums_manifest(checksums, files), [])
        self.assertEqual(validate_portable_package_files(files), [])

    def test_manifest_reports_missing_required_file_and_invalid_dependency_path(self) -> None:
        files = _minimal_files()
        manifest = json.loads(files["skill.pkg.json"].decode("utf-8"))
        manifest["dependencies"]["kb_dependencies_file"] = "../kb.json"
        del files["compiled/runtime_bundle.json"]

        issues = validate_portable_manifest(manifest, file_paths=set(files))
        codes = {issue.code for issue in issues}

        self.assertIn("manifest_dependency_kb_dependencies_file_invalid", codes)
        self.assertIn("package_required_file_missing", codes)
        self.assertIn("manifest_file_missing_from_package", codes)

    def test_checksums_detect_mismatch_and_missing_entries(self) -> None:
        files = _minimal_files()
        checksums = json.loads(files["checksums.json"].decode("utf-8"))
        checksums["files"][0]["sha256"] = "sha256:" + "0" * 64
        checksums["files"] = checksums["files"][:-1]

        issues = validate_checksums_manifest(checksums, files)
        codes = {issue.code for issue in issues}

        self.assertIn("checksum_mismatch", codes)
        self.assertIn("checksum_missing_for_file", codes)

    def test_package_hash_ignores_manifest_package_hash_value(self) -> None:
        files = _minimal_files()
        manifest = json.loads(files["skill.pkg.json"].decode("utf-8"))
        manifest["package_hash"] = "sha256:" + "1" * 64
        files["skill.pkg.json"] = json.dumps(manifest, sort_keys=True).encode("utf-8")
        first = compute_package_hash(files)

        manifest["package_hash"] = "sha256:" + "2" * 64
        files["skill.pkg.json"] = json.dumps(manifest, sort_keys=True).encode("utf-8")
        second = compute_package_hash(files)

        self.assertEqual(first, second)
        self.assertTrue(first.startswith("sha256:"))

    def test_package_validator_detects_hash_mismatch(self) -> None:
        files = _minimal_files()
        manifest = json.loads(files["skill.pkg.json"].decode("utf-8"))
        manifest["package_hash"] = "sha256:" + "0" * 64
        files["skill.pkg.json"] = json.dumps(manifest, sort_keys=True).encode("utf-8")

        codes = {issue.code for issue in validate_portable_package_files(files)}

        self.assertIn("package_hash_mismatch", codes)

    def test_normalize_package_path_rejects_traversal(self) -> None:
        self.assertEqual(normalize_package_path("source/runtime_bundle.json"), "source/runtime_bundle.json")
        with self.assertRaises(ValueError):
            normalize_package_path("../runtime_bundle.json")


if __name__ == "__main__":
    unittest.main()
