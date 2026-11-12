"""r17 recording, grouped isolation and billing regression contracts."""
from tests.support import test_env  # noqa
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from app.services import patient_record_facts as f
from tests.unit.test_patient_record_facts import unit, snapshot, META, no_fact

class Fix8Tests(unittest.TestCase):
    def test_recording_preserves_route_identity_and_replay_rejects_mismatch(self):
        from app.services.patient_record_facts_replay import Recorder, Replay
        from app.services.patient_record_fact_schema import Extraction
        from app.services.patient_record_models import validate_meta
        for name in ('qwen3.8-27b', 'qwen3.6-35b-a3b', 'Qwen3.6-35B-A3B-FP8'):
            for returned in (name, 'different-model'):
                with self.subTest(target=name, returned=returned), tempfile.TemporaryDirectory() as td:
                    path = Path(td) / 'calls.jsonl'
                    meta = {**META, 'model_name': returned, 'resolved_model_name': name}
                    context = {'units': [{'ref': 'u1', 'text': '合成原文'}]}
                    Recorder(path, lambda *args: ({}, meta))('task', context, Extraction, 'v', {})
                    _, restored = Replay(path)('task', context, Extraction, 'v', {})
                    self.assertEqual(restored['resolved_model_name'], name)
                    self.assertEqual(restored['model_name'], returned)
                    if returned == name:
                        validate_meta(restored)
                    else:
                        with self.assertRaisesRegex(ValueError, 'PATIENT_RECORD_MODEL_MISMATCH'):
                            validate_meta(restored)

    def test_groups_keep_good_facts_and_dimension_gap(self):
        calls=[]
        def model(task, context, *args):
            calls.append(task)
            if task==f.FACT_GROUPS[1][0]: raise TimeoutError()
            if task==f.FACT_GROUPS[0][0]:
                return dict(facts=[dict(ref='u1',dimension='diagnosis',fields={'name':'肺炎'})],no_fact=[],needs_review=[],failed=[]),META
            return no_fact(context)
        result=f.advance(f.build_work(snapshot([unit()]))[0],{},'v',{},model)
        self.assertEqual(len(calls),3)
        self.assertEqual(len(result['facts']),1)
        self.assertFalse(result['retryable'])
        self.assertEqual(result['outcomes'][0]['status'],'needs_review')
        self.assertEqual(result['outcomes'][0]['dimension_gaps'][0]['dimensions'],list(f.FACT_GROUPS[1][1]))

    def test_record_replay_deterministic_missing_and_tamper(self):
        from app.services.patient_record_facts_replay import Recorder, Replay, replay
        snap=snapshot([unit()]); snap['version_id']='v'
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'calls.jsonl'
            def answer(task,context,*args):
                if task!=f.FACT_GROUPS[0][0]: return no_fact(context)
                return dict(facts=[dict(ref='u1',dimension='diagnosis',fields={'name':'肺炎'})],no_fact=[],needs_review=[],failed=[]),META
            recorder=Recorder(path,answer)
            for w in f.build_work(snap): f.advance(w,{},'v',{},recorder)
            first=replay(snap,path); second=replay(snap,path)
            self.assertEqual(first,second)
            self.assertEqual(first['facts'][0]['fields']['name'],'肺炎')
            self.assertEqual(first['stats']['missing_request_count'],0)
            lines=path.read_text().splitlines(); path.write_text('\n'.join(lines[1:])+'\n')
            missing=replay(snap,path)
            self.assertEqual(missing['stats']['missing_request_count'],1)
            self.assertEqual(missing['stats']['unreplayed_units'][0]['status'],'unreplayed')
            row=json.loads(lines[0]); row['result']['facts']=[]
            path.write_text(json.dumps(row)+'\n')
            with self.assertRaisesRegex(ValueError,'RECORDING_CORRUPT'): Replay(path)

    def test_prompt_mismatch_not_reused(self):
        from app.services.patient_record_facts_replay import Recorder, replay
        snap=snapshot([unit()]); snap['version_id']='v'
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'calls.jsonl'
            for w in f.build_work(snap): f.advance(w,{},'v',{},Recorder(path,no_fact_call))
            with patch('app.services.patient_record_facts_replay.prompt_hash',return_value='changed'):
                result=replay(snap,path)
            self.assertEqual(result['stats']['missing_request_count'],3)
            self.assertTrue(all(x['reason']=='prompt_mismatch' for x in result['stats']['missing_requests']))

    def test_zero_frontpage_and_repeated_totals(self):
        snap=snapshot([unit('一般医疗服务费：0  护理费：0  其他费用：0')])
        snap['documents'][0]['document_type']='病案首页'
        result=f.advance(f.build_work(snap)[0],{},'v',{},no_fact_call)
        self.assertEqual({x['fields']['name'] for x in result['facts']},{'一般医疗服务费','护理费','其他费用'})
        self.assertTrue(all(x['fields']['amount']=='0' for x in result['facts']))
        fact=copy.deepcopy(result['facts'][0]);fact['fields']={'name':'费用合计','amount':'10.00'}
        other=copy.deepcopy(fact); other['sources'][0]['page_no']=2
        different=copy.deepcopy(fact);different['fields']['amount']='11.00'
        ordinary=copy.deepcopy(fact);ordinary['fields']['name']='护理费'
        merged=f.merge_identity_facts([('a',fact),('b',other),('c',different),('d',ordinary),('e',copy.deepcopy(ordinary))])
        self.assertEqual(len(merged),4); self.assertEqual(len(merged[0][1]['sources']),2)

def no_fact_call(task,context,*args): return no_fact(context)

class Fix8ExtendedTests(unittest.TestCase):
    def test_actual_s1_page2_twelve_zero_amounts_gate_and_revalidation(self):
        from tests.support.patient_record_eval_fixture import load
        snap=load('s1',[2]); work=f.build_work(snap)
        facts=[x for w in work for x in f.advance(w,{},'v',{},no_fact_call)['facts']]
        zero=[x for x in facts if x['dimension']=='billing' and x['fields'].get('amount')=='0']
        self.assertEqual(len(zero),12)
        self.assertEqual(len({x['fields']['name'] for x in zero}),12)
        atoms={a['atom_id']:a for w in work for a in w['atoms']}
        for fact in zero: self.assertEqual(fact,f.revalidate_stored_fact(fact,atoms))

    def test_group_specific_split_followup_and_no_fact_merge(self):
        calls=[]
        units=[unit('第一段'),unit('第二段')];units[1]['unit_id']='second'
        work=f.build_work(snapshot(units))[0]
        def model(task,context,*args):
            size=len(context['units']);calls.append((task,size))
            if task==f.FACT_GROUPS[0][0] and size==2: raise ValueError('MODEL_OUTPUT_TRUNCATED')
            data,meta=no_fact(context)
            if task==f.FACT_GROUPS[1][0] and size==2: data['no_fact']=data['no_fact'][:1]
            return data,meta
        result=f.advance(work,{},'v',{},model)
        self.assertEqual([size for task,size in calls if task==f.FACT_GROUPS[0][0]],[2,1,1])
        self.assertEqual([size for task,size in calls if task==f.FACT_GROUPS[1][0]],[2,1])
        self.assertEqual([size for task,size in calls if task==f.FACT_GROUPS[2][0]],[2])
        self.assertEqual([o['status'] for o in result['outcomes']],['no_fact','no_fact'])
        self.assertEqual(f.coverage([work],[result])['uncovered'],0)

    def test_individual_gates_do_not_drop_other_groups(self):
        work=f.build_work(snapshot([unit('诊断肺炎；予阿莫西林')]))[0]
        def model(task,context,*args):
            if task==f.FACT_GROUPS[2][0]: return no_fact(context)
            dim,fields=('diagnosis',{'name':'肺癌'}) if task==f.FACT_GROUPS[0][0] else ('medication_order',{'name':'阿莫西林'})
            return dict(facts=[dict(ref='u1',dimension=dim,fields=fields)],no_fact=[],needs_review=[],failed=[]),META
        result=f.advance(work,{},'v',{},model)
        self.assertEqual([x['dimension'] for x in result['facts']],['medication_order'])
        self.assertEqual(result['outcomes'][0]['status'],'needs_review')
        self.assertEqual(result['outcomes'][0]['dimension_gaps'][0]['reason_code'],'FIELD_NOT_IN_EXCERPT')

    def test_review_quality_is_not_false_missing_coverage(self):
        work=f.build_work(snapshot([unit()]))[0]
        def model(task,context,*args):
            if task!=f.FACT_GROUPS[0][0]:return no_fact(context)
            return dict(facts=[dict(ref='u1',dimension='diagnosis',fields={'name':'肺炎'},uncertain=True)],
                        no_fact=[],needs_review=[],failed=[]),META
        result=f.advance(work,{},'v',{},model)
        self.assertEqual(result['outcomes'][0]['status'],'needs_review')
        self.assertEqual(result['outcomes'][0]['dimension_gaps'],[])
        self.assertIsNone(result['outcomes'][0]['reason_code'])

    def test_record_errors_and_context_changes(self):
        from app.services.patient_record_facts_replay import Recorder, Replay, replay
        snap=snapshot([unit()]); snap['version_id']='v'
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'calls.jsonl'
            def fail(*args): raise ValueError('MODEL_OUTPUT_TRUNCATED')
            for w in f.build_work(snap): f.advance(w,{},'v',{},Recorder(path,fail))
            result=replay(snap,path)
            self.assertEqual(result['stats']['missing_request_count'],0)
            self.assertEqual(result['results'][0]['outcomes'][0]['reason_code'],'MODEL_OUTPUT_TRUNCATED')
            snap['units'][0]['full_text']='不同内容'
            self.assertEqual(replay(snap,path)['stats']['missing_request_count'],3)

    def test_config_off_and_prompt_contracts(self):
        import os
        from app.core.config import _get_settings_cached
        from app.llm.prompt_loader import load_prompt
        with patch.dict(os.environ,{'PATIENT_RECORD_FACT_RECORD_CALLS':'false'}):
            self.assertFalse(_get_settings_cached.__wrapped__().patient_record_fact_record_calls)
        with patch.dict(os.environ,{'PATIENT_RECORD_FACT_RECORD_CALLS':'true'}):
            self.assertTrue(_get_settings_cached.__wrapped__().patient_record_fact_record_calls)
        for task,dimensions in f.FACT_GROUPS:
            text=load_prompt('tasks',task)
            self.assertTrue(text)
            for d in f.SCHEMAS:
                self.assertEqual(d+'(' in text,d in dimensions)

from tests.unit.test_patient_record_facts_storage import FactStorageTests, recorded

class Fix8RecordingIntegrationTests(FactStorageTests):
    def test_worker_recording_switch_and_replay(self):
        from dataclasses import replace
        from app.services import patient_record_facts_storage as storage
        from app.services.patient_record_facts_replay import replay
        from app.core.config import get_settings
        version,_,gid=self.create_facts()
        settings=replace(get_settings(),patient_record_fact_record_calls=True)
        with patch.object(storage,'get_settings',return_value=settings),patch.object(storage,'call_model',side_effect=recorded):
            storage.process_step(gid)
        path=Path(settings.storage_root)/'patient_record_facts'/gid/'calls.jsonl'
        self.assertTrue(path.exists());self.assertEqual(path.stat().st_mode & 0o777,0o600)
        with self.connection() as conn:
            row=conn.execute('SELECT snapshot_json FROM encounter_fact_generations WHERE generation_id=%s',(gid,)).fetchone()
        result=replay(json.loads(row['snapshot_json']),path)
        self.assertEqual(result['stats']['missing_request_count'],0)
        self.assertEqual(result['stats']['coverage']['uncovered'],0)
        self.assertGreater(result['stats']['matched_calls'],0)
        for line in path.read_text().splitlines():
            entry=json.loads(line)
            self.assertEqual(set(entry)-{'error'}, {'format','task','request_hash','prompt_hash','work_index','result','meta','record_hash'})
            self.assertNotIn('api_base',entry['meta']); self.assertNotIn('api_key',entry['meta'])

for name in dir(FactStorageTests):
    if name.startswith('test_') and name not in Fix8RecordingIntegrationTests.__dict__: setattr(Fix8RecordingIntegrationTests,name,None)
# Do not discover the imported fixture class again.
del FactStorageTests

class Fix8RecordingEdges(unittest.TestCase):
    def test_canonical_context_and_concurrent_capture(self):
        from concurrent.futures import ThreadPoolExecutor
        from app.services.patient_record_facts_replay import Recorder,Replay,request_key
        from app.services.patient_record_fact_schema import Extraction
        a={'units':[{'ref':'u1','text':'原文'}],'other':{'b':2,'a':1}}
        b={'other':{'a':1,'b':2},'units':[{'text':'原文','ref':'u1'}]}
        task=f.FACT_GROUPS[0][0]
        self.assertEqual(request_key(task,a,Extraction,'v'),request_key(task,b,Extraction,'v'))
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'calls.jsonl';record=Recorder(path,no_fact_call)
            with ThreadPoolExecutor(4) as pool:
                list(pool.map(lambda _:record(task,a,Extraction,'v',{}),range(12)))
            reader=Replay(path)
            self.assertEqual(len(path.read_text().splitlines()),12)
            for _ in range(12):self.assertEqual(reader(task,b,Extraction,'v',{})[0]['no_fact'],['u1'])
            with self.assertRaisesRegex(ValueError,'REPLAY_MISSING'):reader(task,b,Extraction,'v',{})
            self.assertEqual(reader.missing[-1]['reason'],'recording_exhausted')

    def test_group_transport_length_is_not_empty_success(self):
        import httpx
        from app.llm.client import LLMClient,_task_max_tokens
        from app.services.patient_record_fact_schema import Extraction
        client=LLMClient()
        try:
            for task,_ in f.FACT_GROUPS:
                self.assertEqual(_task_max_tokens(task,2000),8000)
                response=httpx.Response(200,json={'choices':[{'finish_reason':'length','message':{'content':'{}'}}],
                    'usage':{'completion_tokens':8000}},request=httpx.Request('POST','http://example.invalid'))
                with patch.object(client._http,'post',return_value=response),patch.object(client,'_record_attempt_audit'):
                    with self.assertRaisesRegex(ValueError,'MODEL_OUTPUT_TRUNCATED'):
                        client._remote_response(task_name=task,context={},output_model=Extraction,
                            response_json_schema=Extraction.model_json_schema(),system_prompt='',task_prompt='',template_prompt='',
                            allowed_tools=[],model_override='qwen3.8-27b',source_context={'source_kind':'test','source_id':'offline'})
        finally:client._http.close()
