"""Source inventory completeness and the three bounded M4 round-one repairs."""
from tests.support import test_env  # noqa: F401
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from app.services import patient_record_facts as f
from app.services.patient_record_fact_items import review_failures
from app.services.patient_record_fact_text_rules import form_fields, restore_lab_qualifier
from app.services.patient_record_fact_table_rules import literal_mapping
from tests.unit.test_patient_record_facts import META, unit, snapshot


class Round1Tests(unittest.TestCase):
    def extract(self, text, facts=(), document='入院记录', status='extracted', task=None):
        snap = snapshot([unit(text)])
        snap['documents'][0]['document_type'] = document
        work = f.build_work(snap)[0]; calls = []
        def call(name, context, *args):
            calls.append(context)
            return {'facts':copy.deepcopy(list(facts)),
                    'no_fact':['u1'] if status=='no_fact' else [],
                    'needs_review':['u1'] if status=='needs_review' else [],
                    'failed':['u1'] if status=='failed' else []}, META
        result = f.advance(work, {}, 'v', {}, call, _task=task or f.FACT_EXTRACT_TASK)
        return result, work, calls

    def test_partial_list_marks_only_missing_item_after_gate(self):
        result, work, calls = self.extract('检验：钠: 140 mmol/L，钾: 4.0 mmol/L',
            [{'ref':'u1','dimension':'lab_result','fields':{'name':'钠','result':'140','unit':'mmol/L'}}])
        self.assertEqual(len(result['facts']),2)
        self.assertEqual(result['facts'][0]['quality'],'confirmed')
        self.assertEqual(result['facts'][1]['quality'],'needs_review')
        self.assertEqual(result['facts'][1]['fields'],{'name':'钾','result':'4.0','unit':'mmol/L'})
        self.assertEqual([(x['fields']['name'],x['status']) for x in result['item_outcomes']],
                         [('钠','extracted'),('钾','extracted')])
        self.assertIsNone(result['item_outcomes'][1]['reason_code'])
        self.assertEqual(result['outcomes'][0]['status'],'needs_review')
        failures=review_failures([result])
        self.assertEqual(len(failures),0)
        self.assertEqual(len(calls),1)
        self.assertEqual(len(calls[0]['units'][0]['source_items']),2)
        atom = work['atoms'][0]
        for item in result['item_outcomes']:
            self.assertEqual(item['excerpt'], atom['text'][item['start']:item['end']])
        f.revalidate_stored_fact(result['facts'][0],{atom['atom_id']:atom})

    def test_no_fact_cannot_hide_inventory_and_groups_do_not_cross(self):
        text='检验：钠: 140 mmol/L'
        result,_,_=self.extract(text,status='no_fact',task=f.FACT_GROUPS[1][0])
        self.assertEqual(result['outcomes'][0]['status'],'needs_review')
        self.assertEqual(result['facts'][0]['fields'],{'name':'钠','result':'140','unit':'mmol/L'})
        self.assertEqual(result['facts'][0]['quality'],'needs_review')
        self.assertEqual(result['item_outcomes'][0]['status'],'extracted')
        result,_,_=self.extract(text,status='no_fact',task=f.FACT_GROUPS[0][0])
        self.assertEqual(result['outcomes'][0]['status'],'no_fact')
        self.assertFalse(result['item_outcomes'])

    def test_gate_failure_stays_failed_and_item_is_not_accounted(self):
        result,_,_=self.extract('检验：钠: 140 mmol/L',
            [{'ref':'u1','dimension':'lab_result','fields':{'name':'钠','result':'999'}}])
        self.assertFalse(result['facts'])
        self.assertEqual(result['outcomes'][0]['status'],'failed')
        self.assertEqual(result['outcomes'][0]['reason_code'],'FIELD_NOT_IN_EXCERPT')
        self.assertEqual(result['item_outcomes'][0]['status'],'needs_review')

    def test_numbered_diagnoses_and_labelled_fields(self):
        result,_,_=self.extract('入院诊断：1.肺炎；2.贫血',status='no_fact')
        self.assertEqual([x['fields']['name'] for x in result['item_outcomes']],['肺炎','贫血'])
        result,_,_=self.extract('讨论地点：办公室',status='no_fact')
        self.assertEqual(result['item_outcomes'][0]['fields'],{'name':'讨论地点','value':'办公室'})
        result,_,_=self.extract('1.肺炎：鉴别诊断讨论',status='no_fact')
        self.assertFalse(result['item_outcomes'])
        result,_,_=self.extract('入院诊断：（1）肺炎（2）贫血。治疗计划：1.休息',status='no_fact')
        self.assertEqual([x['fields']['name'] for x in result['item_outcomes']],['肺炎','贫血'])

    def test_lab_inventory_excludes_admin_fees_signatures_and_vitals(self):
        for text,document in [('病案号:123 入院时间:2026年01月01日 护理费:0','病案首页'),
                              ('检验记录 签名时间:2026年01月01日 体温:37.0','入院记录'),
                              ('触痛(-)，浮肿(-)','入院记录')]:
            result,_,_=self.extract(text,status='no_fact')
            self.assertFalse([x for x in result['item_outcomes'] if x['dimension']=='lab_result'],text)

    def test_explicit_qualitative_and_shared_lab_list_is_inventoried(self):
        result,_,_=self.extract('EB病毒抗体IgM 阳性。T-SPOT、血沉均正常',status='no_fact')
        self.assertEqual([x['fields'] for x in result['item_outcomes']],
                         [{'name':'EB病毒抗体IgM','result':'阳性'},
                          {'name':'T-SPOT','result':'正常'},{'name':'血沉','result':'正常'}])
        self.assertEqual([x['fields'] for x in result['facts']],
                         [{'name':'T-SPOT','result':'正常'},{'name':'血沉','result':'正常'}])

    def test_aligned_lab_row_no_fact_is_an_item_gap_not_layout_recovery(self):
        u=unit();rows=[['项目','结果'],['钠','140']]
        u.update(unit_type='table',table_rows=[[{'text':x,'col_span':1,'row_span':1} for x in row] for row in rows],
                 full_text='项目 结果\n钠 140')
        work=f.build_work(snapshot([u]))[0]
        def call(task,context,*args):
            if task==f.FACT_MAP_TASK:return {'series':[],'semantic_columns':[0,1]},META
            return {'facts':[],'no_fact':[a['ref'] for a in context['units']],'needs_review':[],'failed':[]},META
        result=f.advance(work,{},'v',{},call)
        self.assertFalse(result['facts'])
        self.assertEqual(len(result['item_outcomes']),1)
        self.assertEqual(result['item_outcomes'][0]['source']['row_no'],1)
        self.assertEqual(result['item_outcomes'][0]['reason_code'],'ITEM_OMITTED')
        changed=copy.deepcopy(work);changed['atoms'][1]['rule_aligned']=False
        result=f.advance(changed,{},'v',{},call)
        self.assertFalse(result['item_outcomes'])

    def test_performed_list_never_infers_plan_or_other_atom(self):
        for text in ('拟行“导尿、灌肠”', '建议行“导尿、灌肠”', '拒绝行“导尿、灌肠”',
                     '尚未行“导尿、灌肠”', '无须行“导尿、灌肠”', '不行“导尿、灌肠”'):
            result,_,_=self.extract(text,status='no_fact')
            self.assertFalse(result['item_outcomes'],text)
            self.assertFalse(result['facts'])
        result,_,_=self.extract('已实施导尿、灌肠',status='needs_review')
        self.assertEqual([x['fields']['name'] for x in result['item_outcomes']],['导尿','灌肠'])
        result,_,_=self.extract('牵引（悬吊治疗）、高压氧',status='no_fact')
        self.assertFalse(result['item_outcomes'])

    def test_equal_instances_cannot_share_one_returned_fact(self):
        result,_,_=self.extract('检验：钠: 140 mmol/L；钠: 140 mmol/L',
            [{'ref':'u1','dimension':'lab_result','fields':{'name':'钠','result':'140'}}])
        self.assertEqual([x['status'] for x in result['item_outcomes']],['extracted','needs_review'])

    def test_qualifier_restored_from_source_without_guessing(self):
        for flag,source in [('(非反应','项目甲:0.4(非反应'),('非反应性','项目甲:0.4(非反应性')]:
            result,work,_=self.extract(source,[{'ref':'u1','dimension':'lab_result',
                'fields':{'name':'项目甲','result':'0.4','abnormal_flag':flag}}])
            fields=result['facts'][0]['fields']
            self.assertEqual(fields['result'],source.split(':')[1])
            self.assertNotIn('abnormal_flag',fields)
            f.revalidate_stored_fact(result['facts'][0],{a['atom_id']:a for a in work['atoms']})
        for source in ('项目甲:0.4；项目乙:(非反应', '项目甲:0.45(非反应', '项目甲:0.4'):
            fields={'name':'项目甲','result':'0.4','abnormal_flag':'(非反应'}
            restore_lab_qualifier(fields,source)
            self.assertEqual(fields['result'],'0.4')
        fields={'name':'项目甲','result':'0.4','abnormal_flag':'t'}
        restore_lab_qualifier(fields,'项目甲:0.4t');f.enrich_cells('lab_result',fields)
        self.assertNotIn('abnormal_flag',fields)

    def test_special_care_zero_and_scale_admin_labels(self):
        self.assertEqual(form_fields('护理级别：特级护理 0 天 I级护理 3 天'),
            [{'name':'特级护理','value':'0 天'},{'name':'I级护理','value':'3 天'}])
        result,_,_=self.extract('病区名称: 康复中心',
            [{'ref':'u1','dimension':'basic_info','fields':{'name':'病区名称','value':'康复中心'}}],document='风险评估量表')
        self.assertEqual(len(result['facts']),1)
        result,_,_=self.extract('活动评分: 3',
            [{'ref':'u1','dimension':'basic_info','fields':{'name':'活动评分','value':'3'}}],document='风险评估量表')
        self.assertFalse(result['facts'])

    def test_composite_header_is_exact_not_substring(self):
        mapping=literal_mapping(['出院诊断 出院诊断','出院诊断 疾病编码','出院诊断 入院病情'],'病案首页')
        self.assertEqual(mapping['series'][1],{'dimension':'basic_info','columns':{'value':2},'constants':{'name':'入院病情'}})
        self.assertIsNone(literal_mapping(['出院诊断 abc','疾病编码','入院病情'],'病案首页'))

    def test_interleaved_homepage_selector_remains_source_bound(self):
        header=['疾\n出院诊断\n编','病 入院\n码 病情','出院诊断','疾病\n编码','入院\n病情']
        rows=[header,['主要诊断:肺炎','1','','',''],['其他诊断:-','','','','']]
        u=unit();u.update(unit_type='table',table_rows=[[{'text':x,'col_span':1,'row_span':1} for x in row] for row in rows],
                         full_text='\n'.join(' '.join(row) for row in rows))
        snap=snapshot([u]);snap['documents'][0]['document_type']='病案首页'
        work=f.build_work(snap)[0]
        result=f.advance(work,{},'v',{},lambda *args: (_ for _ in ()).throw(AssertionError('no model')))
        condition=next(x for x in result['facts'] if x['dimension']=='basic_info')
        diagnosis=next(x for x in result['facts'] if x['dimension']=='diagnosis')
        self.assertEqual(len(result['facts']),2)
        self.assertEqual(diagnosis['fields']['name'],'肺炎')
        self.assertEqual(condition['fields'],{'name':'入院病情','value':'1'})
        self.assertEqual(condition['field_columns'],{'value':[1]})
        atoms={a['atom_id']:a for a in work['atoms']}
        f.revalidate_stored_fact(condition,atoms)
        forged=copy.deepcopy(condition);forged['fields']['value']='4'
        with self.assertRaisesRegex(ValueError,'FIELD_NOT_IN_EXCERPT'):
            f.revalidate_stored_fact(forged,atoms)

    def test_numbered_advice_continuation_with_other_class_is_filtered(self):
        snap=snapshot([unit('出院医嘱：'),{**unit('1.门诊随访'), 'unit_id':'other','order_index':1}])
        snap['documents'][0]['document_type']='出院记录'
        work=f.build_work(snap)[0]
        def call(*args):
            return {'facts':[{'ref':'u2','dimension':'medication_order','fields':{'name':'门诊随访','order_type':'其他'}}],
                    'no_fact':['u1'],'needs_review':[],'failed':[]},META
        result=f.advance(work,{},'v',{},call,_task=f.FACT_GROUPS[1][0])
        self.assertFalse(result['facts'])

    def test_advice_removed_but_drugs_and_real_non_drug_rows_survive(self):
        for text,name in [('出院医嘱：加强护理，合理饮食','加强护理'),
                          ('出院医嘱：门诊随访；口服阿莫西林','门诊随访'),
                          ('病情变化，及时就诊','及时就诊')]:
            result,_,_=self.extract(text,[{'ref':'u1','dimension':'medication_order',
                                         'fields':{'name':name,'order_type':'出院带药'}}])
            self.assertFalse(result['facts'],text)
            self.assertEqual(result['excluded_facts'][0]['reason_code'],'NOT_COUNTED_BY_RULE')
        for text,name in [('出院带药：阿莫西林','阿莫西林'),('出院带药：口服药物甲','药物甲')]:
            result,_,_=self.extract(text,[{'ref':'u1','dimension':'medication_order',
                                         'fields':{'name':name,'order_type':'出院带药'}}])
            self.assertEqual(len(result['facts']),1,text)
        u=unit(); rows=[['年月日时分','医嘱内容'],['2026-01-01 12:00','普通饮食'],['2026-01-01 12:01','Ⅰ级护理']]
        u.update(unit_type='table', table_rows=[[{'text':x,'col_span':1,'row_span':1} for x in row] for row in rows],
                 full_text='\n'.join(' '.join(row) for row in rows))
        snap=snapshot([u]);snap['documents'][0]['document_type']='出院带药医嘱单'
        work=f.build_work(snap)[0]
        result=f.advance(work,{},'v',{},lambda *args: (_ for _ in ()).throw(AssertionError('no model')))
        self.assertEqual(len(result['facts']),2)
        self.assertTrue(all(x['fields']['order_type']=='其他' for x in result['facts']))
        for fact in result['facts']:
            f.revalidate_stored_fact(fact,{a['atom_id']:a for a in work['atoms']})


class RecordedResponseTests(unittest.TestCase):
    def test_strict_hash_checks_remain_and_diagnostic_never_changes_source(self):
        from app.services.patient_record_facts_replay import Replay, sha
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'calls.jsonl'
            context={'units':[{'ref':'u1','text':'原始来源'}]}
            row={'format':1,'task':'task','request_hash':sha({**context,'source_kind':'patient_record','source_id':'v'}),
                 'prompt_hash':'old','result':{'facts':[]},'meta':META}
            path.write_text(json.dumps({**row,'record_hash':sha(row)}))
            with patch('app.services.patient_record_facts_replay.prompt_hash',return_value='new'):
                with self.assertRaisesRegex(ValueError,'REPLAY_MISSING'):
                    Replay(path)('task',context,object,'v',{})
                diagnostic=Replay(path,recorded_responses=True)
                new={'units':[{**context['units'][0],'source_items':[]}]}
                diagnostic('task',new,object,'v',{})
                self.assertEqual(len(diagnostic.contract_drift),1)
                changed={'units':[{'ref':'u1','text':'不同来源','source_items':[]}]}
                with self.assertRaisesRegex(ValueError,'REPLAY_MISSING'):
                    Replay(path,recorded_responses=True)('task',changed,object,'v',{})
