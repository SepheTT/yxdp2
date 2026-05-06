from __future__ import annotations

import hashlib
import json
import sys
import unittest
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.qc_rules.catalog.mapping_loader import load_rule_ref_mapping
from app.qc_rules.checkers import get_checker


class TestChartQcShandongCatalog(unittest.TestCase):
    def _catalog(self) -> dict:
        path = (
            Path(__file__).resolve().parents[2]
            / "app"
            / "qc_rules"
            / "catalog"
            / "library"
            / "chart_qc_shandong_inpatient_v1.yaml"
        )
        return yaml.safe_load(path.read_text(encoding="utf-8"))

    def test_catalog_has_draft_identity_and_source_hash(self) -> None:
        catalog = self._catalog()
        repo_root = Path(__file__).resolve().parents[3]
        source_doc = catalog["source_docs"][0]
        source_path = repo_root / source_doc["path"]
        digest = hashlib.sha256(source_path.read_bytes()).hexdigest()

        self.assertEqual(catalog["catalog_id"], "chart_qc_shandong_inpatient_v1")
        self.assertEqual(catalog["production_status"], "draft_only")
        self.assertEqual(catalog["clinical_signoff"], "pending")
        self.assertEqual(source_doc["hash"], f"sha256:{digest}")
        self.assertNotIn("catalog_hash", catalog)

    def test_catalog_rules_use_registered_checkers_and_mapping_refs(self) -> None:
        catalog = self._catalog()
        mapping = load_rule_ref_mapping()
        mapped_refs = {entry["rule_ref"] for entry in mapping["entries"]}
        section_schema_path = (
            Path(__file__).resolve().parents[2]
            / "app"
            / "chart_platform"
            / "presets"
            / "sections"
            / "inpatient_cn_base_v1.json"
        )
        section_schema = json.loads(section_schema_path.read_text(encoding="utf-8"))
        valid_roles = {
            role
            for section in section_schema["sections"]
            for role in section.get("semantic_roles", [])
        }

        self.assertGreaterEqual(len(catalog["rules"]), 5)
        for rule in catalog["rules"]:
            with self.subTest(rule_id=rule["rule_id"]):
                self.assertIn(rule["source_rule_ref"], mapped_refs)
                self.assertIsNotNone(get_checker(rule["checker_type"]))
                self.assertIn(rule["determinability"], {"pdf_deterministic", "pdf_semantic", "pdf_suspected"})
                self.assertIn(rule["report_bucket"], {"confirmed_issue", "suspected_issue", "needs_system_data"})
                self.assertNotIn("catalog_hash", rule)
                self.assertTrue(set(rule["section_roles"]).issubset(valid_roles))
                for fact_ref in rule["required_facts"]:
                    self.assertIn(".", fact_ref)
                if rule["rule_id"] == "SD-0018":
                    required_names = rule.get("parameters", {}).get("required_field_names")
                    self.assertIsInstance(required_names, list)
                    self.assertIn("姓名", required_names)
                    self.assertIn("记录日期", required_names)

    def test_system_data_rules_do_not_enter_confirmed_issue_bucket(self) -> None:
        catalog = self._catalog()
        system_data_rules = [rule for rule in catalog["rules"] if rule.get("system_data_requirement")]

        self.assertGreaterEqual(len(system_data_rules), 1)
        for rule in system_data_rules:
            self.assertEqual(rule["report_bucket"], "needs_system_data")
            self.assertEqual(rule["fallback_status"], "needs_system_data")

    def test_deterministic_checkers_are_executable_not_stubs(self) -> None:
        catalog = self._catalog()
        sample_facts = {
            "document_inventory": {"document_present": True},
            "field_atoms": [
                {"field_name": "姓名", "field_value": "合成患者"},
                {"field_name": "性别", "field_value": "女"},
                {"field_name": "年龄", "field_value": "46岁"},
                {"field_name": "婚姻", "field_value": "已婚"},
                {"field_name": "民族", "field_value": "汉族"},
                {"field_name": "职业", "field_value": "职员"},
                {"field_name": "出生地", "field_value": "山东济南"},
                {"field_name": "现住址", "field_value": "合成地址"},
                {"field_name": "入院日期", "field_value": "2026-05-04"},
                {"field_name": "记录日期", "field_value": "2026-05-04"},
                {"field_name": "病史陈述者", "field_value": "患者本人"},
            ],
            "timeline_events": {
                "admission_time": "2026-05-04T08:00:00",
                "admission_record_completed_at": "2026-05-04T09:00:00",
            },
            "section_provenance": {"section_time": "2026-05-04T09:30:00"},
            "signature_facts": {"doctor_signature_present": True},
            "consent_chain": {"consent_signed_before_event": True},
        }

        for rule in catalog["rules"]:
            if rule.get("determinability") != "pdf_deterministic":
                continue
            checker = get_checker(rule["checker_type"])
            assert checker is not None
            result = checker.function(
                {
                    "facts": sample_facts,
                    "required_facts": rule["required_facts"],
                    "parameters": {**rule.get("parameters", {}), "max_delta_minutes": 1440},
                }
            )
            with self.subTest(rule_id=rule["rule_id"]):
                self.assertNotEqual(result.get("status"), "not_evaluated")
                self.assertIn(result.get("status"), {"pass", "fail", "insufficient_info"})


if __name__ == "__main__":
    unittest.main()
