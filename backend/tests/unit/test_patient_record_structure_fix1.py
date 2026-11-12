"""Regression of repeated headers using the actual M2 replay, never remote inference."""
from tests.support import test_env  # noqa: F401
import asyncio
import json
import re
import copy
import unittest
from dataclasses import asdict
from unittest.mock import AsyncMock, patch
from psycopg.errors import UndefinedTable
from app.services import patient_record_structure as s
from app.services import patient_record_structure_storage as store
from app.services import patient_record_processing as parsing
from tests.unit.test_patient_record_structure import unit
from tests.unit import test_patient_record_pages as page_tests


def strong_signal_double(task, context, schema, version_id, policy):
    meta={'llm_mode':'remote_exact','model_name':'qwen3.8-27b','resolved_model_name':'qwen3.8-27b'}
    if task == s.TYPE_TASK:
        # No page/sample identifiers: classify only explicit headings, then abstain.
        for u in context['units']:
            text=''.join(u['text'].split())
            for category, pattern in s.TITLE_RULES:
                if re.fullmatch(pattern,text):
                    return {'document_type':category},meta
        return {'document_type':'未识别'},meta
    return {'decisions':[{'unit_id':c['unit_id'], 'decision':
        'continue' if 'continuation' in c['signals'] else 'new'} for c in context['candidates']]},meta


def run(pages):
    units,roles=s.reading_input(pages)
    state=s.initial_state(units,roles)
    while not state.get('complete'):
        state=s.advance(state,units,'offline',{},strong_signal_double)
    return state,units,roles


class RealHeaderRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        page_tests.PatientRecordPagesTests.setUpClass()
        cls.raw_counts={n:sum(len(parsing.content_units(p)) for p in result.pages)
                        for n,result in page_tests.PatientRecordPagesTests.results.items()}
        cls.results={n:run([(asdict(p),parsing.content_units(p)) for p in result.pages])
                     for n,result in page_tests.PatientRecordPagesTests.results.items()}

    def test_sample2_continuation_and_record_title(self):
        state,units,roles=self.results[2]
        nodes=state['nodes']
        death=[n for n in nodes if n['document_type']=='死亡记录']
        self.assertEqual([(n['start_page'],n['end_page']) for n in death],[(3,4)])
        first=next(n for n in nodes if n['start_page']==7)
        self.assertEqual(first['document_type'],'首次病程记录')
        self.assertGreaterEqual(first['end_page'],9)
        for page in (8,9):
            head=next(u for u in units if u['page_no']==page)
            self.assertNotIn(head['unit_id'],[n['start_unit_id'] for n in nodes])
        admission=[n for n in nodes if n['document_type']=='入院记录']
        self.assertEqual([(n['start_page'],n['end_page']) for n in admission],[(5,6)])
        self.assertFalse(any(len(n['unit_ids'])==1 for n in nodes))
        self.assertTrue(any(r['role']=='page_header' and r['page_no']==4 for r in roles.values()))

    def test_sample3_forms_do_not_merge(self):
        nodes=self.results[3][0]['nodes']
        self.assertEqual(nodes[0]['document_type'],'病案首页')
        nursing=[n for n in nodes if n['document_type']=='护理记录']
        self.assertEqual([(n['start_page'],n['end_page']) for n in nursing],[(57,114)])
        fees=[n for n in nodes if n['document_type']=='费用清单']
        self.assertEqual([(n['start_page'],n['end_page']) for n in fees],[(115,117)])
        for page in range(47,53):
            selected=[n for n in nodes if n['start_page']<=page<=n['end_page']]
            self.assertTrue(selected)
            self.assertFalse(any('医嘱' in n['document_type'] for n in selected))

    def test_sparse_calls_and_full_coverage(self):
        for number,(state,units,roles) in self.results.items():
            self.assertLessEqual(len(state['audits']),40,number)
            self.assertEqual(state['coverage']['uncovered'],0)
            self.assertEqual(state['coverage']['overlaps'],0)
            self.assertEqual(state['coverage']['raw_units_accounted'],self.raw_counts[number])


class Fix1Contracts(unittest.TestCase):
    def test_old_checkpoint_restarts_even_if_complete(self):
        units=[unit(0,'入院记录'),unit(1,'正文'*30)]
        old=s.initial_state(units,{})
        old.update(ruleset='patient_document_structure/1',complete=True,nodes=[{'stale':True}])
        new=s.advance(old,units,'offline',{},strong_signal_double)
        self.assertEqual(new['ruleset'],s.RULESET)
        self.assertNotEqual(new.get('nodes'),old['nodes'])

    def test_dispatch_before_tables_exist(self):
        for module,name,dispatch in ((store,'pending',store.dispatch),(parsing,'pending_batches',parsing.dispatch_batches)):
            redis=AsyncMock()
            with patch.object(module,name,side_effect=UndefinedTable('not initialized')):
                asyncio.run(dispatch({'redis':redis}))
            redis.enqueue_job.assert_not_called()

    def test_dispatch_does_not_hide_other_errors(self):
        with patch.object(store,'pending',side_effect=RuntimeError('unexpected')):
            with self.assertRaises(RuntimeError): asyncio.run(store.dispatch({'redis':AsyncMock()}))

class StructuralSignalTests(unittest.TestCase):
    def project(self,pages):
        raw=[({'selected_source':'ocr'},us) for us in pages]
        with patch.object(s,'page_reading_view',side_effect=lambda t,us:{'units':copy.deepcopy(us)}):
            return run(raw)

    def test_fuzzy_split_header_is_role_body_is_not(self):
        a=[unit(0,'示例市人民医院'),unit(1,'死亡记录'),unit(2,'姓名：某某'),unit(3,'科室：内科'),unit(4,'住院号：123'),unit(5,'正文'*40)]
        b=[unit(6,'示例市人民医院',2),unit(7,'死亡记录',2),unit(8,'姓名:某某 科室:内科',2),unit(9,'住院号:123',2),unit(10,'12. 贫血？',2),unit(11,'续写'*40,2)]
        state,units,roles=self.project([a,b])
        self.assertEqual(len(state['nodes']),1)
        self.assertEqual(state['nodes'][0]['document_type'],'死亡记录')
        self.assertEqual({roles[str(i)]['role'] for i in range(6,10)},{'page_header'})
        self.assertIn('10',[u['unit_id'] for u in units])

    def test_same_page_date_title_is_one_boundary_unknown_stays_independent(self):
        units=[unit(0,'首次病程记录'),unit(1,'正文'*30),unit(2,'2024-07-10 17:25'),
               unit(3,'未知病程记录'),unit(4,'正文'*30)]
        state=s.initial_state(units,{})
        while not state.get('complete'): state=s.advance(state,units,'test',{},strong_signal_double)
        self.assertEqual([n['unit_ids'] for n in state['nodes']],[['0','1'],['2','3','4']])
        self.assertEqual(state['nodes'][1]['document_type'],'未识别')

    def test_title_fragment_cannot_be_created_by_model(self):
        units=[unit(0,'入院记录'),unit(1,'病案首页'),unit(2,'正文'*40)]
        state=s.initial_state(units,{})
        while not state.get('complete'): state=s.advance(state,units,'test',{},strong_signal_double)
        self.assertEqual(len(state['nodes']),1)
        # A separate title-only page remains representable.
        units=[unit(0,'入院记录'),unit(1,'费用清单',2),unit(2,'项目'*40,2)]
        state=s.initial_state(units,{})
        while not state.get('complete'): state=s.advance(state,units,'test',{},strong_signal_double)
        self.assertEqual(len(state['nodes']),2)

    def test_weak_gaps_and_bare_dates_never_call_boundary_model(self):
        units=[unit(0,'正文'*30),unit(1,'2024-07-10 17:25',2),unit(2,'继续正文'*30,2)]
        self.assertEqual(s.initial_state(units,{})['jobs'],[])

    def test_body_record_type_beats_generic_header(self):
        units=[{**unit(0,'2024-07-10 17:25'),'header_title':'病程记录'},unit(1,'首次病程记录'),unit(2,'正文'*30)]
        self.assertEqual(s.rule_type(units),'首次病程记录')
        units[1]['full_text']='陌生病程记录'
        self.assertIsNone(s.rule_type(units))

    def test_repeated_table_does_not_erase_independent_same_page_heading(self):
        table='日期 时间 意识 体温 心率 呼吸 血压 血氧 入量 出量 护理措施 护士签名\n'+('数据 '*30)
        a=[unit(0,'示例市人民医院'),unit(1,table,kind='table')]
        b=[unit(2,'示例市人民医院',2),unit(3,table,2,'table'),unit(4,'未知独立表单',2),unit(5,'新正文'*30,2)]
        state,units,roles=self.project([a,b])
        self.assertEqual(len(state['nodes']),2)
        self.assertEqual(state['nodes'][1]['start_unit_id'],'4')
        self.assertNotIn('4',roles)
