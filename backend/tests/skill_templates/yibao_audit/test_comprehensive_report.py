import sys, json
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ._base import SkillTestCase
from . import fixtures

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

    def test_string_policy_basis_does_not_crash_report(self):
        self._setup()
        audit_result = json.loads((self.output / "audit_result.json").read_text())
        audit_result["appeal_items"][0]["policy_basis"] = "地方医保规则：同类型项目不得重复收费"
        (self.output / "audit_result.json").write_text(json.dumps(audit_result, ensure_ascii=False))

        import assemble_comprehensive_report
        self.assertEqual(assemble_comprehensive_report.main(), 0)
        rep = (self.output / "医保综合审核报告.md").read_text()
        self.assertIn("地方医保规则：同类型项目不得重复收费", rep)

    def test_invalid_refuses(self):
        self._setup(valid=False)
        import assemble_comprehensive_report
        self.assertEqual(assemble_comprehensive_report.main(), 1)
        self.assertFalse((self.output / "医保综合审核报告.md").exists())

    def test_external_artifact_failure_refuses_report(self):
        self._setup()
        import assemble_comprehensive_report
        with patch.object(assemble_comprehensive_report, "write_external_result", side_effect=RuntimeError("artifact boom")):
            self.assertEqual(assemble_comprehensive_report.main(), 1)
        report = self.output / "医保综合审核报告.md"
        self.assertFalse(report.exists())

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
        self.assertIn("可按以下方向核实", rep)
        self.assertIn("追溯码", rep)
        self.assertIn("模拟证明材料", rep)
        self.assertIn("真实证据不足，未生成正式申诉依据", rep)
        self.assertNotIn("经核实，", rep)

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

    def test_same_incision_discount_report_overrides_wrong_model_wording(self):
        (self.work / "validation.json").write_text(json.dumps({"valid": True, "errors": []}))
        (self.work / "audit_context.json").write_text(json.dumps({
            "mode": "comprehensive",
            "source_kind": "structured",
        }, ensure_ascii=False))
        (self.work / "notice_points.json").write_text(json.dumps({"points": [{
            "point_id": "P1",
            "raw_text": fixtures.SAME_INCISION_NOTICE,
            "alleged_item": "肠粘连松解术 + 胆囊切除术",
            "alleged_violation_type": "same_incision_discount",
            "involved_items": ["肠粘连松解术", "胆囊切除术"],
        }]}, ensure_ascii=False))
        (self.work / "reconciliation.json").write_text(json.dumps({"checks": [{
            "point_id": "P1",
            "check_id": "P1-same-incision-discount",
            "check_type": "same_incision_discount",
            "discrepancy": True,
            "status": "valid",
            "discount_status": "already_discounted",
            "actual_discount_applied": True,
            "actual_discount_summary": "已按折价收费（主手术全额、至少一个同台手术数量小于1）",
            "involved_items": ["肠粘连松解术", "胆囊切除术"],
            "matched_fee_item_ids": ["FS1", "FS2", "FS3", "FS4"],
            "source_evidence_ids": ["EV-FEE-SURG-ADH"],
            "db_proof": "fee_item 同切口手术收费明细：胆囊切除术 quantity=1.0 amount=1560.0；肠粘连松解术 quantity=0.5 amount=865.0",
            "detail": "通知称同切口同台手术应折价；收费明细显示胆囊切除术 quantity=1.0 amount=1560.0；肠粘连松解术 quantity=0.5 amount=865.0，已体现折价收费",
        }]}, ensure_ascii=False))
        (self.output / "audit_result.json").write_text(json.dumps({
            "mode": "comprehensive",
            "findings": [],
            "appeal_items": [{"point_id": "P1", "alleged_item": "肠粘连松解术",
                              "support_status": "strong_support",
                              "reasoning": "粘连分离是胆囊切除术内涵组成部分，不应单独计收",
                              "suggested_argument": "肠粘连松解术不应单独计收，应予纠正",
                              "evidence": [{"evidence_id": "EV-FEE-SURG-ADH",
                                            "excerpt": "肠粘连松解术",
                                            "location": "fee_item"}]}],
            "reconciliation": [{"point_id": "P1", "check_id": "P1-same-incision-discount",
                                "reasoning": "肠粘连松解术不应单独计收，应予纠正"}],
        }, ensure_ascii=False))
        import assemble_comprehensive_report
        self.assertEqual(assemble_comprehensive_report.main(), 0)
        rep = (self.output / "医保综合审核报告.md").read_text()
        self.assertIn("已体现折价收费", rep)
        self.assertIn("医保初审认定未体现折价收费与实际收费记录不符", rep)
        self.assertNotIn("不应单独计收", rep)
        self.assertNotIn("应予纠正", rep)

    def test_same_incision_discount_does_not_add_generic_simulated_argument(self):
        (self.work / "validation.json").write_text(json.dumps({"valid": True, "errors": []}))
        (self.work / "audit_context.json").write_text(json.dumps({
            "mode": "comprehensive",
            "source_kind": "structured",
        }, ensure_ascii=False))
        (self.work / "notice_points.json").write_text(json.dumps({"points": [{
            "point_id": "P1",
            "raw_text": fixtures.SAME_INCISION_NOTICE,
            "alleged_item": "肠粘连松解术 + 胆囊切除术",
            "alleged_violation_type": "same_incision_discount",
            "involved_items": ["肠粘连松解术", "胆囊切除术"],
        }]}, ensure_ascii=False))
        (self.work / "reconciliation.json").write_text(json.dumps({"checks": [{
            "point_id": "P1",
            "check_id": "P1-same-incision-discount",
            "check_type": "same_incision_discount",
            "discrepancy": True,
            "status": "valid",
            "discount_status": "already_discounted",
            "actual_discount_applied": True,
            "actual_discount_summary": "已按折价收费（主手术全额、至少一个同台手术数量小于1）",
            "involved_items": ["肠粘连松解术", "胆囊切除术"],
            "matched_fee_item_ids": ["FS1", "FS2", "FS3", "FS4"],
            "source_evidence_ids": ["EV-FEE-SURG-ADH"],
            "db_proof": "fee_item 同切口手术收费明细：胆囊切除术 quantity=1.0 amount=1560.0；肠粘连松解术 quantity=0.5 amount=865.0",
            "detail": "通知称同切口同台手术应折价；收费明细显示胆囊切除术 quantity=1.0 amount=1560.0；肠粘连松解术 quantity=0.5 amount=865.0，已体现折价收费",
        }]}, ensure_ascii=False))
        (self.output / "audit_result.json").write_text(json.dumps({
            "mode": "comprehensive",
            "findings": [],
            "appeal_items": [{"point_id": "P1", "alleged_item": "肠粘连松解术",
                              "support_status": "insufficient_info",
                              "reasoning": "未找到可直接引用证据",
                              "suggested_argument": "不生成正式申诉依据",
                              "evidence": []}],
            "reconciliation": [],
        }, ensure_ascii=False))
        import assemble_comprehensive_report
        self.assertEqual(assemble_comprehensive_report.main(), 0)
        rep = (self.output / "医保综合审核报告.md").read_text()
        self.assertIn("已体现折价收费", rep)
        self.assertIn("医保初审认定未体现折价收费与实际收费记录不符", rep)
        self.assertNotIn("模拟申诉理由，仅供医生训练/参考", rep)
