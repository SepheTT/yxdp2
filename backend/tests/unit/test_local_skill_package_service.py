from __future__ import annotations

import json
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


def _portable_bundle_files(*, schema_version: str = "portable-skill-package/v1") -> dict[str, bytes]:
    from app.services.portable_method_package_contract import build_checksums_manifest, compute_package_hash, sha256_uri

    files: dict[str, bytes] = {
        "SKILL.md": _GENERAL_SKILL_MD.encode("utf-8"),
        "compiled/runtime_bundle.json": b'{"bundle_type":"clinical_method_bundle","review_type":"medication_analysis_case_review"}',
        "compiled/authoring_bundle.json": b'{"authoring":"bundle"}',
        "compiled/compiled_dsl.json": b'{"source":"compiler"}',
        "compiled/launch_contract.json": b'{"mode":"case"}',
        "source/facts_contract.json": b'{"contract_id":"generic_clinical_facts_contract_v1"}',
        "source/report_template.json": b'{"template_id":"medication_analysis_v1"}',
        "source/reasoning_schema.json": b'{"reasoning_units":[{"unit_id":"u1"}]}',
        "source/skill_config.json": b'{"pipeline":["extract_patient_facts"]}',
        "source/section_schema.json": b'{"schema_id":"inpatient_cn_base_v1"}',
        "source/authoring_meta.json": b'{"source":"portable"}',
        "dependencies/capabilities.json": b'{"schema_version":"capability-dependencies/v1","capabilities":[]}',
        "dependencies/kb_dependencies.json": b'{"schema_version":"kb-dependencies/v1","dependencies":[{"doc_id":"doc-1"}]}',
        "dependencies/runtime_dependencies.json": b'{"schema_version":"runtime-dependencies/v1","runtime_adapter":"clinical_case"}',
        "dependencies/package_dependency_report.json": b'{"schema_version":"package-dependency-report/v1","status":"compatible"}',
    }
    if schema_version == "portable-skill-package/v2":
        files.update({
            "source/input_contract.json": json.dumps({
                "schema_version": "clinical-input-contract/v1",
                "input_kind": "table_file",
                "accepted_file_types": ["xlsx"],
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
                "prescription_group_key": "序号",
                "column_mapping": {},
                "required_columns": ["patient_id", "medications.raw_name"],
            }, ensure_ascii=False, sort_keys=True).encode("utf-8"),
            "source/rule_pack.json": b'{"schema_version":"clinical-rule-pack/v1","rule_pack_id":"ppi_table_batch_v1","review_type":"ppi_medication_review","dimensions":["indication"],"rules":[]}',
            "source/authoring_meta.json": json.dumps({
                "schema_version": "clinical-authoring-meta/v1",
                "authoring_source": "method_package",
                "method_owner": "clinical-platform",
                "pilot_status": "pilot",
            }, ensure_ascii=False, sort_keys=True).encode("utf-8"),
            "source/known_limits.md": b"# Known limits\n\nPilot only.\n",
            "examples/sample_case_001.input.json": b'{"schema_version":"clinical-example-input/v1","example_id":"sample_case_001","input_kind":"table_file","deidentified":true}',
            "expected_outputs/sample_case_001.expected.json": b'{"schema_version":"clinical-expected-output/v1","example_id":"sample_case_001","assertions":[{"assertion_id":"report_section_present_overview","kind":"report_section_present","args":{"section":"overview"},"expected":true}]}',
            "signoff/clinical_signoff.json": b'{"schema_version":"clinical-signoff/v1","product_validation_status":"pending","clinical_decision_status":"pending"}',
        })
    manifest = {
        "schema_version": schema_version,
        "export_kind": "portable_method_package",
        "pack_format": "clinical_method_bundle",
        "export_mode": "portable",
        "exported_at": "2026-05-02T00:00:00Z",
        "source_environment": {"app": "yxdp2", "runtime_contract_version": "v1"},
        "source_skill": {"skill_id": "source-skill", "skill_name": "Source"},
        "source_version": {
            "skill_version_id": "source-version",
            "method_version": "portable-v2" if schema_version == "portable-skill-package/v2" else "portable-v1",
            "method_compile_hash": "sha256:compile",
        },
        "method": {"method_type": "medication_analysis_case_review", "runtime_adapter": "clinical_case"},
        "dependencies": {
            "capabilities_file": "dependencies/capabilities.json",
            "kb_dependencies_file": "dependencies/kb_dependencies.json",
            "runtime_dependencies_file": "dependencies/runtime_dependencies.json",
            "package_dependency_report_file": "dependencies/package_dependency_report.json",
        },
        "files": [
            {"path": path, "sha256": sha256_uri(payload)}
            for path, payload in sorted(files.items())
            if path not in {"skill.pkg.json", "checksums.json"}
        ],
        "package_hash": "sha256:pending",
    }
    files["skill.pkg.json"] = json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode("utf-8")
    files["checksums.json"] = json.dumps(build_checksums_manifest(files), ensure_ascii=False, sort_keys=True).encode("utf-8")
    manifest["package_hash"] = compute_package_hash(files)
    files["skill.pkg.json"] = json.dumps(manifest, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return files


class TestLocalSkillPackageService(unittest.TestCase):
    def test_local_workflow_v2_definition_is_detected_before_generic_workflow_bundle(self) -> None:
        from app.services.local_skill_package_service import _detect_local_pack_format

        result = _detect_local_pack_format(
            manifest={},
            file_map={
                "SKILL.md": _GENERAL_SKILL_MD.encode("utf-8"),
                "workflow/definition.json": json.dumps({
                    "format": "general_workflow_v2",
                    "nodes": [],
                    "edges": [],
                }).encode("utf-8"),
            },
            parse_result=SimpleNamespace(is_pharma_skill=False),
            bundle_info={"is_bundle": True},
        )

        self.assertEqual(result, "general_workflow_v2")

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
                "bundle_root_path": None,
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
        mock_get_package.assert_called_once_with(
            unittest.mock.ANY,
            "pkg-1",
            owner_user_id="user-1",
            is_admin=True,
            expose_bundle_root_path=False,
        )
        self.assertIsNone(result["package"].get("bundle_root_path"))

    @patch("app.services.local_skill_package_service.get_skill_package")
    @patch("app.services.local_skill_package_service.update_skill_package_materialization")
    @patch("app.services.local_skill_package_service.create_skill_package", return_value="pkg-portable")
    def test_import_local_portable_package_records_contract_validation(
        self,
        mock_create_package,
        mock_update_package,
        mock_get_package,
    ) -> None:
        from app.services.local_skill_package_service import LocalPackageUpload, import_local_skill_package

        files = _portable_bundle_files()
        with tempfile.TemporaryDirectory() as tmp:
            uploads_dir = Path(tmp) / "uploads"
            mock_get_package.return_value = {
                "package_id": "pkg-portable",
                "bundle_root_path": str(uploads_dir / "skill_packages" / "pkg-portable" / "bundle"),
                "pack_format": "clinical_method_bundle",
                "compatibility_status": "compatible",
            }
            with patch(
                "app.services.local_skill_package_service.get_settings",
                return_value=SimpleNamespace(uploads_dir=uploads_dir),
            ):
                result = import_local_skill_package(
                    MagicMock(),
                    owner_user_id="user-1",
                    files=[
                        LocalPackageUpload(filename=Path(path).name, relative_path=path, content=payload)
                        for path, payload in files.items()
                    ],
                )

        self.assertEqual(result["package_id"], "pkg-portable")
        self.assertEqual(result["pack_format"], "clinical_method_bundle")
        self.assertEqual(mock_create_package.call_args.kwargs["compatibility_status"], "compatible")
        self.assertEqual(
            mock_create_package.call_args.kwargs["manifest"]["portable_schema_version"],
            "portable-skill-package/v1",
        )
        self.assertEqual(
            mock_create_package.call_args.kwargs["compatibility_report"]["portable_package"]["status"],
            "compatible",
        )
        mock_update_package.assert_called_once()

    @patch("app.services.local_skill_package_service.get_skill_package")
    @patch("app.services.local_skill_package_service.update_skill_package_materialization")
    @patch("app.services.local_skill_package_service.create_skill_package", return_value="pkg-portable-v2")
    def test_import_local_portable_v2_package_records_contract_validation(
        self,
        mock_create_package,
        mock_update_package,
        mock_get_package,
    ) -> None:
        from app.services.local_skill_package_service import LocalPackageUpload, import_local_skill_package

        files = _portable_bundle_files(schema_version="portable-skill-package/v2")
        with tempfile.TemporaryDirectory() as tmp:
            uploads_dir = Path(tmp) / "uploads"
            mock_get_package.return_value = {
                "package_id": "pkg-portable-v2",
                "bundle_root_path": str(uploads_dir / "skill_packages" / "pkg-portable-v2" / "bundle"),
                "pack_format": "clinical_method_bundle",
                "compatibility_status": "compatible",
            }
            with patch(
                "app.services.local_skill_package_service.get_settings",
                return_value=SimpleNamespace(uploads_dir=uploads_dir),
            ):
                result = import_local_skill_package(
                    MagicMock(),
                    owner_user_id="user-1",
                    files=[
                        LocalPackageUpload(filename=Path(path).name, relative_path=path, content=payload)
                        for path, payload in files.items()
                    ],
                )

        self.assertEqual(result["package_id"], "pkg-portable-v2")
        self.assertEqual(result["pack_format"], "clinical_method_bundle")
        self.assertEqual(mock_create_package.call_args.kwargs["compatibility_status"], "compatible")
        self.assertEqual(
            mock_create_package.call_args.kwargs["manifest"]["portable_schema_version"],
            "portable-skill-package/v2",
        )
        self.assertEqual(
            mock_create_package.call_args.kwargs["compatibility_report"]["portable_package"]["status"],
            "compatible",
        )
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

    @patch("app.services.local_skill_package_service.create_skill_from_markdown")
    @patch("app.services.local_skill_package_service.get_skill_package")
    def test_authoring_creation_overrides_reject_publish_or_unknown_keys(
        self,
        mock_get_package,
        mock_create_from_markdown,
    ) -> None:
        from app.services.local_skill_package_service import materialize_local_skill_package

        with tempfile.TemporaryDirectory() as tmp:
            bundle_root = Path(tmp) / "bundle"
            bundle_root.mkdir(parents=True, exist_ok=True)
            (bundle_root / "SKILL.md").write_text(_GENERAL_SKILL_MD, encoding="utf-8")
            mock_get_package.return_value = {
                "package_id": "pkg-1",
                "bundle_root_path": str(bundle_root),
                "pack_format": "prompt_md",
                "compatibility_status": "compatible",
                "compatibility_report": {"suggested_runtime_mode": "default"},
                "manifest": {"entry": "SKILL.md"},
                "materialized_skill_id": None,
                "materialized_version_id": None,
                "source_ref": "SKILL.md",
            }
            with self.assertRaisesRegex(ValueError, "unsupported local package creation overrides"):
                materialize_local_skill_package(
                    MagicMock(),
                    package_id="pkg-1",
                    owner_user_id="user-1",
                    creation_overrides={"is_published": True},
                )
        mock_create_from_markdown.assert_not_called()

    @patch("app.services.local_skill_package_service.update_skill_package_materialization")
    @patch("app.services.local_skill_package_service.execute")
    @patch("app.services.local_skill_package_service.create_skill_from_markdown")
    @patch("app.services.local_skill_package_service.get_skill_package")
    def test_materialize_reads_tool_runtime_tools_from_real_skill_pkg_json(
        self,
        mock_get_package,
        mock_create_from_markdown,
        _mock_execute,
        _mock_update_package,
    ) -> None:
        from app.services.local_skill_package_service import materialize_local_skill_package

        with tempfile.TemporaryDirectory() as tmp:
            bundle_root = Path(tmp) / "bundle"
            bundle_root.mkdir(parents=True, exist_ok=True)
            (bundle_root / "SKILL.md").write_text(_GENERAL_SKILL_MD, encoding="utf-8")
            (bundle_root / "skill.pkg.json").write_text(
                json.dumps({"tool_runtime_tools": ["search_skill_kb"]}, ensure_ascii=False),
                encoding="utf-8",
            )

            mock_get_package.side_effect = [
                {
                    "package_id": "pkg-1",
                    "bundle_root_path": str(bundle_root),
                    "pack_format": "prompt_md",
                    "compatibility_status": "compatible",
                    "compatibility_report": {
                        "suggested_runtime_mode": "deep_agent",
                        "suggested_execution_protocol": "tool_runtime_v1",
                    },
                    # Deliberately omit tool_runtime_tools from summary manifest:
                    # materialize must read real skill.pkg.json.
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

            materialize_local_skill_package(
                MagicMock(),
                package_id="pkg-1",
                owner_user_id="user-1",
                is_admin=False,
            )

        overrides = mock_create_from_markdown.call_args.kwargs["overrides"]
        self.assertEqual(
            overrides["tool_runtime_tools"],
            {"schema_version": "tool_runtime_tools_v1", "enabled_tools": ["search_skill_kb"]},
        )

    @patch("app.services.local_skill_package_service.update_skill_package_materialization")
    @patch("app.services.local_skill_package_service.execute")
    @patch("app.services.local_skill_package_service.create_skill_from_markdown")
    @patch("app.services.local_skill_package_service.get_skill_package")
    def test_materialize_reads_launch_contract_from_real_skill_pkg_json(
        self,
        mock_get_package,
        mock_create_from_markdown,
        _mock_execute,
        _mock_update_package,
    ) -> None:
        from app.services.local_skill_package_service import materialize_local_skill_package

        launch_contract = {
            "mode": "job",
            "result_surface": "artifact_preview",
            "runner_scope": "general",
            "requires_upload": True,
            "accepts_file_types": ["xlsx"],
            "max_files_per_run": 1,
            "max_file_size_mb": 50,
        }
        with tempfile.TemporaryDirectory() as tmp:
            bundle_root = Path(tmp) / "bundle"
            bundle_root.mkdir(parents=True, exist_ok=True)
            (bundle_root / "SKILL.md").write_text(_GENERAL_SKILL_MD, encoding="utf-8")
            (bundle_root / "skill.pkg.json").write_text(
                json.dumps({"launch_contract": launch_contract}, ensure_ascii=False),
                encoding="utf-8",
            )

            mock_get_package.side_effect = [
                {
                    "package_id": "pkg-1",
                    "bundle_root_path": str(bundle_root),
                    "pack_format": "deep_agent_bundle",
                    "compatibility_status": "compatible",
                    "compatibility_report": {
                        "suggested_runtime_mode": "deep_agent",
                        "suggested_execution_protocol": "tool_runtime_v1",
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

            materialize_local_skill_package(
                MagicMock(),
                package_id="pkg-1",
                owner_user_id="user-1",
                is_admin=False,
            )

        overrides = mock_create_from_markdown.call_args.kwargs["overrides"]
        self.assertEqual(overrides["launch_contract"], launch_contract)

    @patch("app.services.local_skill_package_service.update_skill_package_materialization")
    @patch("app.services.local_skill_package_service.execute")
    @patch("app.services.local_skill_package_service.create_skill_from_markdown")
    @patch("app.services.local_skill_package_service.get_skill_package")
    def test_materialize_reads_output_artifact_contract_from_real_skill_pkg_json(
        self,
        mock_get_package,
        mock_create_from_markdown,
        _mock_execute,
        _mock_update_package,
    ) -> None:
        from app.services.local_skill_package_service import materialize_local_skill_package

        contract = {
            "schema_version": "output_artifact_contract_v1",
            "required_artifacts": [{"path": "/output/result.json"}],
        }
        with tempfile.TemporaryDirectory() as tmp:
            bundle_root = Path(tmp) / "bundle"
            bundle_root.mkdir(parents=True, exist_ok=True)
            (bundle_root / "SKILL.md").write_text(_GENERAL_SKILL_MD, encoding="utf-8")
            (bundle_root / "skill.pkg.json").write_text(
                json.dumps({"output_artifact_contract": contract}, ensure_ascii=False),
                encoding="utf-8",
            )

            mock_get_package.side_effect = [
                {
                    "package_id": "pkg-1",
                    "bundle_root_path": str(bundle_root),
                    "pack_format": "deep_agent_bundle",
                    "compatibility_status": "compatible",
                    "compatibility_report": {},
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

            materialize_local_skill_package(
                MagicMock(),
                package_id="pkg-1",
                owner_user_id="user-1",
                is_admin=False,
            )

        overrides = mock_create_from_markdown.call_args.kwargs["overrides"]
        self.assertEqual(
            overrides["output_artifact_contract"],
            {
                "schema_version": "output_artifact_contract_v1",
                "required_artifacts": [{"path": "result.json"}],
            },
        )

    @patch("app.services.local_skill_package_service.update_skill_package_materialization")
    @patch("app.services.local_skill_package_service.execute")
    @patch("app.services.local_skill_package_service.create_skill_from_markdown")
    @patch("app.services.local_skill_package_service.get_skill_package")
    def test_materialize_prefers_real_manifest_protocol_when_summary_scanner_defaults_to_code_block(
        self,
        mock_get_package,
        mock_create_from_markdown,
        _mock_execute,
        _mock_update_package,
    ) -> None:
        from app.services.local_skill_package_service import materialize_local_skill_package

        with tempfile.TemporaryDirectory() as tmp:
            bundle_root = Path(tmp) / "bundle"
            bundle_root.mkdir(parents=True, exist_ok=True)
            (bundle_root / "SKILL.md").write_text(_GENERAL_SKILL_MD, encoding="utf-8")
            (bundle_root / "skill.pkg.json").write_text(
                json.dumps({
                    "suggested_runtime_mode": "deep_agent",
                    "suggested_execution_protocol": "tool_runtime_v1",
                    "tool_runtime_tools": ["search_skill_kb"],
                }, ensure_ascii=False),
                encoding="utf-8",
            )

            mock_get_package.side_effect = [
                {
                    "package_id": "pkg-1",
                    "bundle_root_path": str(bundle_root),
                    "pack_format": "deep_agent_bundle",
                    "compatibility_status": "compatible_with_warnings",
                    "compatibility_report": {
                        "suggested_runtime_mode": "deep_agent",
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

            materialize_local_skill_package(
                MagicMock(),
                package_id="pkg-1",
                owner_user_id="user-1",
                is_admin=False,
            )

        overrides = mock_create_from_markdown.call_args.kwargs["overrides"]
        self.assertEqual(overrides["runtime_mode"], "deep_agent")
        self.assertEqual(overrides["execution_protocol"], "tool_runtime_v1")
        self.assertEqual(
            overrides["tool_runtime_tools"],
            {"schema_version": "tool_runtime_tools_v1", "enabled_tools": ["search_skill_kb"]},
        )

    @patch("app.services.local_skill_package_service.update_skill_package_materialization")
    @patch("app.services.local_skill_package_service.execute")
    @patch("app.services.local_skill_package_service.create_skill_from_markdown")
    @patch("app.services.local_skill_package_service.get_skill_package")
    def test_materialize_portable_package_writes_structured_method_fields(
        self,
        mock_get_package,
        mock_create_from_markdown,
        mock_execute,
        mock_update_package,
    ) -> None:
        from app.services.local_skill_package_service import materialize_local_skill_package

        # Storage unit: model an already eligible declaration. The catalog
        # regression separately proves the real retired clinical_case refusal.
        with patch('app.services.runtime_capability_catalog_service.assert_new_catalog_declarations'), tempfile.TemporaryDirectory() as tmp:
            bundle_root = Path(tmp) / "bundle"
            bundle_root.mkdir(parents=True, exist_ok=True)
            files = _portable_bundle_files()
            for path, payload in files.items():
                target = bundle_root / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(payload)
            manifest = json.loads(files["skill.pkg.json"].decode("utf-8"))

            mock_get_package.side_effect = [
                {
                    "package_id": "pkg-portable",
                    "bundle_root_path": str(bundle_root),
                    "pack_format": "clinical_method_bundle",
                    "compatibility_status": "compatible",
                    "compatibility_report": {
                        "suggested_runtime_mode": "default",
                        "suggested_execution_protocol": "code_block_v1",
                    },
                    "manifest": manifest,
                    "materialized_skill_id": None,
                    "materialized_version_id": None,
                    "source_ref": "portable.skill.zip",
                },
                {
                    "package_id": "pkg-portable",
                    "materialized_skill_id": "skill-1",
                    "materialized_version_id": "ver-1",
                },
            ]
            mock_create_from_markdown.return_value = {
                "skill_id": "skill-1",
                "version_id": "ver-1",
                "skill_name": "Portable Skill",
            }

            result = materialize_local_skill_package(
                MagicMock(),
                package_id="pkg-portable",
                owner_user_id="user-1",
                is_admin=False,
            )

        self.assertEqual(result["skill_id"], "skill-1")
        portable_update_sql = str(mock_execute.call_args_list[-1].args[1])
        portable_update_params = mock_execute.call_args_list[-1].args[2]
        self.assertIn("runtime_bundle_json", portable_update_sql)
        self.assertIn("dryrun_approved_at = NULL", portable_update_sql)
        self.assertIn("last_dryrun_run_id = NULL", portable_update_sql)
        self.assertEqual(json.loads(portable_update_params[1])["bundle_type"], "clinical_method_bundle")
        self.assertEqual(json.loads(portable_update_params[12]), ["doc-1"])
        self.assertEqual(portable_update_params[13], "portable-v1")
        self.assertEqual(portable_update_params[14], "sha256:compile")
        mock_update_package.assert_called_once_with(
            unittest.mock.ANY,
            "pkg-portable",
            materialized_skill_id="skill-1",
            materialized_version_id="ver-1",
            import_status="materialized",
        )

    @patch("app.services.local_skill_package_service.update_skill_package_materialization")
    @patch("app.services.local_skill_package_service.execute")
    @patch("app.services.local_skill_package_service.create_skill_from_markdown")
    @patch("app.services.local_skill_package_service.get_skill_package")
    def test_materialize_portable_package_revalidates_bundle_files(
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
            files = _portable_bundle_files()
            files["source/facts_contract.json"] = b'{"tampered":true}'
            for path, payload in files.items():
                target = bundle_root / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(payload)
            manifest = json.loads(files["skill.pkg.json"].decode("utf-8"))

            mock_get_package.return_value = {
                "package_id": "pkg-portable",
                "bundle_root_path": str(bundle_root),
                "pack_format": "clinical_method_bundle",
                "compatibility_status": "compatible",
                "compatibility_report": {},
                "manifest": manifest,
                "materialized_skill_id": None,
                "materialized_version_id": None,
                "source_ref": "portable.skill.zip",
            }
            mock_create_from_markdown.return_value = {
                "skill_id": "skill-1",
                "version_id": "ver-1",
                "skill_name": "Portable Skill",
            }

            with self.assertRaisesRegex(ValueError, "portable package validation failed"):
                materialize_local_skill_package(
                    MagicMock(),
                    package_id="pkg-portable",
                    owner_user_id="user-1",
                    is_admin=False,
                )

        mock_update_package.assert_not_called()
        mock_create_from_markdown.assert_not_called()

    @patch("app.services.local_skill_package_service.update_skill_package_materialization")
    @patch("app.services.local_skill_package_service.execute")
    @patch("app.services.local_skill_package_service.create_skill_from_markdown")
    @patch("app.services.local_skill_package_service.get_skill_package")
    def test_materialize_portable_package_allows_warning_only_validation_issues(
        self,
        mock_get_package,
        mock_create_from_markdown,
        _mock_execute,
        mock_update_package,
    ) -> None:
        from app.services.local_skill_package_service import materialize_local_skill_package
        from app.services.portable_method_package_contract import PortablePackageIssue

        # Storage unit: model an already eligible declaration. The catalog
        # regression separately proves the real retired clinical_case refusal.
        with patch('app.services.runtime_capability_catalog_service.assert_new_catalog_declarations'), tempfile.TemporaryDirectory() as tmp:
            bundle_root = Path(tmp) / "bundle"
            bundle_root.mkdir(parents=True, exist_ok=True)
            files = _portable_bundle_files()
            for path, payload in files.items():
                target = bundle_root / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(payload)
            manifest = json.loads(files["skill.pkg.json"].decode("utf-8"))

            mock_get_package.side_effect = [
                {
                    "package_id": "pkg-portable",
                    "bundle_root_path": str(bundle_root),
                    "pack_format": "clinical_method_bundle",
                    "compatibility_status": "compatible",
                    "compatibility_report": {
                        "suggested_runtime_mode": "default",
                        "suggested_execution_protocol": "code_block_v1",
                    },
                    "manifest": manifest,
                    "materialized_skill_id": None,
                    "materialized_version_id": None,
                    "source_ref": "portable.skill.zip",
                },
                {
                    "package_id": "pkg-portable",
                    "materialized_skill_id": "skill-1",
                    "materialized_version_id": "ver-1",
                },
            ]
            mock_create_from_markdown.return_value = {
                "skill_id": "skill-1",
                "version_id": "ver-1",
                "skill_name": "Portable Skill",
            }

            warning = PortablePackageIssue(
                "portable_warning_only",
                "warning-only issue should not block materialization",
                "skill.pkg.json",
                severity="warning",
            )
            with patch(
                "app.services.local_skill_package_service.validate_portable_package_files",
                return_value=[warning],
            ):
                result = materialize_local_skill_package(
                    MagicMock(),
                    package_id="pkg-portable",
                    owner_user_id="user-1",
                    is_admin=False,
                )

        self.assertEqual(result["skill_id"], "skill-1")
        mock_update_package.assert_called_once_with(
            unittest.mock.ANY,
            "pkg-portable",
            materialized_skill_id="skill-1",
            materialized_version_id="ver-1",
            import_status="materialized",
        )


if __name__ == "__main__":
    unittest.main()
