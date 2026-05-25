import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _base import SkillTestCase
import fixtures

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
