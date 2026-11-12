"""Synthetic snapshot delivery, typed citations and both QA engines; no external calls."""
from tests.support import test_env  # noqa
import asyncio
import copy
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from tests.support.model_targets import exact_target
from contextlib import ExitStack
from tests.support.his_facts import snapshot,detail
from tests.unit.test_patient_record_p2m2 import Harness
from app.services import patient_record_runtime_source as src,patient_record_qa_evidence as evidence
from app.services import patient_record_sourceqa_chunks as chunks,patient_record_sourceqa_service as sourceqa
from app.services.patient_record_qa_service import QAService
from app.services.material_blocks.assembly import DeliverySet


def material():
    frozen=snapshot(detail('a'),detail('b'))
    return dict(units=frozen['units'],parse_run_id='p'),dict(items=frozen['documents'])

class SnapshotRuntime(unittest.TestCase):
    def setUp(self):
        self.snap,self.directory=material()
        self.context=dict(user_id='u',version_id='v',parse_run_id='p',document_id='d',encounter_id='e',qa_run_id='q',source_kind='mda_medcase')
        self.stack=self.enterContext(ExitStack())
        self.stack.enter_context(patch.object(src,'snapshot_material',return_value=(self.snap,self.directory)))
        self.stack.enter_context(patch('app.services.patient_record_access.version',return_value={}))
        self.stack.enter_context(patch('app.services.patient_record_run_context.load_user',return_value=SimpleNamespace(user_id='u')))
        self.stack.enter_context(patch.object(evidence,'execute'))
    def register(self,**kw):
        u=self.snap['units'][0];text=u['full_text']
        return evidence.register(None,self.context,'call',unit_id=u['unit_id'],page_no=None,representation='full_text',
            start=0,end=len(text),text=text,quality='snapshot_original',citation_eligible=True,**kw)
    def test_acceptance_script_redacts_errors_and_checks_literal_replay(self):
        from scripts.acceptance.his_source_acceptance import verify_snapshot,verify_medications,verify_replay,main
        from app.services.patient_record_snapshots import normalize_payload,build_units
        from io import StringIO
        from contextlib import redirect_stdout
        raw=dict(info=dict(id='info',instid='synthetic',mc_code='synthetic'),data=[detail('a')])
        payload=normalize_payload(raw,'2026-01-01','2026-01-01');version=dict(version_id='v',parse_run_id='p',file_sha256='a'*64)
        units=build_units(payload,version)
        p,rebuilt,counts=verify_snapshot(payload.model_dump(),raw,version,units)
        self.assertEqual(counts['details'],1);self.assertEqual(verify_medications(p,rebuilt,version)['silent_dropping'],0)
        bad=copy.deepcopy(units);bad[0]['full_text']='伪造'
        with self.assertRaises(ValueError):verify_snapshot(payload.model_dump(),raw,version,bad)
        with self.assertRaises(ValueError):verify_replay({'citation':{'source_ref':'fake'}},[])
        out=StringIO()
        with redirect_stdout(out):code=main(['--verify-data','--imports-file','/tmp/private-patient-secret-missing'])
        self.assertEqual(code,1);self.assertNotIn('private-patient-secret',out.getvalue())

    def test_original_url_server_owned_emoji_and_identity_fields_reject_forgery(self):
        receipt=self.register();receipt['returned']=True
        self.assertIsNone(receipt['original_page_url']);self.assertIn('/snapshot/details/a',receipt['original_source_url'])
        self.assertTrue(evidence.valid_subset(receipt,{},qa_run_id='q',user_id='u'))
        for key,value in [('page_no',1),('original_source_url','https://evil'),('locator',{**receipt['locator'],'detail_id':'b'}),
                          ('locators',[receipt['locator']]),('version_id','other'),('parse_run_id','other'),('content_hash','bad')]:
            self.assertFalse(evidence.valid_subset(receipt,{key:value},qa_run_id='q',user_id='u'))
        for ctx in [('q','other'),('other','u')]:self.assertFalse(evidence.valid_subset(receipt,{},qa_run_id=ctx[0],user_id=ctx[1]))
        receipt['returned']=False;self.assertFalse(evidence.valid_subset(receipt,{},qa_run_id='q',user_id='u'))
        with self.assertRaises(ValueError): self.register(locator={**self.snap['units'][0]['source']['locator'],'detail_id':'b'})
    def test_multidetail_fragment_publication_replays_all_and_subrange_only_intersections(self):
        fragment=chunks.snapshot_fragments(self.snap['units'],self.directory)[0]
        self.assertEqual(len(fragment['locators']),2)
        result=sourceqa.public_result(None,self.context,dict(body='按记录 [S1]',completeness='answered'),{'S1':dict(fragment,chunk_id='internal',page_no=None)})
        citation=result['citations'][0];self.assertEqual(citation['unit_id'],'internal')
        self.assertTrue(citation['returned']);self.assertIsNone(citation['page_no'])
        locations=src.resolved_locations(citation,0,len(citation['excerpt']))['original_locations']
        self.assertEqual([x['locator']['detail_id'] for x in locations],['a','b'])
        second=fragment['locators'][1]
        only=src.resolved_locations(citation,second['chunk_start'],second['chunk_end'])['original_locations']
        self.assertEqual([x['locator']['detail_id'] for x in only],['b'])
        bad=copy.deepcopy(fragment);bad['locators'][1]['detail_id']='a'
        with self.assertRaises(ValueError):sourceqa.public_result(None,self.context,dict(body='错误 [S1]',completeness='answered'),{'S1':dict(bad,chunk_id='internal',page_no=None)})
        with self.assertRaises(ValueError):sourceqa.public_result(None,self.context,dict(body='错误 [S1,P1]',completeness='answered'),{'S1':dict(fragment,chunk_id='internal',page_no=None)})
    def test_long_fragments_preserve_every_codepoint_and_no_cross_document_merging(self):
        self.snap['units'][0]['full_text']='甲😀\n'*3000
        projected=chunks.snapshot_fragments(self.snap['units'],self.directory)
        self.assertEqual(''.join(f['text'][:l['chunk_end']] for f in projected for l in f['locators'] if l['detail_id']=='a'),'甲😀\n'*3000)
        separate=copy.deepcopy(self.directory);first=separate['items'][0];separate['items']=[dict(first,unit_ids=[u['unit_id']],document_id=str(i)) for i,u in enumerate(self.snap['units'])]
        self.assertEqual({f['record_document_id'] for f in chunks.snapshot_fragments(self.snap['units'],separate)}, {'0','1'})
    def test_sourceqa_shared_loop_preset_model_publishes_pageless_multidetail(self):
        import json
        from unittest.mock import MagicMock
        from app.services import source_qa_service as loop
        from app.services.source_qa_contract import freeze
        fragment=chunks.snapshot_fragments(self.snap['units'],self.directory)[0]
        fragment.update(projection_id='projection',evidence_text_hash='hash',parse_run_id='p',run_id='p',version_id='v',source_identity={'doc_id':'d'},exact_evidence_scope={'doc_id':'d'},chunk_id='internal',candidate_id='internal',source_scope='patient_record',doc_id='d',source_unit_id=fragment['source_unit_id'],page_no=None,paragraph_id='internal',source_type='paragraph',structural_ref=None)
        frozen=freeze(question='记录甲药了吗',actor='u',session_id='s',context={'documents':[{'source_document_id':'d'}]},history=[],scope={})
        target=exact_target(model_name='qwen3.8-27b',qwen36_thinking_mode='disabled',api_base='http://preset',task_name='default_agent_turn_v1',resolved=None)
        captured=[]
        async def stream(*a,**kw):
            self.assertIn('甲药',json.dumps(kw['messages'],ensure_ascii=False))
            yield SimpleNamespace(type='text',data=json.dumps(dict(kind='answer',body='已记录甲药 [S1]',completeness='answered'),ensure_ascii=False))
            yield SimpleNamespace(type='terminal_receipt',data={'stop_reason':'stop'})
        def finish(turn,token,answer,**kw):
            if answer:captured.append(sourceqa.public_result(None,self.context,answer,{'S1':fragment}))
            elif kw.get('error'):captured.append(kw['error'])
        with patch.object(loop,'get_conn',return_value=MagicMock()),patch.object(loop,'retrieve',return_value=([fragment],{})),patch.object(loop,'revalidate'),patch('app.llm.chat_stream.stream_chat_completion_to_target',stream):
            result=asyncio.run(loop.execute_source_qa(frozen,turn_id='q',token='test',runtime_run_id='q',checkpoint_fn=MagicMock(),finish_fn=finish,resolve_target=lambda **kw:target))
        self.assertTrue(result['completed'],captured);self.assertEqual(captured[0]['status'],'complete')
        self.assertIsNone(captured[0]['citations'][0]['page_no']);self.assertEqual(len(captured[0]['citations'][0]['locators']),2)

    def test_sourceqa_neighbors_stay_in_document_and_omission_is_explicit(self):
        from app.services import patient_record_sourceqa_reading as reading,patient_record_sourceqa_index as index
        from app.services.document_source_reading_service import ReadingBudget
        self.snap['units'][0]['full_text']='甲😀'*2000
        rows=chunks.snapshot_fragments(self.snap['units'],self.directory)
        for i,r in enumerate(rows):r.update(chunk_id=str(i),page_no=None)
        context={**self.context,'directory':self.directory}
        with patch.object(reading,'live',return_value=(context,{},{})),patch.object(index,'hydrate',return_value=[rows[0]]),patch.object(index,'page_units',return_value=rows):
            delivered,trace=reading.read(None,{},[rows[0]],ReadingBudget(max_total_bytes=len(rows[0]['text'].encode()),max_actions=3),lambda:None)
            self.assertEqual(delivered,[rows[0]]);self.assertFalse(trace['complete']);self.assertTrue(trace['omitted_chunk_ids'])
            with self.assertRaises(ValueError):reading.read(None,{},[rows[0]],ReadingBudget(),lambda:None,pages=[1])

    def test_six_step_preset_result_keeps_no_page_original_and_snapshot_notice(self):
        h=Harness(classification=False,text='记录甲药 1 mg',keywords=['甲药'])
        h.source.update(page_no=None,source_kind='mda_medcase',locator=self.snap['units'][0]['source']['locator'],original_page_url=None,
            original_source_url=src.replay_url(self.snap['units'][0]['source']['locator']),scan_origin=False)
        context={**self.context,'model_name':'qwen3.8-27b','qa_run_id':'run','source_metadata':{'notice':'静态快照'}}
        service=QAService(context,h.tool,h.model,h.publish,h.cancelled)
        result=asyncio.run(service.run('记录了什么'))
        self.assertTrue(result['facts'],result['gaps']);self.assertIsNone(result['facts'][0]['sources'][0]['page_no'])
        self.assertEqual(result['source_metadata']['notice'],'静态快照')
    def test_prepared_or_returned_does_not_become_actual_sent(self):
        source=self.register();source['returned']=True
        delivery=DeliverySet(self.context)
        self.assertFalse(delivery.allows(source['source_ref'],0,source['end']))
        payload=dict(items=[dict(text=source['excerpt'],source=source)])
        delivery.receive('patient_record_read_original',payload)
        self.assertTrue(delivery.allows(source['source_ref'],0,source['end']))
        self.assertFalse(delivery.allows(source['source_ref'],0,source['end']+1))
    def test_fixed_object_source_requires_version_manifest_and_detail_identity(self):
        from app.services.check_items_contract import source_location,object_basis_present
        loc=self.snap['units'][0]['source']['locator']
        source=dict(locator=loc,page_no=None,unit_id=loc['unit_id'],char_start=0,char_end=12)
        obj=dict(object_id='o',name='甲药',sources=[source]);snapshot=dict(objects=[obj])
        registry=SimpleNamespace(delivery_windows={})
        claim=dict(source,role='object_original',source_ref='r',start=0,end=5,quote='甲药')
        self.assertTrue(object_basis_present(snapshot,'o',[claim],registry))
        for key in ('version_id','parse_run_id','snapshot_sha256','manifest_sha256','detail_id','record_document_id'):
            bad=dict(claim,locator={**loc,key:'other'})
            self.assertNotEqual(source_location(source),source_location(bad))
            self.assertFalse(object_basis_present(snapshot,'o',[bad],registry))
