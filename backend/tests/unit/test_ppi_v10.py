"""v10 uses real export spellings, synthetic identities, no model calls."""
from copy import deepcopy
import hashlib
import json
import unittest
from app.services.ppi_review_content import clinical_policy_facts, load_content, content_at_least
from app.services.ppi_review_workflow import fixed_definition, definition_content_version, clinical_item
from app.services.ppi_io_control import required_policy_evidence
from app.services.table_supply_days import compute_supply_days
from app.services.terminology_vocabulary import MATCHER_V2
from tests.unit import test_ppi_v8 as v8

DOC = '344036e0-e763-440b-bd7f-abd652bb2b11'
TREATMENT = ('6.3.1 共识意见: 治疗 LPRD 应给予标准剂量 PPI 每日 2 次、餐前 30~60 min 服用, '
             '或标准剂量 P-CAB, 疗程 8~12 周, 甚至更长。[证据等级: 中等质量; 推荐级别: 弱推荐]')


class PPIv10Tests(unittest.TestCase):
    def setUp(self):
        self.f = v8.PPIv8Tests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.p = self.f.p
        self.f.fixture.diagnosis('喉咽反流、鼾症')
        self.drug()
        self.f.fixture.evidence(TREATMENT, DOC, 10)

    def drug(self, dose='10mg', frequency='qd', **kwargs):
        kwargs.setdefault('route','口服(口服)')
        drug = self.f.drug(dose=dose, frequency=frequency, **kwargs)
        drug['supply_days'] = compute_supply_days(drug['fields'], drug['cell_refs'], matcher_version=MATCHER_V2)
        return drug

    def facts(self, version='v10'):
        return clinical_policy_facts(self.p, version)

    def checks(self, **kwargs):
        return {c['check_key']:c for c in self.f.result('v10', **kwargs)['checks']}

    def test_antiplatelet_export_triggers_both_clauses_only_in_v10(self):
        for name in ('(集采)硫酸氢氯吡格雷片(波立维)', '阿司匹林肠溶片', '(集采)利伐沙班片(10mg*28片)', '依诺肝素钠注射液'):
            self.f.fixture.partner(name)
            ids = {e['id'] for e in required_policy_evidence(self.facts(), load_content('v10'))}
            self.assertTrue({'antithrombotic_risks','antithrombotic_ppi'} <= ids, name)
            # Broader reading is not a new prevention verdict.
            self.assertEqual(self.facts()['gastroprotection_risk']['required_verdict'], self.facts('v9')['gastroprotection_risk']['required_verdict'])
        self.f.fixture.partner('(集采)硫酸氢氯吡格雷片(波立维)')
        self.assertNotIn('antithrombotic_risks', {e['id'] for e in required_policy_evidence(self.facts('v9'),load_content('v9'))})
        self.f.fixture.partner('维生素C片')
        self.assertNotIn('antithrombotic_risks', {e['id'] for e in required_policy_evidence(self.facts(),load_content('v10'))})

    def test_real_diagnosis_forms_uncertainty_negation_and_english_boundary(self):
        for text in ('喉咽反流、鼾症','反流性咽喉炎、反流性食管炎','反流性咽喉炎',
                     '反流性咽喉炎、反流性食管炎、过敏性鼻炎','咽喉反流性疾病','疑似LPRD','lprd可疑','不能排除喉咽反流'):
            self.f.fixture.diagnosis(text)
            self.assertEqual(self.checks()['indication']['verdict'],'合理',text)
            self.assertTrue(self.facts()['lprd']['matched_diagnoses'])
        for text in ('否认喉咽反流','无LPRD','排除反流性咽喉炎','XLPRDX','咽喉炎','咽部异物感'):
            self.f.fixture.diagnosis(text)
            self.assertFalse(self.facts()['lprd']['matched_diagnoses'], text)
            self.assertFalse(any(e['id'].startswith('lprd_') for e in required_policy_evidence(self.facts(),load_content('v10'))))

    def test_positive_host_overrides_manual_or_negative_with_current_evidence(self):
        for verdict in ('不合理','需人工','合理'):
            for check in self.f.fixture.f.model['checks']:
                if check['check_key'] in ('indication','dose','frequency'): check.update(verdict=verdict,reason='表1-1未列，频次不足')
            checks=self.checks()
            for key in ('indication','dose','frequency'):
                self.assertEqual(checks[key]['verdict'],'合理',key)
                self.assertEqual(checks[key]['basis'][0]['document_id'],DOC)
                self.assertEqual(checks[key]['determination_source'],'host_institution_lprd_policy')
                self.assertEqual(checks[key]['model_host_conflict'],verdict!='合理')
        self.f.fixture.f.model['checks']=[]
        self.assertEqual(self.checks()['indication']['verdict'],'合理')

    def test_current_item_document_and_clause_required(self):
        for key in ('indication','dose','frequency'):
            self.assertEqual(self.checks(deliveries=())[key]['verdict'],'需人工')
        self.f.fixture.evidence(TREATMENT,'wrong-document',10)
        self.assertEqual(self.checks()['indication']['verdict'],'需人工')
        self.f.fixture.evidence('参考文献：LPRD PPI','344036e0-e763-440b-bd7f-abd652bb2b11',10)
        self.assertEqual(self.checks()['indication']['verdict'],'需人工')

    def test_standard_twice_daily_low_dose_and_frequency_not_insufficient(self):
        for dose, frequency in [('20mg','bid'),('10mg','qd'),('5mg','qd'),('10mg','q12h')]:
            self.drug(dose=dose,frequency=frequency)
            self.assertEqual(self.checks()['dose']['verdict'],'合理')
            self.assertEqual(self.checks()['frequency']['verdict'],'合理')
        self.drug(dose='20mg',frequency='bid')
        self.assertEqual(self.facts()['lprd']['ppi_daily_doses'][0]['daily_mg'],'40')

    def test_excess_single_daily_or_frequency_unknown_and_injection_stay_model_owned(self):
        for dose,frequency in [('21mg','bid'),('40mg','qd'),('20mg','tid'),('10mg','prn'),('10mg','st'),('10mg','qw'),('10mg','qod')]:
            self.drug(dose=dose,frequency=frequency)
            self.assertIsNone(self.facts()['lprd']['dose_verdict'])
        for frequency in ('tid','prn','st','qd或bid','未知','qw','qod'):
            self.drug(frequency=frequency)
            self.assertIsNone(self.facts()['lprd']['frequency_verdict'])
        self.drug(route='静脉滴注')
        self.assertIsNone(self.facts()['lprd']['dose_verdict'])
        self.assertIsNone(self.facts()['lprd']['frequency_verdict'])

    def test_lprd_mixed_gerd_does_not_fall_back_to_average_reflux_approval(self):
        self.f.fixture.diagnosis('反流性咽喉炎、反流性食管炎')
        self.drug(dose='70mg',frequency='qw')
        self.assertEqual(self.facts()['dose_policy']['required_verdict'],'合理')
        self.assertIsNone(self.facts()['lprd']['dose_verdict'])
        self.assertNotIn('determination_source',self.checks()['dose'])

    def test_literal_supplements_survive_empty_search_and_bind_to_judge_prompt(self):
        from contextlib import contextmanager
        from unittest.mock import Mock, patch
        from app.services import general_workflow_v2_executors as ex, general_task_service
        self.f.fixture.partner('(集采)硫酸氢氯吡格雷片(波立维)')
        docs=[DOC,'f5a8ecf4-5ff6-4f28-907c-d8800794e185']
        definition=fixed_definition(docs,content_version='v10')
        nodes=definition['nodes'][2]['config']['body']['nodes']
        @contextmanager
        def connection(): yield object()
        registry=self.f.fixture.f.registry
        invoke=Mock(return_value='{"checks":[]}')
        ctx=ex.ExecutionContext(parent_run_id='synthetic-run',parent_skill_id='synthetic-skill',user_id='synthetic-user',is_admin=False,run_purpose='production_review',safe_mode=True,lifecycle_enforcement='enforce',registry=registry,conn_factory=connection,table_definition=definition,table_item=dict(item_key=self.p['item_key'],frozen_input_json=json.dumps(self.p)),manifest={'knowledge_scopes':{'guidelines':{'resolved_doc_ids':docs}}},runtime_file_ids=[],runtime_files=[],workflow_inputs=None,input_text='',runtime_options={},llm_invoke=invoke)
        def literal(ctx,entry):
            texts={'lprd_treatment':TREATMENT,'lprd_trial':'6.3.2 PPI 试验性治疗 8~12 周后评估疗效',
                   'lprd_course':'多数 LPRD 是一个慢性病程, 推荐至少为 8 周',
                   'antithrombotic_risks':'服用抗栓药物发生消化道损伤和出血的危险因素包括联用其他抗栓药',
                   'antithrombotic_ppi':'建议消化道损伤高风险患者联用 PPI'}
            text=texts[entry['id']]
            r=registry.mint(document_id=entry['document_id'],document_name='合成共识',usage='formal_evidence',runtime_owner='workflow',chunk_id='synthetic-'+entry['id'],page_no=entry['page_no'],parse_run_id='synthetic-parse',projection_id='synthetic-projection',excerpt=text,origin_run_id='synthetic-run')
            return [dict(source_ref=r.source_ref,excerpt=text,page_no=r.page_no,doc_title=r.document_name)]
        resolver=ex.ValueResolver({},iteration_vars={'item':ex.RuntimeValue(clinical_item(self.p,content_version='v10'))})
        resolver.outputs['query']=ex.exec_template_transform(ctx,nodes[0],resolver).outputs
        with patch.object(general_task_service,'_build_skill_runtime_tools',return_value=([],{'search_skill_kb':Mock(side_effect=RuntimeError('offline-search'))},[])), patch('app.services.ppi_io_control.retrieve_policy_evidence',side_effect=literal) as retrieve:
            found=ex.exec_knowledge_retrieval(ctx,nodes[1],resolver)
        self.assertEqual(retrieve.call_count,5)
        resolver.outputs['guidelines']=found.outputs
        resolver.outputs['judge']=ex.exec_llm(ctx,nodes[2],resolver).outputs
        self.assertEqual(len(ctx.table_deliveries),5)
        self.assertIn(TREATMENT,invoke.call_args.kwargs['user_message'])
        result=ex.exec_table_review_result(ctx,nodes[3],resolver).outputs['object'].value
        check=next(c for c in result['checks'] if c['check_key']=='indication')
        self.assertEqual(check['verdict'],'合理')
        self.assertEqual(check['basis'][0]['document_id'],DOC)

    def test_sum_rows_prevents_excess_and_partial_unknown_approval(self):
        drug=self.drug(dose='20mg',frequency='bid')
        extra=deepcopy(drug);extra['medication_id']='synthetic-extra'
        self.p['medications'].append(extra);self.p['ppi_medication_ids'].append(extra['medication_id'])
        self.assertIsNone(self.facts()['lprd']['dose_verdict'])
        self.assertIsNone(self.facts()['lprd']['frequency_verdict'])
        extra['fields']['frequency']='prn';extra['cell_refs']['frequency']['raw_text']='prn'
        extra['supply_days']=compute_supply_days(extra['fields'],extra['cell_refs'],matcher_version=MATCHER_V2)
        self.assertIsNone(self.facts()['lprd']['dose_verdict'])

    def test_course_is_unbounded_short_prescription_is_not_short_total_course(self):
        self.f.fixture.diagnosis('疑似LPRD、急性胃炎')
        for quantity in (1,7,120):
            self.drug(quantity=quantity)
            duration=self.facts()['duration_policy']
            self.assertEqual(duration['effective_classification'],'chronic')
            self.assertIsNone(duration['guideline_upper_days'])
            self.assertIsNone(duration['required_verdict'])
            self.assertEqual(self.checks()['duration']['verdict'],'合理')
        self.assertEqual(self.facts()['duration_policy']['guideline_courses'][0]['recommended_course_min_days'],56)

    def test_version_inheritance_provenance_prompt_and_legacy(self):
        old,new=load_content('v9'),load_content('v10')
        self.assertEqual(old['checks'],new['checks'])
        self.assertEqual(new['terminology_matcher_version'],MATCHER_V2)
        d=fixed_definition([DOC],content_version='v10')
        self.assertEqual(definition_content_version(d),'v10')
        self.assertEqual(d['nodes'][2]['config']['max_concurrency'],6)
        self.assertIn('lprd_policy',d['nodes'][2]['config']['body']['nodes'][2]['config']['prompt_template'])
        self.assertIn('lprd',json.loads(clinical_item(self.p,content_version='v10')['judgement'])['institution_policy_facts'])
        for version in ('v6','v7','v8','v9'):
            self.assertNotIn('lprd', self.facts(version))
            self.assertEqual(definition_content_version(fixed_definition([DOC],content_version=version)),version)
        for source in new['institution_policy']['lprd_policy']['guideline_sources']:
            self.assertEqual(hashlib.sha256(source['quote'].encode()).hexdigest(),source['quote_sha256'])
        self.assertFalse(content_at_least('v11',10))

if __name__=='__main__': unittest.main()
