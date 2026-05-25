import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _base import SkillTestCase
import fixtures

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
        (self.output / "audit_result.json").write_text(json.dumps({"mode": "appeal_text", "findings": [],
            "appeal_items": [{"point_id": "P1", "support_status": "partial_support",
                              "evidence": [{"evidence_id": ev["evidence_id"], "excerpt": ev["text"][:20]}]}]}, ensure_ascii=False))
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
