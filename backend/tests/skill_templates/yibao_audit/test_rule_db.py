import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ._base import SkillTestCase

class TestRuleDb(SkillTestCase):
    def _conn(self):
        import appeal_utils as au
        return au.open_ro(self.rule_path)

    def test_applicable_rules_union_city_and_national(self):
        import rule_db
        vt = {r["violation_type"] for r in rule_db.applicable_rules(self._conn(), "R-DUP", "371500")}
        self.assertIn("一天内重复收费", vt)  # 该规则 region=000000，须被市级查询并取

    def test_price_limit_from_rule_content(self):
        import rule_db
        rules = rule_db.applicable_rules(self._conn(), "P-OK", "371500")
        rule = next(r for r in rules if r["violation_type"] == "医疗服务项目限定单价收费")
        self.assertEqual(rule_db.price_limit_for(rule, self._conn(), "P-OK"), 240.0)

    def test_item_meta_deterministic_on_duplicate_code(self):
        import rule_db
        a = rule_db.item_meta(self._conn(), "P-OK")
        b = rule_db.item_meta(self._conn(), "P-OK")
        self.assertEqual(a["level3_price"], b["level3_price"])  # 重复码下结果稳定
        self.assertEqual(a["surcharge_type"], 0)
