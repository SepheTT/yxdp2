"""Synthetic regression contracts; no stored patient input or response."""
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
from jsonschema import Draft202012Validator
from app.services import table_review_result_contract as ct
from app.services import general_workflow_v2_executors as ex
from app.services.ppi_review_workflow import fixed_definition, clinical_item
from tests.unit import test_ppi_review_s1s2 as fixtures


class Run3RegressionTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ReviewContractTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def checks(self):
        return {c['check_key']: c for c in self.f.run_contract()['checks']}

    def route(self, value, drug_index=0):
        d = self.f.prescription['medications'][drug_index]
        d['fields']['route'] = value
        d['cell_refs']['route'].update(value=value, raw_text=value)

    def age(self, value):
        self.f.prescription['fields']['age'] = value
        for ref in self.f.prescription['cell_refs'].values():
            if ref['field'] == 'age':
                ref['value'] = value

    def test_non_injection_routes_override_missing_or_omission(self):
        before = deepcopy(self.f.prescription)
        for route in ['口服', 'PO', 'oral', '口服(口服)', '口服（PO）', '嚼服', '咀嚼服用', '吸入', '含化']:
            with self.subTest(route=route):
                self.route(route)
                ck = next(c for c in self.f.model['checks'] if c['check_key'] == 'diluent_admin')
                ck.update(assessability='missing', verdict='需人工', fact_refs=[], basis=[])
                checked = self.checks()['diluent_admin']
                self.assertEqual(checked['assessability'], 'not_applicable')
                self.assertEqual(checked['determination_source'], 'host_ppi_route')
                self.assertEqual(checked['gap_reasons'], [])
                self.assertEqual(checked['fact_refs'][0], self.f.prescription['medications'][0]['cell_refs']['route'])
                self.assertEqual(checked['route_terminology'][0]['concept_id'], 'inhalation' if route == '吸入' else 'buccal' if route == '含化' else 'oral')
        self.f.model['checks'] = [c for c in self.f.model['checks'] if c['check_key'] != 'diluent_admin']
        self.assertEqual(self.checks()['diluent_admin']['assessability'], 'not_applicable')
        self.assertEqual(self.f.prescription['medications'][0]['supply_days'], before['medications'][0]['supply_days'])

    def test_injection_unknown_and_composite_routes_keep_model_review(self):
        for route in ['静脉滴注', '静脉滴注(静脉滴注)', '注射用药', '静脉注射或静脉滴注', '肌内注射', 'IV', '', '未知', '口服/静滴', '口服(静滴)', '其他用药途径']:
            with self.subTest(route=route):
                self.route(route)
                ck = next(c for c in self.f.model['checks'] if c['check_key'] == 'diluent_admin')
                ck.update(assessability='missing', verdict='需人工', fact_refs=[])
                self.assertEqual(self.checks()['diluent_admin']['verdict'], '需人工')
                self.assertNotEqual(self.checks()['diluent_admin']['assessability'], 'not_applicable')

    def test_one_injected_ppi_prevents_prescription_opt_out(self):
        self.f.prescription['ppi_medication_ids'] = [d['medication_id'] for d in self.f.prescription['medications']]
        self.route('口服')
        self.route('静脉滴注', 1)
        self.assertNotEqual(self.checks()['diluent_admin']['assessability'], 'not_applicable')

    def test_adult_age_overrides_model_and_children_or_unknown_stay_open(self):
        ck = next(c for c in self.f.model['checks'] if c['check_key'] == 'pediatric_special')
        ck.update(assessability='missing', verdict='需人工', fact_refs=[])
        for value in ['18', '18岁', '18周岁', '18.5 years', '65', '151']:
            with self.subTest(age=value):
                self.age(value)
                checked = self.checks()['pediatric_special']
                self.assertEqual(checked['assessability'], 'not_applicable')
                self.assertEqual(checked['determination_source'], 'host_age')
                self.assertEqual(checked['fact_refs'][0]['field'], 'age')
        for value in ['17', '17.9岁', '18月', '18天', '', '不详', '18或16岁']:
            with self.subTest(age=value):
                self.age(value)
                self.assertEqual(self.checks()['pediatric_special']['verdict'], '需人工')

    def test_host_inapplicability_cannot_be_replaced_by_negative_or_missing_model_check(self):
        self.route('口服')
        self.age('18')
        for ck in self.f.model['checks']:
            if ck['check_key'] in {'diluent_admin', 'pediatric_special'}:
                ck.update(verdict='不合理', assessability='missing', reason='合' * 500,
                          fact_refs=[{'ref_id': 'synthetic-other-item'}], basis=[])
        for key in ['diluent_admin', 'pediatric_special']:
            ck = self.checks()[key]
            self.assertEqual(ck['assessability'], 'not_applicable')
            self.assertEqual(ck['verdict'], '合理')
            self.assertNotIn('reason_truncated', ck)
        self.f.model['checks'] = [c for c in self.f.model['checks']
                                 if c['check_key'] not in {'diluent_admin', 'pediatric_special'}]
        self.assertEqual(self.checks()['pediatric_special']['assessability'], 'not_applicable')

    def test_text_guard_preserves_content_verdict_and_evidence_for_all_verdicts(self):
        ck = self.f.model['checks'][0]
        limit = ct.TEXT_RUNAWAY_GUARD_CHARS
        for verdict, assessment in [('合理', 'checked'), ('不合理', 'checked'), ('需人工', 'missing')]:
            for size in [30, 31, 120, 121, limit - 1, limit, limit + 1, 6000]:
                with self.subTest(verdict=verdict, size=size):
                    ck.update(verdict=verdict, assessability=assessment,
                              reason='合' * size, recommendation='建议' * size)
                    original = deepcopy(self.f.model)
                    baseline = self.f.run_contract()['checks'][0]
                    ck.update(reason='合成理由', recommendation='合成建议')
                    short = self.f.run_contract()['checks'][0]
                    self.f.model = original
                    ck = self.f.model['checks'][0]
                    for key in ['verdict', 'assessability', 'basis', 'fact_refs', 'gap_reasons']:
                        self.assertEqual(baseline[key], short[key])
                    for field in ['reason', 'recommendation']:
                        text = original['checks'][0][field]
                        expected = (text[:limit - len(ct.TEXT_TRUNCATION_MARKER)]
                                    + ct.TEXT_TRUNCATION_MARKER) if len(text) > limit else text
                        self.assertEqual(baseline[field], expected)
                        self.assertEqual(baseline.get(field + '_truncated', False), len(text) > limit)
                    self.assertEqual(self.f.model, original)

    def test_legacy_long_text_envelope_reaches_soft_guard_without_rejection(self):
        self.f.model['checks'][0].update(reason='合' * 130000, recommendation='建议' * 70000)
        model = ct.decode_table_review_result({'item_key': self.f.prescription['item_key'],
                                              'checks_json': json.dumps(self.f.model['checks'], ensure_ascii=False)})
        original = deepcopy(model)
        self.f.model = model
        checked = self.checks()['indication']
        self.assertEqual(checked['verdict'], '合理')
        for field in ['reason', 'recommendation']:
            self.assertTrue(checked[field].endswith('（已截断）'))
            self.assertEqual(len(checked[field]), ct.TEXT_RUNAWAY_GUARD_CHARS)
        self.assertEqual(model, original)

    def test_native_negative_reason_keeps_basis_and_truncation_does_not_hide_missing_evidence(self):
        self.f.model = {'checks': [{k: deepcopy(v) for k, v in c.items()
                                   if k not in {'issue_type', 'medication_ids', 'recommendation'}}
                                  for c in self.f.model['checks']]}
        for ck in self.f.model['checks']:
            ck['fact_refs'] = [{'ref_id': f['ref_id']} for f in ck['fact_refs']]
        ck = self.f.model['checks'][0]
        ck.update(verdict='不合理', reason='合' * 2001, recommendation='建议' * 2001)
        checked = self.checks()['indication']
        self.assertEqual(checked['verdict'], '不合理')
        self.assertTrue(checked['reason_truncated'])
        self.assertTrue(checked['recommendation_truncated'])
        self.assertTrue(checked['basis'])
        ck['basis'] = []
        checked = self.checks()['indication']
        self.assertEqual(checked['verdict'], '需人工')
        self.assertIn('依据未核实', checked['gap_reasons'])
        self.assertTrue(checked['reason'].startswith('依据未核实'))

    def test_schema_has_no_prose_limits_for_native_or_legacy_results(self):
        for legacy in [False, True]:
            validator = Draft202012Validator(ct.model_result_schema(legacy=legacy))
            for verdict, assessment in [('合理', 'checked'), ('不合理', 'checked'),
                                        ('需人工', 'missing'), ('合理', 'not_applicable')]:
                with self.subTest(legacy=legacy, verdict=verdict, assessment=assessment):
                    check = {'check_key': 'conditional_indication', 'assessability': assessment,
                             'verdict': verdict, 'reason': '合' * 6000,
                             'recommendation': '建议' * 6000, 'fact_refs': []}
                    self.assertTrue(validator.is_valid({'checks': [check]}))

    def test_native_not_applicable_keeps_explanation_and_recommendation(self):
        # This conditional dimension is model-owned, unlike host age/route opt-outs.
        self.f.model = {'checks': [{k: deepcopy(v) for k, v in c.items()
                                  if k not in {'issue_type', 'medication_ids'}}
                                 for c in self.f.model['checks']]}
        ck = next(c for c in self.f.model['checks'] if c['check_key'] == 'conditional_indication')
        ck.update(verdict='合理', assessability='not_applicable', reason='说明' * 100,
                  recommendation='核实建议' * 20)
        checked = self.checks()['conditional_indication']
        self.assertEqual(checked['assessability'], 'not_applicable')
        self.assertEqual(checked['reason'], ck['reason'])
        self.assertEqual(checked['recommendation'], ck['recommendation'])

    def test_clopidogrel_binds_pair_without_unrelated_drug_but_partner_still_required(self):
        d = self.f.prescription['medications'][1]
        d['fields']['raw_name'] = '氯吡格雷片'
        d['cell_refs']['raw_name']['value'] = '氯吡格雷片'
        extra = deepcopy(d)
        extra['medication_id'] = 'synthetic-unrelated'
        extra['fields']['raw_name'] = '合成其他药物'
        for ref in extra['cell_refs'].values():
            ref['ref_id'] += ':extra'
        extra['cell_refs']['raw_name']['value'] = '合成其他药物'
        self.f.prescription['medications'].append(extra)
        ck = next(c for c in self.f.model['checks'] if c['check_key'] == 'ddi_clopidogrel')
        ck['medication_ids'] = [d['medication_id'] for d in self.f.prescription['medications'][:2]]
        ck['fact_refs'] = [{'ref_id': d['cell_refs']['raw_name']['ref_id']} for d in self.f.prescription['medications'][:2]]
        self.assertEqual(self.checks()['ddi_clopidogrel']['verdict'], '合理')
        ck['fact_refs'].pop()
        self.assertIn('same_prescription_drug_facts_not_bound', self.checks()['ddi_clopidogrel']['gap_reasons'])

    def test_prompt_supplies_per_check_name_refs_and_requires_supported_negatives(self):
        self.route('口服')
        self.age('18岁')
        invoke = Mock(return_value=json.dumps(self.f.model))
        ctx = SimpleNamespace(table_item={'item_key': self.f.prescription['item_key'], 'frozen_input_json': json.dumps(self.f.prescription)},
            table_guideline_refs=frozenset(), table_deliveries=(), table_guideline_passages=(),
            registry=self.f.registry, parent_run_id='synthetic-run', manifest={}, llm_invoke=invoke)
        definition = fixed_definition(['synthetic-guideline'])
        judge = definition['nodes'][2]['config']['body']['nodes'][2]
        resolver = ex.ValueResolver({'guidelines': {'text': ex.RuntimeValue('[]')}},
            iteration_vars={'item': ex.RuntimeValue(clinical_item(self.f.prescription))})
        ex.exec_llm(ctx, judge, resolver)
        prompt = invoke.call_args.kwargs['user_message']
        na = prompt.split('宿主不适用维度（省略这些检查）：')[1].split('\n')[0]
        self.assertIn('diluent_admin', na)
        self.assertIn('pediatric_special', na)
        required = json.loads(prompt.split('宿主各维度必需药名fact_refs（全部绑定）：')[1].split('\n')[0])
        self.assertEqual(len(required['ddi_other']), len(self.f.prescription['medications']))
        self.assertIn('必须判不合理', prompt)
        self.assertIn('不得为了简短省略不合理问题', prompt)
