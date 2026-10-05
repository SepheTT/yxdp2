import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ._base import SkillTestCase
from . import fixtures

class TestPhase2Validate(SkillTestCase):
    def setUp(self):
        super().setUp()
        fixtures.write_notice(self.work)
        # reconcile 的 rule_applicability 依赖 evaluations.json，故先跑评估流水线
        import resolve_context, notice_points, match_rules, evaluate_deterministic, reconcile
        resolve_context.main(); notice_points.main()
        match_rules.main(); evaluate_deterministic.main(); reconcile.main()
        # 取一条真实证据文本做合法申诉 excerpt
        import appeal_utils as au
        conn = au.open_ro(self.enc_path)
        self.real = conn.execute("SELECT evidence_id, chunk_text FROM evidence_chunk WHERE chunk_text!='' LIMIT 1").fetchone()

    def _write(self, payload):
        (self.output / "audit_result.json").write_text(json.dumps(payload, ensure_ascii=False))

    def test_reconciliation_ref_must_exist(self):
        self._write({"mode": "comprehensive", "findings": [],
                     "reconciliation": [{"point_id": "P9", "check_id": "P9-count", "reasoning": "x"}]})
        import validate_result
        self.assertEqual(validate_result.main(), 1)
        v = json.loads((self.work / "validation.json").read_text())
        self.assertTrue(any(e["code"] == "reconciliation_ref_not_found" for e in v["errors"]))

    def test_appeal_evidence_required(self):
        (self.work / "reconciliation.json").write_text(json.dumps({"checks": []}, ensure_ascii=False))
        self._write({"mode": "comprehensive", "findings": [],
                     "appeal_items": [{"point_id": "P1", "support_status": "strong_support", "evidence": []}]})
        import validate_result
        self.assertEqual(validate_result.main(), 1)
        v = json.loads((self.work / "validation.json").read_text())
        self.assertTrue(any(e["code"] == "appeal_evidence_required" for e in v["errors"]))

    def test_valid_comprehensive_passes(self):
        # 取权威对账里一条真实 check
        recon = json.loads((self.work / "reconciliation.json").read_text())["checks"]
        c = next(c for c in recon if c["discrepancy"] and c.get("status") != "invalid")
        # 通知 fixture 产出 P1/P2/P3，覆盖度门禁要求每个争议点都被申诉覆盖（P2/P3 用 insufficient_info 无需证据）
        self._write({"mode": "comprehensive",
                     "findings": [{"item_id": "F1", "mi_code": "P-OK", "violation_type": "医疗服务项目限定单价收费",
                                   "support_status": "compliant", "evidence": []}],  # compliant 无需证据（Phase1）
                     "appeal_items": [{"point_id": "P1", "support_status": "strong_support",
                                       "suggested_argument": "通知称10次，病历证据与对账结果支持按实际情况复核。",
                                       "evidence": [{"evidence_id": self.real["evidence_id"], "excerpt": self.real["chunk_text"][:40]}]},
                                      {"point_id": "P2", "support_status": "insufficient_info", "evidence": []},
                                      {"point_id": "P3", "support_status": "insufficient_info", "evidence": []}],
                     "reconciliation": [{"point_id": c["point_id"], "check_id": c["check_id"], "reasoning": "通知与事实不符"}]})
        import validate_result
        self.assertEqual(validate_result.main(), 0)

    def test_findings_status_field_is_accepted_for_legacy_agent_output(self):
        self._write({"mode": "comprehensive",
                     "findings": [{"item_id": "F1", "mi_code": "P-OK", "violation_type": "医疗服务项目限定单价收费",
                                   "status": "compliant", "evidence": []}],
                     "appeal_items": [{"point_id": p, "support_status": "insufficient_info", "evidence": []}
                                      for p in ("P1", "P2", "P3")],
                     "reconciliation": []})
        import validate_result
        self.assertEqual(validate_result.main(), 0)

    def test_appeal_nested_evaluation_status_and_structured_table_evidence_pass(self):
        self._write({"mode": "comprehensive",
                     "findings": [],
                     "appeal_items": [{"point_id": "P1",
                                       "evaluation": {"status": "strong_support",
                                                      "reasoning": "收费明细与通知不一致。"},
                                       "appeal_strategy": {"suggested_argument": "请按实际收费明细复核。"},
                                       "evidence": [{"evidence_id": self.real["evidence_id"],
                                                     "source": "structured",
                                                     "source_table": "order_item",
                                                     "excerpt": "结构化医嘱表显示该项目已取消。"}]},
                                      {"point_id": "P2", "support_status": "insufficient_info", "evidence": []},
                                      {"point_id": "P3", "support_status": "insufficient_info", "evidence": []}],
                     "reconciliation": []})
        import validate_result
        self.assertEqual(validate_result.main(), 0)

    def test_appeal_nested_evaluation_reasoning_counts_as_reasoning(self):
        self._write({"mode": "comprehensive",
                     "findings": [],
                     "appeal_items": [{"point_id": "P1",
                                       "evaluation": {"status": "risk_for_appeal",
                                                      "reasoning": "患者年龄与限制年龄段不匹配，申诉风险较高。"},
                                       "evidence": [{"evidence_id": self.real["evidence_id"],
                                                     "source": "structured",
                                                     "source_table": "order_item",
                                                     "excerpt": "结构化记录显示患者实际年龄为13岁。"}]},
                                      {"point_id": "P2", "support_status": "insufficient_info", "evidence": []},
                                      {"point_id": "P3", "support_status": "insufficient_info", "evidence": []}],
                     "reconciliation": []})
        import validate_result
        self.assertEqual(validate_result.main(), 0)

    def test_drug_child_risk_requires_policy_or_label_evidence(self):
        fixtures.add_drug_child_order_case(self.enc_path, self.rule_path, include_rule=False)
        fixtures.write_notice(self.work, fixtures.DRUG_CHILD_NOTICE)
        import resolve_context, notice_points, match_rules, evaluate_deterministic, reconcile
        resolve_context.main(); notice_points.main(); match_rules.main(); evaluate_deterministic.main(); reconcile.main()
        self._write({"mode": "comprehensive",
                     "findings": [],
                     "appeal_items": [{"point_id": "P1",
                                       "support_status": "risk_for_appeal",
                                       "reasoning": "患者17岁且存在氨糖美辛肠溶片医嘱，但未绑定说明书或医保规则依据。",
                                       "evidence": [{"evidence_id": "EV-ORDER-AMX",
                                                     "excerpt": "医嘱；氨糖美辛肠溶片"}]}],
                     "reconciliation": []})
        import validate_result
        self.assertEqual(validate_result.main(), 1)
        v = json.loads((self.work / "validation.json").read_text())
        self.assertTrue(any(e["code"] == "drug_age_risk_requires_policy_evidence" for e in v["errors"]))

    def test_reconciliation_absence_proof_accepted(self):
        # CT existence(not_found) 无实物证据，但 absence_checked=True → 引用应被接受（不报 evidence_missing）
        recon = json.loads((self.work / "reconciliation.json").read_text())["checks"]
        c = next(c for c in recon if c["check_type"] == "existence" and c["discrepancy"] and c.get("absence_checked"))
        self._write({"mode": "comprehensive",
                     "findings": [{"item_id": "F1", "mi_code": "P-OK", "violation_type": "医疗服务项目限定单价收费",
                                   "support_status": "compliant", "evidence": []}],
                     "appeal_items": [{"point_id": p, "support_status": "insufficient_info", "evidence": []}
                                      for p in ("P1", "P2", "P3")],  # 覆盖度门禁：每个通知争议点须被申诉覆盖
                     "reconciliation": [{"point_id": c["point_id"], "check_id": c["check_id"], "reasoning": "病历中无此项目"}]})
        import validate_result
        self.assertEqual(validate_result.main(), 0)

    def test_reconciliation_check_evidence_is_bound_to_check_id(self):
        recon = json.loads((self.work / "reconciliation.json").read_text())["checks"]
        c = next(c for c in recon if c["check_type"] == "existence" and c["discrepancy"] and c.get("db_proof"))
        notice_pids = [
            p["point_id"]
            for p in json.loads((self.work / "notice_points.json").read_text())["points"]
            if p["point_id"] != c["point_id"]
        ]
        self._write({"mode": "comprehensive",
                     "findings": [],
                     "appeal_items": [{"point_id": c["point_id"],
                                       "support_status": "strong_support",
                                       "reasoning": "通知项目在收费明细中不存在。",
                                       "suggested_argument": "请按实际收费明细撤销认定。",
                                       "evidence": [{"evidence_id": c["check_id"],
                                                     "evidence_type": "reconciliation",
                                                     "source": "reconciliation",
                                                     "binding": "check_id",
                                                     "excerpt": c["db_proof"]}]},
                                      *[
                                          {"point_id": pid, "support_status": "insufficient_info", "evidence": []}
                                          for pid in notice_pids
                                      ]],
                     "reconciliation": []})
        import validate_result
        self.assertEqual(validate_result.main(), 0)

    def test_model_named_reconciliation_evidence_matches_db_proof(self):
        recon = json.loads((self.work / "reconciliation.json").read_text())["checks"]
        c = next(c for c in recon if c["check_type"] == "existence" and c["discrepancy"] and c.get("db_proof"))
        notice_pids = [
            p["point_id"]
            for p in json.loads((self.work / "notice_points.json").read_text())["points"]
            if p["point_id"] != c["point_id"]
        ]
        self._write({"mode": "comprehensive",
                     "findings": [{"point_id": c["point_id"],
                                   "status": "compliant",
                                   "evidence": [{"evidence_id": f"{c['check_id']}-check",
                                                 "evidence_type": "db_query",
                                                 "excerpt": c["db_proof"]}]}],
                     "appeal_items": [{"point_id": c["point_id"],
                                       "appeal_conclusion": "申诉成立",
                                       "appeal_reason": "违规通知认定的违规事实与实际收费记录不符。",
                                       "reconciliation_ref": c["check_id"],
                                       "evidence": [{"evidence_id": "EV-REC-P1",
                                                     "evidence_type": "fee_item",
                                                     "excerpt": c["db_proof"]}]},
                                      *[
                                          {"point_id": pid, "support_status": "insufficient_info", "evidence": []}
                                          for pid in notice_pids
                                      ]],
                     "reconciliation": []})
        import validate_result
        self.assertEqual(validate_result.main(), 0)

    def test_reconciliation_db_proof_accepted(self):
        # P-OK rule_applicability 仅有 db_proof（无患者证据、非 absence）→ 引用应被接受
        recon = json.loads((self.work / "reconciliation.json").read_text())["checks"]
        c = next(c for c in recon if c["check_type"] == "rule_applicability" and c["discrepancy"]
                 and c.get("db_proof") and not c.get("absence_checked"))
        self._write({"mode": "comprehensive",
                     "findings": [{"item_id": "F1", "mi_code": "P-OK", "violation_type": "医疗服务项目限定单价收费",
                                   "support_status": "compliant", "evidence": []}],
                     "appeal_items": [{"point_id": p, "support_status": "insufficient_info", "evidence": []}
                                      for p in ("P1", "P2", "P3")],  # 覆盖度门禁：每个通知争议点须被申诉覆盖
                     "reconciliation": [{"point_id": c["point_id"], "check_id": c["check_id"], "reasoning": "DB 重算判定合规，认定不成立"}]})
        import validate_result
        self.assertEqual(validate_result.main(), 0)

    def test_structured_patient_demographics_evidence_is_validated_against_ctx(self):
        self._write({"mode": "comprehensive",
                     "findings": [{"item_id": "F1", "mi_code": "P-OK", "violation_type": "医疗服务项目限定单价收费",
                                   "support_status": "compliant", "evidence": []}],
                     "appeal_items": [{"point_id": "P1", "support_status": "strong_support",
                                       "reasoning": "患者年龄40岁，不符合儿童限定条件。",
                                       "suggested_argument": "请结合患者年龄事实复核儿童限定项目。",
                                       "evidence": [{
                                           "evidence_id": "STRUCT-PATIENT-DEMOGRAPHICS",
                                           "evidence_type": "structured_patient_demographics",
                                           "excerpt": "患者性别：男；患者年龄：40岁",
                                           "metadata": {"age": 40, "gender": "男"},
                                       }]},
                                      {"point_id": "P2", "support_status": "insufficient_info", "evidence": []},
                                      {"point_id": "P3", "support_status": "insufficient_info", "evidence": []}],
                     "reconciliation": []})
        import validate_result
        self.assertEqual(validate_result.main(), 0)

    def test_empty_notice_blocks_notice_unparsed(self):
        # comprehensive 但通知 0 个争议点 → block（notice_unparsed）
        (self.work / "notice_points.json").write_text(json.dumps({"points": []}, ensure_ascii=False))
        self._write({"mode": "comprehensive",
                     "findings": [{"item_id": "F1", "mi_code": "P-OK", "violation_type": "医疗服务项目限定单价收费",
                                   "support_status": "compliant", "evidence": []}]})
        import validate_result
        self.assertEqual(validate_result.main(), 1)
        v = json.loads((self.work / "validation.json").read_text())
        self.assertTrue(any(e["code"] == "notice_unparsed" for e in v["errors"]))

    def test_low_confidence_point_strong_support_blocked(self):
        # low_confidence 通知点被据以做 strong_support → block（appeal_on_low_confidence_point）
        (self.work / "notice_points.json").write_text(json.dumps(
            {"points": [{"point_id": "PLC", "parse_status": "low_confidence", "match_status": "not_found"}]},
            ensure_ascii=False))
        self._write({"mode": "comprehensive",
                     "findings": [{"item_id": "F1", "mi_code": "P-OK", "violation_type": "医疗服务项目限定单价收费",
                                   "support_status": "compliant", "evidence": []}],
                     "appeal_items": [{"point_id": "PLC", "support_status": "strong_support",
                                       "evidence": [{"evidence_id": self.real["evidence_id"], "excerpt": self.real["chunk_text"][:40]}]}]})
        import validate_result
        self.assertEqual(validate_result.main(), 1)
        v = json.loads((self.work / "validation.json").read_text())
        self.assertTrue(any(e["code"] == "appeal_on_low_confidence_point" for e in v["errors"]))
