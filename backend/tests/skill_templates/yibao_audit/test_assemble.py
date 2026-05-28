import sys, json
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _base import SkillTestCase

class TestAssemble(SkillTestCase):
    def _setup_result(self, valid=True):
        (self.work / "validation.json").write_text(json.dumps({"valid": valid, "errors": []}))
        (self.output / "audit_result.json").write_text(json.dumps({
            "mode": "self_audit", "findings": [
                {"item_id": "X1", "mi_code": "P-OVER", "item_name": "超限检查项目",
                 "violation_type": "医疗服务项目限定单价收费", "support_status": "confirmed_violation",
                 "rule_id": "R-POVER", "basis": "依据A", "observed": 300.0, "threshold": 240.0,
                 "evidence": [{"evidence_id": "EV-FEE-FX-POVER", "excerpt": "费用；超限检查项目", "location": "fee_item"}],
                 "reasoning": "单价 300 超限价 240", "suggested_argument": "建议核减至限价"}]}, ensure_ascii=False))

    def test_report_generated(self):
        self._setup_result()
        import assemble_self_audit_report
        self.assertEqual(assemble_self_audit_report.main(), 0)
        report = (self.output / "医保自查报告.md").read_text()
        self.assertIn("超限检查项目", report)
        self.assertIn("confirmed_violation", report)
        self.assertIn("R-POVER", report)   # 规则依据须展示
        self.assertIn("依据A", report)

    def test_invalid_refuses(self):
        self._setup_result(valid=False)
        import assemble_self_audit_report
        self.assertEqual(assemble_self_audit_report.main(), 1)
        self.assertFalse((self.output / "医保自查报告.md").exists())

    def test_report_survives_external_artifact_failure(self):
        self._setup_result()
        import assemble_self_audit_report
        with patch.object(assemble_self_audit_report, "write_external_result", side_effect=RuntimeError("artifact boom")):
            self.assertEqual(assemble_self_audit_report.main(), 0)
        report = self.output / "医保自查报告.md"
        self.assertTrue(report.exists())
        self.assertIn("超限检查项目", report.read_text())
