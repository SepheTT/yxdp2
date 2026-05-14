from __future__ import annotations

import json
import unittest

from app.services.portable_method_package_contract import (
    PPI_TABLE_BATCH_CLINICAL_DICTIONARY_FILES,
    PORTABLE_PACKAGE_REQUIRED_FILES,
    PORTABLE_PACKAGE_REQUIRED_FILES_V2,
    PORTABLE_PACKAGE_SCHEMA_VERSION_V2,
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


def _minimal_v2_files(*, include_script: bool = False, sandbox_policy: bool = False) -> dict[str, bytes]:
    files = _minimal_files()
    files.pop("skill.pkg.json", None)
    files.pop("checksums.json", None)
    files.update({
        "compiled/compiled_dsl.json": b'{"schema_version":"compiled-dsl/v1","rules":[]}',
        "compiled/launch_contract.json": b'{"result_surface":"table_batch_report"}',
        "source/input_contract.json": json.dumps({
            "schema_version": "clinical-input-contract/v1",
            "input_kind": "table_file",
            "accepted_file_types": ["xlsx", "csv"],
            "max_files_per_run": 1,
            "requires_upload": True,
            "grouping": {
                "group_key": "serial_no",
                "source_column": "序号",
                "semantic": "prescription_group",
            },
        }, ensure_ascii=False, sort_keys=True).encode("utf-8"),
        "source/parser_preset.json": json.dumps({
            "schema_version": "table-parser-preset/v1",
            "parser_id": "ppi_table_parser_v1",
            "sheet_strategy": "first_non_empty",
            "sheet_name": None,
            "prescription_group_key": "序号",
            "column_mapping": {},
            "required_columns": ["patient_id", "medications.raw_name"],
        }, ensure_ascii=False, sort_keys=True).encode("utf-8"),
        "source/rule_pack.json": json.dumps({
            "schema_version": "clinical-rule-pack/v1",
            "rule_pack_id": "ppi_table_batch_v1",
            "review_type": "ppi_medication_review",
            "dimensions": ["indication", "drug_selection"],
            "rules": [],
        }, ensure_ascii=False, sort_keys=True).encode("utf-8"),
        "source/authoring_meta.json": json.dumps({
            "schema_version": "clinical-authoring-meta/v1",
            "authoring_source": "method_package",
            "method_owner": "clinical-platform",
            "clinical_owner": None,
            "pilot_status": "pilot",
        }, ensure_ascii=False, sort_keys=True).encode("utf-8"),
        "source/known_limits.md": b"# Known limits\n\nPilot package.\n",
        "prompts/manifest.json": json.dumps({
            "schema_version": "clinical-prompts-manifest/v1",
            "prompts": {
                "explanation": {
                    "path": "prompts/explanation_prompt.md",
                    "purpose": "rule_explanation",
                    "required_feature_flag": "FEATURE_TABLE_BATCH_LLM_EXPLANATION",
                },
            },
        }, ensure_ascii=False, sort_keys=True).encode("utf-8"),
        "prompts/explanation_prompt.md": b"Explain rule hits without making new clinical findings.\n",
        "examples/sample_case_001.input.json": json.dumps({
            "schema_version": "clinical-example-input/v1",
            "example_id": "sample_case_001",
            "input_kind": "table_file",
            "source_file_ref": "sample.xlsx",
            "deidentified": True,
            "expected_group_count": 1,
        }, ensure_ascii=False, sort_keys=True).encode("utf-8"),
        "expected_outputs/sample_case_001.expected.json": json.dumps({
            "schema_version": "clinical-expected-output/v1",
            "example_id": "sample_case_001",
            "assertions": [
                {
                    "assertion_id": "report_section_present_overview",
                    "kind": "report_section_present",
                    "args": {"section": "overview"},
                    "expected": True,
                },
            ],
        }, ensure_ascii=False, sort_keys=True).encode("utf-8"),
        "signoff/clinical_signoff.json": json.dumps({
            "schema_version": "clinical-signoff/v1",
            "product_validation_status": "pending",
            "clinical_decision_status": "pending",
            "signed_by": None,
            "signed_at": None,
            "notes": "",
        }, ensure_ascii=False, sort_keys=True).encode("utf-8"),
    })
    if include_script:
        files["scripts/run.py"] = b"print('draft only')\n"
    manifest = _minimal_manifest(files)
    manifest["schema_version"] = PORTABLE_PACKAGE_SCHEMA_VERSION_V2
    manifest["source_version"] = {
        "skill_version_id": "ver-2",
        "method_version": "ppi-v2",
        "method_compile_hash": "sha256:v2compile",
    }
    manifest["method"] = {
        "method_type": "medication_analysis_case_review",
        "review_type": "ppi_medication_review",
        "runtime_adapter": "clinical_table_batch",
    }
    if sandbox_policy:
        manifest["agent_policy"] = {"sandbox": {"mode": "sandbox"}}
    files["skill.pkg.json"] = json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode("utf-8")
    files["checksums.json"] = json.dumps(build_checksums_manifest(files), ensure_ascii=False, sort_keys=True).encode("utf-8")
    manifest["package_hash"] = compute_package_hash(files)
    files["skill.pkg.json"] = json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode("utf-8")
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


def _refresh_manifest_and_checksums(files: dict[str, bytes]) -> None:
    manifest = json.loads(files["skill.pkg.json"].decode("utf-8"))
    manifest["package_hash"] = "sha256:pending"
    files["skill.pkg.json"] = json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode("utf-8")
    files["checksums.json"] = json.dumps(build_checksums_manifest(files), ensure_ascii=False, sort_keys=True).encode("utf-8")
    manifest["package_hash"] = compute_package_hash(files)
    files["skill.pkg.json"] = json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode("utf-8")


class TestPortableMethodPackageContract(unittest.TestCase):
    def test_contract_payload_exposes_required_files(self) -> None:
        payload = portable_contract_payload()

        self.assertEqual(payload["schema_version"], "portable-skill-package/v1")
        self.assertIn("portable-skill-package/v2", payload["supported_schema_versions"])
        self.assertIn("compiled/runtime_bundle.json", payload["required_files"])
        self.assertEqual(set(payload["required_files"]), PORTABLE_PACKAGE_REQUIRED_FILES)
        self.assertEqual(
            set(payload["required_files_by_schema_version"][PORTABLE_PACKAGE_SCHEMA_VERSION_V2]),
            PORTABLE_PACKAGE_REQUIRED_FILES_V2,
        )
        conditional = payload["conditional_required_files_by_schema_version"][PORTABLE_PACKAGE_SCHEMA_VERSION_V2]
        self.assertEqual(
            set(conditional["clinical_table_batch_review/ppi_medication_review"]),
            PPI_TABLE_BATCH_CLINICAL_DICTIONARY_FILES,
        )
        self.assertIn(
            "ddi_pair_in_catalog",
            payload["rule_pack_allowed_ops_by_schema_version"][PORTABLE_PACKAGE_SCHEMA_VERSION_V2],
        )

    def test_valid_manifest_and_checksums_pass(self) -> None:
        files = _minimal_files()
        manifest = json.loads(files["skill.pkg.json"].decode("utf-8"))
        checksums = json.loads(files["checksums.json"].decode("utf-8"))

        self.assertEqual(validate_portable_manifest(manifest, file_paths=set(files)), [])
        self.assertEqual(validate_checksums_manifest(checksums, files), [])
        self.assertEqual(validate_portable_package_files(files), [])

    def test_valid_v2_manifest_and_payload_files_pass(self) -> None:
        files = _minimal_v2_files()
        manifest = json.loads(files["skill.pkg.json"].decode("utf-8"))

        self.assertEqual(manifest["schema_version"], PORTABLE_PACKAGE_SCHEMA_VERSION_V2)
        self.assertEqual(validate_portable_package_files(files), [])

    def test_valid_v2_case_pdf_chart_qc_package_payload_passes(self) -> None:
        files = _minimal_v2_files()
        input_contract = json.loads(files["source/input_contract.json"].decode("utf-8"))
        input_contract["input_kind"] = "case_pdf"
        input_contract["accepted_file_types"] = ["pdf"]
        input_contract.pop("grouping", None)
        input_contract["case_document"] = {"semantic": "inpatient_medical_record_pdf"}
        files["source/input_contract.json"] = json.dumps(input_contract, ensure_ascii=False, sort_keys=True).encode("utf-8")
        files["source/parser_preset.json"] = json.dumps({
            "schema_version": "chart-section-parser-preset/v1",
            "parser_id": "chart_qc_section_parser_v1",
            "section_schema_preset_id": "shandong_inpatient_cn_v1",
            "source_schema_id": "shandong_inpatient_cn_v1",
            "document_role_strategy": "section_heading_and_synonym_match",
        }, ensure_ascii=False, sort_keys=True).encode("utf-8")
        rule_pack = json.loads(files["source/rule_pack.json"].decode("utf-8"))
        rule_pack["rule_pack_schema"] = {
            "allowed_ops": ["document_present", "timeline_delta", "signature_presence"],
            "arbitrary_code_allowed": False,
            "evaluation_model": "catalog_checkers_v1",
        }
        rule_pack["rules"] = [{
            "rule_id": "chart_qc_case_pdf_rule",
            "runtime_enabled": True,
            "emits_finding": True,
            "evaluation": {
                "logic": "all",
                "conditions": [
                    {"op": "document_present", "args": {"section_role": "admission_record"}},
                ],
            },
        }]
        files["source/rule_pack.json"] = json.dumps(rule_pack, ensure_ascii=False, sort_keys=True).encode("utf-8")
        manifest = json.loads(files["skill.pkg.json"].decode("utf-8"))
        manifest["method"] = {
            "product_id": "chart_qc_case_review",
            "method_type": "chart_qc_case_review",
            "runtime_adapter": "clinical_case",
        }
        manifest["source_version"]["method_version"] = "chart-qc-case-pdf-v1"
        manifest["package_hash"] = "sha256:pending"
        files["skill.pkg.json"] = json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode("utf-8")
        files["checksums.json"] = json.dumps(build_checksums_manifest(files), ensure_ascii=False, sort_keys=True).encode("utf-8")
        manifest["package_hash"] = compute_package_hash(files)
        files["skill.pkg.json"] = json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode("utf-8")

        self.assertEqual(validate_portable_package_files(files), [])

    def test_v1_manifest_does_not_require_v2_files(self) -> None:
        files = _minimal_files()

        self.assertEqual(validate_portable_package_files(files), [])
        self.assertNotIn("source/input_contract.json", files)

    def test_v2_manifest_requires_new_contract_files_and_prefixes(self) -> None:
        files = _minimal_v2_files()
        del files["source/input_contract.json"]
        for path in list(files):
            if path.startswith("examples/") or path.startswith("expected_outputs/"):
                del files[path]
        files["examples/note.txt"] = b"placeholder files do not satisfy V2 fixtures\n"
        files["expected_outputs/note.txt"] = b"placeholder files do not satisfy V2 fixtures\n"
        manifest = json.loads(files["skill.pkg.json"].decode("utf-8"))
        manifest["package_hash"] = "sha256:pending"
        files["skill.pkg.json"] = json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode("utf-8")
        files["checksums.json"] = json.dumps(build_checksums_manifest(files), ensure_ascii=False, sort_keys=True).encode("utf-8")
        manifest["package_hash"] = compute_package_hash(files)
        files["skill.pkg.json"] = json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode("utf-8")

        codes = {issue.code for issue in validate_portable_package_files(files)}

        self.assertIn("package_required_file_missing", codes)
        self.assertIn("package_required_file_prefix_missing", codes)

    def test_v2_ppi_table_batch_requires_dictionary_files(self) -> None:
        files = _minimal_v2_files()
        manifest = json.loads(files["skill.pkg.json"].decode("utf-8"))
        manifest["method"] = {
            "product_id": "clinical_table_batch_review",
            "method_type": "ppi_medication_review",
            "runtime_adapter": "clinical_table_batch",
        }
        manifest["package_hash"] = "sha256:pending"
        files["skill.pkg.json"] = json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode("utf-8")
        files["checksums.json"] = json.dumps(build_checksums_manifest(files), ensure_ascii=False, sort_keys=True).encode("utf-8")
        manifest["package_hash"] = compute_package_hash(files)
        files["skill.pkg.json"] = json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode("utf-8")

        issues = validate_portable_package_files(files)
        missing_paths = {issue.path for issue in issues if issue.code == "package_required_file_missing"}

        self.assertTrue(PPI_TABLE_BATCH_CLINICAL_DICTIONARY_FILES.issubset(missing_paths))

    def test_v2_rule_pack_rejects_unsupported_operator_and_code_execution(self) -> None:
        files = _minimal_v2_files()
        rule_pack = json.loads(files["source/rule_pack.json"].decode("utf-8"))
        rule_pack["rule_pack_schema"] = {
            "allowed_ops": ["has_drug_class", "run_python"],
            "arbitrary_code_allowed": True,
            "evaluation_model": "bounded_ops_v1",
        }
        rule_pack["rules"] = [
            {
                "rule_id": "unsafe_rule",
                "runtime_enabled": True,
                "emits_finding": True,
                "evaluation": {
                    "logic": "all",
                    "conditions": [
                        {"op": "run_python", "args": {"code": "print('no')"}},
                    ],
                },
            }
        ]
        files["source/rule_pack.json"] = json.dumps(rule_pack, ensure_ascii=False, sort_keys=True).encode("utf-8")
        _refresh_manifest_and_checksums(files)

        codes = {issue.code for issue in validate_portable_package_files(files)}

        self.assertIn("rule_pack_arbitrary_code_allowed", codes)
        self.assertIn("rule_pack_operator_unsupported", codes)

    def test_v2_runtime_enabled_rule_requires_bounded_evaluation(self) -> None:
        files = _minimal_v2_files()
        rule_pack = json.loads(files["source/rule_pack.json"].decode("utf-8"))
        rule_pack["rules"] = [
            {
                "rule_id": "runtime_rule_without_evaluation",
                "runtime_enabled": True,
                "emits_finding": True,
            }
        ]
        files["source/rule_pack.json"] = json.dumps(rule_pack, ensure_ascii=False, sort_keys=True).encode("utf-8")
        _refresh_manifest_and_checksums(files)

        codes = {issue.code for issue in validate_portable_package_files(files)}

        self.assertIn("rule_pack_evaluation_missing", codes)

    def test_v2_rejects_invalid_signoff_status_and_assertion_kind(self) -> None:
        files = _minimal_v2_files()
        signoff = json.loads(files["signoff/clinical_signoff.json"].decode("utf-8"))
        signoff["clinical_decision_status"] = "rubber_stamp"
        files["signoff/clinical_signoff.json"] = json.dumps(signoff, ensure_ascii=False, sort_keys=True).encode("utf-8")
        expected = json.loads(files["expected_outputs/sample_case_001.expected.json"].decode("utf-8"))
        expected["assertions"][0]["kind"] = "mystery_assertion"
        files["expected_outputs/sample_case_001.expected.json"] = json.dumps(expected, ensure_ascii=False, sort_keys=True).encode("utf-8")
        manifest = json.loads(files["skill.pkg.json"].decode("utf-8"))
        files["checksums.json"] = json.dumps(build_checksums_manifest(files), ensure_ascii=False, sort_keys=True).encode("utf-8")
        manifest["package_hash"] = compute_package_hash(files)
        files["skill.pkg.json"] = json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode("utf-8")

        codes = {issue.code for issue in validate_portable_package_files(files)}

        self.assertIn("clinical_signoff_status_invalid", codes)
        self.assertIn("expected_output_assertion_kind_unsupported", codes)

    def test_v2_requires_method_version_compile_hash_and_prompt_feature_flag(self) -> None:
        files = _minimal_v2_files()
        manifest = json.loads(files["skill.pkg.json"].decode("utf-8"))
        manifest["source_version"].pop("method_version", None)
        manifest["source_version"]["method_compile_hash"] = "compile-without-prefix"
        prompts = json.loads(files["prompts/manifest.json"].decode("utf-8"))
        prompts["prompts"]["explanation"].pop("required_feature_flag", None)
        files["prompts/manifest.json"] = json.dumps(prompts, ensure_ascii=False, sort_keys=True).encode("utf-8")
        manifest["package_hash"] = "sha256:pending"
        files["skill.pkg.json"] = json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode("utf-8")
        files["checksums.json"] = json.dumps(build_checksums_manifest(files), ensure_ascii=False, sort_keys=True).encode("utf-8")
        manifest["package_hash"] = compute_package_hash(files)
        files["skill.pkg.json"] = json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode("utf-8")

        codes = {issue.code for issue in validate_portable_package_files(files)}

        self.assertIn("manifest_method_version_missing", codes)
        self.assertIn("manifest_method_compile_hash_missing", codes)
        self.assertIn("prompts_manifest_feature_flag_missing", codes)

    def test_v2_scripts_require_sandbox_policy(self) -> None:
        files = _minimal_v2_files(include_script=True)

        codes = {issue.code for issue in validate_portable_package_files(files)}

        self.assertIn("package_scripts_require_sandbox_policy", codes)

        sandboxed = _minimal_v2_files(include_script=True, sandbox_policy=True)
        self.assertEqual(validate_portable_package_files(sandboxed), [])

        disabled = _minimal_v2_files(include_script=True, sandbox_policy=True)
        manifest = json.loads(disabled["skill.pkg.json"].decode("utf-8"))
        manifest["agent_policy"]["sandbox"]["mode"] = "disabled"
        manifest["package_hash"] = "sha256:pending"
        disabled["skill.pkg.json"] = json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode("utf-8")
        disabled["checksums.json"] = json.dumps(build_checksums_manifest(disabled), ensure_ascii=False, sort_keys=True).encode("utf-8")
        manifest["package_hash"] = compute_package_hash(disabled)
        disabled["skill.pkg.json"] = json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode("utf-8")
        disabled_codes = {issue.code for issue in validate_portable_package_files(disabled)}
        self.assertIn("package_scripts_require_sandbox_policy", disabled_codes)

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
