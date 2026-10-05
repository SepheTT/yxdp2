import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ._base import SkillTestCase
from . import fixtures

class TestTextAppeal(SkillTestCase):
    def setUp(self):
        super().setUp()
        self.enc_path.unlink()
        fixtures.write_case_text(self.input)
        fixtures.write_notice(self.work)
        import resolve_context, text_source
        resolve_context.main(); text_source.main()

    def test_notice_points_text_only(self):
        import notice_points
        self.assertEqual(notice_points.main(), 0)
        pts = json.loads((self.work / "notice_points.json").read_text())["points"]
        self.assertTrue(pts)
        self.assertTrue(all(p["match_status"] == "text_only" for p in pts))

    def test_collect_text_evidence(self):
        import notice_points, collect_evidence
        notice_points.main()
        self.assertEqual(collect_evidence.main(), 0)
        data = json.loads((self.work / "evidence_candidates.json").read_text())
        ap = data.get("appeal_items") or []
        # "重复收费项目" 应在病历文本里命中证据
        hit = next((a for a in ap if a.get("candidates")), None)
        self.assertIsNotNone(hit)
        self.assertTrue(hit["candidates"][0]["evidence_id"].startswith("TXT-"))
