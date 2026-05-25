import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _base import SkillTestCase

class TestComprehensiveReport(SkillTestCase):
    def _setup(self, valid=True):
        (self.work / "validation.json").write_text(json.dumps({"valid": valid, "errors": []}))
        (self.work / "reconciliation.json").write_text(json.dumps({"checks": [
            {"point_id": "P1", "check_id": "P1-count", "check_type": "count", "discrepancy": True,
             "claimed_count": 10, "actual_count": 3, "count_scope": "per_day", "status": "valid",
             "source_evidence_ids": ["EV-FEE-FX-RDUP"]}]}, ensure_ascii=False))
        (self.output / "audit_result.json").write_text(json.dumps({"mode": "comprehensive",
            "findings": [{"item_id": "F1", "item_name": "彩超心脏", "violation_type": "医疗服务项目限定单价收费",
                          "support_status": "compliant", "evidence": []}],
            "appeal_items": [{"point_id": "P1", "alleged_item": "重复收费项目", "support_status": "strong_support",
                              "reasoning": "病历显示当日仅3次", "suggested_argument": "应按实际3次核定",
                              "evidence": [{"evidence_id": "EV-FEE-FX-RDUP", "excerpt": "重复收费项目", "location": "fee_item"}]}],
            "reconciliation": [{"point_id": "P1", "check_id": "P1-count", "reasoning": "通知称10次实际3次"}]}, ensure_ascii=False))

    def test_report_has_three_sections(self):
        self._setup()
        import assemble_comprehensive_report
        self.assertEqual(assemble_comprehensive_report.main(), 0)
        rep = (self.output / "医保综合审核报告.md").read_text()
        self.assertIn("自查", rep); self.assertIn("申诉", rep); self.assertIn("对账", rep)
        self.assertIn("就诊与数据源概要", rep)      # 第一段：概要
        self.assertIn("通知称10次实际3次", rep)   # 模型叙述
        self.assertIn("10", rep); self.assertIn("3", rep)  # 权威事实
        self.assertIn("EV-FEE-FX-RDUP", rep)       # 对账行展示证据/证明（evidence_id 或 db_proof）

    def test_invalid_refuses(self):
        self._setup(valid=False)
        import assemble_comprehensive_report
        self.assertEqual(assemble_comprehensive_report.main(), 1)
        self.assertFalse((self.output / "医保综合审核报告.md").exists())
