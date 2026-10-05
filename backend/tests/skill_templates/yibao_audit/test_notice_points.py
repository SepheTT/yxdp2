import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ._base import SkillTestCase
from . import fixtures

class TestNoticePoints(SkillTestCase):
    def setUp(self):
        super().setUp()
        fixtures.write_notice(self.work)
        import resolve_context; resolve_context.main()

    def _points(self):
        import notice_points
        self.assertEqual(notice_points.main(), 0)
        data = json.loads((self.work / "notice_points.json").read_text())
        return {p["point_id"]: p for p in data["points"]}

    def test_three_points_parsed(self):
        pts = self._points()
        self.assertEqual(len(pts), 3)

    def test_rdup_matched_with_count_and_date(self):
        p = next(p for p in self._points().values() if "R-DUP" in (p.get("alleged_code") or ""))
        self.assertEqual(p["match_status"], "matched")
        self.assertEqual(p["matched_mi_code"], "R-DUP")        # matched 时回写单一 mi_code
        self.assertEqual(p["candidate_mi_codes"], ["R-DUP"])   # 候选 mi_code（非 fee_item_id）
        self.assertEqual(p["alleged_count"], 10)
        self.assertEqual(p["alleged_date"], "2026-03-29")
        self.assertEqual(p["alleged_violation_type"], "一天内重复收费")

    def test_ct_not_found(self):
        p = next(p for p in self._points().values() if "CT" in (p.get("alleged_item") or ""))
        self.assertEqual(p["match_status"], "not_found")
        self.assertIsNone(p.get("alleged_code"))               # CT平扫无编码仍能解析
        self.assertIsNone(p.get("matched_mi_code"))

    def test_rule_match_status_can_be_none(self):
        # 某点的违规类型在其命中项目下无对应规则 → rule_match_status=none
        pts = self._points()
        self.assertTrue(any(p["rule_match_status"] == "none" for p in pts.values()))

    def test_every_point_has_status_keys(self):
        for p in self._points().values():
            self.assertIn("match_status", p)
            self.assertIn("rule_match_status", p)

    def test_notice_picked_up_from_uploaded_input_file(self):
        # 无 /work/notice_from_user.txt，但 /input 有命中 NOTICE_NAME_RE 的上传通知文件 → 应被 find_notice_text 取到
        (self.work / "notice_from_user.txt").unlink()
        (self.input / "违规通知.txt").write_text(fixtures.NOTICE_TEXT, encoding="utf-8")
        import resolve_context; resolve_context.main()  # 重新探测 notice_present
        self.assertEqual(len(self._points()), 3)

    def test_uploaded_notice_wins_over_generic_input_text(self):
        (self.work / "notice_from_user.txt").write_text("请基于上传材料生成医保申诉要点。", encoding="utf-8")
        (self.input / "notice.txt").write_text(fixtures.NOTICE_TEXT, encoding="utf-8")
        import resolve_context; resolve_context.main()
        ctx = json.loads((self.work / "audit_context.json").read_text())
        self.assertTrue(ctx["notice_present"])
        self.assertEqual(len(self._points()), 3)

    def test_drug_indication_notice_is_parsed_and_mapped(self):
        fixtures.add_drug_indication_case(self.enc_path, self.rule_path)
        fixtures.write_notice(self.work, fixtures.DRUG_INDICATION_NOTICE)
        import resolve_context; resolve_context.main()
        pts = self._points()
        self.assertEqual(len(pts), 1)
        p = next(iter(pts.values()))
        self.assertEqual(p["alleged_item"], "重组人碱性成纤维细胞生长因子")
        self.assertEqual(p["alleged_violation_type"], "药品限适应症")
        self.assertEqual(p["policy_limit"], "限Ⅱ度烧伤")
        self.assertEqual(p["match_status"], "matched")
        self.assertEqual(p["matched_mi_code"], "XD03-505-2025")
        self.assertEqual(p["rule_match_status"], "unique")
        self.assertEqual(p["candidate_rule_ids"], ["DR-IND-XD03-505-2025"])

    def test_same_incision_discount_kept_as_combo_point(self):
        fixtures.add_same_incision_discount_case(self.enc_path)
        fixtures.write_notice(self.work, fixtures.SAME_INCISION_NOTICE)
        import resolve_context; resolve_context.main()
        pts = self._points()
        self.assertEqual(len(pts), 1)
        p = next(iter(pts.values()))
        self.assertEqual(p["alleged_violation_type"], "same_incision_discount")
        self.assertEqual(p["alleged_date"], "2025-11-26")
        self.assertEqual(p["involved_items"], ["肠粘连松解术", "胆囊切除术"])
        self.assertEqual(p["match_status"], "matched")
        self.assertIn("SURG-ADH", p["candidate_mi_codes"])
        self.assertIn("SURG-GB", p["candidate_mi_codes"])
        self.assertEqual(p["rule_match_status"], "none")

    def test_explicit_runtime_notice_text_is_trusted_without_keyword_score(self):
        text = "当前患者信息显示属于儿童人群，处方中存在儿童禁用的药品贝米肝素钠注射液/贝米肝素钠注射液"
        (self.work / "notice_from_user.txt").write_text(text, encoding="utf-8")
        (self.work / "notice_from_user.meta.json").write_text(
            json.dumps({"source": "explicit_input_text", "notice_present": True}, ensure_ascii=False),
            encoding="utf-8",
        )
        import resolve_context; resolve_context.main()
        pts = self._points()
        self.assertEqual(len(pts), 1)
        p = next(iter(pts.values()))
        self.assertEqual(p["alleged_violation_type"], "药品儿童禁用")
        self.assertEqual(p["alleged_item"], "贝米肝素钠注射液")

    def test_drug_child_forbidden_notice_matches_order_item(self):
        fixtures.add_drug_child_order_case(self.enc_path, self.rule_path, include_rule=True)
        fixtures.write_notice(self.work, fixtures.DRUG_CHILD_NOTICE)
        import resolve_context; resolve_context.main()
        pts = self._points()
        self.assertEqual(len(pts), 1)
        p = next(iter(pts.values()))
        self.assertEqual(p["alleged_violation_type"], "药品儿童禁用")
        self.assertEqual(p["alleged_item"], "氨糖美辛肠溶片")
        self.assertEqual(p["match_status"], "matched_order")
        self.assertEqual(p["matched_mi_code"], "DRUG-AMX")
        self.assertEqual(p["rule_match_status"], "unique")
        self.assertEqual(p["candidate_rule_ids"], ["DR-AGE-AMX"])

    def test_freeform_age_notice_extracts_age_limited_item(self):
        import notice_points
        pts = notice_points.parse_points("患者的实际年龄为13岁9月3日，但开具了0~7岁使用的Ⅰ级护理-儿童（加收）")
        self.assertEqual(len(pts), 1)
        self.assertEqual(pts[0]["alleged_violation_type"], "医疗服务项目限儿童使用")
        self.assertEqual(pts[0]["alleged_item"], "Ⅰ级护理-儿童（加收）")

    def test_roman_grade_notice_matches_chinese_grade_fee_item(self):
        fixtures.add_child_surcharge_reversal_case(self.enc_path, self.rule_path)
        fixtures.write_notice(self.work, fixtures.CHILD_SURCHARGE_ALIAS_NOTICE)
        import resolve_context; resolve_context.main()
        pts = self._points()
        self.assertEqual(len(pts), 1)
        p = next(iter(pts.values()))
        self.assertEqual(p["alleged_item"], "Ⅰ级护理-儿童（加收）")
        self.assertEqual(p["match_status"], "matched")
        self.assertEqual(p["matched_mi_code"], "N-CHILD-SUR")
        self.assertEqual(p["rule_match_status"], "unique")

    def test_freeform_count_notice_extracts_bracket_item(self):
        import notice_points
        pts = notice_points.parse_points("单次就诊中，诊疗项目【住院诊查费（普通）】实际开具6次，其上限为5次，超出限定频次")
        self.assertEqual(len(pts), 1)
        self.assertEqual(pts[0]["alleged_violation_type"], "一天内重复收费")
        self.assertEqual(pts[0]["alleged_item"], "住院诊查费（普通）")
        self.assertEqual(pts[0]["policy_limit_count"], 5)

    def test_count_limit_parses_bare_limit_in_frequency_context(self):
        import notice_points
        pts = notice_points.parse_points("单次就诊中，诊疗项目【床位费（多人间）】实际开具2次，其上限为1，超出限定频次")
        self.assertEqual(len(pts), 1)
        self.assertEqual(pts[0]["alleged_violation_type"], "一天内重复收费")
        self.assertEqual(pts[0]["alleged_item"], "床位费（多人间）")
        self.assertEqual(pts[0]["alleged_count"], 2)
        self.assertEqual(pts[0]["policy_limit_count"], 1)

    def test_count_limit_does_not_parse_price_limit_as_frequency(self):
        import notice_points
        pts = notice_points.parse_points("诊疗项目【超限检查项目】实际开具6次，限价5元/次，疑似超标准收费")
        self.assertEqual(len(pts), 1)
        self.assertEqual(pts[0]["alleged_count"], 6)
        self.assertIsNone(pts[0]["policy_limit_count"])

    def test_same_type_repeated_items_are_kept_as_involved_items(self):
        fixtures.add_same_type_nursing_reversal_case(self.enc_path)
        fixtures.write_notice(self.work, fixtures.SAME_TYPE_NURSING_NOTICE)
        import resolve_context; resolve_context.main()
        pts = self._points()
        self.assertEqual(len(pts), 1)
        p = next(iter(pts.values()))
        self.assertEqual(p["alleged_violation_type"], "一天内重复收费")
        self.assertEqual(p["involved_items"], ["会阴护理", "一级护理"])
        self.assertEqual(p["alleged_item"], "会阴护理 + 一级护理")
        self.assertEqual(p["match_status"], "matched")
        self.assertIn("N-PERINEAL", p["candidate_mi_codes"])
        self.assertIn("N-LEVEL1", p["candidate_mi_codes"])
        self.assertNotIn("会阴护理 + 一级护理", p["item_matches"][0]["match_criteria"])
