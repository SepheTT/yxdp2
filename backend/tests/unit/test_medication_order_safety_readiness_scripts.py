from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.measure_pharmacy_l1_v0_proxy import measure_patient_facts_rows, render_markdown  # noqa: E402
from scripts.medication_order_safety_pilot_run_closure import build_closure_report, render_markdown as render_closure_markdown  # noqa: E402
from scripts.medication_order_safety_pilot_smoke import run_scenarios  # noqa: E402


class PharmacyReadinessScriptTests(unittest.TestCase):
    def test_proxy_measurement_reports_aggregate_launch_fact_coverage(self) -> None:
        rows = [
            {
                "patient_facts_json": json.dumps(
                    {
                        "pharmacy_core": {
                            "patient_basics": {"age_years": 67, "sex": "male", "weight_kg": 70},
                            "medication_orders": [
                                {
                                    "raw_name": "奥美拉唑",
                                    "dose_text": "20mg",
                                    "frequency": "bid",
                                    "route": "口服",
                                    "source_refs": [{"quote": "医嘱证据"}],
                                }
                            ],
                            "key_labs": [
                                {
                                    "name": "肌酐",
                                    "value": "120",
                                    "unit": "umol/L",
                                    "source_refs": [{"quote": "检验证据"}],
                                }
                            ],
                            "missingness": [],
                        }
                    },
                    ensure_ascii=False,
                )
            },
            {
                "patient_facts_json": json.dumps(
                    {
                        "medications": [
                            {"name": "阿司匹林", "dose": "", "frequency": "", "route": "", "source_refs": []}
                        ],
                        "lab_results": [{"item": "ALT", "value": "33", "unit": "U/L"}],
                        "age": None,
                        "sex": "unknown",
                        "weight": None,
                    },
                    ensure_ascii=False,
                )
            },
        ]

        report = measure_patient_facts_rows(rows)

        self.assertEqual(report["cases_scanned"], 2)
        self.assertEqual(report["cases_parsed"], 2)
        self.assertEqual(report["source_modes"], {"legacy_proxy": 1, "pharmacy_core": 1})
        self.assertEqual(report["coverage"]["has_source_backed_complete_order_core"]["cases"], 1)
        self.assertEqual(report["coverage"]["has_renal_lab"]["cases"], 1)
        self.assertEqual(report["coverage"]["has_source_backed_renal_lab"]["cases"], 1)
        self.assertEqual(report["evidence_summary"]["medication_orders_without_source_refs"], 1)

        serialized = json.dumps(report, ensure_ascii=False)
        markdown = render_markdown(report)
        self.assertNotIn("奥美拉唑", serialized)
        self.assertNotIn("阿司匹林", serialized)
        self.assertNotIn("医嘱证据", serialized)
        self.assertNotIn("奥美拉唑", markdown)

    def test_medication_order_safety_synthetic_smoke_scenarios_pass(self) -> None:
        report = run_scenarios(["missing_context", "disallowed_pass", "renal_missingness", "source_backed_issue"])

        self.assertTrue(report["synthetic_no_phi"])
        self.assertTrue(report["passed"], report)
        by_name = {item["scenario"]: item for item in report["scenarios"]}
        self.assertEqual(
            by_name["disallowed_pass"]["actual_status"]["order_core_fields_source_backed"],
            "insufficient_info",
        )
        self.assertEqual(
            by_name["renal_missingness"]["actual_status"]["renal_dose_context_source_backed"],
            "insufficient_info",
        )
        self.assertEqual(
            by_name["source_backed_issue"]["actual_status"]["order_core_fields_source_backed"],
            "issue",
        )

    def test_pilot_run_closure_smoke_without_db(self) -> None:
        report = build_closure_report(execute_db=False)

        self.assertTrue(report["passed"], report)
        self.assertFalse(report["execute_db"])
        self.assertTrue(report["checks"]["product"])
        self.assertTrue(report["checks"]["package"])
        self.assertTrue(report["checks"]["runtime_smoke"])
        self.assertTrue(report["checks"]["db_creation"])
        self.assertTrue(report["product"]["checks"]["support_status_pilot"])
        self.assertTrue(report["product"]["checks"]["dry_run_recommends_pharmacy_contract"])
        self.assertTrue(report["package"]["checks"]["pharmacy_paths_rejected_without_contract"])
        self.assertTrue(report["package"]["checks"]["pharmacy_paths_accepted_with_contract"])
        self.assertTrue(report["package"]["checks"]["allowed_statuses_excludes_ok"])
        self.assertTrue(report["runtime_smoke"]["smoke"]["passed"])

        markdown = render_closure_markdown(report)
        self.assertIn("Pilot Run Closure", markdown)
        self.assertIn("DB creation executed: `False`", markdown)
        self.assertNotIn("synthetic-drug-a", json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
