import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ._base import SkillTestCase
from . import fixtures

class TestPhase2Smoke(SkillTestCase):
    def test_comprehensive_pipeline(self):
        fixtures.write_notice(self.work)
        import resolve_context, notice_points, match_rules, evaluate_deterministic, reconcile, collect_evidence
        self.assertEqual(resolve_context.main(), 0)
        self.assertEqual(notice_points.main(), 0)
        self.assertEqual(match_rules.main(), 0)
        self.assertEqual(evaluate_deterministic.main(), 0)
        self.assertEqual(reconcile.main(), 0)
        self.assertEqual(collect_evidence.main(), 0)
        ctx = json.loads((self.work / "audit_context.json").read_text())
        self.assertEqual(ctx["mode"], "comprehensive")
        self.assertGreaterEqual(len(json.loads((self.work / "reconciliation.json").read_text())["checks"]), 3)
        self.assertIn("appeal_items", json.loads((self.work / "evidence_candidates.json").read_text()))

    def test_same_incision_notice_to_report_uses_authoritative_discount_fact(self):
        fixtures.add_same_incision_discount_case(self.enc_path)
        fixtures.write_notice(self.work, fixtures.SAME_INCISION_NOTICE)
        import resolve_context, notice_points, match_rules, evaluate_deterministic, reconcile, collect_evidence
        self.assertEqual(resolve_context.main(), 0)
        self.assertEqual(notice_points.main(), 0)
        self.assertEqual(match_rules.main(), 0)
        self.assertEqual(evaluate_deterministic.main(), 0)
        self.assertEqual(reconcile.main(), 0)
        self.assertEqual(collect_evidence.main(), 0)
        recon = json.loads((self.work / "reconciliation.json").read_text())["checks"]
        same = next(c for c in recon if c["check_type"] == "same_incision_discount")
        self.assertEqual(same["discount_status"], "already_discounted")
        (self.output / "audit_result.json").write_text(json.dumps({
            "mode": "comprehensive",
            "findings": [{"item_id": "F1", "item_name": "胆囊切除术",
                          "violation_type": "same_incision_discount",
                          "support_status": "compliant", "evidence": []}],
            "appeal_items": [{
                "point_id": "P1",
                "alleged_item": "肠粘连松解术",
                "support_status": "strong_support",
                "reasoning": "粘连分离是胆囊切除术内涵组成部分，不应单独计收",
                "suggested_argument": "肠粘连松解术不应单独计收，应予纠正",
                "evidence": [{"evidence_id": "EV-FEE-SURG-ADH",
                              "excerpt": "肠粘连松解术",
                              "location": "fee_item"}],
            }],
            "reconciliation": [{"point_id": same["point_id"],
                                "check_id": same["check_id"],
                                "reasoning": "肠粘连松解术不应单独计收，应予纠正"}],
        }, ensure_ascii=False))
        import validate_result, assemble_comprehensive_report
        self.assertEqual(validate_result.main(), 0)
        self.assertEqual(assemble_comprehensive_report.main(), 0)
        rep = (self.output / "医保综合审核报告.md").read_text()
        self.assertIn("已体现折价收费", rep)
        self.assertIn("医保初审认定未体现折价收费与实际收费记录不符", rep)
        self.assertNotIn("不应单独计收", rep)
        self.assertNotIn("应予纠正", rep)
