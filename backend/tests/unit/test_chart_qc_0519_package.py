from __future__ import annotations

import json
import unittest
from pathlib import Path

from app.services.portable_method_package_contract import validate_portable_package_files


PACKAGE_ROOT = Path(__file__).resolve().parents[2] / "app" / "chart_platform" / "method_packages" / "chart_qc_0519_v1"


def _package_files() -> dict[str, bytes]:
    return {
        path.relative_to(PACKAGE_ROOT).as_posix(): path.read_bytes()
        for path in sorted(PACKAGE_ROOT.rglob("*"))
        if path.is_file()
    }


def _package_json(path: str) -> dict[str, object]:
    return json.loads((PACKAGE_ROOT / path).read_text(encoding="utf-8"))


class ChartQc0519PackageTests(unittest.TestCase):
    def test_package_validates_as_portable_v2_case_pdf_method(self) -> None:
        files = _package_files()
        manifest = _package_json("skill.pkg.json")

        self.assertEqual(manifest["schema_version"], "portable-skill-package/v2")
        self.assertEqual(manifest["source_skill"]["skill_name"], "病历质控0519")
        self.assertEqual(manifest["source_skill"]["skill_id"], "canonical-chart-qc-0519-package")
        self.assertEqual(manifest["source_skill"]["source_of_truth"], "xlsx_rule_workbook")
        self.assertEqual(manifest["method"]["product_id"], "chart_qc_case_review")
        self.assertEqual(manifest["method"]["runtime_adapter"], "clinical_case")
        self.assertEqual(validate_portable_package_files(files), [])

    def test_rule_catalog_preserves_all_excel_rules_and_uses_code_as_authoritative_id(self) -> None:
        catalog = _package_json("source/rules_0519.json")
        rules = catalog["rules"]

        self.assertEqual(len(rules), 68)
        self.assertEqual(len(catalog["groups"]), 23)
        self.assertEqual(catalog["defaults"]["severity"], "一般缺陷")
        self.assertEqual(catalog["defaults"]["deduct_points"], 0)
        self.assertIs(catalog["defaults"]["single_reject"], False)

        rule_by_code = {rule["rule_code"]: rule for rule in rules}
        self.assertIn("1.10.1", rule_by_code)
        self.assertEqual(rule_by_code["1.10.1"]["rule_group_code"], "1.10")
        self.assertEqual(rule_by_code["1.10.1"]["source_columns"]["STD_EVALUATION_CODE"], "1.1")
        self.assertEqual(rule_by_code["1.10.1"]["rule_group_name"], "会诊")
        self.assertEqual(rule_by_code["1.1.1"]["check_field"], "入院记录")
        self.assertIn("主诉", rule_by_code["1.1.1"]["check_rule"])
        self.assertEqual(rule_by_code["1.1.1"]["rule_name"], rule_by_code["1.1.1"]["check_rule"])
        self.assertEqual(rule_by_code["1.1.1"]["rule_title"], rule_by_code["1.1.1"]["source_columns"]["NAME"])
        self.assertNotEqual(rule_by_code["1.1.1"]["rule_name"], rule_by_code["1.1.1"]["source_columns"]["NAME"])
        self.assertTrue(rule_by_code["1.1.3"]["default_pass"])
        self.assertEqual(rule_by_code["1.1.3"]["rule_name"], "检查规则为空，按 0519 规则配置默认符合")
        self.assertEqual(rule_by_code["1.1.3"]["rule_title"], rule_by_code["1.1.3"]["source_columns"]["NAME"])
        self.assertEqual(rule_by_code["1.1.3"]["default_outcome"]["source"], "rule_table_default")
        self.assertEqual(rule_by_code["1.1.3"]["default_outcome"]["policy_source"], "xlsx_blank_check_rule_default_pass_v1")
        self.assertEqual(rule_by_code["1.1.3"]["default_outcome"]["conclusion"], "默认符合（检查规则为空，未实际核查）")

    def test_rules_are_split_into_formal_content_and_core_system_lanes(self) -> None:
        rules = _package_json("source/rules_0519.json")["rules"]
        counts: dict[str, int] = {}
        for rule in rules:
            counts[rule["qc_lane"]] = counts.get(rule["qc_lane"], 0) + 1

        self.assertEqual(counts, {"content_qc": 34, "core_system_qc": 21, "formal_qc": 13})
        self.assertTrue(all(rule["qc_category"] == "形式质控" for rule in rules if rule["qc_lane"] == "formal_qc"))
        self.assertTrue(all(rule["qc_category"] == "内涵质控" for rule in rules if rule["qc_lane"] != "formal_qc"))
        self.assertTrue(all(rule["requires_system_data"] is True for rule in rules if rule["qc_lane"] == "core_system_qc"))
        self.assertEqual(sum(1 for rule in rules if rule.get("default_pass")), 26)
        self.assertEqual(sum(1 for rule in rules if str(rule.get("check_rule") or "").strip()), 42)

    def test_reasoning_schema_has_one_checkpoint_per_rule_and_formal_subset(self) -> None:
        schema = _package_json("source/reasoning_schema.json")
        rules = _package_json("source/rules_0519.json")["rules"]
        rule_by_code = {rule["rule_code"]: rule for rule in rules}
        units = schema["reasoning_units"]
        checkpoints = [checkpoint for unit in units for checkpoint in unit["checkpoints"]]
        checkpoint_by_id = {checkpoint["id"]: checkpoint for checkpoint in checkpoints}
        formal_marked = [checkpoint for checkpoint in checkpoints if checkpoint.get("source") == "formal_rules"]

        self.assertEqual(len(units), 23)
        self.assertEqual(len(checkpoints), 68)
        self.assertEqual(schema["max_parallel"], 2)
        self.assertEqual(len(formal_marked), 13)
        self.assertEqual(schema["formal_qc_deterministic_subset"]["checkpoint_count"], 13)
        self.assertEqual(schema["formal_qc_deterministic_subset"]["unit_count"], 4)
        self.assertEqual(len(schema["formal_rules"]["rules"]), 13)
        self.assertEqual(checkpoint_by_id["1.1.1"]["rule_name"], rule_by_code["1.1.1"]["check_rule"])
        self.assertEqual(checkpoint_by_id["1.1.1"]["rule_title"], rule_by_code["1.1.1"]["source_columns"]["NAME"])
        self.assertIn(rule_by_code["1.1.1"]["check_rule"], checkpoint_by_id["1.1.1"]["check"])
        self.assertNotIn(rule_by_code["1.1.1"]["source_columns"]["NAME"], checkpoint_by_id["1.1.1"]["check"])
        self.assertIn("检查规则为空", checkpoint_by_id["1.1.3"]["check"])

    def test_checkpoint_evidence_selector_policy_is_0519_opt_in(self) -> None:
        schema = _package_json("source/reasoning_schema.json")
        checkpoints = [checkpoint for unit in schema["reasoning_units"] for checkpoint in unit["checkpoints"]]
        semantic = [checkpoint for checkpoint in checkpoints if checkpoint.get("qc_lane") != "formal_qc"]
        semantic_needs_review = [
            checkpoint
            for checkpoint in semantic
            if not checkpoint.get("default_pass")
        ]
        semantic_default = [
            checkpoint
            for checkpoint in semantic
            if checkpoint.get("default_pass")
        ]
        formal = [checkpoint for checkpoint in checkpoints if checkpoint.get("qc_lane") == "formal_qc"]

        self.assertEqual(schema["evidence_selection_policy"]["enabled"], True)
        self.assertEqual(schema["evidence_selection_policy"]["mode"], "checkpoint_snippets_v1")
        self.assertEqual(schema["evidence_selection_policy"]["seed_source"], "rule_table_check_field_and_check_rule_v1")
        self.assertEqual(
            schema["evidence_selection_policy"]["fallback_policy"],
            "batch_section_text_when_any_checkpoint_misses",
        )
        self.assertEqual(len(semantic), 55)
        self.assertEqual(len(semantic_default), 25)
        self.assertEqual(len(semantic_needs_review), 30)
        self.assertTrue(all(checkpoint.get("evidence_selectors") for checkpoint in semantic_needs_review))
        self.assertTrue(all("evidence_selectors" not in checkpoint for checkpoint in semantic_default))
        self.assertTrue(all("evidence_selectors" not in checkpoint for checkpoint in formal))
        self.assertTrue(
            all(
                selector.get("seed_source") == "rule_table_check_field_and_check_rule_v1"
                for checkpoint in semantic_needs_review
                for selector in checkpoint.get("evidence_selectors", [])
                if selector.get("type") == "keyword_window"
            )
        )
        by_id = {checkpoint["id"]: checkpoint for checkpoint in semantic_needs_review}
        self.assertEqual(by_id["1.3.3"]["evidence_selectors"][0]["type"], "full_relevant_sections")
        self.assertEqual(by_id["2.6.1"]["evidence_selectors"][0]["type"], "full_relevant_sections")
        self.assertEqual(
            by_id["2.6.1"]["evidence_selectors"][0]["section_roles"],
            ["death_note", "death_discussion_note"],
        )

    def test_check_field_mapping_audit_is_packaged(self) -> None:
        audit = _package_json("source/check_field_mapping_audit.json")
        entries = audit["entries"]
        by_code = {entry["rule_code"]: entry for entry in entries}

        self.assertEqual(audit["summary"]["rule_count"], 68)
        self.assertEqual(audit["summary"]["default_pass_count"], 26)
        self.assertEqual(audit["summary"]["check_rule_count"], 42)
        self.assertEqual(by_code["1.2.2"]["section_roles"], ["discharge_summary", "orders"])
        self.assertEqual(by_code["1.3.2"]["scope_kind"], "all_chart")
        self.assertEqual(by_code["1.1.3"]["mapping_status"], "default_pass")
        self.assertEqual(by_code["2.6.1"]["section_roles"], ["death_note", "death_discussion_note"])
        self.assertEqual(by_code["2.6.1"]["mapping_status"], "mapped_2_6_1_death_discussion_override")

    def test_optimized_selectors_gates_and_formal_direct_policy_are_packaged(self) -> None:
        schema = _package_json("source/reasoning_schema.json")
        units = {unit["unit_id"]: unit for unit in schema["reasoning_units"]}

        self.assertEqual(schema["deterministic_hint_policy"]["unresolved_action"], "fallback_to_llm")
        self.assertEqual(schema["formal_qc_deterministic_subset"]["unresolved_action"], "insufficient_info")
        self.assertEqual(schema["default_outcome_policy"]["checkpoint_count"], 26)
        self.assertTrue(
            all((unit.get("completion_policy") or {}).get("allow_insufficient_info") is True for unit in units.values()),
            "0519 extraction_gap relies on raw insufficient_info remaining available before public projection",
        )

        all_formal = [
            checkpoint
            for unit in schema["reasoning_units"]
            for checkpoint in unit["checkpoints"]
            if checkpoint.get("source") == "formal_rules"
        ]
        self.assertTrue(all_formal)
        self.assertTrue(
            all(
                (checkpoint.get("deterministic_formal_qc") or {}).get("unresolved_action") == "insufficient_info"
                for checkpoint in all_formal
            )
        )

        unit_1_10 = units["chart_qc_0519_unit_1_10"]
        required_roles = [
            selector["values"][0]
            for selector in unit_1_10["section_selectors"]
            if selector.get("required")
        ]
        self.assertEqual(required_roles, [])
        selected_roles = {
            role
            for selector in unit_1_10["section_selectors"]
            for role in selector.get("values", [])
        }
        self.assertIn("consultation_note", selected_roles)
        self.assertIn("daily_progress_note", selected_roles)

        for unit_id in ("chart_qc_0519_unit_1_4", "chart_qc_0519_unit_1_5"):
            self.assertFalse(
                any(selector.get("required") for selector in units[unit_id]["section_selectors"]),
                f"{unit_id} must not short-circuit before checkpoint-specific evidence selection",
            )

        unit_1_4_roles = {
            role
            for selector in units["chart_qc_0519_unit_1_4"]["section_selectors"]
            for role in selector.get("values", [])
        }
        self.assertIn("cover_sheet", unit_1_4_roles)
        self.assertIn("daily_progress_note", unit_1_4_roles)
        self.assertIn("procedure_note", unit_1_4_roles)

        unit_1_5_roles = {
            role
            for selector in units["chart_qc_0519_unit_1_5"]["section_selectors"]
            for role in selector.get("values", [])
        }
        self.assertIn("daily_progress_note", unit_1_5_roles)
        self.assertIn("consent_form", unit_1_5_roles)
        self.assertIn("procedure_note", unit_1_5_roles)

        unit_3_1_roles = {
            role
            for selector in units["chart_qc_0519_unit_3_1"]["section_selectors"]
            for role in selector.get("values", [])
        }
        self.assertIn("cover_sheet", unit_3_1_roles)
        self.assertIn("diagnostic_report", unit_3_1_roles)

    def test_output_contract_declares_full_rule_results_projection(self) -> None:
        output_contract = _package_json("source/output_contract.json")
        launch_contract = _package_json("compiled/launch_contract.json")

        self.assertEqual(output_contract["public_full_result_field"], "rule_results")
        self.assertIn("rule_results", launch_contract["external_output_fields"])
        self.assertEqual(output_contract["rule_result_fields"]["rule_code"], "string; original CODE from workbook")
        self.assertIn("caller alias of rule_group_code", output_contract["rule_result_fields"]["evaluationId"])
        self.assertIn("caller alias of rule_code", output_contract["rule_result_fields"]["standardId"])
        self.assertIn("executable 检查规则", output_contract["rule_result_fields"]["rule_name"])
        self.assertIn("executable 检查规则", output_contract["rule_result_fields"]["standardName"])
        self.assertIn("not used as executable QC requirement", output_contract["rule_result_fields"]["rule_title"])
        self.assertIn("1|0|NULL", output_contract["rule_result_fields"]["result"])
        self.assertIn("issue=0", output_contract["rule_result_fields"]["result"])
        self.assertIn("original workbook ID", output_contract["rule_result_fields"]["standardOriginalId"])
        self.assertIn("maps internal insufficient_info to issue", output_contract["rule_result_fields"]["status"])
        self.assertIn("original_status", output_contract["rule_result_fields"])
        self.assertIn("conversion_policy", output_contract["rule_result_fields"])


if __name__ == "__main__":
    unittest.main()
