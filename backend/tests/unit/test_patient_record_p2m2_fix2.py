"""Sanitized literal rows from Q03/Q06 fix1 recordings; no external I/O."""
from tests.support.patient_record_real_fixture import resolve_real_fixture, LazyRealJSON
import asyncio
import copy
import json
from pathlib import Path
import threading
import unittest
from unittest.mock import patch
from contextlib import contextmanager

from app.services.patient_record_qa_service import QAService

CASES = LazyRealJSON('patient_record_qa/fix2.json')


def engine(case):
    obj = QAService(case['context'], None, None, None, None)
    obj.sources = {s['source_ref']:copy.deepcopy(s) for s in case['sources']}
    return obj


class Safety(unittest.TestCase):
    def test_native_rows_have_exact_ranges_without_invented_headers(self):
        from app.services.patient_record_tools import physical_table_rows
        rows=[['记录日期','血氧饱和度%','评估者'],['2026-02-26 11:15','100',''],['2026-02-26 11:30','100','']]
        text='\n'.join(' '.join(row) for row in rows)
        unit={'table_ref':{'raw_structure':{'rows':rows}}}
        actual=physical_table_rows(unit,text,'table_text',0,len(text),'')
        self.assertEqual(len(actual),3)
        self.assertFalse(actual[1]['context_supplied'])
        self.assertEqual(text[actual[1]['start']:actual[1]['end']].rstrip(),'2026-02-26 11:15 100')

    def test_classified_row_uses_its_physical_range_and_keeps_repeated_rows(self):
        obj=engine(CASES[1]);s=CASES[1]['sources'][0];fact=CASES[1]['classified'][1]
        text=s['excerpt'];a=text.index('2026-02-26 11:30');b=text.index('\n',a)
        item={'source':s,'text':text,'table_rows':[{'row_no':2,'start':a,'end':b,'cells':[]} ]}
        draft=obj.classified_draft(fact,[item])
        self.assertEqual(draft['citations'][0]['excerpt'],text[a:b].rstrip())
        self.assertTrue(obj.gate(draft))

    def test_recorded_search_absence_never_passes_even_with_valid_citation(self):
        for case in CASES:
            obj = engine(case); source = case['sources'][0]
            for text in case['absence_texts']:
                with self.subTest(text=text):
                    self.assertIsNone(obj.gate({'text':text, 'citations':[{
                        'source_ref':source['source_ref'], 'excerpt':source['excerpt']}]}))

    def test_literal_clinical_negation_suspicion_plan_and_recorded_absence_are_allowed(self):
        from app.services.patient_record_qa_evidence import digest
        for text in ('未见明显异常。','考虑肺炎。','拟行手术。','家族史未记载。'):
            obj=engine(CASES[0]);s=next(iter(obj.sources.values()))
            s.update(start=0,end=len(text),excerpt=text,content_hash=digest(text))
            self.assertTrue(obj.gate({'text':text,'citations':[{'source_ref':s['source_ref'],'excerpt':text}]}))

    def test_arbitrary_wrong_offsets_still_rejected(self):
        for case in CASES:
            for fact in case['composed']:
                self.assertIsNone(engine(case).gate(fact))

    def test_direct_classified_candidates_keep_real_rows_and_returned_sources(self):
        for case in CASES:
            obj=engine(case)
            originals=[{'source':s,'text':s['excerpt']} for s in case['sources']]
            drafts=[obj.classified_draft(f,originals) for f in case['classified']]
            self.assertEqual(len(drafts),len(case['classified']))
            for fact, draft in zip(case['classified'],drafts):
                self.assertEqual(draft['candidate_ids'],[fact['occurrence_id']])
                self.assertTrue(obj.gate(draft))

    def test_model_citations_do_not_request_arithmetic_offsets(self):
        from app.services.patient_record_qa_service import SCHEMAS
        schema=SCHEMAS['extract'].model_json_schema()
        refs=[v for v in schema['$defs'].values() if 'source_ref' in v.get('properties',{})]
        self.assertTrue(refs)
        self.assertNotIn('start',refs[0]['properties'])
        self.assertNotIn('end',refs[0]['properties'])


class Stream(unittest.IsolatedAsyncioTestCase):
    async def test_transient_pool_timeout_does_not_end_stream(self):
        from app.services import patient_record_qa_store as store
        from psycopg_pool import PoolTimeout
        final={'status':'complete','message_id':'m','result':{'facts':[]}}
        with patch.object(store,'load',side_effect=[PoolTimeout('private connection details'),final]) as load:
            stream=store.stream_states('s',None,'r',interval=.001)
            async def terminal():
                saw_heartbeat=False
                async for state in stream:
                    self.assertNotIn('private',str(state))
                    if state.get('status') in store.TERMINAL:
                        self.assertTrue(saw_heartbeat)
                        return state
                    self.assertEqual(state['status'],'running')
                    self.assertTrue(state['progress']['heartbeat'])
                    saw_heartbeat=True
                self.fail('stream ended without its final state')
            try:
                self.assertEqual(await asyncio.wait_for(terminal(),3),final)
                self.assertEqual(load.call_count,2)
                with self.assertRaises(StopAsyncIteration):
                    await asyncio.wait_for(anext(stream),3)
            finally:
                await stream.aclose()

    async def test_blocked_load_keeps_sending_heartbeat_then_final(self):
        from app.services import patient_record_qa_store as store
        release=threading.Event();started=threading.Event();calls=[]
        def blocked(*args):
            calls.append(1);started.set();release.wait(3)
            return {'status':'complete','message_id':'m','result':{'facts':[]}}
        try:
            with patch.object(store,'load',blocked):
                stream=store.stream_states('s',None,'r',interval=.01,
                    initial={'message_id':'m','progress':{'step':3,'calls':4}})
                for _ in range(4):
                    state=await asyncio.wait_for(anext(stream),.3)
                    self.assertTrue(state['progress']['heartbeat'])
                    self.assertEqual(state['message_id'],'m')
                    self.assertEqual(state['progress']['step'],3)
                self.assertEqual(len(calls),1)
                release.set()
                self.assertEqual((await anext(stream))['status'],'complete')
                await stream.aclose()
        finally:release.set()

    async def test_polling_never_requests_row_lock_on_running_state(self):
        from app.services import patient_record_qa_store as store
        @contextmanager
        def conn():yield object()
        def fetch(conn,sql,args):
            self.assertNotIn('FOR UPDATE',sql)
            return {'state_json':json.dumps({'status':'running','accepted_at':store.time.time()})}
        with patch.object(store,'get_conn',conn),patch.object(store.chat,'binding',return_value=({'binding_id':'b'},{})),patch.object(store,'fetch_one',fetch):
            self.assertEqual(store.load('s',None,'r')['status'],'running')

    async def test_idle_state_heartbeats_and_disconnect_do_not_accumulate_polls(self):
        from app.services import patient_record_qa_store as store
        state={'status':'running','message_id':'m','progress':{'step':3}}
        # This tests idle/disconnect polling, not whether a real executor can
        # start within 1ms. Blocked real-thread heartbeats are tested above.
        async def immediate(func,*args):
            return func(*args)
        with patch.object(store,'load',return_value=state) as load, \
             patch.object(store.asyncio,'to_thread',side_effect=immediate):
            stream=store.stream_states('s',None,'r',interval=.001)
            self.assertEqual(await anext(stream),state)
            self.assertEqual(await anext(stream),state)
            await stream.aclose()
            count=load.call_count
            await asyncio.sleep(.02)
            self.assertEqual(load.call_count,count)

    async def test_expiry_rereads_terminal_state_and_never_overwrites_it(self):
        from app.services import patient_record_qa_store as store
        @contextmanager
        def conn():yield object()
        old={'state_json':json.dumps({'status':'running','accepted_at':0})}
        final={'status':'complete','result':{'facts':[]}}
        with patch.object(store,'get_conn',conn),patch.object(store.chat,'binding',return_value=({'binding_id':'b'},{})),patch.object(store,'fetch_one',side_effect=[old,{'state_json':json.dumps(final)}]),patch.object(store,'write_terminal') as write:
            self.assertEqual(store.load('s',None,'r'),final)
            write.assert_not_called()


class CandidateRetention(unittest.IsolatedAsyncioTestCase):
    async def test_document_heading_is_read_not_promoted_from_directory(self):
        obj=engine(CASES[0]);calls=[]
        obj.context['directory']={'items':[{'document_id':'doc','start_page':28,'start_unit_id':'28:heading'}]}
        async def tool(name,**params):
            calls.append((name,params));return {'items':[{'text':'长期医嘱单','source':{'source_ref':'heading-read'}}]}
        obj.tool=tool
        result=await obj.document_context({'sources':[{'record_document_id':'doc'}]})
        self.assertEqual(calls,[('read_original',{'page_no':28,'unit_id':'28:heading'})])
        self.assertEqual(result[0]['source']['source_ref'],'heading-read')

    async def test_organization_cannot_drop_rows_or_inject_unknown_ids(self):
        obj=engine(CASES[0])
        drafts=[obj.classified_draft(f,[{'source':s,'text':s['excerpt']} for s in CASES[0]['sources']]) for f in CASES[0]['classified']]
        seen=[]
        async def call(stage,body):
            seen.append(body)
            return {'ordered_ids':['0','invented','0'],'clues':[]}
        obj.call=call
        result,_=await obj.organize('逐行列出',drafts+drafts,[])
        self.assertEqual(len(result),len(drafts))
        self.assertEqual([f['candidate_ids'] for f in result],[f['candidate_ids'] for f in drafts])
        self.assertNotIn('originals',seen[0])
        self.assertNotIn('citations',seen[0]['facts'][0])

    async def test_budget_stop_keeps_every_candidate_for_verification(self):
        from app.services.patient_record_qa_service import BudgetStop, input_bound, LIMITS
        obj=engine(CASES[1]);obj.question='时间和读数'
        drafts=[obj.classified_draft(f,[{'source':s,'text':s['excerpt']} for s in CASES[1]['sources']]) for f in CASES[1]['classified']]
        async def call(*args):raise BudgetStop('输入超出步骤预算')
        obj.call=call
        result,_=await obj.organize(obj.question,drafts,[])
        self.assertEqual(len(result),5)
        accepted=[{**f,'id':str(i),'sources':obj.gate(f)} for i,f in enumerate(result)]
        batches=[b async for b in obj.verification_batches(accepted)]
        self.assertEqual(sum(map(len,batches)),5)
        payload=obj.verify_payload(batches[0])
        self.assertEqual(len(payload['originals']),1)
        self.assertLessEqual(input_bound('verify',payload),LIMITS['verify'][1])

    async def test_relative_surgery_date_uses_returned_original_not_classification(self):
        from app.services.patient_record_qa_evidence import digest
        obj=engine(CASES[1]);obj.question='手术当天血氧读数'
        text='患儿于今日2026-02-26 10:15:00-2026-02-26 10:40:00在静吸复合麻醉下行头部血管闭合或'
        source={**CASES[1]['sources'][0],'source_ref':'anchor','unit_id':'8:blocks:1',
                'representation':'full_text','start':0,'end':len(text),'excerpt':text,'content_hash':digest(text)}
        obj.sources['anchor']=source
        self.assertEqual(obj.verify_payload([])['question_context'][0]['excerpt'],text)
        source['returned']=False
        self.assertFalse(obj.verify_payload([])['question_context'])

    async def test_selected_originals_reach_extraction_without_keyword_hits(self):
        obj=engine(CASES[1]);obj.question='时间和读数'
        obj.classification_reads=[{'source':s,'text':s['excerpt']} for s in CASES[1]['sources']]
        seen=[]
        async def pages(*args,**kwargs):return [],'complete',[]
        async def call(stage,body):
            seen.extend(body['originals']);return {'facts':[],'clues':[]}
        obj.pages=pages;obj.call=call
        obj.merge_terms(['血氧监测'],'system',48)
        await obj.search_extract(['血氧监测'],'extract')
        self.assertTrue(any('2026-02-26 11:45 99' in i['text'] for i in seen))

    async def test_extraction_keeps_candidate_ids_available_for_original_corrections(self):
        obj=engine(CASES[1]);obj.question='时间和读数'
        f=CASES[1]['classified'][0];obj.selected={f['occurrence_id']:f}
        obj.classification_reads=[{'source':s,'text':s['excerpt']} for s in CASES[1]['sources']]
        seen=[]
        async def call(stage,body):seen.append(body);return {'facts':[],'clues':[]}
        obj.call=call
        await obj.search_extract([],'extract')
        self.assertEqual(seen[0]['classified'][0]['id'],f['occurrence_id'])
        self.assertEqual(seen[0]['classified'][0]['fields'],f['fields'])
