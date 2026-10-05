import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ._base import SkillTestCase

class TestMatchRules(SkillTestCase):
    def setUp(self):
        super().setUp()
        import resolve_context; resolve_context.main()

    def test_matches_all_fixture_codes(self):
        import match_rules
        self.assertEqual(match_rules.main(), 0)
        data = json.loads((self.work / "rule_matches.json").read_text())
        by_code = {it["mi_code"]: it for it in data["items"]}
        self.assertSetEqual(set(by_code), {"P-OK", "P-OVER", "G-FEM", "R-DUP", "C-CLIN", "P-MULTI", "A-CHILD", "S-ADDON"})
        self.assertEqual(data["matched_item_count"], 8)  # 去重，P-OK 只一项
        self.assertEqual(by_code["P-OK"]["surcharge_type"], 0)
