"""System applicability and transport tests; synthetic prescriptions only."""
from copy import deepcopy
import json
import unittest

from app.services import table_review_result_contract as contract
from app.services.ppi_review_content import identify_drug
from app.services.ppi_review_workflow import diagnosis_query, retrieval_query_groups, clinical_item
from tests.unit import test_ppi_review_s1s2 as fixtures


class ApplicabilityTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ReviewContractTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def partner(self, name):
        d = self.f.prescription['medications'][1]
        d['fields']['raw_name'] = name
        d['cell_refs']['raw_name']['value'] = name
        d['drug_identity'] = identify_drug(name)
        for c in self.f.model['checks']:
            for r in c['fact_refs']:
                if r['ref_id'] == d['cell_refs']['raw_name']['ref_id']:
                    r['quote'] = name

    def checks(self):
        return {c['check_key']: c for c in self.f.run_contract()['checks']}

    def test_absent_partners_override_missing_and_omitted_model_checks(self):
        for c in self.f.model['checks']:
            if c['check_key'] in {'duplicate', 'ddi_clopidogrel', 'gastroprotection'}:
                c.update(assessability='missing', verdict='需人工', fact_refs=[], medication_ids=[])
        self.f.model['checks'] = [c for c in self.f.model['checks'] if c['check_key'] != 'duplicate']
        checks = self.checks()
        for key in ('duplicate', 'ddi_clopidogrel', 'gastroprotection'):
            self.assertEqual(checks[key]['assessability'], 'not_applicable')
            self.assertEqual(checks[key]['verdict'], '合理')
            self.assertEqual(checks[key]['reason'], '本处方未开具相关药物（院外/其他处方用药未知）')
            self.assertTrue(checks[key]['fact_refs'])
            self.assertEqual(checks[key]['gap_reasons'], [])

    def test_present_partner_keeps_model_judgement(self):
        for name, keys in [('硫酸氢氯吡格雷片', ['ddi_clopidogrel', 'gastroprotection']),
                           ('Clopidogrel tablets', ['ddi_clopidogrel', 'gastroprotection']),
                           ('阿司匹林肠溶片', ['gastroprotection']), ('布洛芬片', ['gastroprotection']),
                           ('华法林钠片', ['ddi_other', 'gastroprotection']),
                           ('甲氨蝶呤片', ['ddi_other']),
                           ('法莫替丁片', ['duplicate']), ('伏诺拉生片', ['duplicate']),
                           ('奥美拉唑肠溶胶囊', ['duplicate'])]:
            with self.subTest(name=name):
                self.partner(name)
                for c in self.f.model['checks']:
                    c.update(assessability='missing', verdict='需人工')
                if identify_drug(name)['class'] == 'PPI':
                    self.f.prescription['ppi_medication_ids'] = [d['medication_id'] for d in self.f.prescription['medications']]
                else:
                    self.f.prescription['ppi_medication_ids'] = [self.f.prescription['medications'][0]['medication_id']]
                checked = self.checks()
                for key in keys:
                    self.assertEqual(checked[key]['verdict'], '需人工')
                    self.assertNotEqual(checked[key]['assessability'], 'not_applicable')

    def test_single_ppi_has_no_other_ddi_but_unknown_partner_still_needs_model(self):
        self.assertNotEqual(self.checks()['ddi_other']['assessability'], 'not_applicable')
        self.f.prescription['medications'] = self.f.prescription['medications'][:1]
        self.f.model['checks'] = [c for c in self.f.model['checks'] if c['check_key'] != 'ddi_other']
        self.assertEqual(self.checks()['ddi_other']['assessability'], 'not_applicable')

    def test_present_duplicate_partner_cannot_be_skipped_by_model(self):
        self.partner('法莫替丁片')
        c = next(c for c in self.f.model['checks'] if c['check_key'] == 'duplicate')
        c.update(assessability='not_applicable')
        self.assertIn('required_dimension_not_applicable_invalid', self.checks()['duplicate']['gap_reasons'])

    def test_single_drug_dimensions_cover_only_ppi_but_co_drug_checks_bind_all(self):
        ppi = self.f.prescription['medications'][0]
        allowed = {r['ref_id'] for r in ppi['cell_refs'].values()} | {
            r['ref_id'] for r in self.f.prescription['cell_refs'].values() if r['field'] in contract.CLINICAL_FIELDS}
        for c in self.f.model['checks']:
            if c['check_key'] not in contract.ALL_DRUG_CHECKS:
                c['medication_ids'] = [ppi['medication_id']]
                c['fact_refs'] = [r for r in c['fact_refs'] if r['ref_id'] in allowed]
        for key in ('indication', 'dose', 'frequency', 'route', 'duration'):
            self.assertEqual(self.checks()[key]['verdict'], '合理')
        self.partner('硫酸氢氯吡格雷片')
        c = next(c for c in self.f.model['checks'] if c['check_key'] == 'ddi_clopidogrel')
        c['fact_refs'] = [r for r in c['fact_refs'] if r['ref_id'] in allowed]
        self.assertIn('same_prescription_drug_facts_not_bound', self.checks()['ddi_clopidogrel']['gap_reasons'])

    def test_borderline_indications_are_never_overridden(self):
        for key in ('indication', 'conditional_indication'):
            c = next(c for c in self.f.model['checks'] if c['check_key'] == key)
            c.update(verdict='需人工', assessability='missing', reason='可疑诊断或PCI随访需药师确认')
        self.assertEqual(self.f.run_contract()['verdict'], '需人工')
        for key in ('indication', 'conditional_indication'):
            self.assertEqual(self.checks()[key]['verdict'], '需人工')

    def test_compact_native_output_reconstructs_host_fields_and_keeps_fact_validation(self):
        model = deepcopy(self.f.model)
        model.pop('item_key')
        for c in model['checks']:
            for field in ('issue_type', 'medication_ids', 'recommendation'):
                c.pop(field)
            c['fact_refs'] = [{'ref_id': r['ref_id']} for r in c['fact_refs']]
        self.f.model = model
        self.assertEqual(self.f.run_contract()['verdict'], '合理')
        self.f.model['checks'][0]['fact_refs'] = [{'ref_id': 'other-prescription'}]
        self.assertEqual(self.f.run_contract()['verdict'], '需人工')

    def test_new_model_schema_preserves_normal_explanation_and_recommendation(self):
        schema = contract.model_result_schema()
        from jsonschema import Draft202012Validator
        model = {'checks': [{'check_key': 'indication', 'assessability': 'checked',
                 'verdict': '合理', 'reason': '字' * 30, 'fact_refs': []}]}
        self.assertTrue(Draft202012Validator(schema).is_valid(model))
        model['checks'][0]['reason'] += '字'
        self.assertTrue(Draft202012Validator(schema).is_valid(model))
        model['checks'][0].update(reason='正常', recommendation='多余建议')
        self.assertTrue(Draft202012Validator(schema).is_valid(model))
        self.assertNotIn('medication_ids', schema['properties']['checks']['items']['properties'])
        self.assertNotIn('item_key', schema['properties'])

    def test_diagnosis_only_query_expands_alias_without_changing_clinical_facts(self):
        p = deepcopy(self.f.prescription)
        p['fields']['diagnoses'] = '喉咽反流（可疑）'
        before = deepcopy(p)
        query = diagnosis_query(p)
        self.assertIn('咽喉反流', query)
        self.assertIn('可疑', query)
        self.assertNotIn('艾司奥美拉唑', query)
        self.assertEqual(p, before)
        p['fields']['diagnoses'] = ''
        self.assertEqual(diagnosis_query(p), '')

    def test_query_reservations_keep_twelve_slots_and_scope_input_unchanged(self):
        p = self.f.prescription
        groups = retrieval_query_groups(p, '合成PPI核心查询')
        self.assertEqual([n for _, n in groups], [2, 3, 4, 3])
        self.assertEqual(sum(n for _, n in groups), 12)
        self.assertNotIn('PPI', groups[0][0])
        p['fields']['diagnoses'] = ''
        self.assertEqual([n for _, n in retrieval_query_groups(p, '核心')], [5, 4, 3])

    def test_short_fact_numbers_restore_exact_host_provenance(self):
        model = {'checks': []}
        facts = contract.build_judgement_material(self.f.prescription)['cell_refs']
        aliases = {r['ref_id']: f'[F{i}]' for i, r in enumerate(facts.values(), 1)}
        for c in deepcopy(self.f.model['checks']):
            for field in ('issue_type', 'medication_ids', 'recommendation'):
                c.pop(field)
            c['fact_refs'] = [{'ref_id': aliases[r['ref_id']]} for r in c['fact_refs']]
            model['checks'].append(c)
        self.f.model = model
        material = json.loads(clinical_item(self.f.prescription)['judgement'])
        self.assertEqual(set(material['cell_refs']), set(aliases.values()))
        result = self.f.run_contract()
        self.assertEqual(result['verdict'], '合理')
        for ref in result['checks'][0]['fact_refs']:
            self.assertEqual(ref, facts[ref['ref_id']])
        self.f.model['checks'][0]['fact_refs'] = [{'ref_id': '[F999]'}]
        self.assertEqual(self.checks()['indication']['verdict'], '需人工')

    def test_native_text_guard_is_soft_and_reasonable_recommendation_is_preserved(self):
        self.f.model = {'checks': [{k: v for k, v in c.items()
                        if k not in {'issue_type', 'medication_ids', 'recommendation'}}
                        for c in self.f.model['checks']]}
        for c in self.f.model['checks']:
            c['fact_refs'] = [{'ref_id': r['ref_id']} for r in c['fact_refs']]
        self.f.model['checks'][0]['reason'] = '字' * 2001
        checked = self.f.run_contract()['checks'][0]
        self.assertEqual(len(checked['reason']), 2000)
        self.assertTrue(checked['reason'].endswith('（已截断）'))
        self.assertTrue(checked['reason_truncated'])
        self.f.model['checks'][0].update(reason='合成正常', recommendation='多余建议')
        self.assertEqual(self.f.run_contract()['checks'][0]['recommendation'], '多余建议')

    def test_malformed_compact_envelope_reports_protocol_error(self):
        for model in ({'checks': None}, {'checks': 42}, None):
            with self.subTest(model=model), self.assertRaises(contract.TableReviewProtocolError):
                contract.validate_table_review_result(self.f.prescription, model,
                    run_id='synthetic-run', registry=self.f.registry, deliveries=(),
                    allowed_document_ids=self.f.allowed)
