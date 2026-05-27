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

    def test_insufficient_info_without_evidence_adds_simulated_training_argument(self):
        (self.work / "validation.json").write_text(json.dumps({"valid": True, "errors": []}))
        (self.work / "audit_context.json").write_text(json.dumps({
            "mode": "comprehensive",
            "source_kind": "structured",
        }, ensure_ascii=False))
        (self.work / "notice_points.json").write_text(json.dumps({"points": [{
            "point_id": "P1",
            "raw_text": "甲磺酸倍他司汀片追溯码未及时上传，予以扣款。",
            "alleged_item": "甲磺酸倍他司汀片",
            "alleged_violation_type": "追溯码上传不规范",
        }]}, ensure_ascii=False))
        (self.work / "reconciliation.json").write_text(json.dumps({"checks": []}, ensure_ascii=False))
        (self.output / "audit_result.json").write_text(json.dumps({
            "mode": "comprehensive",
            "findings": [{"item_id": "F1", "item_name": "彩超心脏",
                          "violation_type": "医疗服务项目限定单价收费",
                          "support_status": "compliant", "evidence": []}],
            "appeal_items": [{"point_id": "P1", "alleged_item": "甲磺酸倍他司汀片",
                              "support_status": "insufficient_info",
                              "reasoning": "未找到可直接引用证据",
                              "suggested_argument": "不生成正式申诉依据",
                              "evidence": []}],
            "reconciliation": [],
        }, ensure_ascii=False))
        import assemble_comprehensive_report
        self.assertEqual(assemble_comprehensive_report.main(), 0)
        rep = (self.output / "医保综合审核报告.md").read_text()
        self.assertIn("未找到可直接引用证据", rep)
        self.assertIn("模拟申诉理由，仅供医生训练/参考，不代表已核实事实", rep)
        self.assertIn("追溯码", rep)
        self.assertIn("模拟证明材料", rep)
        self.assertIn("真实证据不足，未生成正式申诉依据", rep)

    def test_simulated_argument_not_rendered_when_real_evidence_exists(self):
        (self.work / "validation.json").write_text(json.dumps({"valid": True, "errors": []}))
        (self.work / "audit_context.json").write_text(json.dumps({
            "mode": "comprehensive",
            "source_kind": "structured",
        }, ensure_ascii=False))
        (self.work / "notice_points.json").write_text(json.dumps({"points": [{
            "point_id": "P1",
            "raw_text": "重复收费项目多次计费，初审认定为重复收费。",
            "alleged_item": "重复收费项目",
            "alleged_violation_type": "重复收费",
        }]}, ensure_ascii=False))
        (self.work / "reconciliation.json").write_text(json.dumps({"checks": []}, ensure_ascii=False))
        (self.output / "audit_result.json").write_text(json.dumps({
            "mode": "comprehensive",
            "findings": [{"item_id": "F1", "item_name": "彩超心脏",
                          "violation_type": "医疗服务项目限定单价收费",
                          "support_status": "compliant", "evidence": []}],
            "appeal_items": [{"point_id": "P1", "alleged_item": "重复收费项目",
                              "support_status": "strong_support",
                              "reasoning": "病历显示当日仅3次",
                              "suggested_argument": "应按实际3次核定",
                              "simulated_argument": {"text": "不应展示的模拟理由"},
                              "evidence": [{"evidence_id": "EV-FEE-FX-RDUP",
                                            "excerpt": "重复收费项目",
                                            "location": "fee_item"}]}],
            "reconciliation": [],
        }, ensure_ascii=False))
        import assemble_comprehensive_report
        self.assertEqual(assemble_comprehensive_report.main(), 0)
        rep = (self.output / "医保综合审核报告.md").read_text()
        self.assertIn("应按实际3次核定", rep)
        self.assertNotIn("不应展示的模拟理由", rep)
        self.assertNotIn("模拟申诉理由，仅供医生训练/参考", rep)
