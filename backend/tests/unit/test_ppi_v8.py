"""v8 dose policy: synthetic prescriptions, frozen guideline facts, no models."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import hashlib
import json
import unittest
from unittest.mock import patch

from app.services.ppi_review_content import clinical_policy_facts, load_content, identify_drug, content_at_least
from app.services.ppi_review_workflow import fixed_definition, definition_content_version, clinical_item
from app.services.table_supply_days import compute_supply_days
from app.services import table_review_service as table
from app.services.table_review_result_contract import model_result_schema
from tests.unit import test_ppi_clinical_policy as fixtures, test_ppi_v7 as v7


class PPIv8Tests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.ClinicalPolicyTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.p = self.fixture.f.prescription
        self.fixture.partner('维生素C片')
        self.fixture.diagnosis('反流性食管炎')

    def drug(self, name='雷贝拉唑肠溶片', dose='10mg', frequency='qd', **fields):
        drug = self.p['medications'][0]
        changes = dict(raw_name=name, dose=dose, frequency=frequency, route='口服', specification='10mg', quantity=7)
        changes.update(fields)
        drug['fields'].update(changes)
        for key, value in changes.items():
            if key in drug['cell_refs']:
                drug['cell_refs'][key].update(value=str(value), raw_text=str(value))
        drug['drug_identity'] = identify_drug(name)
        drug['supply_days'] = compute_supply_days(drug['fields'], drug['cell_refs'])
        return drug

    def facts(self, version='v8'):
        return clinical_policy_facts(self.p, version)

    def result(self, version='v8', **kw):
        return self.fixture.f.run_contract(content_version=version, **kw)

    def dose_check(self, version='v8', **kw):
        return next(c for c in self.result(version, **kw)['checks'] if c['check_key'] == 'dose')

    def test_three_reported_shapes_same_host_verdict_note_and_source(self):
        for name, frequency in [('雷贝拉唑肠溶片','qd'),('奥美拉唑肠溶胶囊','qn'),('奥美拉唑肠溶胶囊','qd')]:
            for model_verdict in ('合理','不合理','需人工'):
                with self.subTest(name=name, frequency=frequency, model_verdict=model_verdict):
                    self.drug(name, frequency=frequency)
                    next(c for c in self.fixture.f.model['checks'] if c['check_key']=='dose').update(verdict=model_verdict, reason='合成模型理由')
                    check = self.dose_check()
                    self.assertEqual(check['verdict'], '合理')
                    self.assertIn('如为初始治疗，剂量低于标准剂量（20 mg/d），请医生确认', check['reason'])
                    self.assertIn('第4页表3-1', check['reason'])
                    self.assertEqual(check['determination_source'], 'host_institution_reflux_dose_policy')
                    self.assertEqual(check['model_host_conflict'], model_verdict != '合理')
                    self.assertEqual(check['model_verdict'], model_verdict)
                    self.assertFalse(check['gap_reasons'])
                    self.assertNotIn('合成模型理由', check['reason'])
                    source = check['policy_basis'][0]
                    self.assertEqual(source['document_id'], 'd11fb7ad-f11f-446b-a295-f939817dfc5d')
                    self.assertEqual(source['page_no'], 4)
                    self.assertEqual(hashlib.sha256(source['quote'].encode()).hexdigest(), source['quote_sha256'])

    def test_low_and_upper_boundaries_all_six_drugs(self):
        rows = [('奥美拉唑',10,20),('兰索拉唑',15,30),('泮托拉唑',20,40),('雷贝拉唑',10,20),('艾司奥美拉唑',20,40),('艾普拉唑',5,10)]
        for name, low, standard in rows:
            for value in (low, standard):
                with self.subTest(name=name, value=value):
                    self.drug(name, dose=f'{value}mg')
                    self.assertEqual(self.facts()['dose_policy']['required_verdict'], '合理')
                    self.assertEqual('如为初始治疗' in self.dose_check()['reason'], value < standard)
            for value in (low-1, standard+1):
                self.drug(name, dose=f'{value}mg')
                self.assertIsNone(self.facts()['dose_policy']['required_verdict'])
                self.assertNotIn('determination_source', self.dose_check())

    def test_confirmed_uncertain_and_negated_diagnoses(self):
        self.drug()
        for diagnosis in ('食管炎', '反流性食管炎', '胃食管反流', '胃食管反流病', 'GERD', 'gerd', '疑似GERD', '食管炎可疑', '不能排除反流性食管炎'):
            self.fixture.diagnosis(diagnosis)
            self.assertEqual(self.facts()['dose_policy']['required_verdict'], '合理', diagnosis)
        for diagnosis in ('慢性胃炎', '胃溃疡', '烧心', '反酸', '咽喉反流', '否认GERD', '排除食管炎', '无胃食管反流', 'XGERDX', ''):
            self.fixture.diagnosis(diagnosis)
            self.assertIsNone(self.facts()['dose_policy']['required_verdict'], diagnosis)

    def test_fixed_frequencies_convert_daily_dose_and_variable_remains_model_owned(self):
        for frequency, dose, daily in [('bid','5mg','10'),('q12h','5mg','10'),('qn','10mg','10'),('qd','0.01g','10')]:
            self.drug(dose=dose, frequency=frequency)
            facts = self.facts()['dose_policy']
            self.assertEqual(facts['required_verdict'], '合理')
            self.assertEqual(facts['ppi_daily_doses'][0]['daily_mg'], daily)
        for frequency in ('prn','st','未知','qd或bid',''):
            self.drug(frequency=frequency)
            self.assertIsNone(self.facts()['dose_policy']['required_verdict'])

    def test_mass_dose_needs_no_supply_quantity_and_count_dose_needs_verified_strength(self):
        self.drug(quantity='')
        self.assertEqual(self.facts()['dose_policy']['required_verdict'], '合理')
        self.drug(dose='1片', specification='10mg×7片/盒', quantity='7片')
        self.assertEqual(self.facts()['dose_policy']['required_verdict'], '合理')
        self.drug(dose='1片', specification='10mg', quantity=7)
        self.assertIsNone(self.facts()['dose_policy']['required_verdict'])
        self.drug(route='静脉滴注')
        self.assertIsNone(self.facts()['dose_policy']['required_verdict'])

    def test_sum_same_drug_rows_and_do_not_override_partially_unknown_doses(self):
        drug = self.drug(dose='10mg')
        second = deepcopy(drug)
        second['medication_id'] = 'synthetic-second-ppi'
        self.p['medications'].append(second)
        self.p['ppi_medication_ids'].append(second['medication_id'])
        self.assertEqual(self.facts()['dose_policy']['ppi_daily_doses'][0]['daily_mg'], '20')
        second['fields']['dose'] = '20mg'
        second['supply_days'] = compute_supply_days(second['fields'])
        self.assertIsNone(self.facts()['dose_policy']['required_verdict'])
        second['fields']['frequency'] = 'prn'
        second['supply_days'] = compute_supply_days(second['fields'])
        self.assertIsNone(self.facts()['dose_policy']['required_verdict'])

    def test_absent_model_dose_still_determined_without_forging_runtime_evidence(self):
        self.drug()
        self.fixture.f.model['checks'] = [c for c in self.fixture.f.model['checks'] if c['check_key'] != 'dose']
        check = self.dose_check(deliveries=())
        self.assertEqual(check['verdict'], '合理')
        self.assertEqual(check['basis'], [])
        self.assertEqual(check['basis_status'], '未引用指南')
        self.assertTrue(check['policy_basis'])
        self.assertNotIn('source_ref', check['policy_basis'][0])

    def test_v7_results_and_other_dimensions_unchanged(self):
        self.drug()
        next(c for c in self.fixture.f.model['checks'] if c['check_key']=='dose').update(verdict='不合理')
        legacy = self.result('v7')
        current = self.result('v8')
        self.assertNotIn('dose_policy', legacy['institution_policy_facts'])
        self.assertEqual(next(c for c in legacy['checks'] if c['check_key']=='dose')['verdict'], '不合理')
        self.assertEqual([c for c in legacy['checks'] if c['check_key']!='dose'], [c for c in current['checks'] if c['check_key']!='dose'])
        for diagnosis in ('慢性胃炎疑似','腹痛','胃溃疡','PCI术后'):
            self.fixture.diagnosis(diagnosis)
            self.assertEqual(self.result('v7')['checks'], self.result('v8')['checks'])

    def test_version_recognition_prompt_concurrency_and_dispatch(self):
        self.drug()
        for count in (1,6,60):
            definition = fixed_definition(['synthetic-guideline'],content_version='v8',max_concurrency=count)
            self.assertEqual(definition_content_version(definition), 'v8')
        definition = fixed_definition(['synthetic-guideline'],content_version='v8')
        self.assertEqual(definition['nodes'][2]['config']['max_concurrency'], 6)
        self.assertIn('reflux_dose_policy',definition['nodes'][2]['config']['body']['nodes'][2]['config']['prompt_template'])
        material = json.loads(clinical_item(self.p,content_version='v8')['judgement'])
        self.assertEqual(material['institution_policy_facts']['dose_policy']['required_verdict'],'合理')
        self.assertEqual(model_result_schema(content_version='v7'),model_result_schema(content_version='v8'))
        with patch.object(table,'_execute_concurrent_items',return_value='synthetic-dispatched') as concurrent:
            self.assertEqual(table.execute_items(type('Context',(),{'table_definition':definition})(),None),'synthetic-dispatched')
            concurrent.assert_called_once()
        for version in (None,'v10','v07','v7-extra'):
            self.assertFalse(content_at_least(version,7))

    def test_v8_search_reuses_four_concurrent_queries(self):
        fixture = v7.PPIv7Tests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        original = fixed_definition
        def definition(*args, **kw):
            kw['content_version']='v8'
            return original(*args, **kw)
        with patch.object(v7,'fixed_definition',side_effect=definition):
            fixture.retrieval()

    def test_content_inherits_v7_except_new_policy_and_version(self):
        old, new = load_content('v7'), load_content('v8')
        new['content_version']=old['content_version'];new['checklist_version']=old['checklist_version']
        new['institution_policy'].pop('reflux_dose_policy')
        new['institution_policy']['version']=old['institution_policy']['version']
        for check in new['checks']:
            if check['check_key']=='dose':check['instruction']=check['instruction'].split('；反流/食管炎的剂量按reflux_dose_policy')[0]
        self.assertEqual(new,old)


if __name__=='__main__': unittest.main()
