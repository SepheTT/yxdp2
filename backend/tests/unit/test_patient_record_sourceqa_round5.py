"""Question selection, original-backed lookup and closed-world denial prerequisites."""
from tests.support import test_env  # noqa: F401
import copy
import json
import time
import unittest
from contextlib import ExitStack
from unittest.mock import MagicMock, patch
from app.services import patient_record_sourceqa_facts as facts
from app.services import patient_record_sourceqa_reading as reading
from app.services import patient_record_sourceqa_index as index
from app.services.document_source_reading_service import ReadingBudget
from app.services.source_qa_service import generation_messages, admit_units
from tests.unit.test_patient_record_sourceqa_facts import parent, fake_medication_projection
from tests.unit.test_patient_record_sourceqa_review_batches import fixture, supported


class Selection(unittest.TestCase):
    def rows(self):
        return [dict(entry_id='a'*24, name='阿莫西林',classification='undetermined',
                     issues=['FIELD_MISSING:execution_date'],source_role='order',start_time='2026-10-01 09:00'),
                dict(entry_id='b'*24, name='合成未知药',source_role='order',stop_time='2026-10-02 09:00'),
                dict(entry_id='c'*24, name='华法林',source_role='order')]

    def test_known_target_without_execution_date_is_full_not_dropped(self):
        rows=self.rows();original=copy.deepcopy(rows)
        selected,unknown,excluded=facts.select_medications(rows,'用了哪些抗菌药？')
        self.assertEqual([r['name'] for r in selected],['阿莫西林'])
        self.assertEqual(selected[0]['issues'],['FIELD_MISSING:execution_date'])
        self.assertEqual(selected[0]['classification'],'undetermined')
        self.assertEqual(unknown,[dict(entry_id='b'*24,name='合成未知药',has_start=False,has_stop=True)])
        self.assertEqual(excluded[0]['drug_classes'],['anticoagulant','antithrombotic'])
        self.assertTrue(excluded[0]['class_sources']);self.assertEqual(rows,original)

    def test_missing_class_source_never_treats_unknown_as_outside(self):
        with patch('app.services.material_blocks.scope.assets',return_value={}):
            selected,index_rows,excluded=facts.select_medications(self.rows(),'用了哪些抗菌药？')
        self.assertEqual(selected,[]);self.assertEqual(excluded,[]);self.assertEqual(len(index_rows),3)
        self.assertFalse(any('citations' in r for r in index_rows))

    def test_generic_medication_question_retains_full_list(self):
        for question in ('用了哪些药，各用了多久？','所有用药有哪些？'):
            selected,index_rows,excluded=facts.select_medications(self.rows(),question)
            self.assertEqual(selected,self.rows());self.assertEqual(index_rows,[])

    def test_specific_test_and_diagnosis_only_match_observed_names(self):
        rows=[dict(fact_id='f1',fields=dict(name='肌酐')),dict(fact_id='f2',fields=dict(name='血糖'))]
        self.assertEqual(facts.fact_name_filter(rows,'肌酐检验结果如何？','lab_result'),rows[:1])
        self.assertEqual(facts.fact_name_filter(rows,'有哪些检验异常？','lab_result'),rows)
        dx=[dict(fields=dict(name='糖尿病')),dict(fields=dict(name='脑梗死'))]
        self.assertEqual(facts.fact_name_filter(dx,'糖尿病诊断记录？','diagnosis'),dx[:1])
        self.assertIn('key_labs',facts.requested_blocks('肌酐检验结果如何？'))

    def prepare(self, lookup=None, name='合成未知药'):
        text=f'{name} 开始：2026-10-01 09:00 停止：2026-10-03 08:30'
        physical=parent(text)
        source=dict(source_ref='receipt',page_no=1,unit_id='u',representation='full_text',start=0,end=len(text),citation_eligible=True)
        row=dict(entry_id='b'*24,name=name,classification='undetermined',source_role='order',issues=['FIELD_MISSING:execution_date'],
                 start_time='2026-10-01 09:00',stop_time='2026-10-03 08:30',sources=[dict(page_no=1,unit_id='u',char_start=0,char_end=len(text))])
        ctx=dict(user_id='user',session_id='s',qa_run_id='q',encounter_id='e',version_id='v',parse_run_id='p',
                 document_id='d',generation_id='g',revision=1,source_kind='pdf')
        frozen=dict(hash='synthetic-hash',version='source-qa/v2',patient_record_context=ctx,question='用了哪些抗菌药？',history=[])
        with ExitStack() as stack:
            stack.enter_context(patch.object(index,'page_units',return_value=[physical]))
            stack.enter_context(patch('app.services.patient_record_qa_evidence.mark_returned'))
            stack.enter_context(patch('app.services.patient_record_medication_tool.material_list',return_value={'status':'complete'}))
            stack.enter_context(patch('app.services.patient_record_medication_tool.SourceQAMedications',return_value=fake_medication_projection(row)))
            reader=stack.enter_context(patch.dict('app.services.patient_record_slim_tools.EXECUTORS', {
                'patient_record_read_original':lambda *a:dict(items=[dict(text=text,source=source)],has_more=False)}))
            units,audit=facts.prepare(MagicMock(),frozen,{}, {},ReadingBudget(max_total_bytes=24000,max_actions=3),lambda:None,
                **({'entry_ids':lookup} if lookup is not None else {}))
        return frozen,units,audit

    def test_index_only_initial_delivery_and_lookup_gets_original_and_display(self):
        frozen,units,audit=self.prepare()
        self.assertEqual(units,[]);self.assertEqual(audit['facts'],0)
        messages,size=generation_messages(frozen,{},[dict(record_facts_audit=audit)],None,True)
        payload=json.loads(messages[1]['content'])['record_materials']
        self.assertEqual(payload['facts'],[]);self.assertEqual(len(payload['medication_index']),1)
        self.assertLess(size,67200);self.assertFalse(payload['medication_coverage']['category_complete'])
        frozen,units,audit=self.prepare({'b'*24})
        self.assertEqual(audit['lookup_delivered_ids'],['b'*24])
        self.assertEqual(units[0]['evidence_text'],'合成未知药 开始：2026-10-01 09:00 停止：2026-10-03 08:30')
        sources={};admit_units(frozen,sources,units)
        payload=facts.model_materials(sources,question=frozen['question'])
        self.assertEqual(payload['platform_calculations'][0]['display'],'47.5 小时（跨 2 个日期）')
        self.assertEqual(payload['facts'][0]['citations'],['S1'])
        self.assertTrue(payload['medication_coverage']['index_read_complete'])

    def test_known_category_is_delivered_with_original_display_and_budget_margin(self):
        frozen,units,audit=self.prepare(name='阿莫西林')
        sources={};admit_units(frozen,sources,units)
        messages,size=generation_messages(frozen,sources,[dict(record_facts_audit=audit)],None,True)
        materials=json.loads(messages[1]['content'])['record_materials']
        self.assertEqual(materials['facts'][0]['name'],'阿莫西林')
        self.assertEqual(materials['facts'][0]['issues'],['FIELD_MISSING:execution_date'])
        self.assertEqual(materials['facts'][0]['classification'],'undetermined')
        self.assertEqual(materials['facts'][0]['citations'],['S1'])
        self.assertEqual(materials['platform_calculations'][0]['display'],'47.5 小时（跨 2 个日期）')
        self.assertTrue(materials['medication_coverage']['category_complete'])
        self.assertLessEqual(size,96000*.7)
        self.assertEqual(materials['medication_index'],[])

    def test_unknown_or_cross_record_lookup_id_does_not_mint_a_fact(self):
        with self.assertRaisesRegex(ValueError, 'source_qa_lookup_entry_not_in_index'):
            self.prepare({'a'*24})
        self.assertEqual(facts.lookup_entry_ids('核对 m_'+ 'b'*24 +' 和 '+ 'a'*24),{'a'*24,'b'*24})
        self.assertEqual(facts.lookup_entry_ids('prefix'+ 'b'*24+'suffix'),set())

    def test_lookup_reader_uses_existing_prepare_not_semantic_search(self):
        frozen,_,_=self.prepare();conn=MagicMock();conn.__enter__.return_value=conn
        with patch.object(reading,'get_conn',return_value=conn),patch.object(reading,'live',return_value=({}, {}, {})), \
             patch.object(facts,'prepare',return_value=([],dict(selection_policy=facts.SELECTION_POLICY,
                requested_dimensions=['medications'],delivered_dimensions={'medications':0},gaps=[]))) as prepare, \
             patch.object(index,'authorize_retrieval_transmission') as transmission:
            _,trace=reading.retrieve(frozen,'核对 '+ 'b'*24,ReadingBudget(max_total_bytes=24000,max_actions=3),time.monotonic()+30,lambda:None,[dict(chunk_id='old')])
        self.assertEqual(prepare.call_args.kwargs['entry_ids'],{'b'*24});transmission.assert_not_called()
        self.assertEqual(trace['retrieval']['status'],'published_facts_first')

    def test_irrelevant_fact_growth_never_adds_full_originals(self):
        target=self.rows()[0];other=dict(self.rows()[2],sources=['x'*20000])
        selected,unknown,excluded=facts.select_medications([target]+[dict(other,entry_id=f'{i:024x}') for i in range(200)],'抗菌药有哪些？')
        self.assertEqual(selected,[target]);self.assertEqual(unknown,[])
        self.assertLess(len(json.dumps(excluded,ensure_ascii=False).encode()),50000)

    def test_unread_index_and_partial_projection_block_denial(self):
        frozen,_,audit=self.prepare()
        materials=facts.model_materials({},question=frozen['question'],navigation=audit)
        segment=dict(segment_id='segment-1',text='未使用抗菌药物。',evidence_unit_refs=[])
        self.assertIsNotNone(facts.negative_issue(segment,materials,frozen['question']))
        for text in ('尚不能确认是否使用抗菌药物。','材料缺失不代表未使用抗菌药物。','不能排除其他抗菌药物。'):
            self.assertIsNone(facts.negative_issue(dict(segment,text=text),materials,frozen['question']))
        frozen,units,audit=self.prepare({'b'*24});sources={};admit_units(frozen,sources,units)
        materials=facts.model_materials(sources,question=frozen['question'])
        self.assertIsNotNone(facts.negative_issue(segment,materials,frozen['question']))
        self.assertIsNone(facts.negative_issue(dict(segment,evidence_unit_refs=['S1']),materials,frozen['question']))
        materials['medication_coverage']['index_complete']=False
        self.assertIsNotNone(facts.negative_issue(dict(segment,evidence_unit_refs=['S1']),materials,frozen['question']))


class NegativeReview(unittest.IsolatedAsyncioTestCase):
    async def test_model_cannot_waive_negative_prerequisite(self):
        e,_,sources=fixture(count=1)
        e.frozen['question']='用了哪些抗菌药？'
        sources['S1']['_record_fact_packet']=dict(selection_policy=facts.SELECTION_POLICY,facts=[],calculations=[],
            medication_index=[dict(entry_id='a'*24,name='合成未知药',has_start=False,has_stop=False)],
            medication_coverage=dict(index_complete=True,target_count=0,category_complete=False))
        async def call(role,task,messages,deadline):
            payload=json.loads(messages[1]['content'])
            return supported(payload)
        with patch.object(e,'call',side_effect=call):
            passed=await e.assess(dict(kind='answer',body='未使用抗菌药物[S1]。',completeness='answered'),sources,time.monotonic()+30,'semantic_review')
        self.assertFalse(passed)
        self.assertEqual(e.receipt['reviews'][-1]['segment_reviews'][0]['verdict'],'unsupported')
        self.assertIn('完整',e.receipt['review_issues'][-1][0]['reason'])
