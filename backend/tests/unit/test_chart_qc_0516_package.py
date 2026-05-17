from __future__ import annotations

import json
import unittest
from pathlib import Path

from app.services.portable_method_package_contract import validate_portable_package_files


PACKAGE_ROOT = Path(__file__).resolve().parents[2] / "app" / "chart_platform" / "method_packages" / "chart_qc_0516_v1"
REPORT_PATH = Path(__file__).resolve().parents[3] / "tasks" / "chart-qc-0516-package-equivalence-2026-05-16.json"
DETERMINISTIC_REPORT_PATH = (
    Path(__file__).resolve().parents[3] / "tasks" / "chart-qc-0516-deterministic-formal-qc-2026-05-16.json"
)


def _package_files() -> dict[str, bytes]:
    return {
        path.relative_to(PACKAGE_ROOT).as_posix(): path.read_bytes()
        for path in sorted(PACKAGE_ROOT.rglob("*"))
        if path.is_file()
    }


def _package_json(path: str) -> dict[str, object]:
    return json.loads((PACKAGE_ROOT / path).read_text(encoding="utf-8"))


class ChartQc0516PackageTests(unittest.TestCase):
    def test_package_validates_as_portable_v2_case_pdf_method(self) -> None:
        files = _package_files()
        manifest = _package_json("skill.pkg.json")

        self.assertEqual(manifest["schema_version"], "portable-skill-package/v2")
        self.assertEqual(manifest["source_skill"]["skill_name"], "病历质控0516")
        self.assertEqual(manifest["source_skill"]["source_skill_name"], "病历质控0514")
        self.assertEqual(manifest["source_skill"]["skill_id"], "canonical-chart-qc-0516-package")
        self.assertEqual(manifest["method"]["product_id"], "chart_qc_case_review")
        self.assertEqual(manifest["method"]["runtime_adapter"], "clinical_case")
        self.assertEqual(manifest["source_version"]["source_skill_version_id"], "7ff2b03e-430f-4977-b6a4-20e56aafb7ae")
        self.assertEqual(
            manifest["source_version"]["method_compile_hash"],
            "sha256:fed9007e2aa880559a7169685e184fee156425bb01955a498959a183d94da14d",
        )
        self.assertEqual(validate_portable_package_files(files), [])

    def test_input_contract_is_pdf_only_not_table_batch(self) -> None:
        input_contract = _package_json("source/input_contract.json")
        launch_contract = _package_json("compiled/launch_contract.json")
        parser_preset = _package_json("source/parser_preset.json")

        self.assertEqual(input_contract["input_kind"], "case_pdf")
        self.assertEqual(input_contract["accepted_file_types"], ["pdf"])
        self.assertEqual(parser_preset["schema_version"], "chart-section-parser-preset/v1")
        self.assertEqual(parser_preset["section_schema_preset_id"], "shandong_inpatient_cn_v1")
        self.assertTrue(launch_contract["needs_case_pdf"])
        self.assertEqual(launch_contract["accepts_file_types"], ["pdf"])
        self.assertEqual(launch_contract["max_files_per_run"], 1)
        self.assertIsNot(launch_contract.get("needs_table_file"), True)
        for disallowed in ("xlsx", "xls", "csv"):
            self.assertIn(disallowed, input_contract["disallowed_file_types"])

    def test_reasoning_snapshot_preserves_0514_operational_contracts(self) -> None:
        reasoning_schema = _package_json("source/reasoning_schema.json")
        units = reasoning_schema["reasoning_units"]
        contracts = {
            unit["unit_id"]: unit["json_stability_contract"]
            for unit in units
            if unit.get("json_stability_contract")
        }

        self.assertEqual(len(units), 35)
        self.assertEqual(reasoning_schema["max_parallel"], 2)
        self.assertEqual(len(contracts), 10)
        self.assertEqual(
            {contract["version"] for contract in contracts.values()},
            {"2026-05-15-v1"},
        )
        self.assertIn("sd_unit_binganshouye", contracts)
        self.assertIn("sd_unit_ruyuanjilu", contracts)

    def test_formal_qc_subset_is_marked_in_all_reasoning_schema_copies(self) -> None:
        source_reasoning = _package_json("source/reasoning_schema.json")
        runtime_bundle = _package_json("compiled/runtime_bundle.json")
        authoring_bundle = _package_json("compiled/authoring_bundle.json")
        schemas = [
            source_reasoning,
            runtime_bundle["reasoning_schema"],
            authoring_bundle["reasoning_schema"],
        ]

        for schema in schemas:
            subset = schema["formal_qc_deterministic_subset"]
            self.assertEqual(subset["subset_id"], "chart_qc_0516_formal_qc_pr2_v1")
            self.assertEqual(subset["execution_point"], "run_reasoning_units.formal_rules_engine")
            self.assertEqual(subset["checkpoint_count"], 67)
            self.assertEqual(subset["unit_count"], 28)
            self.assertEqual(schema["max_parallel"], 2)
            self.assertEqual(len(schema["formal_rules"]["rules"]), 67)
            marked = [
                checkpoint
                for unit in schema["reasoning_units"]
                for checkpoint in unit.get("checkpoints", [])
                if checkpoint.get("deterministic_formal_qc")
            ]
            self.assertEqual(len(marked), 67)
            self.assertEqual({checkpoint["source"] for checkpoint in marked}, {"formal_rules"})
            self.assertTrue(all(checkpoint.get("formal_rule_id") for checkpoint in marked))
            self.assertTrue(all("reference" not in checkpoint for checkpoint in marked))
            self.assertTrue(all("suggestion" not in checkpoint for checkpoint in marked))
            self.assertEqual(
                {checkpoint["deterministic_formal_qc"]["engine"] for checkpoint in marked},
                {"document_field_hints_v1"},
            )
            self.assertTrue(
                all(checkpoint["deterministic_formal_qc"].get("formal_rule_id") for checkpoint in marked)
            )

    def test_formal_rules_hold_full_checkpoint_text_outside_reasoning_units(self) -> None:
        source_reasoning = _package_json("source/reasoning_schema.json")
        source_formal_rules = _package_json("source/formal_rules.json")
        compiled_formal_rules = _package_json("compiled/formal_rules.json")

        self.assertEqual(source_reasoning["formal_rules"]["rule_set_id"], "chart_qc_0516_formal_rules_v1")
        self.assertEqual(source_formal_rules["rule_set_id"], source_reasoning["formal_rules"]["rule_set_id"])
        self.assertEqual(compiled_formal_rules["compiled_from"], "source/formal_rules.json")
        self.assertEqual(len(source_formal_rules["rules"]), 67)
        first_rule = source_formal_rules["rules"][0]
        self.assertIn("checkpoint", first_rule)
        self.assertIn("reference", first_rule["checkpoint"])
        self.assertIn("suggestion", first_rule["checkpoint"])
        self.assertIs(first_rule["checkpoint"]["deterministic_formal_qc"]["clinical_meaning_inference_allowed"], False)
        self.assertEqual(first_rule["execution"]["engine"], "document_field_hints_v1")
        self.assertEqual(first_rule["execution"]["unresolved_action"], "fallback_to_llm")

    def test_compiled_rules_are_preserved_and_formal_rule_pack_is_runtime_source(self) -> None:
        compiled = _package_json("compiled/compiled_dsl.json")
        rule_pack = _package_json("source/rule_pack.json")

        self.assertEqual(len(compiled["rules"]), 8)
        self.assertEqual(len(rule_pack["rules"]), 8)
        self.assertEqual(
            [rule["rule_id"] for rule in rule_pack["rules"]],
            [rule["rule_id"] for rule in compiled["rules"]],
        )
        self.assertTrue(all(rule["runtime_enabled"] is False for rule in rule_pack["rules"]))
        self.assertIn("formal_rules.json", " ".join(rule_pack["notes"]))
        self.assertEqual(
            rule_pack["formal_qc_deterministic_subset"]["runtime_source_of_truth"],
            "source/formal_rules.json",
        )
        self.assertTrue(rule_pack["formal_qc_deterministic_subset"]["rule_pack_runtime_enabled"])

    def test_equivalence_report_passes_core_snapshot_gates(self) -> None:
        report = json.loads(REPORT_PATH.read_text(encoding="utf-8"))
        checks = report["checks"]

        self.assertEqual(report["verdict"], {"status": "pass", "blocking": []})
        self.assertTrue(checks["reasoning_unit_count"]["matches"])
        self.assertTrue(checks["reasoning_unit_ids"]["matches"])
        self.assertTrue(checks["max_parallel"]["matches"])
        self.assertTrue(checks["json_stability_contracts"]["unit_ids_match"])
        self.assertTrue(checks["json_stability_contracts"]["payloads_match"])
        self.assertTrue(checks["compiled_rule_signatures"]["matches"])
        self.assertEqual(checks["db_package_registration"]["package_id"], "canonical-chart-qc-0516-package")

    def test_deterministic_formal_qc_report_passes_marker_gates(self) -> None:
        report = json.loads(DETERMINISTIC_REPORT_PATH.read_text(encoding="utf-8"))

        self.assertEqual(report["verdict"], {"status": "pass", "blocking": []})
        self.assertEqual(report["subset"]["checkpoint_count"], 67)
        self.assertEqual(report["subset"]["unit_count"], 28)
        self.assertTrue(report["safety"]["max_parallel_unchanged"])
        self.assertIs(report["safety"]["clinical_meaning_inference_allowed"], False)


if __name__ == "__main__":
    unittest.main()
