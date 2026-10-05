import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ._base import SkillTestCase
from . import fixtures

class TestTextValidateAssemble(SkillTestCase):
    def setUp(self):
        super().setUp()
        self.enc_path.unlink()
        fixtures.write_case_text(self.input)
        fixtures.write_notice(self.work)
        import resolve_context, text_source, notice_points, collect_evidence
        resolve_context.main(); text_source.main(); notice_points.main(); collect_evidence.main()

    def test_reconcile_skipped_in_text(self):
        import reconcile
        self.assertEqual(reconcile.main(), 0)
        self.assertEqual(json.loads((self.work / "reconciliation.json").read_text())["checks"], [])

    def test_validate_text_appeal_binds_text_evidence(self):
        idx = json.loads((self.work / "text_index.json").read_text())["chunks"]
        ev = idx[0]
        # 通知 fixture 产出 P1/P2/P3，覆盖度门禁在 text 模式同样生效；P2/P3 用 insufficient_info 覆盖
        (self.output / "audit_result.json").write_text(json.dumps({"mode": "appeal_text", "findings": [],
            "appeal_items": [{"point_id": "P1", "support_status": "partial_support",
                              "reasoning": "文本证据提示可作为申诉线索。",
                              "suggested_argument": "请结合文本证据申请人工复核。",
                              "evidence": [{"evidence_id": ev["evidence_id"], "excerpt": ev["text"][:20]}]},
                             {"point_id": "P2", "support_status": "insufficient_info", "evidence": []},
                             {"point_id": "P3", "support_status": "insufficient_info", "evidence": []}]}, ensure_ascii=False))
        import reconcile, validate_result
        reconcile.main()
        self.assertEqual(validate_result.main(), 0)

    def test_assemble_text_header(self):
        (self.work / "validation.json").write_text(json.dumps({"valid": True, "errors": []}))
        (self.output / "audit_result.json").write_text(json.dumps({"mode": "appeal_text", "findings": [],
            "appeal_items": [{"point_id": "P1", "alleged_item": "重复收费项目", "support_status": "partial_support",
                              "reasoning": "病历提示有指征", "evidence": []}], "reconciliation": []}, ensure_ascii=False))
        import assemble_comprehensive_report
        self.assertEqual(assemble_comprehensive_report.main(), 0)
        rep = (self.output / "医保综合审核报告.md").read_text()
        self.assertIn("未做编码级核验", rep)

    def test_assemble_text_insufficient_info_adds_simulated_training_argument(self):
        (self.work / "notice_points.json").write_text(json.dumps({"points": [{
            "point_id": "P1",
            "raw_text": "重复收费项目多次计费，初审认定为重复收费。",
            "alleged_item": "重复收费项目",
            "alleged_violation_type": "重复收费",
        }]}, ensure_ascii=False))
        (self.work / "validation.json").write_text(json.dumps({"valid": True, "errors": []}))
        (self.output / "audit_result.json").write_text(json.dumps({
            "mode": "appeal_text",
            "findings": [],
            "appeal_items": [{"point_id": "P1", "alleged_item": "重复收费项目",
                              "support_status": "insufficient_info",
                              "reasoning": "文本源未召回可直接引用证据",
                              "suggested_argument": "不生成正式申诉依据",
                              "evidence": []}],
            "reconciliation": [],
        }, ensure_ascii=False))
        import assemble_comprehensive_report
        self.assertEqual(assemble_comprehensive_report.main(), 0)
        rep = (self.output / "医保综合审核报告.md").read_text()
        self.assertIn("未做编码级核验", rep)
        self.assertIn("模拟申诉理由，仅供医生训练/参考，不代表已核实事实", rep)
        self.assertIn("可按以下方向核实", rep)
        self.assertIn("重复收费", rep)
        self.assertIn("真实证据不足，未生成正式申诉依据", rep)
        self.assertNotIn("经核实，", rep)

    def test_text_notice_present_zero_points_blocked(self):
        """text mode + notice_present=True + 0 parsed points → notice_unparsed error (fail-closed)."""
        # Overwrite the notice with a non-actionable line that has no violation keywords,
        # so notice_points.parse_points returns [].
        fixtures.write_notice(self.work, text="请人工查看附件。")
        import notice_points as np_mod
        np_mod.main()
        np_data = json.loads((self.work / "notice_points.json").read_text())
        # Assert 0 points parsed — this is the precondition the test exercises.
        self.assertEqual(len(np_data.get("points", [])), 0,
                         "precondition: notice must parse to 0 points for this test to be meaningful")
        # Submit a syntactically valid but empty appeal result.
        (self.output / "audit_result.json").write_text(json.dumps(
            {"mode": "appeal_text", "findings": [], "appeal_items": []}, ensure_ascii=False))
        import validate_result
        ret = validate_result.main()
        val = json.loads((self.work / "validation.json").read_text())
        self.assertEqual(ret, 1)
        codes = [e["code"] for e in val["errors"]]
        self.assertIn("notice_unparsed", codes)

    def test_text_source_without_appeal_text_mode_blocked(self):
        """text source + no notice → mode==text_only_no_notice → validate must fail with text_source_requires_appeal_text."""
        # Re-run setUp in text-only-no-notice configuration: enc already unlinked + case text written by setUp.
        # Remove the notice that setUp wrote, so resolve_context picks text_only_no_notice.
        (self.work / "notice_from_user.txt").unlink()
        import resolve_context, sys as _sys
        for m in ("resolve_context",):
            _sys.modules.pop(m, None)
        import resolve_context  # noqa: F811  fresh module after pop
        rc_ret = resolve_context.main()
        ctx = json.loads((self.work / "audit_context.json").read_text())
        # Precondition: confirms the scenario (text source, no-notice mode).
        self.assertEqual(ctx.get("source_kind"), "text")
        self.assertEqual(ctx.get("mode"), "text_only_no_notice")
        # resolve_context returns 2 for text_only_no_notice — that is expected and not this test's concern.
        self.assertEqual(rc_ret, 2)
        # Write a syntactically valid result that matches the (wrong) mode.
        (self.output / "audit_result.json").write_text(
            json.dumps({"mode": "text_only_no_notice", "findings": [], "appeal_items": []}, ensure_ascii=False)
        )
        import validate_result
        ret = validate_result.main()
        val = json.loads((self.work / "validation.json").read_text())
        self.assertEqual(ret, 1)
        codes = [e["code"] for e in val["errors"]]
        self.assertIn("text_source_requires_appeal_text", codes)

    def test_text_low_confidence_point_strong_support_blocked(self):
        """text 模式下，parse_status==low_confidence 的争议点不得有 strong_support/partial_support（与 comprehensive 行为一致）。"""
        # 从 text_index 取一个真实 TXT- chunk 用于构造合法 evidence
        idx = json.loads((self.work / "text_index.json").read_text())["chunks"]
        ev = idx[0]
        # 覆盖 notice_points.json：P1 是 low_confidence 解析点
        (self.work / "notice_points.json").write_text(json.dumps({
            "points": [{"point_id": "P1", "parse_status": "low_confidence",
                        "alleged_item": "重复收费项目", "alleged_code": None,
                        "alleged_violation_type": None, "alleged_count": None,
                        "alleged_date": None, "match_status": "not_found",
                        "matched_mi_code": None, "rule_match_status": "no_rule"}]
        }, ensure_ascii=False))
        # 提交 appeal_text 结果：P1 用 strong_support + 真实 text_index 证据
        (self.output / "audit_result.json").write_text(json.dumps({
            "mode": "appeal_text",
            "findings": [],
            "appeal_items": [{"point_id": "P1", "support_status": "strong_support",
                              "evidence": [{"evidence_id": ev["evidence_id"],
                                            "excerpt": ev["text"][:20]}]}]
        }, ensure_ascii=False))
        import validate_result
        ret = validate_result.main()
        val = json.loads((self.work / "validation.json").read_text())
        self.assertEqual(ret, 1)
        codes = [e["code"] for e in val["errors"]]
        self.assertIn("appeal_on_low_confidence_point", codes)
