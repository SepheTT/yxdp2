from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.qc_rules.catalog.mapping_loader import collect_contract_rule_refs, load_rule_ref_mapping


class TestChartQcRuleMappingManifest(unittest.TestCase):
    def test_mapping_manifest_covers_v1_and_shandong_rule_refs(self) -> None:
        repo_backend = Path(__file__).resolve().parents[2]
        contracts_root = repo_backend / "app" / "chart_platform" / "presets" / "facts_contracts"
        mapping = load_rule_ref_mapping()
        entries_by_ref = {entry["rule_ref"]: entry for entry in mapping["entries"]}

        self.assertEqual(mapping["mapping_id"], "chart_qc_inpatient_v1_to_v2")
        self.assertEqual(mapping["target_contract"], "chart_qc_inpatient_v2")
        self.assertEqual(len(entries_by_ref), 111)
        for contract_id in ("chart_qc_inpatient_v1", "shandong_chart_qc_v1"):
            refs = collect_contract_rule_refs(contracts_root / contract_id)
            self.assertGreater(len(refs), 0)
            self.assertTrue(refs.issubset(entries_by_ref), f"{contract_id} has unmapped rule refs")
            for rule_ref in refs:
                self.assertIn(contract_id, entries_by_ref[rule_ref]["source_contracts"])

    def test_manifest_marks_shandong_deterministic_rules_translated(self) -> None:
        mapping = load_rule_ref_mapping()

        entries_by_ref = {entry["rule_ref"]: entry for entry in mapping["entries"]}
        translated = {
            "规则0016": "SD-0016",
            "规则0017": "SD-0017",
            "规则0018": "SD-0018",
            "规则0031": "SD-0031",
            "规则0033": "SD-0033",
            "规则0061": "SD-0061",
        }
        for rule_ref, target_rule_code in translated.items():
            self.assertEqual(entries_by_ref[rule_ref]["status"], "translated_to_v2")
            self.assertEqual(entries_by_ref[rule_ref]["target_rule_code"], target_rule_code)

        self.assertIn("legacy_only", {entry["status"] for entry in mapping["entries"]})


if __name__ == "__main__":
    unittest.main()
