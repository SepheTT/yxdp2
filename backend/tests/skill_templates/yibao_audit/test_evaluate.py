import sys, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ._base import SkillTestCase
from . import fixtures

class TestEvaluate(SkillTestCase):
    def setUp(self):
        super().setUp()
        import resolve_context, match_rules
        resolve_context.main(); match_rules.main()

    def _evals(self):
        import evaluate_deterministic
        self.assertEqual(evaluate_deterministic.main(), 0)
        data = json.loads((self.work / "evaluations.json").read_text())
        out = {}
        for it in data["items"]:
            for e in it["evaluations"]:
                out[(it["mi_code"], e["violation_type"])] = e
        return out

    def test_price_compliant_and_confirmed(self):
        e = self._evals()
        ok = e[("P-OK", "医疗服务项目限定单价收费")]
        self.assertEqual(ok["status"], "compliant")
        self.assertEqual(ok["threshold"], 240.0)
        over = e[("P-OVER", "医疗服务项目限定单价收费")]
        self.assertEqual(over["status"], "confirmed")
        self.assertEqual(over["observed"], 300.0)

    def test_gender_confirmed_for_male(self):
        self.assertEqual(self._evals()[("G-FEM", "医疗服务项目限性别使用")]["status"], "confirmed")

    def test_repeat_confirmed(self):
        e = self._evals()[("R-DUP", "一天内重复收费")]
        self.assertEqual(e["status"], "confirmed")
        self.assertEqual(e["observed"], 3)

    def test_clinical_needs_review(self):
        self.assertEqual(self._evals()[("C-CLIN", "过度检查")]["status"], "needs_clinical_review")

    def test_price_ambiguity_degrades_to_needs_review(self):
        # P-MULTI 同类两条限价(4/8.4)歧义 → 不得输出 confirmed/compliant
        self.assertEqual(self._evals()[("P-MULTI", "医疗服务项目限定单价收费")]["status"], "needs_review")

    def test_eval_gender_helper(self):
        import evaluate_deterministic as ev
        self.assertEqual(ev._eval_gender({"ref_rule_id": "MI-0-GENDER-F"}, "男")[0], "confirmed")
        self.assertEqual(ev._eval_gender({"ref_rule_id": "MI-0-GENDER-F"}, "女")[0], "compliant")

    def test_age_degraded_to_needs_review(self):
        # 年龄类 Phase 1 降级：A-CHILD(限儿童,患者40岁) 不得 confirmed/compliant，应 needs_review
        self.assertEqual(self._evals()[("A-CHILD", "医疗服务项目限儿童使用")]["status"], "needs_review")

    def test_drug_child_forbidden_rule_confirmed_from_order_item(self):
        fixtures.add_drug_child_order_case(self.enc_path, self.rule_path, include_rule=True)
        import resolve_context, match_rules
        resolve_context.main()
        match_rules.main()
        e = self._evals()[("DRUG-AMX", "药品儿童禁用")]
        self.assertEqual(e["status"], "confirmed")
        self.assertEqual(e["observed"], 17)
        self.assertIn("儿童", e["threshold"])

    def test_addon_repeat_degraded_to_needs_review(self):
        # S-ADDON 含加收变体(surcharge_type=2) → 重复类降级 needs_review，不得 confirmed
        self.assertEqual(self._evals()[("S-ADDON", "一天内重复收费")]["status"], "needs_review")
