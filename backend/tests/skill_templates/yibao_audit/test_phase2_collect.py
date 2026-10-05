import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ._base import SkillTestCase
from . import fixtures

class TestPhase2Collect(SkillTestCase):
    def setUp(self):
        super().setUp()
        fixtures.write_notice(self.work)
        import resolve_context, match_rules, evaluate_deterministic, notice_points
        resolve_context.main(); match_rules.main(); evaluate_deterministic.main(); notice_points.main()

    def test_appeal_items_evidence_present(self):
        import collect_evidence
        self.assertEqual(collect_evidence.main(), 0)
        data = json.loads((self.work / "evidence_candidates.json").read_text())
        self.assertIn("items", data)         # 自查段（Phase1）保留
        self.assertIn("appeal_items", data)  # 新增申诉段
        rdup = next((a for a in data["appeal_items"] if a["point_id"] == "P1"), None)
        self.assertIsNotNone(rdup)
