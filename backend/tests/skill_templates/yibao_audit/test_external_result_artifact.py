import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ._base import SkillTestCase  # noqa: E402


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
        self.assertIsNone(item["suggested_argument"])
        self.assertIn("可按以下方向核实", item["simulated_argument"])
        self.assertIn("SIMULATED_ARGUMENT_PRESENT", [warning["code"] for warning in artifact["warnings"]])

    def test_partial_support_backfills_missing_suggested_argument(self):
        (self.work / "validation.json").write_text(json.dumps({"valid": True, "errors": []}))
        (self.work / "audit_context.json").write_text(json.dumps({
            "mode": "comprehensive",
            "source_kind": "structured",
        }, ensure_ascii=False))
        (self.work / "notice_points.json").write_text(json.dumps({"points": [{
            "point_id": "P1",
            "alleged_item": "重组人碱性成纤维细胞生长因子",
            "raw_text": "重组人碱性成纤维细胞生长因子限Ⅱ度烧伤。",
        }]}, ensure_ascii=False))
        (self.work / "reconciliation.json").write_text(json.dumps({"checks": []}, ensure_ascii=False))
        (self.output / "audit_result.json").write_text(json.dumps({
            "mode": "comprehensive",
            "findings": [],
            "appeal_items": [{
                "point_id": "P1",
                "alleged_item": "重组人碱性成纤维细胞生长因子",
                "policy_limit": "限Ⅱ度烧伤",
                "support_status": "partial_support",
                "reasoning": "患者同时存在Ⅱ度烧伤成分，但不足以直接推翻违规认定",
                "evidence": [{
                    "evidence_id": "EV-DIAG",
                    "evidence_type": "diagnosis",
                    "excerpt": "诊断；下肢烧伤(三度、二度)",
                }],
            }],
            "reconciliation": [],
        }, ensure_ascii=False))

        import assemble_external_result

        artifact = assemble_external_result.build_external_result("report")
        item = artifact["appeal_items"][0]
        self.assertFalse(item["simulated"])
        self.assertIsNotNone(item["suggested_argument"])
        self.assertIn("限Ⅱ度烧伤", item["suggested_argument"])
        self.assertIn("补充申诉依据", item["suggested_argument"])

    def test_appeal_item_uses_nested_evaluation_status_and_strategy(self):
        (self.work / "validation.json").write_text(json.dumps({"valid": True, "errors": []}))
        (self.work / "audit_context.json").write_text(json.dumps({
            "mode": "comprehensive",
            "source_kind": "structured",
        }, ensure_ascii=False))
        (self.work / "notice_points.json").write_text(json.dumps({"points": [{
            "point_id": "P1",
            "alleged_item": "贝米肝素钠注射液",
            "raw_text": "儿童禁用药品贝米肝素钠注射液。",
        }]}, ensure_ascii=False))
        (self.work / "reconciliation.json").write_text(json.dumps({"checks": [{
            "point_id": "P1",
            "check_id": "P1-existence",
            "check_type": "existence",
            "discrepancy": True,
            "status": "valid",
            "detail": "认定项目在收费明细中不存在",
            "db_proof": "fee_item LIKE 贝米肝素钠注射液 -> 0",
        }]}, ensure_ascii=False))
        (self.output / "audit_result.json").write_text(json.dumps({
            "mode": "comprehensive",
            "findings": [],
            "appeal_items": [{
                "point_id": "P1",
                "target_item": "贝米肝素钠注射液",
                "evaluation": {
                    "status": "strong_support",
                    "reasoning": "医嘱已取消且无收费。",
                },
                "appeal_strategy": {
                    "suggested_argument": "该药品未实际收费，请予撤销违规认定。",
                },
                "evidence": [{
                    "evidence_id": "EV-ORDER",
                    "evidence_type": "order",
                    "source": "structured",
                    "source_table": "order_item",
                    "excerpt": "医嘱状态为已取消，未实际收费。",
                }],
            }],
            "reconciliation": [],
        }, ensure_ascii=False))

        import assemble_external_result

        artifact = assemble_external_result.build_external_result("report")
        item = artifact["appeal_items"][0]
        self.assertEqual(item["support_status"], "strong_support")
        self.assertEqual(item["suggested_argument"], "该药品未实际收费，请予撤销违规认定。")
        self.assertIn("医嘱已取消", item["reasoning"])

    def test_reconciliation_absence_proof_promotes_insufficient_info_to_support(self):
        (self.work / "validation.json").write_text(json.dumps({"valid": True, "errors": []}))
        (self.work / "audit_context.json").write_text(json.dumps({
            "mode": "comprehensive",
            "source_kind": "structured",
        }, ensure_ascii=False))
        (self.work / "notice_points.json").write_text(json.dumps({"points": [{
            "point_id": "P1",
            "alleged_item": "贝米肝素钠注射液",
            "raw_text": "儿童禁用药品贝米肝素钠注射液。",
        }]}, ensure_ascii=False))
        (self.work / "reconciliation.json").write_text(json.dumps({"checks": [{
            "point_id": "P1",
            "check_id": "P1-existence",
            "check_type": "existence",
            "discrepancy": True,
            "status": "valid",
            "absence_checked": True,
            "detail": "认定项目在病历中不存在（贝米肝素钠注射液）",
            "db_proof": "fee_item WHERE item_name LIKE '%贝米肝素钠注射液%' AND refund_flag=0 → 0 行",
        }]}, ensure_ascii=False))
        (self.output / "audit_result.json").write_text(json.dumps({
            "mode": "comprehensive",
            "findings": [],
            "appeal_items": [{
                "point_id": "P1",
                "alleged_item": "贝米肝素钠注射液",
                "verdict": "insufficient_info",
                "rationale": "模型未能自行形成申诉结论。",
                "evidence": [],
            }],
            "reconciliation": [],
        }, ensure_ascii=False))

        import assemble_external_result

        artifact = assemble_external_result.build_external_result("report")
        item = artifact["appeal_items"][0]
        self.assertEqual(item["support_status"], "strong_support")
        self.assertIn("P1-existence", item["evidence_ids"])
        self.assertIn("0 行", item["evidence"][0]["excerpt"])
        self.assertIn("现有证据支持申诉", item["suggested_argument"])

    def test_missing_drug_policy_rule_does_not_promote_to_support(self):
        (self.work / "validation.json").write_text(json.dumps({"valid": True, "errors": []}))
        (self.work / "audit_context.json").write_text(json.dumps({
            "mode": "comprehensive",
            "source_kind": "structured",
        }, ensure_ascii=False))
        (self.work / "notice_points.json").write_text(json.dumps({"points": [{
            "point_id": "P1",
            "alleged_item": "氨糖美辛肠溶片",
            "alleged_violation_type": "药品儿童禁用",
            "raw_text": "儿童禁用的药品氨糖美辛肠溶片。",
        }]}, ensure_ascii=False))
        (self.work / "reconciliation.json").write_text(json.dumps({"checks": [{
            "point_id": "P1",
            "check_id": "P1-rule",
            "check_type": "rule_applicability",
            "discrepancy": False,
            "status": "valid",
            "rule_applicability_status": "needs_review",
            "rule_id": None,
            "db_proof": "applicable_rules(DRUG-AMX,药品儿童禁用) → 0 条规则",
            "detail": "本地规则库未命中该药品禁用依据，需补充说明书或医保规则",
        }]}, ensure_ascii=False))
        (self.output / "audit_result.json").write_text(json.dumps({
            "mode": "comprehensive",
            "findings": [],
            "appeal_items": [{
                "point_id": "P1",
                "alleged_item": "氨糖美辛肠溶片",
                "support_status": "insufficient_info",
                "reasoning": "缺少药品禁用依据。",
                "evidence": [],
            }],
            "reconciliation": [],
        }, ensure_ascii=False))

        import assemble_external_result

        artifact = assemble_external_result.build_external_result("report")
        item = artifact["appeal_items"][0]
        self.assertEqual(item["support_status"], "insufficient_info")
        self.assertIsNone(item["suggested_argument"])
        self.assertIn("药品说明书、医保药品目录或限制用药规则依据", item["required_materials"])

    def test_count_without_policy_basis_does_not_promote_to_strong_support(self):
        (self.work / "validation.json").write_text(json.dumps({"valid": True, "errors": []}))
        (self.work / "audit_context.json").write_text(json.dumps({
            "mode": "comprehensive",
            "source_kind": "structured",
        }, ensure_ascii=False))
        (self.work / "notice_points.json").write_text(json.dumps({"points": [{
            "point_id": "P1",
            "alleged_item": "住院诊查费（普通）",
            "raw_text": "住院诊查费（普通）实际开具6次，其上限为5次。",
        }]}, ensure_ascii=False))
        (self.work / "reconciliation.json").write_text(json.dumps({"checks": [{
            "point_id": "P1",
            "check_id": "P1-count",
            "check_type": "count",
            "discrepancy": True,
            "status": "valid",
            "claimed_count": 5,
            "actual_count": 6,
            "policy_limit_count": 5,
            "policy_basis_status": "basis_missing",
            "detail": "住院诊查费（普通）实际开具6次；但本地规则库未命中上限5次政策依据",
            "db_proof": "count(住院诊查费)=6; policy_limit=5; basis_missing",
        }]}, ensure_ascii=False))
        (self.output / "audit_result.json").write_text(json.dumps({
            "mode": "comprehensive",
            "findings": [],
            "appeal_items": [{
                "point_id": "P1",
                "alleged_item": "住院诊查费（普通）",
                "support_status": "insufficient_info",
                "reasoning": "",
                "evidence": [],
            }],
            "reconciliation": [],
        }, ensure_ascii=False))

        import assemble_external_result

        artifact = assemble_external_result.build_external_result("report")
        item = artifact["appeal_items"][0]
        self.assertEqual(item["support_status"], "insufficient_info")
        self.assertIn("上限5次政策依据", item["reasoning"])
        self.assertIn("P1-count", item["evidence_ids"])

    def test_charge_summary_discrepancy_does_not_hide_count_support_check(self):
        (self.work / "validation.json").write_text(json.dumps({"valid": True, "errors": []}))
        (self.work / "audit_context.json").write_text(json.dumps({
            "mode": "comprehensive",
            "source_kind": "structured",
        }, ensure_ascii=False))
        (self.work / "notice_points.json").write_text(json.dumps({"points": [{
            "point_id": "P1",
            "alleged_item": "住院诊查费（普通）",
            "raw_text": "住院诊查费（普通）实际开具6次，其上限为5次。",
        }]}, ensure_ascii=False))
        (self.work / "reconciliation.json").write_text(json.dumps({"checks": [
            {
                "point_id": "P1",
                "check_id": "P1-charge-summary",
                "check_type": "charge_summary",
                "discrepancy": True,
                "status": "valid",
                "detail": "住院诊查费收费汇总：正向金额60，负向金额-60，最终净额0",
                "db_proof": "fee_item signed amount summary: net=0",
            },
            {
                "point_id": "P1",
                "check_id": "P1-count",
                "check_type": "count",
                "discrepancy": True,
                "status": "valid",
                "claimed_count": 5,
                "actual_count": 6,
                "policy_limit_count": 5,
                "policy_basis_status": "basis_found",
                "detail": "通知称上限5次，病历6次，本地规则库已命中依据",
                "db_proof": "count(住院诊查费)=6; policy_limit=5; basis_found",
            },
        ]}, ensure_ascii=False))
        (self.output / "audit_result.json").write_text(json.dumps({
            "mode": "comprehensive",
            "findings": [],
            "appeal_items": [{
                "point_id": "P1",
                "alleged_item": "住院诊查费（普通）",
                "support_status": "insufficient_info",
                "reasoning": "",
                "evidence": [],
            }],
            "reconciliation": [],
        }, ensure_ascii=False))

        import assemble_external_result

        artifact = assemble_external_result.build_external_result("report")
        item = artifact["appeal_items"][0]
        self.assertEqual(item["support_status"], "strong_support")
        self.assertIn("本地规则库已命中依据", item["reasoning"])

    def test_non_discrepant_count_policy_detail_beats_existence_fallback(self):
        (self.work / "validation.json").write_text(json.dumps({"valid": True, "errors": []}))
        (self.work / "audit_context.json").write_text(json.dumps({
            "mode": "comprehensive",
            "source_kind": "structured",
        }, ensure_ascii=False))
        (self.work / "notice_points.json").write_text(json.dumps({"points": [{
            "point_id": "P1",
            "alleged_item": "住院诊查费（普通）",
            "raw_text": "住院诊查费（普通）实际开具6次，其上限为5次。",
        }]}, ensure_ascii=False))
        (self.work / "reconciliation.json").write_text(json.dumps({"checks": [
            {
                "point_id": "P1",
                "check_id": "P1-existence",
                "check_type": "existence",
                "discrepancy": False,
                "status": "valid",
                "detail": "项目存在（住院诊查费（普通））",
            },
            {
                "point_id": "P1",
                "check_id": "P1-count",
                "check_type": "count",
                "discrepancy": False,
                "status": "valid",
                "claimed_count": 6,
                "actual_count": 6,
                "policy_limit_count": 5,
                "policy_basis_status": "basis_missing",
                "detail": "住院诊查费（普通）实际开具6次；但本地规则库未命中上限5次政策依据",
            },
        ]}, ensure_ascii=False))
        (self.output / "audit_result.json").write_text(json.dumps({
            "mode": "comprehensive",
            "findings": [],
            "appeal_items": [{
                "point_id": "P1",
                "alleged_item": "住院诊查费（普通）",
                "support_status": "insufficient_info",
                "evidence": [],
            }],
            "reconciliation": [],
        }, ensure_ascii=False))

        import assemble_external_result

        artifact = assemble_external_result.build_external_result("report")
        item = artifact["appeal_items"][0]
        self.assertIn("上限5次政策依据", item["reasoning"])
        self.assertNotEqual(item["reasoning"], "项目存在（住院诊查费（普通））")

    def test_appeal_conclusion_success_maps_to_strong_support(self):
        (self.work / "validation.json").write_text(json.dumps({"valid": True, "errors": []}))
        (self.work / "audit_context.json").write_text(json.dumps({
            "mode": "comprehensive",
            "source_kind": "structured",
        }, ensure_ascii=False))
        (self.work / "notice_points.json").write_text(json.dumps({"points": [{
            "point_id": "P1",
            "alleged_item": "贝米肝素钠注射液",
            "raw_text": "儿童禁用药品贝米肝素钠注射液。",
        }]}, ensure_ascii=False))
        (self.work / "reconciliation.json").write_text(json.dumps({"checks": [{
            "point_id": "P1",
            "check_id": "P1-existence",
            "check_type": "existence",
            "discrepancy": True,
            "status": "valid",
            "absence_checked": True,
            "detail": "认定项目在病历中不存在（贝米肝素钠注射液）",
            "db_proof": "fee_item WHERE item_name LIKE '%贝米肝素钠注射液%' AND refund_flag=0 → 0 行",
        }]}, ensure_ascii=False))
        (self.output / "audit_result.json").write_text(json.dumps({
            "mode": "comprehensive",
            "findings": [],
            "appeal_items": [{
                "point_id": "P1",
                "appeal_conclusion": "申诉成立",
                "appeal_reason": "违规通知认定的违规事实与实际收费记录不符。",
                "reconciliation_ref": "P1-existence",
                "evidence": [{
                    "evidence_id": "EV-REC-P1",
                    "evidence_type": "fee_item",
                    "excerpt": "fee_item WHERE item_name LIKE '%贝米肝素钠注射液%' AND refund_flag=0 → 0 行",
                }],
            }],
            "reconciliation": [],
        }, ensure_ascii=False))

        import assemble_external_result

        artifact = assemble_external_result.build_external_result("report")
        item = artifact["appeal_items"][0]
        self.assertEqual(item["support_status"], "strong_support")
        self.assertIn("违规事实与实际收费记录不符", item["suggested_argument"])
        self.assertIn("EV-REC-P1", item["evidence_ids"])

    def test_risk_for_appeal_uses_derived_next_action_and_reconciliation_evidence(self):
        (self.work / "validation.json").write_text(json.dumps({"valid": True, "errors": []}))
        (self.work / "audit_context.json").write_text(json.dumps({
            "mode": "comprehensive",
            "source_kind": "structured",
        }, ensure_ascii=False))
        (self.work / "notice_points.json").write_text(json.dumps({"points": [{
            "point_id": "P1",
            "alleged_item": "一级护理-儿童（加收）",
            "raw_text": "患者13岁但开具0~7岁儿童护理加收。",
        }]}, ensure_ascii=False))
        (self.work / "reconciliation.json").write_text(json.dumps({"checks": [{
            "point_id": "P1",
            "check_id": "P1-rule",
            "check_type": "rule_applicability",
            "discrepancy": False,
            "status": "valid",
            "detail": "患者年龄13岁，限制条件为0~7岁，直接申诉风险较高",
            "source_evidence_ids": ["EV-AGE"],
            "source_evidence": [{
                "evidence_id": "EV-AGE",
                "evidence_type": "clinical_note",
                "excerpt": "年龄：13岁9月",
                "source": "reconciliation",
            }],
        }]}, ensure_ascii=False))
        (self.output / "audit_result.json").write_text(json.dumps({
            "mode": "comprehensive",
            "findings": [],
            "appeal_items": [{
                "point_id": "P1",
                "target_item": "一级护理-儿童（加收）",
                "support_status": "risk_for_appeal",
                "description": "患者年龄13岁，项目限制为0~7岁。",
                "evidence": [],
            }],
            "reconciliation": [],
        }, ensure_ascii=False))

        import assemble_external_result

        artifact = assemble_external_result.build_external_result("report")
        item = artifact["appeal_items"][0]
        self.assertEqual(item["support_status"], "risk_for_appeal")
        self.assertIsNone(item["suggested_argument"])
        self.assertIn("不建议直接形成正式申诉", item["next_action"])
        self.assertIn("患者年龄/出生日期证明材料", item["required_materials"])
        self.assertIn("EV-AGE", item["evidence_ids"])
        self.assertEqual(item["evidence"][0]["source"], "reconciliation")

    def test_fully_reversed_charge_summary_softens_risk_for_appeal(self):
        (self.work / "validation.json").write_text(json.dumps({"valid": True, "errors": []}))
        (self.work / "audit_context.json").write_text(json.dumps({
            "mode": "comprehensive",
            "source_kind": "structured",
        }, ensure_ascii=False))
        (self.work / "notice_points.json").write_text(json.dumps({"points": [{
            "point_id": "P1",
            "alleged_item": "Ⅰ级护理-儿童（加收）",
            "raw_text": "患者13岁但开具0~7岁儿童护理加收。",
        }]}, ensure_ascii=False))
        (self.work / "reconciliation.json").write_text(json.dumps({"checks": [
            {
                "point_id": "P1",
                "check_id": "P1-rule",
                "check_type": "rule_applicability",
                "discrepancy": False,
                "status": "valid",
                "detail": "患者年龄13岁，限制条件为0~7岁，直接申诉风险较高",
                "source_evidence": [{"evidence_id": "EV-AGE", "excerpt": "年龄：13岁"}],
            },
            {
                "point_id": "P1",
                "check_id": "P1-charge-summary",
                "check_type": "charge_summary",
                "discrepancy": True,
                "status": "valid",
                "detail": "一级护理-儿童（加收）收费汇总：正向金额24，负向金额-24，最终净额0，正向收费已被负向记录全额冲销",
                "db_proof": "fee_item signed amount summary: net=0",
                "charge_summary": {
                    "reversal_status": "fully_reversed",
                    "positive_amount": 24,
                    "negative_amount": -24,
                    "net_amount": 0,
                },
            },
        ]}, ensure_ascii=False))
        (self.output / "audit_result.json").write_text(json.dumps({
            "mode": "comprehensive",
            "findings": [],
            "appeal_items": [{
                "point_id": "P1",
                "target_item": "Ⅰ级护理-儿童（加收）",
                "support_status": "risk_for_appeal",
                "description": "患者年龄13岁，项目限制为0~7岁。",
                "evidence": [],
            }],
            "reconciliation": [],
        }, ensure_ascii=False))

        import assemble_external_result

        artifact = assemble_external_result.build_external_result("report")
        item = artifact["appeal_items"][0]
        self.assertEqual(item["support_status"], "partial_support")
        self.assertIn("最终净额0", item["reasoning"])
        self.assertIn("P1-charge-summary", item["evidence_ids"])
        self.assertIsNone(item["risk_note"])
        self.assertIn("补充申诉线索", item["next_action"])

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

    def test_external_result_normalizes_model_field_drift(self):
        import assemble_external_result

        (self.work / "validation.json").write_text(json.dumps({"valid": True, "errors": []}))
        (self.work / "audit_context.json").write_text(json.dumps({
            "mode": "comprehensive",
            "source_kind": "structured",
        }, ensure_ascii=False))
        (self.work / "reconciliation.json").write_text(json.dumps({"checks": []}, ensure_ascii=False))
        (self.work / "evaluations.json").write_text(json.dumps({"items": [{
            "mi_code": "011102030010000",
            "item_name": "住院诊查费（普通）",
            "evaluations": [{
                "rule_id": "R-STABLE",
                "violation_type": "超住院天数限定",
                "layer": "deterministic",
                "status": "needs_review",
                "observed": 10,
                "threshold": 9,
                "detail": "需人工复核计费天数",
                "basis": "规则依据",
            }],
        }]}, ensure_ascii=False))
        (self.work / "evidence_candidates.json").write_text(json.dumps({"items": [{
            "mi_code": "011102030010000",
            "item_name": "住院诊查费（普通）",
            "candidates": [{
                "evidence_id": "EV-FEE-STABLE",
                "evidence_type": "fee_item",
                "location": "fee_item:EV-FEE-STABLE",
                "excerpt": "费用；住院诊查费",
            }],
        }], "appeal_items": []}, ensure_ascii=False))

        (self.work / "notice_points.json").write_text(json.dumps({"points": [{
            "point_id": "drug_indication_bFGF",
            "notice_text": "药品超出医保限定支付范围。",
            "dispute_label": "药品超限定支付范围",
            "matched_items": ["XD03-505-2025"],
            "keywords": ["生长因子"],
        }]}, ensure_ascii=False))
        (self.output / "audit_result.json").write_text(json.dumps({
            "mode": "comprehensive",
            "findings": [{
                "item_id": "drug_indication_bFGF",
                "item_name": "外用重组人碱性成纤维细胞生长因子",
                "mi_code": "XD03-505-2025",
                "violation_type": "药品限适应症",
                "support_status": "compliant",
                "reasoning": "包含二度烧伤诊断",
                "evidence": [],
            }],
            "appeal_items": [{
                "point_id": "drug_indication_bFGF",
                "alleged_item": "外用重组人碱性成纤维细胞生长因子",
                "support_status": "strong_support",
                "reasoning": "包含二度烧伤诊断",
                "suggested_argument": "申请复核",
                "policy_basis": {"rule_id": "国家医保药品目录", "basis": "限Ⅱ度烧伤"},
                "evidence": [{"evidence_id": "EV-DIAG", "excerpt": "下肢烧伤(三度、二度)"}],
            }],
            "reconciliation": [],
        }, ensure_ascii=False))
        first = assemble_external_result.build_external_result("report")

        (self.work / "notice_points.json").write_text(json.dumps({"points": [{
            "point_id": "A1",
            "raw_text": "违规描述：药品超出医保限定支付范围。",
            "alleged_item": "外用重组人碱性成纤维细胞生长因子",
            "alleged_violation_type": "药品限适应症",
            "note": "手动识别",
        }]}, ensure_ascii=False))
        (self.output / "audit_result.json").write_text(json.dumps({
            "mode": "comprehensive",
            "findings": [{
                "point_id": "F1",
                "item_code": "011102030010000",
                "item_name": "住院诊查费（普通）",
                "category": "deterministic_self_check",
                "determination": "insufficient_info",
                "support_status": "insufficient_info",
                "note": "需人工复核",
                "evidence": [{
                    "evidence_id": "EV-FEE",
                    "evidence_type": "fee_item",
                    "excerpt": "费用；住院诊查费",
                    "location": "fee_item:EV-FEE",
                }],
            }],
            "appeal_items": [{
                "point_id": "A1",
                "alleged_item": "外用重组人碱性成纤维细胞生长因子",
                "support_status": "strong_support",
                "evidence": [{"evidence_id": "EV-DIAG", "excerpt": "下肢烧伤(三度、二度)"}],
            }],
            "reconciliation": [],
        }, ensure_ascii=False))
        second = assemble_external_result.build_external_result("report")

        self.assertEqual(set(first["notice_points"][0].keys()), set(second["notice_points"][0].keys()))
        self.assertEqual(set(first["findings"][0].keys()), set(second["findings"][0].keys()))
        self.assertEqual(set(first["appeal_items"][0].keys()), set(second["appeal_items"][0].keys()))
        self.assertEqual(first["findings"], second["findings"])
        self.assertEqual(first["findings"][0]["item_code"], "011102030010000")
        self.assertEqual(first["findings"][0]["support_status"], "insufficient_info")
        self.assertEqual(second["appeal_items"][0]["policy_basis"], {"rule_id": None, "basis": None})
        self.assertIsNotNone(second["appeal_items"][0]["suggested_argument"])
        self.assertIn("现有证据支持申诉", second["appeal_items"][0]["suggested_argument"])
        self.assertIn("evidence", second["appeal_items"][0])
