from __future__ import annotations

import hashlib
import re
import sys
import unittest
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


_REPO_ROOT = Path(__file__).resolve().parents[3]
_FIXTURE_ROOT = _REPO_ROOT / "backend" / "tests" / "fixtures" / "chart_qc" / "new3_shandong"
_MANIFEST_PATH = _FIXTURE_ROOT / "manifest.yaml"
_BASELINE_PATH = _REPO_ROOT / "tasks" / "chart-qc-baseline-2026Q2.yaml"
_CATALOG_PATH = (
    _REPO_ROOT
    / "backend"
    / "app"
    / "qc_rules"
    / "catalog"
    / "library"
    / "chart_qc_shandong_inpatient_v1.yaml"
)


def _load_yaml(path: Path) -> dict:
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise AssertionError(f"{path} must contain a yaml mapping")
    return payload


def _sha256(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


class TestChartQcShandongInstanceFixtures(unittest.TestCase):
    def _manifest(self) -> dict:
        return _load_yaml(_MANIFEST_PATH)

    def test_manifest_identity_and_shared_baseline_reference(self) -> None:
        manifest = self._manifest()
        baseline = _load_yaml(_BASELINE_PATH)

        self.assertEqual(manifest["fixture_set_id"], "chart_qc_new3_shandong_synthetic_v1")
        self.assertEqual(manifest["catalog_id"], "chart_qc_shandong_inpatient_v1")
        self.assertEqual(manifest["facts_contract_id"], "chart_qc_inpatient_v2")
        self.assertEqual(manifest["report_template_id"], "chart_qc_inpatient_v1")
        self.assertEqual(manifest["extends"], ["tasks/chart-qc-baseline-2026Q2.yaml#shared_fixture_ids"])
        self.assertEqual(manifest["shared_fixture_ids"], baseline["shared_fixture_ids"])

        fixture_hash_by_id = {
            item["fixture_id"]: item["fixture_content_hash"] for item in manifest["fixtures"]
        }
        for item in baseline["fixtures"]:
            self.assertIn(item["fixture_id"], fixture_hash_by_id)
            self.assertEqual(fixture_hash_by_id[item["fixture_id"]], item["fixture_content_hash"])

    def test_fixture_files_are_phi_free_synthetic_and_hash_locked(self) -> None:
        manifest = self._manifest()
        fixture_ids = set()

        for item in manifest["fixtures"]:
            with self.subTest(fixture_id=item["fixture_id"]):
                fixture_ids.add(item["fixture_id"])
                self.assertEqual(item["source_type"], "synthetic")
                self.assertIn(item["fixture_quality"], {"synthetic", "synthetic_ocr_degraded_proxy"})
                self.assertEqual(item["approval"]["legal"], "not_required_synthetic")
                fixture_path = _FIXTURE_ROOT / item["file"]
                self.assertTrue(fixture_path.exists())
                self.assertEqual(item["fixture_content_hash"], _sha256(fixture_path))
                text = fixture_path.read_text(encoding="utf-8")
                self.assertIn("合成测试病例", text)
                self.assertNotRegex(text, re.compile(r"\b\d{17}[\dXx]\b"))
                self.assertNotRegex(text, re.compile(r"1[3-9]\d{9}"))
                self.assertNotIn("患者姓名", text)
                self.assertNotIn("身份证", text)
                self.assertNotIn("医保号", text)
                self.assertNotIn("住院号", text)
                self.assertNotIn("住址", text)

        self.assertEqual(len(fixture_ids), len(manifest["fixtures"]))
        self.assertGreaterEqual(len(fixture_ids), 8)

    def test_fixture_set_covers_required_scenarios_and_anchors_exist(self) -> None:
        manifest = self._manifest()
        all_tags = set()
        page_layers = set()

        for item in manifest["fixtures"]:
            all_tags.update(item["scenario_tags"])
            page_layers.add(item["page_layer"])
            text = (_FIXTURE_ROOT / item["file"]).read_text(encoding="utf-8")
            anchors = item.get("expected_evidence_anchors") or []
            self.assertTrue(anchors, item["fixture_id"])
            for anchor in anchors:
                with self.subTest(fixture_id=item["fixture_id"], anchor_id=anchor["anchor_id"]):
                    self.assertIn(anchor["source_anchor"], text)
                    self.assertIn(".", anchor["fact_ref"])
                    self.assertGreaterEqual(int(anchor["page_no"]), 1)
                    self.assertTrue(anchor["section_id"])

        self.assertTrue({"short", "regular", "long"}.issubset(page_layers))
        self.assertIn("complete_inpatient", all_tags)
        self.assertIn("missing_admission_record", all_tags)
        self.assertIn("surgery", all_tags)
        self.assertIn("anesthesia", all_tags)
        self.assertIn("transfusion", all_tags)
        self.assertIn("death", all_tags)
        self.assertIn("critical_rescue", all_tags)
        self.assertIn("ocr_low_quality", all_tags)
        self.assertIn("system_data_requirement", all_tags)

    def test_fixture_fact_coverage_matches_shandong_deterministic_catalog(self) -> None:
        manifest = self._manifest()
        catalog = _load_yaml(_CATALOG_PATH)
        covered = {
            fact_ref
            for item in manifest["fixtures"]
            for fact_ref in item.get("required_fact_coverage", [])
        }
        exceptions = {
            (item["rule_id"], item["fact_ref"])
            for item in manifest.get("coverage_exceptions", [])
        }

        for rule in catalog["rules"]:
            if rule["determinability"] != "pdf_deterministic":
                continue
            for fact_ref in rule["required_facts"]:
                with self.subTest(rule_id=rule["rule_id"], fact_ref=fact_ref):
                    self.assertTrue(
                        fact_ref in covered or (rule["rule_id"], fact_ref) in exceptions,
                        f"{fact_ref} is not covered for {rule['rule_id']}",
                    )

    def test_system_data_gap_fixture_has_needs_system_data_expectation(self) -> None:
        manifest = self._manifest()
        fixture = next(
            item for item in manifest["fixtures"] if item["fixture_id"] == "shandong_system_data_gap_synthetic_v1"
        )
        needs_system_data = fixture["expected_needs_system_data"]
        self.assertEqual(len(needs_system_data), 1)
        self.assertEqual(needs_system_data[0]["rule_id"], "SD-0017")
        self.assertIn("EMR", needs_system_data[0]["rationale"])


if __name__ == "__main__":
    unittest.main()
