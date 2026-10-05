"""Run8 regressions: supply upper bounds and host-owned applicability."""
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from tests.unit import test_ppi_run7_followup as fixtures
from app.services.ppi_review_content import clinical_policy_facts, load_content
from app.services.ppi_review_workflow import clinical_item, fixed_definition, definition_content_version
from app.services.table_review_result_contract import model_result_schema
from app.services.table_supply_days import compute_supply_days
from app.services import general_workflow_v2_executors as ex


class Run8FollowupTests(unittest.TestCase):
    def setUp(self):
        self.helper = fixtures.Run7FollowupTests()
        self.helper.setUp()
        self.addCleanup(self.helper.doCleanups)
        self.f = self.helper.f
        self.policy = self.helper.policy
        self.policy.diagnosis('胃食管反流病')

    def checks(self, **kwargs):
        return {c['check_key']: c for c in self.f.run_contract(content_version='v5', **kwargs)['checks']}

    def model_check(self, key, verdict='需人工', reason='未获得判断'):
        c = next(c for c in self.f.model['checks'] if c['check_key'] == key)
        c.update(verdict=verdict, reason=reason)
        return c

    def omit(self, *keys):
        self.f.model['checks'] = [c for c in self.f.model['checks'] if c['check_key'] not in keys]

    def supply(self, days):
        d = self.f.prescription['medications'][0]
        d['fields'].update(specification='20mg', quantity=str(days), dose='20mg', frequency='qd')
        d['supply_days'] = compute_supply_days(d['fields'], {})

    def test_short_gerd_supply_is_not_short_total_course(self):
        self.supply(28)
        self.model_check('duration', '不合理', 'GERD初始治疗至少8周，供药28天不足56天。')
        c = self.checks()['duration']
        self.assertEqual(c['verdict'], '合理')
        self.assertIn('续方', c['reason'])
        self.assertTrue(c['model_host_conflict'])
        self.assertEqual(c['model_verdict'], '不合理')
        self.assertEqual(next(c for c in self.f.run_contract(content_version='v4')['checks'] if c['check_key'] == 'duration')['verdict'], '不合理')

    def test_all_recommended_minima_are_advice_not_supply_gates(self):
        for diagnosis, days in [('十二指肠溃疡', 14), ('胃溃疡', 28), ('GERD', 28)]:
            with self.subTest(diagnosis=diagnosis):
                self.policy.diagnosis(diagnosis)
                self.supply(days)
                self.model_check('duration', '不合理', '单张供药不足推荐总疗程。')
                self.assertEqual(self.checks()['duration']['verdict'], '合理')
        for course in load_content('v5')['institution_policy']['guideline_courses']:
            self.assertNotIn('min_days', course)
            self.assertFalse(course['supply_lower_bound'])
        self.assertIn('min_days', load_content('v4')['institution_policy']['guideline_courses'][0])

    def test_upper_limits_and_exceptions_keep_evidence_requirement(self):
        self.policy.evidence('十二指肠溃疡疗程4～6周，胃溃疡疗程6～8周；巨大溃疡12周。')
        for diagnosis, days, expected in [('十二指肠溃疡', 42, '合理'), ('十二指肠溃疡', 43, '不合理'),
                ('胃溃疡', 56, '合理'), ('胃溃疡', 57, '不合理'),
                ('胃溃疡；巨大溃疡', 84, '合理'), ('胃溃疡；巨大溃疡', 85, '不合理')]:
            with self.subTest(diagnosis=diagnosis, days=days):
                self.policy.diagnosis(diagnosis)
                self.supply(days)
                self.assertEqual(self.checks()['duration']['verdict'], expected)
                if expected == '不合理':
                    self.assertEqual(self.checks(deliveries=())['duration']['verdict'], '需人工')

    def test_acute_seven_and_emergency_three_day_boundaries(self):
        self.policy.diagnosis('腹痛')
        self.policy.evidence('第十九条 处方一般不得超过七日用量；急诊处方一般不得超过三日用量。',
            load_content('v5')['prescription_quantity_basis']['navigation']['document_id'])
        for emergency, days, expected in [(False, 7, '合理'), (False, 8, '不合理'), (True, 3, '合理'), (True, 4, '不合理')]:
            self.f.prescription['fields']['department'] = '急诊' if emergency else ''
            self.supply(days)
            self.assertEqual(self.checks()['duration']['verdict'], expected)

    def test_unknown_and_uncomputed_supply_are_not_invented(self):
        self.policy.diagnosis('胃炎')
        self.model_check('duration')
        self.assertEqual(self.checks()['duration']['verdict'], '需人工')

    def test_chronic_classification_alone_does_not_prove_guideline_upper_bound(self):
        for diagnosis in ('慢性胃炎', '喉咽反流', '胃食管反流病；慢性胃炎'):
            self.policy.diagnosis(diagnosis)
            self.supply(28)
            self.model_check('duration')
            self.assertFalse(clinical_policy_facts(self.f.prescription, 'v5')['duration_policy']['supply_upper_assessable'])
            self.assertEqual(self.checks()['duration']['verdict'], '需人工')
        self.policy.diagnosis('GERD')
        self.f.prescription['medications'][0]['supply_days']['status'] = 'missing'
        self.assertEqual(self.checks()['duration']['verdict'], '需人工')

    def test_no_indication_is_not_a_second_duration_negative(self):
        self.policy.diagnosis('慢性肾功能不全')
        evidence = self.helper.evidence_set(['renal_sup'])
        self.model_check('duration', '合理')
        checks = self.checks(**evidence)
        self.assertEqual(checks['indication']['verdict'], '不合理')
        self.assertEqual(checks['duration']['verdict'], '合理')
        self.assertNotIn('indication_dependency', clinical_policy_facts(self.f.prescription, 'v5')['duration_policy'])

    def test_no_trigger_is_na_with_omitted_manual_or_false_negative_model(self):
        for verdict in ['需人工', '不合理', '合理']:
            self.model_check('conditional_indication', verdict, '缺手术史需判断。')
            c = self.checks()['conditional_indication']
            self.assertEqual(c['assessability'], 'not_applicable')
            self.assertEqual(c['verdict'], '合理')
            self.assertEqual(c['gap_reasons'], [])
        self.omit('conditional_indication')
        self.assertEqual(self.checks()['conditional_indication']['assessability'], 'not_applicable')

    def test_treatment_indication_does_not_cancel_triggered_prevention(self):
        self.helper.short_partner('布洛芬片')
        self.helper.age('40岁')
        evidence = self.helper.evidence_set(['nsaid_low_risk', 'nsaid_risks'])
        self.model_check('indication', '合理')
        self.omit('conditional_indication', 'gastroprotection')
        for key in ('conditional_indication', 'gastroprotection'):
            c = self.checks(**evidence)[key]
            self.assertEqual(c['verdict'], '不合理')
            self.assertEqual(c['determination_source'], 'host_deterministic_rule')
            self.assertTrue(c['basis'])
            self.assertEqual(self.checks(deliveries=())[key]['verdict'], '需人工')

    def test_triggered_host_positive_repairs_manual_and_omitted_checks(self):
        for drug in ('布洛芬片', '利伐沙班片'):
            self.helper.short_partner(drug)
            self.helper.age('65岁')
            self.model_check('conditional_indication')
            self.model_check('gastroprotection')
            for key in ('conditional_indication', 'gastroprotection'):
                self.assertEqual(self.checks()[key]['verdict'], '合理')
        self.omit('conditional_indication', 'gastroprotection')
        self.assertEqual(self.checks()['conditional_indication']['verdict'], '合理')

    def test_uncovered_trigger_reuses_completed_prevention_instead_of_missing(self):
        self.policy.partner('阿司匹林肠溶片')
        self.model_check('gastroprotection', '合理')
        self.omit('conditional_indication')
        c = self.checks()['conditional_indication']
        self.assertEqual(c['verdict'], '合理')
        self.assertEqual(c['determination_source'], 'host_reused_prevention_assessment')
        self.model_check('gastroprotection', '不合理')
        self.assertEqual(self.checks()['conditional_indication']['verdict'], '不合理')
        self.assertEqual(self.checks(deliveries=())['conditional_indication']['verdict'], '需人工')

    def test_missing_gastroprotection_can_reuse_valid_conditional_assessment(self):
        self.policy.partner('阿司匹林肠溶片')
        self.model_check('conditional_indication', '合理')
        self.omit('gastroprotection')
        self.assertEqual(self.checks()['gastroprotection']['determination_source'], 'host_reused_prevention_assessment')

    def test_unresolved_risk_is_not_falsely_reasonable(self):
        self.policy.partner('注射用肝素')
        self.model_check('gastroprotection')
        self.omit('conditional_indication')
        self.assertEqual(self.checks()['conditional_indication']['verdict'], '需人工')
        self.assertNotEqual(self.checks()['conditional_indication']['assessability'], 'not_applicable')

    def test_other_host_na_overrides_false_model_facts_as_audit_only(self):
        self.helper.age('40岁')
        for key in ('gastroprotection', 'pediatric_special', 'diluent_admin'):
            self.model_check(key, '需人工', '本处方合用氯吡格雷。')
            c = self.checks()[key]
            self.assertEqual(c['assessability'], 'not_applicable')
            self.assertEqual(c['gap_reasons'], [])
            self.assertTrue(c['model_fact_conflicts'])
        self.omit('gastroprotection', 'pediatric_special', 'diluent_admin')
        self.assertTrue(all(self.checks()[k]['assessability'] == 'not_applicable'
            for k in ('gastroprotection', 'pediatric_special', 'diluent_admin')))

    def test_v5_dispatch_prompt_and_native_schema(self):
        for version in ('v1', 'v2', 'v3', 'v4', 'v5'):
            self.assertEqual(definition_content_version(fixed_definition(['synthetic-guideline'], content_version=version)), version)
        definition = fixed_definition(list(self.f.allowed), content_version='v5')
        node = definition['nodes'][2]['config']['body']['nodes'][2]
        ctx = SimpleNamespace(table_definition=definition, table_item={'item_key': self.f.prescription['item_key'],
            'frozen_input_json': json.dumps(self.f.prescription)}, table_guideline_refs=frozenset(),
            table_guideline_passages=(), registry=self.f.registry, parent_run_id='synthetic-run', manifest={},
            llm_invoke=Mock(return_value=json.dumps(self.f.model)))
        resolver = ex.ValueResolver({'guidelines': {'text': ex.RuntimeValue('[]')}},
            iteration_vars={'item': ex.RuntimeValue(clinical_item(self.f.prescription, content_version='v5'))})
        ex.exec_llm(ctx, node, resolver)
        prompt = ctx.llm_invoke.call_args.kwargs['user_message']
        self.assertIn('conditional_indication', prompt.split('宿主不适用维度（省略这些检查）：', 1)[1].split('\n')[0])
        self.assertIn('不是单张处方供药下限', prompt)
        self.assertNotIn('duration随适应证不合理', prompt)
        self.assertNotIn('maxItems', json.dumps(model_result_schema(content_version='v5')))
