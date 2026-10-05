import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ._base import SkillTestCase

class TestValidate(SkillTestCase):
    def setUp(self):
        super().setUp()
        import resolve_context; resolve_context.main()

    def _write(self, findings):
        (self.output / "audit_result.json").write_text(
            json.dumps({"mode": "self_audit", "findings": findings}, ensure_ascii=False))

    def test_bound_real_excerpt_passes(self):
        self._write([{"item_id": "X1", "mi_code": "C-CLIN", "violation_type": "过度检查",
                      "support_status": "needs_clinical_review",
                      "evidence": [{"evidence_id": "EV-NOTE-FX-CRP",
                                    "excerpt": "无感染或炎症性疾病普查指征"}]}])
        import validate_result
        self.assertEqual(validate_result.main(), 0)

    def test_work_audit_result_is_normalized_to_output(self):
        (self.output / "audit_result.json").unlink(missing_ok=True)
        (self.work / "audit_result.json").write_text(json.dumps({
            "mode": "self_audit",
            "findings": [{
                "item_id": "X1",
                "mi_code": "C-CLIN",
                "violation_type": "过度检查",
                "support_status": "needs_clinical_review",
                "evidence": [{
                    "evidence_id": "EV-NOTE-FX-CRP",
                    "excerpt": "无感染或炎症性疾病普查指征",
                }],
            }],
        }, ensure_ascii=False))
        import validate_result
        self.assertEqual(validate_result.main(), 0)
        self.assertTrue((self.output / "audit_result.json").exists())

    def test_excerpt_from_wrong_evidence_id_blocked(self):
        # excerpt 文本真实存在，但绑定到不含该文本的 evidence_id
        self._write([{"item_id": "X1", "mi_code": "C-CLIN", "violation_type": "过度检查",
                      "support_status": "strong_support",
                      "evidence": [{"evidence_id": "EV-FEE-FX-RDUP",
                                    "excerpt": "无感染或炎症性疾病普查指征"}]}])
        import validate_result
        self.assertEqual(validate_result.main(), 1)
        v = json.loads((self.work / "validation.json").read_text())
        self.assertTrue(any(e["code"] == "excerpt_not_in_bound_evidence" for e in v["errors"]))

    def test_fabricated_excerpt_blocked(self):
        self._write([{"item_id": "X1", "mi_code": "C-CLIN", "support_status": "strong_support",
                      "evidence": [{"evidence_id": "EV-NOTE-FX-CRP", "excerpt": "完全伪造的不存在文本ZZZ"}]}])
        import validate_result
        self.assertEqual(validate_result.main(), 1)

    def test_confirmed_price_passes(self):
        self._write([{"item_id": "X1", "mi_code": "P-OVER", "violation_type": "医疗服务项目限定单价收费",
                      "support_status": "confirmed_violation", "rule_id": "R-POVER", "basis": "依据A",
                      "observed": 300.0, "threshold": 240.0,
                      "evidence": [{"evidence_id": "EV-FEE-FX-POVER", "excerpt": "超限检查项目"}]}])
        import validate_result
        self.assertEqual(validate_result.main(), 0)

    def test_numeric_recompute_mismatch_blocked(self):
        # rule_id 正确，但 observed 与 db 复算不一致
        self._write([{"item_id": "X1", "mi_code": "P-OVER", "violation_type": "医疗服务项目限定单价收费",
                      "support_status": "confirmed_violation", "rule_id": "R-POVER",
                      "observed": 999.0, "threshold": 240.0,
                      "evidence": [{"evidence_id": "EV-FEE-FX-POVER", "excerpt": "超限检查项目"}]}])
        import validate_result
        self.assertEqual(validate_result.main(), 1)
        v = json.loads((self.work / "validation.json").read_text())
        self.assertTrue(any(e["code"] == "numeric_claim_mismatch" for e in v["errors"]))

    def test_confirmed_missing_or_unknown_rule_id_blocked(self):
        # 无 rule_id
        self._write([{"item_id": "X1", "mi_code": "P-OVER", "violation_type": "医疗服务项目限定单价收费",
                      "support_status": "confirmed_violation", "observed": 300.0, "threshold": 240.0,
                      "evidence": [{"evidence_id": "EV-FEE-FX-POVER", "excerpt": "超限检查项目"}]}])
        import validate_result
        self.assertEqual(validate_result.main(), 1)
        v = json.loads((self.work / "validation.json").read_text())
        self.assertTrue(any(e["code"] == "rule_id_required" for e in v["errors"]))
        # rule_id 不存在（main 每次重读文件，可直接再调）
        self._write([{"item_id": "X2", "mi_code": "P-OVER", "violation_type": "医疗服务项目限定单价收费",
                      "support_status": "confirmed_violation", "rule_id": "NOPE", "observed": 300.0, "threshold": 240.0,
                      "evidence": [{"evidence_id": "EV-FEE-FX-POVER", "excerpt": "超限检查项目"}]}])
        self.assertEqual(validate_result.main(), 1)
        v = json.loads((self.work / "validation.json").read_text())
        self.assertTrue(any(e["code"] == "rule_id_not_found" for e in v["errors"]))

    def test_multi_threshold_confirmed_rejected(self):
        # P-MULTI 同类双阈值(4/8.4)歧义 → validate 也 fail-closed：即便挑低阈值兄弟规则 R-PM-A 也拒绝 confirmed
        self._write([{"item_id": "X1", "mi_code": "P-MULTI", "violation_type": "医疗服务项目限定单价收费",
                      "support_status": "confirmed_violation", "rule_id": "R-PM-A",
                      "observed": 6.0, "threshold": 4.0,
                      "evidence": [{"evidence_id": "EV-FEE-FX-MULTI", "excerpt": "多阈值项目"}]}])
        import validate_result
        self.assertEqual(validate_result.main(), 1)
        v = json.loads((self.work / "validation.json").read_text())
        self.assertTrue(any(e["code"] == "numeric_claim_mismatch" and e.get("reason") == "ambiguous_or_implicit_limit"
                            for e in v["errors"]))

    def test_gender_confirmed_recomputed_passes(self):
        # 限女性 G-FEM、患者男 → 性别违规成立；validate 复算性别应通过
        self._write([{"item_id": "X1", "mi_code": "G-FEM", "violation_type": "医疗服务项目限性别使用",
                      "support_status": "confirmed_violation", "rule_id": "R-GFEM",
                      "evidence": [{"evidence_id": "EV-NOTE-FX-SEX", "excerpt": "男性患者，产前常规检查与病情不符"}]}])
        import validate_result
        self.assertEqual(validate_result.main(), 0)

    def test_clinical_type_cannot_be_confirmed(self):
        # 过度检查 不在可复算集 → confirmed 被拒
        self._write([{"item_id": "X1", "mi_code": "C-CLIN", "violation_type": "过度检查",
                      "support_status": "confirmed_violation", "rule_id": "R-CLIN",
                      "evidence": [{"evidence_id": "EV-NOTE-FX-CRP", "excerpt": "无感染或炎症性疾病普查指征"}]}])
        import validate_result
        self.assertEqual(validate_result.main(), 1)
        v = json.loads((self.work / "validation.json").read_text())
        self.assertTrue(any(e["code"] == "confirmed_not_recomputable" for e in v["errors"]))

    def test_addon_repeat_confirmed_rejected(self):
        # 含加收变体的项目，confirmed 重复必须被 validate 拒绝（与 evaluate 同等 fail-closed）
        self._write([{"item_id": "X1", "mi_code": "S-ADDON", "violation_type": "一天内重复收费",
                      "support_status": "confirmed_violation", "rule_id": "R-ADDON",
                      "observed": 2, "threshold": 1,
                      "evidence": [{"evidence_id": "EV-FEE-FX-RDUP", "excerpt": "重复收费项目"}]}])
        import validate_result
        self.assertEqual(validate_result.main(), 1)
        v = json.loads((self.work / "validation.json").read_text())
        self.assertTrue(any(e["code"] == "numeric_claim_mismatch" and e.get("reason") == "surcharge_present_needs_review"
                            for e in v["errors"]))

    def test_drug_age_strong_support_requires_policy_or_label_basis(self):
        (self.work / "notice_points.json").write_text(json.dumps({"points": [{
            "point_id": "P1",
            "alleged_item": "氨糖美辛肠溶片",
            "alleged_violation_type": "药品儿童禁用",
            "raw_text": "儿童禁用的药品氨糖美辛肠溶片。",
        }]}, ensure_ascii=False))
        (self.work / "reconciliation.json").write_text(json.dumps({"checks": []}, ensure_ascii=False))
        (self.output / "audit_result.json").write_text(json.dumps({
            "mode": "self_audit",
            "findings": [],
            "appeal_items": [{
                "point_id": "P1",
                "alleged_item": "氨糖美辛肠溶片",
                "support_status": "strong_support",
                "reasoning": "仅凭通知文字判断可申诉。",
                "suggested_argument": "建议申诉。",
                "evidence": [{
                    "evidence_id": "EV-FEE-FX-RDUP",
                    "excerpt": "重复收费项目",
                }],
            }],
        }, ensure_ascii=False))
        import validate_result
        self.assertEqual(validate_result.main(), 1)
        v = json.loads((self.work / "validation.json").read_text())
        self.assertTrue(any(e["code"] == "drug_age_requires_policy_evidence" for e in v["errors"]))
