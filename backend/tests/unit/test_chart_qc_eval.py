from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


_BACKEND_DIR = Path(__file__).resolve().parents[2]
_MANIFEST = _BACKEND_DIR / "tests" / "fixtures" / "chart_qc_eval" / "sample_manifest.json"
_FIELD_MANIFEST = _BACKEND_DIR / "tests" / "fixtures" / "chart_qc_field_eval" / "sample_manifest.json"


class ChartQcEvaluationTests(unittest.TestCase):
    def test_chart_qc_regression_report_is_green(self) -> None:
        from scripts.eval_chart_qc_regression import run_evaluation

        report = run_evaluation(_MANIFEST)

        self.assertGreaterEqual(report["sample_count"], 2)
        self.assertEqual(report["failed_count"], 0)
        self.assertGreaterEqual(report["citation_rule_count"], 5)
        self.assertTrue(all(item["passed"] for item in report["samples"]))

    def test_chart_qc_field_hint_regression_is_green(self) -> None:
        from scripts.eval_chart_qc_field_hints import run_evaluation

        report = run_evaluation(_FIELD_MANIFEST)

        self.assertGreaterEqual(report["sample_count"], 2)
        self.assertEqual(report["failed_count"], 0)
        self.assertTrue(all(item["passed"] for item in report["samples"]))


if __name__ == "__main__":
    unittest.main()
