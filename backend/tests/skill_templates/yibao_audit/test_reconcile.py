import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ._base import SkillTestCase
from . import fixtures

class TestReconcile(SkillTestCase):
    def setUp(self):
        super().setUp()
        fixtures.write_notice(self.work)
        # rule_applicability 依赖 evaluations.json，故对账前先跑评估流水线
        import resolve_context, notice_points, match_rules, evaluate_deterministic
        resolve_context.main(); notice_points.main()
        match_rules.main(); evaluate_deterministic.main()

    def _checks(self):
        import reconcile
        self.assertEqual(reconcile.main(), 0)
        data = json.loads((self.work / "reconciliation.json").read_text())
        return data["checks"]

    def test_rdup_count_discrepancy(self):
        c = next(c for c in self._checks() if c["check_type"] == "count" and "R-DUP" in c.get("claimed_mi_code", ""))
        self.assertTrue(c["discrepancy"])
        self.assertEqual(c["claimed_count"], 10)
        self.assertEqual(c["actual_count"], 3)
        self.assertEqual(c["count_scope"], "per_day")
        # matched_fee_item_ids 是实际收费行 ID（非 mi_code）
        self.assertEqual(sorted(c["matched_fee_item_ids"]), ["F4a", "F4b", "F4c"])

    def test_ct_existence_discrepancy(self):
        existence = [c for c in self._checks() if c["check_type"] == "existence" and c["discrepancy"]]
        self.assertTrue(any(c.get("claimed_mi_code") in (None, "") or "CT" in (c.get("detail") or "") for c in existence))

    def test_ct_existence_accepted_via_absence_proof(self):
        # 项目不存在的反驳无实物证据，但 absence_checked=True → 自检合法（不因缺证据被判 invalid）
        c = next(c for c in self._checks() if c["check_type"] == "existence" and c["discrepancy"])
        self.assertEqual(c["source_evidence_ids"], [])
        self.assertTrue(c["absence_checked"])
        self.assertIn("0 行", c["db_proof"])
        self.assertEqual(c.get("status"), "valid")

    def test_pok_rule_applicability_not_applicable(self):
        # P-OK 彩超限价 240==240 合规 → evaluation=compliant → 认定不成立
        c = next(c for c in self._checks() if c["check_type"] == "rule_applicability" and c.get("actual_mi_code") == "P-OK")
        self.assertEqual(c["rule_applicability_status"], "not_applicable")
        self.assertTrue(c["discrepancy"])
        # 合规反驳无患者证据，但 db_proof（DB 重算）即为证明 → 不因缺证据被判 invalid
        self.assertTrue(c.get("db_proof"))
        self.assertNotEqual(c.get("status"), "invalid")

    def test_age_limit_reconciliation_materializes_demographic_evidence(self):
        synthetic = {"points": [{
            "point_id": "PAGE",
            "alleged_item": "儿童专用项目",
            "matched_mi_code": "A-CHILD",
            "match_status": "matched",
            "alleged_violation_type": "医疗服务项目限儿童使用",
        }]}
        (self.work / "notice_points.json").write_text(json.dumps(synthetic, ensure_ascii=False))
        c = next(c for c in self._checks() if c["point_id"] == "PAGE" and c["check_type"] == "rule_applicability")
        source_evidence = c.get("source_evidence") or []
        self.assertTrue(source_evidence)
        self.assertTrue(any(ev.get("evidence_type") == "structured_patient_demographics" for ev in source_evidence))
        self.assertIn("STRUCT-PATIENT-DEMOGRAPHICS", c.get("source_evidence_ids"))

    def test_drug_child_forbidden_without_rule_needs_materials_not_discrepancy(self):
        fixtures.add_drug_child_order_case(self.enc_path, self.rule_path, include_rule=False)
        fixtures.write_notice(self.work, fixtures.DRUG_CHILD_NOTICE)
        import resolve_context, notice_points, match_rules, evaluate_deterministic
        resolve_context.main(); notice_points.main(); match_rules.main(); evaluate_deterministic.main()
        checks = [c for c in self._checks() if c["point_id"] == "P1"]
        existence = next(c for c in checks if c["check_type"] == "existence")
        rule = next(c for c in checks if c["check_type"] == "rule_applicability")
        self.assertFalse(existence["discrepancy"])
        self.assertEqual(existence.get("matched_fee_item_ids"), [])
        self.assertIn("医嘱", existence.get("detail"))
        self.assertFalse(rule["discrepancy"])
        self.assertEqual(rule["rule_applicability_status"], "needs_review")
        self.assertIsNone(rule.get("rule_id"))
        self.assertIn("0 条规则", rule.get("db_proof"))

    def test_drug_child_forbidden_with_rule_materializes_rule_evidence(self):
        fixtures.add_drug_child_order_case(self.enc_path, self.rule_path, include_rule=True)
        fixtures.write_notice(self.work, fixtures.DRUG_CHILD_NOTICE)
        import resolve_context, notice_points, match_rules, evaluate_deterministic
        resolve_context.main(); notice_points.main(); match_rules.main(); evaluate_deterministic.main()
        rule = next(c for c in self._checks() if c["point_id"] == "P1" and c["check_type"] == "rule_applicability")
        self.assertFalse(rule["discrepancy"])
        self.assertEqual(rule["rule_applicability_status"], "applicable")
        self.assertEqual(rule["evaluation_status"], "confirmed")
        self.assertEqual(rule["rule_id"], "DR-AGE-AMX")
        self.assertTrue(any(ev.get("evidence_type") == "drug_rule" for ev in rule.get("source_evidence") or []))

    def test_ambiguous_not_treated_as_absence(self):
        # 多候选项目/多规则不得被当成"病历中不存在"（绝不产生 discrepancy=true / absence 反驳）
        # setUp 已建好 audit_context.json（reconcile 需读 enc_db_path）；此处仅覆盖 notice_points.json
        synthetic = {"points": [{"point_id": "PX", "alleged_item": "多阈值项目", "match_status": "ambiguous",
                                 "candidate_mi_codes": ["P-MULTI", "X"], "rule_match_status": "multiple",
                                 "alleged_violation_type": "医疗服务项目限定单价收费"}]}
        (self.work / "notice_points.json").write_text(json.dumps(synthetic, ensure_ascii=False))
        import reconcile
        self.assertEqual(reconcile.main(), 0)
        checks = json.loads((self.work / "reconciliation.json").read_text())["checks"]
        c = next(c for c in checks if c["point_id"] == "PX")
        self.assertEqual(c["status"], "needs_review")
        self.assertIs(c["discrepancy"], False)
        self.assertNotIn("absence_checked", c)

    def test_all_checks_have_required_fields(self):
        for c in self._checks():
            self.assertIn("point_id", c); self.assertIn("check_id", c)
            self.assertNotEqual(c.get("status"), "invalid")  # fixture 数据应全合法

    def test_same_incision_discount_already_discounted_is_authoritative_discrepancy(self):
        fixtures.add_same_incision_discount_case(self.enc_path)
        fixtures.write_notice(self.work, fixtures.SAME_INCISION_NOTICE)
        import resolve_context, notice_points
        resolve_context.main(); notice_points.main()
        c = next(c for c in self._checks() if c["check_type"] == "same_incision_discount")
        self.assertEqual(c["discount_status"], "already_discounted")
        self.assertTrue(c["actual_discount_applied"])
        self.assertTrue(c["discrepancy"])  # 初审“应折价”与实际已折价事实冲突
        self.assertEqual(c["status"], "valid")
        self.assertEqual(sorted(c["matched_fee_item_ids"]), ["FS1", "FS2", "FS3", "FS4"])
        self.assertIn("quantity=0.5", c["db_proof"])
        self.assertIn("肠粘连松解术", c["detail"])

    def test_same_incision_discount_date_mismatch_needs_review(self):
        fixtures.add_same_incision_discount_case(self.enc_path)
        fixtures.write_notice(self.work, fixtures.SAME_INCISION_NOTICE.replace("2025-11-26", "2025-11-27"))
        import resolve_context, notice_points
        resolve_context.main(); notice_points.main()
        c = next(c for c in self._checks() if c["check_type"] == "same_incision_discount")
        self.assertEqual(c["discount_status"], "needs_review")
        self.assertEqual(c["status"], "needs_review")
        self.assertIsNone(c["actual_discount_applied"])
        self.assertEqual(c["matched_fee_item_ids"], [])
        self.assertEqual(c["date_range"], "2025-11-27")

    def test_same_incision_discount_full_price_not_discounted(self):
        fixtures.add_same_incision_full_price_case(self.enc_path)
        fixtures.write_notice(self.work, fixtures.SAME_INCISION_NOTICE)
        import resolve_context, notice_points
        resolve_context.main(); notice_points.main()
        c = next(c for c in self._checks() if c["check_type"] == "same_incision_discount")
        self.assertEqual(c["discount_status"], "not_discounted")
        self.assertFalse(c["actual_discount_applied"])
        self.assertFalse(c["discrepancy"])
        self.assertEqual(c["status"], "valid")
        self.assertEqual(sorted(c["matched_fee_item_ids"]), ["FSF1", "FSF2", "FSF3", "FSF4"])
        self.assertNotIn("quantity=0.5", c["db_proof"])

    def test_same_incision_discount_single_item_needs_review(self):
        fixtures.add_same_incision_discount_case(self.enc_path)
        one_item_notice = "患者本次住院【2025-11-26】同时开具【胆囊切除术】属同切口手术，同台进行应折价收费。"
        fixtures.write_notice(self.work, one_item_notice)
        import resolve_context, notice_points
        resolve_context.main(); notice_points.main()
        c = next(c for c in self._checks() if c["check_type"] == "same_incision_discount")
        self.assertEqual(c["discount_status"], "needs_review")
        self.assertEqual(c["status"], "needs_review")
        self.assertFalse(c["discrepancy"])
        self.assertIn("未解析出至少两个组合手术项目", c["detail"])

    def test_same_type_overlap_materializes_charge_summary(self):
        fixtures.add_same_type_nursing_reversal_case(self.enc_path)
        fixtures.write_notice(self.work, fixtures.SAME_TYPE_NURSING_NOTICE)
        import resolve_context, notice_points
        resolve_context.main(); notice_points.main()
        c = next(c for c in self._checks() if c["check_type"] == "same_type_overlap")
        self.assertEqual(c["status"], "valid")
        self.assertTrue(c["discrepancy"])
        self.assertEqual(c["charge_summary"]["overlap_dates"], ["2025-08-24", "2025-08-25"])
        self.assertIn("会阴护理已全额冲销", c["detail"])
        self.assertIn("最终净额0", c["detail"])

    def test_child_surcharge_alias_materializes_charge_summary(self):
        fixtures.add_child_surcharge_reversal_case(self.enc_path, self.rule_path)
        fixtures.write_notice(self.work, fixtures.CHILD_SURCHARGE_ALIAS_NOTICE)
        import resolve_context, notice_points, match_rules, evaluate_deterministic
        resolve_context.main(); notice_points.main(); match_rules.main(); evaluate_deterministic.main()
        checks = [c for c in self._checks() if c["point_id"] == "P1"]
        existence = next(c for c in checks if c["check_type"] == "existence")
        charge = next(c for c in checks if c["check_type"] == "charge_summary")
        self.assertFalse(existence["discrepancy"])
        self.assertEqual(existence["actual_mi_code"], "N-CHILD-SUR")
        self.assertEqual(charge["charge_summary"]["reversal_status"], "fully_reversed")
        self.assertEqual(charge["charge_summary"]["net_amount"], 0.0)
        self.assertIn("全额冲销", charge["detail"])

    def test_count_check_preserves_missing_policy_basis(self):
        fixtures.write_notice(self.work, "单次就诊中，诊疗项目【儿童专用项目】实际开具1次，其上限为2次，超出限定频次")
        import resolve_context, notice_points
        resolve_context.main(); notice_points.main()
        c = next(c for c in self._checks() if c["check_type"] == "count")
        self.assertEqual(c["claimed_count"], 1)
        self.assertEqual(c["actual_count"], 1)
        self.assertEqual(c["policy_limit_count"], 2)
        self.assertEqual(c["policy_basis_status"], "basis_missing")
        self.assertIn("本地规则库未命中该上限依据", c["detail"])

    def test_count_check_flags_actual_over_policy_limit_when_claimed_matches_actual(self):
        synthetic = {"points": [{
            "point_id": "P-LIMIT-COUNT",
            "alleged_item": "重复收费项目",
            "matched_mi_code": "R-DUP",
            "match_status": "matched",
            "candidate_rule_ids": [],
            "alleged_count": 3,
            "policy_limit_count": 2,
            "alleged_violation_type": "一天内重复收费",
        }]}
        (self.work / "notice_points.json").write_text(json.dumps(synthetic, ensure_ascii=False))
        c = next(c for c in self._checks() if c["point_id"] == "P-LIMIT-COUNT" and c["check_type"] == "count")
        self.assertTrue(c["discrepancy"])
        self.assertEqual(c["claimed_count"], 3)
        self.assertEqual(c["actual_count"], 3)
        self.assertEqual(c["policy_limit_count"], 2)
        self.assertEqual(c["policy_basis_status"], "basis_missing")
        self.assertIn("政策上限为2次", c["detail"])

    def test_count_policy_basis_ignores_non_frequency_candidate_rule(self):
        synthetic = {"points": [{
            "point_id": "P-LIMIT",
            "alleged_item": "儿童专用项目",
            "matched_mi_code": "A-CHILD",
            "match_status": "matched",
            "candidate_rule_ids": ["R-CHILD"],
            "alleged_count": 1,
            "policy_limit_count": 2,
            "alleged_violation_type": "一天内重复收费",
        }]}
        (self.work / "notice_points.json").write_text(json.dumps(synthetic, ensure_ascii=False))
        c = next(c for c in self._checks() if c["point_id"] == "P-LIMIT" and c["check_type"] == "count")
        self.assertEqual(c["policy_basis_status"], "basis_missing")
        self.assertIn("本地规则库未命中该上限依据", c["detail"])
