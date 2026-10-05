import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ._base import SkillTestCase

class TestCollectEvidence(SkillTestCase):
    def setUp(self):
        super().setUp()
        import resolve_context, match_rules, evaluate_deterministic
        resolve_context.main(); match_rules.main(); evaluate_deterministic.main()

    def test_collects_for_clinical_and_skips_compliant(self):
        import collect_evidence
        self.assertEqual(collect_evidence.main(), 0)
        data = json.loads((self.work / "evidence_candidates.json").read_text())
        by_code = {it["mi_code"]: it for it in data["items"]}
        self.assertIn("C-CLIN", by_code)            # 过度检查 → 取证
        self.assertNotIn("P-OK", by_code)            # 合规 → 不取证
        self.assertTrue(by_code["C-CLIN"]["candidates"][0]["evidence_id"])
        self.assertTrue(by_code["C-CLIN"]["candidates"][0]["excerpt"])
