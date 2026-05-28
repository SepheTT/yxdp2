import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _base import SkillTestCase  # noqa: E402


class TestExternalResultArtifact(SkillTestCase):
    def test_comprehensive_report_writes_structured_external_artifact(self):
        (self.work / "validation.json").write_text(json.dumps({"valid": True, "errors": []}))
        (self.work / "audit_context.json").write_text(json.dumps({
            "mode": "comprehensive",
            "source_kind": "structured",
            "encounter_id": "ENC1",
            "demographics": {"name": "张某", "age": 72},
            "region": "371500",
        }, ensure_ascii=False))
        (self.work / "notice_points.json").write_text(json.dumps({"points": [{
            "point_id": "P1",
            "alleged_item": "重复收费项目",
            "raw_text": "重复收费项目多次计费。",
        }]}, ensure_ascii=False))
        (self.work / "reconciliation.json").write_text(json.dumps({"checks": [{
            "point_id": "P1",
            "check_id": "P1-count",
            "check_type": "count",
            "discrepancy": True,
            "status": "valid",
            "claimed_count": 10,
            "actual_count": 3,
            "source_evidence_ids": ["EV-1"],
        }]}, ensure_ascii=False))
        (self.work / "evidence_candidates.json").write_text(json.dumps({
            "appeal_items": [{"point_id": "P1", "evidence_id": "EV-1", "text": "重复收费项目当日3次"}]
        }, ensure_ascii=False))
        (self.output / "audit_result.json").write_text(json.dumps({
            "mode": "comprehensive",
            "findings": [],
            "appeal_items": [{
                "point_id": "P1",
                "alleged_item": "重复收费项目",
                "support_status": "strong_support",
                "reasoning": "病历显示当日仅3次",
                "suggested_argument": "应按实际3次核定",
                "evidence": [{"evidence_id": "EV-1", "excerpt": "重复收费项目", "location": "fee_item"}],
            }],
            "reconciliation": [{"point_id": "P1", "check_id": "P1-count", "reasoning": "通知称10次实际3次"}],
        }, ensure_ascii=False))

        import assemble_comprehensive_report

        self.assertEqual(assemble_comprehensive_report.main(), 0)
        artifact = json.loads((self.output / "yibao_appeal_result.json").read_text())
        self.assertEqual(artifact["schema_version"], "yibao_appeal_result/v1")
        self.assertEqual(artifact["mode"], "comprehensive")
        self.assertIn("report_markdown", artifact)
        self.assertEqual(artifact["appeal_items"][0]["suggested_argument"], "应按实际3次核定")
        self.assertEqual(artifact["appeal_items"][0]["evidence_ids"], ["EV-1"])
        self.assertEqual(artifact["evidence"][0]["evidence_id"], "EV-1")
        self.assertEqual(artifact["reconciliation"][0]["actual_count"], 3)

    def test_simulated_argument_is_isolated_from_suggested_argument(self):
        (self.work / "validation.json").write_text(json.dumps({"valid": True, "errors": []}))
        (self.work / "audit_context.json").write_text(json.dumps({
            "mode": "appeal_text",
            "source_kind": "text",
        }, ensure_ascii=False))
        (self.work / "notice_points.json").write_text(json.dumps({"points": [{
            "point_id": "P1",
            "alleged_item": "甲磺酸倍他司汀片",
            "raw_text": "甲磺酸倍他司汀片追溯码未及时上传。",
            "alleged_violation_type": "追溯码上传不规范",
        }]}, ensure_ascii=False))
        (self.work / "reconciliation.json").write_text(json.dumps({"checks": []}, ensure_ascii=False))
        (self.output / "audit_result.json").write_text(json.dumps({
            "mode": "appeal_text",
            "findings": [],
            "appeal_items": [{
                "point_id": "P1",
                "alleged_item": "甲磺酸倍他司汀片",
                "support_status": "insufficient_info",
                "reasoning": "未找到可直接引用证据",
                "suggested_argument": "不生成正式申诉依据",
                "evidence": [],
            }],
            "reconciliation": [],
        }, ensure_ascii=False))

        import assemble_comprehensive_report

        self.assertEqual(assemble_comprehensive_report.main(), 0)
        artifact = json.loads((self.output / "yibao_appeal_result.json").read_text())
        self.assertEqual(artifact["source_kind"], "text")
        item = artifact["appeal_items"][0]
        self.assertTrue(item["simulated"])
        self.assertNotIn("suggested_argument", item)
        self.assertIn("可按以下方向核实", item["simulated_argument"])
        self.assertIn("SIMULATED_ARGUMENT_PRESENT", [warning["code"] for warning in artifact["warnings"]])

    def test_same_incision_discount_external_artifact_uses_authoritative_wording(self):
        (self.work / "validation.json").write_text(json.dumps({"valid": True, "errors": []}))
        (self.work / "audit_context.json").write_text(json.dumps({
            "mode": "comprehensive",
            "source_kind": "structured",
        }, ensure_ascii=False))
        (self.work / "notice_points.json").write_text(json.dumps({"points": [{
            "point_id": "P1",
            "alleged_item": "肠粘连松解术 + 胆囊切除术",
            "alleged_violation_type": "same_incision_discount",
        }]}, ensure_ascii=False))
        (self.work / "reconciliation.json").write_text(json.dumps({"checks": [{
            "point_id": "P1",
            "check_id": "P1-same-incision-discount",
            "check_type": "same_incision_discount",
            "discrepancy": True,
            "status": "valid",
            "discount_status": "already_discounted",
            "actual_discount_summary": "已按折价收费",
            "detail": "通知称同切口同台手术应折价；收费明细显示已体现折价收费",
            "source_evidence_ids": ["EV-FEE-SURG"],
        }]}, ensure_ascii=False))
        (self.output / "audit_result.json").write_text(json.dumps({
            "mode": "comprehensive",
            "findings": [],
            "appeal_items": [{
                "point_id": "P1",
                "alleged_item": "肠粘连松解术",
                "support_status": "strong_support",
                "reasoning": "粘连分离是胆囊切除术内涵，不应单独计收",
                "suggested_argument": "肠粘连松解术不应单独计收，应予纠正",
                "evidence": [{"evidence_id": "EV-FEE-SURG", "excerpt": "肠粘连松解术"}],
            }],
            "reconciliation": [],
        }, ensure_ascii=False))

        import assemble_comprehensive_report

        self.assertEqual(assemble_comprehensive_report.main(), 0)
        artifact = json.loads((self.output / "yibao_appeal_result.json").read_text())
        item = artifact["appeal_items"][0]
        self.assertIn("已体现折价收费", item["suggested_argument"])
        self.assertIn("初审认定未体现折价收费与实际收费记录不符", item["suggested_argument"])
        self.assertNotIn("不应单独计收", item["suggested_argument"])

    def test_empty_business_result_refuses_success_artifact(self):
        (self.work / "validation.json").write_text(json.dumps({"valid": True, "errors": []}))
        (self.output / "audit_result.json").write_text(json.dumps({
            "mode": "comprehensive",
            "findings": [],
            "appeal_items": [],
            "reconciliation": [],
        }, ensure_ascii=False))

        import assemble_external_result

        with self.assertRaises(RuntimeError):
            assemble_external_result.write_external_result("")
        self.assertFalse((self.output / "yibao_appeal_result.json").exists())
