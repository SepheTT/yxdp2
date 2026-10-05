import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ._base import SkillTestCase
from . import fixtures

class TestTextSmoke(SkillTestCase):
    def test_text_pipeline(self):
        self.enc_path.unlink()
        fixtures.write_case_text(self.input)
        fixtures.write_notice(self.work)
        import resolve_context, text_source, notice_points, reconcile, collect_evidence
        self.assertEqual(resolve_context.main(), 0)
        self.assertEqual(text_source.main(), 0)
        self.assertEqual(notice_points.main(), 0)
        self.assertEqual(reconcile.main(), 0)        # text 源 → 空 checks
        self.assertEqual(collect_evidence.main(), 0)
        ctx = json.loads((self.work / "audit_context.json").read_text())
        self.assertEqual(ctx["mode"], "appeal_text")
        self.assertEqual(json.loads((self.work / "reconciliation.json").read_text())["checks"], [])
        self.assertTrue(json.loads((self.work / "evidence_candidates.json").read_text())["appeal_items"])
