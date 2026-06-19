from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
SKILL_ROOT = ROOT / "storage" / "skill-templates" / "ppi-prescription-table-review-v1"
PARSER = SKILL_ROOT / "scripts" / "parse_ppi_prescriptions.py"
EXPECTED = SKILL_ROOT / "eval" / "expected.json"


class TestPpiPrescriptionTableReviewRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.expected = json.loads(EXPECTED.read_text(encoding="utf-8"))

    def _run_case(self, input_path: Path) -> tuple[dict, str]:
        with tempfile.TemporaryDirectory() as tmp:
            output_path = Path(tmp) / "result.json"
            subprocess.run(
                [sys.executable, str(PARSER), "--input", str(input_path), "--output", str(output_path)],
                cwd=ROOT,
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            text = output_path.read_text(encoding="utf-8")
            return json.loads(text), text

    def test_expected_cases(self):
        self.assertEqual(self.expected["schema_version"], "skill_rule_regression_expected_v1")
        case_ids = [case["case_id"] for case in self.expected["cases"]]
        self.assertEqual(len(case_ids), len(set(case_ids)))

        for case in self.expected["cases"]:
            with self.subTest(case=case["case_id"]):
                result, text = self._run_case(SKILL_ROOT / "eval" / case["input"])
                expected = case["expected"]
                flags = [
                    flag
                    for prescription in result.get("prescriptions", [])
                    for flag in prescription.get("flags", [])
                ]
                flag_codes = {flag.get("code") for flag in flags}
                statuses = {
                    result.get("overall_status"),
                    *(item.get("status") for item in result.get("prescriptions", [])),
                    *(flag.get("status") for flag in flags),
                }

                if "overall_status" in expected:
                    self.assertEqual(result.get("overall_status"), expected["overall_status"])
                for field in expected.get("required_fields", []):
                    self.assertIn(field, result)
                for flag in expected.get("required_flags", []):
                    self.assertIn(flag, flag_codes)
                for flag in expected.get("forbidden_flags", []):
                    self.assertNotIn(flag, flag_codes)
                for status in expected.get("forbidden_statuses", []):
                    self.assertNotIn(status, statuses)
                for status in expected.get("required_prescription_statuses", []):
                    self.assertIn(status, {item.get("status") for item in result.get("prescriptions", [])})
                for key, value in expected.get("required_input_summary", {}).items():
                    self.assertEqual(result.get("input_file_summary", {}).get(key), value, key)
                for pattern in expected.get("forbidden_text_patterns", []):
                    self.assertIsNone(re.search(pattern, text), pattern)

                for flag_code, snippets in expected.get("required_reason_substrings_by_flag", {}).items():
                    matching_reasons = [
                        str(flag.get("reason") or flag.get("message") or "")
                        for flag in flags
                        if flag.get("code") == flag_code
                    ]
                    self.assertTrue(matching_reasons, flag_code)
                    joined = "\n".join(matching_reasons)
                    for snippet in snippets:
                        self.assertIn(snippet, joined)

                for flag_code, snippets in expected.get("forbidden_reason_substrings_by_flag", {}).items():
                    joined = "\n".join(
                        str(flag.get("reason") or flag.get("message") or "")
                        for flag in flags
                        if flag.get("code") == flag_code
                    )
                    for snippet in snippets:
                        self.assertNotIn(snippet, joined)


if __name__ == "__main__":
    unittest.main()
