from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
PARSER = ROOT / "storage" / "skill-templates" / "ppi-prescription-table-review-v1" / "scripts" / "parse_ppi_prescriptions.py"


class TestPpiPrescriptionTableReviewV3Parser(unittest.TestCase):
    def _run_parser(self, csv_text: str) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            input_path = Path(tmp) / "input.csv"
            output_path = Path(tmp) / "result.json"
            input_path.write_text(csv_text, encoding="utf-8")
            subprocess.run(
                [sys.executable, str(PARSER), "--input", str(input_path), "--output", str(output_path)],
                cwd=ROOT,
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            return json.loads(output_path.read_text(encoding="utf-8"))

    def test_esomeprazole_clopidogrel_reason_uses_specific_alias(self):
        result = self._run_parser(
            """序号,处方日期,处方号,患者ID,性别,年龄,科室,医生工号,诊断,通用名称,抗菌药等级,规格,数量,包装,剂量,给药频次,给药途径,金额（元）
1,2026-01-01,P1,patient1,男,66岁,心内科,doctor1,冠心病,艾司奥美拉唑镁肠溶片,,,,,20mg,qd,口服,10
,,,,,,,,,氯吡格雷片,,,,,75mg,qd,口服,20
"""
        )

        self.assertEqual(result["overall_status"], "suspected_inappropriate")
        rx = result["prescriptions"][0]
        self.assertEqual(rx["status"], "suspected_inappropriate")
        ddi = next(
            flag
            for flag in rx["flags"]
            if flag.get("rule_id") == "omeprazole_or_esomeprazole_with_clopidogrel"
        )
        self.assertEqual(ddi["status"], "suspected_inappropriate")
        self.assertIn("艾司奥美拉唑", ddi["reason"])
        self.assertNotIn("奥美拉唑、艾司奥美拉唑", ddi["reason"])
        self.assertTrue(ddi["pharmacist_confirmation_required"])

    def test_suspected_status_is_not_hidden_by_insufficient_info(self):
        result = self._run_parser(
            """序号,处方日期,处方号,患者ID,性别,年龄,科室,医生工号,诊断,通用名称,抗菌药等级,规格,数量,包装,剂量,给药频次,给药途径,金额（元）
1,2026-01-01,P2,patient2,男,55岁,心内科,doctor2,,艾司奥美拉唑镁肠溶片,,,,,20mg,qd,口服,10
,,,,,,,,,氯吡格雷片,,,,,75mg,qd,口服,20
"""
        )

        rx = result["prescriptions"][0]
        self.assertEqual(result["overall_status"], "suspected_inappropriate")
        self.assertEqual(rx["status"], "suspected_inappropriate")
        self.assertIn("missing_required_prescription_field", {flag["code"] for flag in rx["flags"]})
        self.assertIn(
            "omeprazole_or_esomeprazole_with_clopidogrel",
            {flag.get("rule_id") for flag in rx["flags"]},
        )


if __name__ == "__main__":
    unittest.main()
