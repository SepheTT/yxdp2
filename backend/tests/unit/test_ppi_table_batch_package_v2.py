from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from openpyxl import Workbook

from app.services.compatibility_scanner import CompatibilityReport
from app.services.local_skill_package_service import (
    LocalPackageUpload,
    import_local_skill_package,
    materialize_local_skill_package,
)
from app.services.portable_method_package_contract import validate_portable_package_files


PACKAGE_ROOT = Path(__file__).resolve().parents[2] / "app" / "chart_platform" / "method_packages" / "ppi_table_batch_v1"


def _package_files() -> dict[str, bytes]:
    return {
        path.relative_to(PACKAGE_ROOT).as_posix(): path.read_bytes()
        for path in sorted(PACKAGE_ROOT.rglob("*"))
        if path.is_file()
    }


def _package_json(path: str) -> dict[str, object]:
    return json.loads((PACKAGE_ROOT / path).read_text(encoding="utf-8"))


def _write_two_row_header_workbook(path: Path) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "处方点评工作表"
    sheet.append(["处方点评工作表", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", "", ""])
    sheet.append(["序号", "处方日期", "处方号", "患者ID", "性别", "年龄", "科室", "医生工号", "诊断", "", "", "", "", "", "", "", "", ""])
    sheet.append(["", "", "", "", "", "", "", "", "", "通用名称", "抗菌药等级", "规格", "数量", "包装", "剂量", "给药频次", "给药途径", "金额（元）"])
    for column in range(1, 10):
        sheet.merge_cells(start_row=2, start_column=column, end_row=3, end_column=column)
    sheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=18)
    sheet.merge_cells(start_row=2, start_column=10, end_row=2, end_column=18)
    sheet.append(["1", "2026-01-02", "53416", "sample-patient", "女", "27岁", "消化内科门诊", "001409", "食管炎", "雷贝拉唑钠肠溶片", "无", "10mg*28", "1", "盒", "10.0 mg", "qd", "口服", "7.18"])
    workbook.save(path)


class PpiTableBatchPackageV2Tests(unittest.TestCase):
    def test_canonical_ppi_package_validates(self) -> None:
        files = _package_files()
        manifest = _package_json("skill.pkg.json")

        self.assertEqual(manifest["schema_version"], "portable-skill-package/v2")
        self.assertEqual(manifest["source_skill"]["skill_code"], "platform-ppi-table-batch-v1")
        self.assertEqual(manifest["method"]["product_id"], "clinical_table_batch_review")
        self.assertEqual(manifest["method"]["runtime_adapter"], "clinical_table_batch")
        self.assertTrue(str(manifest["source_version"]["method_version"]).strip())
        self.assertTrue(str(manifest["source_version"]["method_compile_hash"]).startswith("sha256:"))
        self.assertIn("source/clinical_dictionaries/drug_classes.json", files)
        self.assertIn("source/clinical_dictionaries/drug_master.json", files)
        self.assertIn("source/clinical_dictionaries/dose_regimens.json", files)
        self.assertIn("source/clinical_dictionaries/sup_risk_factors.json", files)
        self.assertIn("source/clinical_dictionaries/gastroprotection_risk_model.json", files)
        self.assertIn("source/clinical_dictionaries/hp_eradication_regimens.json", files)
        self.assertIn("source/clinical_dictionaries/special_population_guidance.json", files)
        self.assertIn("source/clinical_dictionaries/administration_constraints.json", files)
        self.assertGreater(len(_package_json("source/clinical_dictionaries/dose_regimens.json")["entries"]), 20)
        self.assertGreaterEqual(len(_package_json("source/clinical_dictionaries/drug_master.json")["entries"]), 25)
        self.assertGreaterEqual(len(_package_json("source/clinical_dictionaries/sup_risk_factors.json")["entries"]), 8)
        self.assertGreaterEqual(len(_package_json("source/clinical_dictionaries/administration_constraints.json")["entries"]), 3)
        self.assertEqual(_package_json("source/clinical_dictionaries/ddi_catalog.json")["coverage_status"], "curated")
        self.assertEqual(validate_portable_package_files(files), [])

    def test_package_dictionaries_match_builtin_fallback(self) -> None:
        from app.skills_runtime.prescription_review_engine.facts import load_clinical_dictionaries_from_root

        builtin_root = Path(__file__).resolve().parents[2] / "app" / "skills_runtime" / "prescription_review_engine" / "data" / "clinical_dictionaries"
        package_root = PACKAGE_ROOT / "source" / "clinical_dictionaries"

        self.assertEqual(
            load_clinical_dictionaries_from_root(package_root),
            load_clinical_dictionaries_from_root(builtin_root),
        )

    def test_package_rejects_invalid_ddi_coverage_status(self) -> None:
        files = _package_files()
        path = "source/clinical_dictionaries/ddi_catalog.json"
        catalog = json.loads(files[path].decode("utf-8"))
        catalog["coverage_status"] = "aspirational"
        files[path] = json.dumps(catalog, ensure_ascii=False, sort_keys=True).encode("utf-8")

        codes = {issue.code for issue in validate_portable_package_files(files)}

        self.assertIn("ppi_ddi_catalog_coverage_status_invalid", codes)

    def test_rule_pack_uses_bounded_ops_without_legacy_triggers(self) -> None:
        rule_pack = _package_json("source/rule_pack.json")

        allowed_ops = set(rule_pack["rule_pack_schema"]["allowed_ops"])
        self.assertFalse(rule_pack["rule_pack_schema"]["arbitrary_code_allowed"])
        active_dimensions = {
            rule["dimension"]
            for rule in rule_pack["rules"]
            if rule.get("runtime_enabled") is True and rule.get("emits_finding") is True
        }
        self.assertEqual(active_dimensions, {"indication", "drug_selection", "duplicate_medication", "dose_route_frequency", "ddi"})
        for rule in rule_pack["rules"]:
            self.assertNotIn("trigger", rule)
            evaluation = rule.get("evaluation")
            if rule.get("runtime_enabled") is True:
                self.assertTrue(rule.get("emits_finding"))
                self.assertIsInstance(evaluation, dict)
                for condition in evaluation["conditions"]:
                    self.assertIn(condition["op"], allowed_ops)
                    self.assertIsInstance(condition["args"], dict)
            if rule.get("runtime_enabled") is False:
                self.assertFalse(rule.get("emits_finding"))

    def test_parser_preset_maps_user_excel_structure(self) -> None:
        from app.skills_runtime.prescription_review_engine.table_parser import parse_table_file

        parser_preset = _package_json("source/parser_preset.json")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ppi.xlsx"
            _write_two_row_header_workbook(path)
            parsed = parse_table_file(
                path,
                file_id="sample-file",
                file_name="ppi.xlsx",
                parser_preset=parser_preset,
            )

        self.assertEqual(parsed["sheet_count"], 1)
        self.assertEqual(parsed["parser_diagnostics"]["required_column_hit_count"], 2)
        mapped = parsed["sheets"][0]["mapped_columns"]
        self.assertEqual(mapped["patient_id"]["col_name"], "序号")
        self.assertEqual(mapped["medications.raw_name"]["col_name"], "通用名称")
        self.assertEqual(mapped["diagnoses"]["col_name"], "诊断")
        first = parsed["rows"][0]["mapped_values"]
        self.assertEqual(first["patient_id"], "1")
        self.assertEqual(first["prescription_id"], "53416")
        self.assertEqual(first["medications.raw_name"], "雷贝拉唑钠肠溶片")

    @patch("app.services.local_skill_package_service.get_skill_package")
    @patch("app.services.local_skill_package_service.update_skill_package_materialization")
    @patch("app.services.local_skill_package_service.create_skill_package", return_value="pkg-ppi-v2")
    @patch("app.services.local_skill_package_service.scan_bundle")
    def test_package_import_and_materialize_staged_draft(
        self,
        mock_scan_bundle,
        mock_create_package,
        mock_update_package,
        mock_get_package,
    ) -> None:
        files = _package_files()
        manifest = _package_json("skill.pkg.json")
        mock_scan_bundle.return_value = CompatibilityReport(
            status="compatible",
            suggested_runtime_mode="default",
            suggested_execution_protocol="code_block_v1",
        )

        with tempfile.TemporaryDirectory() as tmp:
            uploads_dir = Path(tmp) / "uploads"
            bundle_root = uploads_dir / "skill_packages" / "pkg-ppi-v2" / "bundle"
            mock_get_package.return_value = {
                "package_id": "pkg-ppi-v2",
                "bundle_root_path": str(bundle_root),
                "pack_format": "clinical_method_bundle",
                "compatibility_status": "compatible",
            }
            with patch(
                "app.services.local_skill_package_service.get_settings",
                return_value=SimpleNamespace(uploads_dir=uploads_dir),
            ):
                imported = import_local_skill_package(
                    MagicMock(),
                    owner_user_id="user-1",
                    files=[
                        LocalPackageUpload(filename=Path(path).name, relative_path=path, content=payload)
                        for path, payload in files.items()
                    ],
                )

            self.assertEqual(imported["package_id"], "pkg-ppi-v2")
            self.assertEqual(mock_create_package.call_args.kwargs["manifest"]["portable_schema_version"], "portable-skill-package/v2")
            self.assertEqual(mock_create_package.call_args.kwargs["compatibility_status"], "compatible")

            with patch("app.services.local_skill_package_service.get_skill_package") as mock_get_materialize_package, \
                patch("app.services.local_skill_package_service.create_skill_from_markdown") as mock_create_skill, \
                patch("app.services.local_skill_package_service.execute") as mock_execute, \
                patch("app.services.local_skill_package_service.update_skill_package_materialization") as mock_update_materialized:
                mock_get_materialize_package.side_effect = [
                    {
                        "package_id": "pkg-ppi-v2",
                        "bundle_root_path": str(bundle_root),
                        "pack_format": "clinical_method_bundle",
                        "compatibility_status": "compatible",
                        "compatibility_report": {},
                        "manifest": manifest,
                        "materialized_skill_id": None,
                        "materialized_version_id": None,
                        "source_ref": "ppi_table_batch_v1",
                    },
                    {
                        "package_id": "pkg-ppi-v2",
                        "materialized_skill_id": "skill-ppi",
                        "materialized_version_id": "version-ppi",
                    },
                ]
                mock_create_skill.return_value = {
                    "skill_id": "skill-ppi",
                    "version_id": "version-ppi",
                    "skill_name": "PPI 表格批量点评",
                }

                materialized = materialize_local_skill_package(
                    MagicMock(),
                    package_id="pkg-ppi-v2",
                    owner_user_id="user-1",
                )

        self.assertEqual(materialized["skill_id"], "skill-ppi")
        portable_update_sql = " ".join(str(call.args[1]) for call in mock_execute.call_args_list)
        self.assertIn("is_published = 0", portable_update_sql)
        portable_update_params = mock_execute.call_args_list[-1].args[2]
        self.assertIn("ppi-table-batch-method/v1.0.0", portable_update_params)
        self.assertIn(manifest["source_version"]["method_compile_hash"], portable_update_params)
        mock_update_materialized.assert_called_once_with(
            unittest.mock.ANY,
            "pkg-ppi-v2",
            materialized_skill_id="skill-ppi",
            materialized_version_id="version-ppi",
            import_status="materialized",
        )
        mock_update_package.assert_called_once()


if __name__ == "__main__":
    unittest.main()
