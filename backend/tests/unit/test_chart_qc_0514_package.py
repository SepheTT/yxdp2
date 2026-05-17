from __future__ import annotations

import json
import unittest
from pathlib import Path

from app.services.portable_method_package_contract import validate_portable_package_files


PACKAGE_ROOT = Path(__file__).resolve().parents[2] / "app" / "chart_platform" / "method_packages" / "chart_qc_0514_v1"


def _package_files() -> dict[str, bytes]:
    return {
        path.relative_to(PACKAGE_ROOT).as_posix(): path.read_bytes()
        for path in sorted(PACKAGE_ROOT.rglob("*"))
        if path.is_file()
    }


def _package_json(path: str) -> dict[str, object]:
    return json.loads((PACKAGE_ROOT / path).read_text(encoding="utf-8"))


class ChartQc0514PackageTests(unittest.TestCase):
    def test_package_validates_as_portable_v2_case_pdf_method(self) -> None:
        files = _package_files()
        manifest = _package_json("skill.pkg.json")

        self.assertEqual(manifest["schema_version"], "portable-skill-package/v2")
        self.assertEqual(manifest["source_skill"]["skill_name"], "病历质控0514")
        self.assertEqual(manifest["method"]["product_id"], "chart_qc_case_review")
        self.assertEqual(manifest["method"]["runtime_adapter"], "clinical_case")
        self.assertTrue(str(manifest["source_version"]["method_compile_hash"]).startswith("sha256:"))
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
        self.assertFalse(launch_contract["needs_table_file"])
        for disallowed in ("xlsx", "xls", "csv"):
            self.assertIn(disallowed, input_contract["disallowed_file_types"])
            self.assertIn(disallowed, launch_contract["disallowed_file_types"])

    def test_rule_pack_uses_chart_qc_dimensions_and_catalog_checkers(self) -> None:
        rule_pack = _package_json("source/rule_pack.json")

        self.assertEqual(
            rule_pack["dimensions"],
            [
                "document_completeness",
                "timeliness",
                "signature_identity",
                "required_field_completeness",
                "cross_document_consistency",
                "consent_and_procedure_chain",
                "clinical_content_quality",
            ],
        )
        self.assertFalse(rule_pack["rule_pack_schema"]["arbitrary_code_allowed"])
        self.assertEqual(rule_pack["rule_pack_schema"]["evaluation_model"], "catalog_checkers_v1")
        self.assertIn("section_quote", rule_pack["evidence_priority"])
        self.assertIn("rule_catalog_entry", rule_pack["evidence_priority"])
        self.assertIn("reference_kb", rule_pack["evidence_priority"])

        catalog_rule_ids = {rule.get("catalog_rule_id") for rule in rule_pack["rules"]}
        self.assertTrue({"SD-0016", "SD-0017", "SD-0018", "SD-0031", "SD-0033", "SD-0061"}.issubset(catalog_rule_ids))
        for rule in rule_pack["rules"]:
            self.assertNotIn("trigger", rule)
            self.assertTrue(rule.get("runtime_enabled"))
            self.assertTrue(rule.get("emits_finding"))
            self.assertIsInstance(rule.get("evaluation"), dict)
            for condition in rule["evaluation"]["conditions"]:
                self.assertIn(condition["op"], rule_pack["rule_pack_schema"]["allowed_ops"])

    def test_semantic_rule_is_guarded_by_evidence_policy(self) -> None:
        rule_pack = _package_json("source/rule_pack.json")
        semantic = next(rule for rule in rule_pack["rules"] if rule["dimension"] == "clinical_content_quality")

        self.assertEqual(semantic["checker_type"], "llm_content_verifier")
        condition = semantic["evaluation"]["conditions"][0]
        self.assertTrue(condition["args"]["must_bind_case_quote"])
        self.assertEqual(condition["args"]["missing_evidence_action"], "downgrade_to_insufficient")

        skill_config = _package_json("source/skill_config.json")
        self.assertEqual(skill_config["evidence_policy"]["no_case_evidence_action"], "block")
        self.assertEqual(skill_config["evidence_policy"]["system_data_indicators_action"], "needs_system_data")

    def test_signoff_remains_pending_until_clinical_review(self) -> None:
        signoff = _package_json("signoff/clinical_signoff.json")

        self.assertEqual(signoff["product_validation_status"], "pending")
        self.assertEqual(signoff["clinical_decision_status"], "pending")


if __name__ == "__main__":
    unittest.main()
