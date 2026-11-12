"""Database/network-free acceptance cases for the six-step QA engine."""
import asyncio
import copy
import unittest
from app.services.patient_record_qa_service import QAService, LIMITS
from app.services.patient_record_qa_evidence import digest


class Harness:
    def __init__(self, *, classification=True, text='考虑肺炎，拟行检查。', keywords=None):
        self.calls=[]; self.tools=[]; self.events=[]; self.classification=classification
        self.text=text; self.keywords=keywords or ['肺炎']; self.fail_search=False
        self.forged=False; self.reject=False; self.retry=False; self.cancel=False
        self.source=dict(source_ref='read',qa_run_id='run',returned_to='u',returned=True,
            citation_eligible=True,version_id='v',parse_run_id='p',encounter_id='e',tool_call_id='t',
            page_no=1,unit_id='u1',representation='full_text',start=0,end=len(text),
            excerpt=text,content_hash=digest(text),scan_origin=True)
    async def tool(self,name,**kw):
        self.tools.append((name,kw))
        if name=='overview': return {'dimensions':{},'failed_pages':[],'classification_status':'published' if self.classification else 'unavailable'}
        if name=='list_records':return {'items':[{'occurrence_id':'c1','dimension':'diagnosis','fields':{'name':'肺炎'},'sources':[{'source_ref':'candidate'}]}] if self.classification else [],'next_cursor':None,'status':'complete' if self.classification else 'classification_unavailable'}
        if name=='search':
            if self.fail_search:raise OSError('private text must not leak')
            return {'items':[{'source':{'source_ref':'hit'},'keywords':self.keywords}], 'next_cursor':None,'unsearched_pages':[]}
        return {'items':[{'text':self.text,'source':copy.deepcopy(self.source)}],'continuation':None}
    def fact(self):return {'text':self.text,'citations':[{'source_ref':'fake' if self.forged else 'read','excerpt':self.text}], 'candidate_ids':['c1'] if self.classification else []}
    async def model(self,task,context,schema,**kw):
        step=task.removeprefix('patient_record_qa_').removesuffix('_v1');self.calls.append(step)
        if self.retry and self.calls.count(step)==1:raise ValueError('MODEL_OUTPUT_MALFORMED')
        if step=='expand':out={'terms':self.keywords,'categories':['diagnosis']}
        elif step=='select':out={'selections':[{'id':'c1','decision':'relevant'}]}
        elif step=='extract':out={'facts':[self.fact()], 'clues':[]}
        elif step=='compose':out={'ordered_ids':[f['id'] for f in context['facts']], 'clues':[]}
        elif step=='followup':out={'terms':[],'reason':'无新线索'}
        else:out={'verdicts':[{'id':f['id'],'status':'unsupported' if self.reject else 'supported',
            'checks':{k:True for k in ('subject','time','value','unit','assertion','record_kind')},'reason':'逐字相符'} for f in context['facts']]}
        return out,{'model_name':'qwen3.8-27b','resolved_model_name':'qwen3.8-27b','llm_mode':'remote_exact','prompt_tokens':10,'completion_tokens':10}
    async def publish(self,state):self.events.append(copy.deepcopy(state))
    async def cancelled(self):return self.cancel
    async def run(self,**kw):
        engine=QAService({'model_name':'qwen3.8-27b','qa_run_id':'run','user_id':'u','version_id':'v','parse_run_id':'p','encounter_id':'e'},self.tool,self.model,self.publish,self.cancelled)
        result=await engine.run('记录了什么',**kw);return result


class SixSteps(unittest.IsolatedAsyncioTestCase):
    async def test_order_and_union(self):
        h=Harness();r=await h.run(focus=['用户重点'])
        self.assertEqual([s['step'] for s in r['steps']],list(range(1,7)))
        self.assertEqual({x['term'] for x in r['checklist']['terms']},{'肺炎','用户重点'})
        self.assertTrue(r['facts']);self.assertIn('扫描',r['facts'][0]['notice'])
    async def test_classification_unavailable_still_extracts(self):
        h=Harness(classification=False);r=await h.run()
        self.assertIn('extract',h.calls);self.assertEqual(r['checklist']['counts']['original'],1)
        self.assertTrue(r['gaps'])
    async def test_query_failure_is_not_zero(self):
        h=Harness();h.fail_search=True;r=await h.run()
        self.assertEqual(r['checklist']['terms'][0]['status'],'unchecked')
        self.assertNotIn('private text',str(r))
    async def test_forged_or_previous_round_citation_rejected(self):
        for old in (False,True):
            h=Harness();h.forged=not old
            if old:h.source['qa_run_id']='previous'
            r=await h.run();self.assertEqual(r['facts'],[])
    async def test_failed_verification_never_streams_draft(self):
        h=Harness();h.reject=True;r=await h.run();self.assertEqual(r['facts'],[])
        self.assertTrue(all('facts' not in e for e in h.events))
    async def test_retry_charged_once(self):
        h=Harness();h.retry=True;r=await h.run()
        self.assertEqual(sum(c['retry'] for c in r['budget']['calls']),1)
        self.assertLessEqual(len(r['budget']['calls']),17)
    async def test_long_question_partial(self):
        h=Harness();engine=QAService({'model_name':'qwen3.8-27b','qa_run_id':'run','user_id':'u','version_id':'v'},h.tool,h.model,h.publish,h.cancelled)
        r=await engine.run('问'*30000);self.assertEqual(r['status'],'partial');self.assertEqual(h.calls,[])
    async def test_cancel_stops_new_calls(self):
        h=Harness();h.cancel=True;r=await h.run();self.assertEqual(h.calls,[]);self.assertEqual(r['status'],'cancelled')
    async def test_negation_plan_suspicion_not_promoted(self):
        for text in ('不用PCIA','不排除肺炎','拟行手术'):
            h=Harness(text=text);original=h.fact
            h.fact=lambda:{**original(),'text':'已执行治疗'}
            r=await h.run();self.assertEqual(r['facts'],[])
    def test_hard_limits(self):
        self.assertEqual(sum(x[0] for x in LIMITS.values()),16)


class AdditionalAcceptance(unittest.IsolatedAsyncioTestCase):
    async def test_zero_hits_remains_scoped_not_absence(self):
        h=Harness(classification=False);original=h.tool
        async def tool(name,**kw):
            if name=='search':return {'items':[],'next_cursor':None,'unsearched_pages':[]}
            return await original(name,**kw)
        h.tool=tool;r=await h.run()
        self.assertEqual(r['checklist']['terms'][0]['status'],'not_found')
        self.assertEqual(r['checklist']['terms'][0]['reason'],'在本版已查范围内未找到')
    async def test_original_correction_counted_separately(self):
        h=Harness(text='未见肺炎');original=h.fact
        h.fact=lambda:{**original(),'corrected':True}
        r=await h.run();self.assertEqual(r['checklist']['counts'],{'classification':1,'original':0,'corrected':1})
        self.assertEqual(r['facts'][0]['text'],'未见肺炎')
    async def test_followup_stops_at_two_rounds(self):
        h=Harness();original=h.model
        async def model(task,context,schema,**kw):
            data,meta=await original(task,context,schema,**kw)
            if task.endswith(('compose_v1','extract_v1')):data['clues']=['继续核对原文指向']
            if task.endswith('followup_v1'):data={'terms':['新词'+str(len(h.calls))],'reason':'原文指向'}
            return data,meta
        original_tool=h.tool
        async def tool(name,**kw):
            value=await original_tool(name,**kw)
            if name=='search':value['items'][0]['source']['unit_id']='hit'+str(len(h.tools))
            return value
        h.tool=tool;h.model=model;r=await h.run()
        self.assertEqual(r['checklist']['followup_rounds'],2)
        self.assertEqual(h.calls.count('followup'),2)
    async def test_mismatched_excerpt_rejected(self):
        h=Harness();original=h.fact
        h.fact=lambda:{**original(),'citations':[{'source_ref':'read','excerpt':'编造摘录'}]}
        self.assertFalse((await h.run())['facts'])
    async def test_over_100_unverified_never_published(self):
        h=Harness(text='记录');original=h.model
        async def model(task,context,schema,**kw):
            data,meta=await original(task,context,schema,**kw)
            if task.endswith('extract_v1'):
                data['facts']=[{**h.fact(),'text':f'记录 {i}'} for i in range(101)]
            return data,meta
        h.model=model;r=await h.run()
        self.assertLessEqual(len(r['facts']),100);self.assertEqual(r['status'],'partial')
        self.assertTrue(any('unverified_ids' in x for x in r['raw_gaps']))
    async def test_deadline_stops_without_additional_calls(self):
        h=Harness();now=[0.0];engine=QAService({'model_name':'qwen3.8-27b','qa_run_id':'run','user_id':'u','version_id':'v'},h.tool,h.model,h.publish,h.cancelled,clock=lambda:now[0])
        now[0]=301;r=await engine.run('问题');self.assertEqual(r['status'],'partial');self.assertEqual(h.calls,[])
    async def test_cancel_during_call_no_subsequent_call(self):
        h=Harness();original=h.model
        async def model(*args,**kw):
            out=await original(*args,**kw);h.cancel=True;return out
        h.model=model;r=await h.run();self.assertEqual(h.calls,['expand']);self.assertEqual(r['status'],'cancelled')
    async def test_budget_17_including_retry(self):
        h=Harness();engine=QAService({'model_name':'qwen3.8-27b','qa_run_id':'run','user_id':'u','version_id':'v'},h.tool,h.model,h.publish,h.cancelled)
        from app.services.patient_record_qa_service import BudgetStop
        engine.calls=[{'input_reserved':1,'output_reserved':1}]*17
        with self.assertRaises(BudgetStop):await engine.call('expand',{'question':'x'})
        self.assertEqual(h.calls,[])
    def test_table_skip_only_complete_row_and_context(self):
        h=Harness(text='药 10mg qd 停用\n');s=h.source;s['representation']='table_text'
        engine=QAService({'model_name':'qwen3.8-27b','qa_run_id':'run','user_id':'u','version_id':'v'},h.tool,h.model,h.publish,h.cancelled)
        row={'row_no':1,'cells':['药','10mg','qd','停用'],'start':0,'end':len(h.text),'context_supplied':True}
        source={**s,'row_no':1,'field_spans':{'name':'药','dose':'10mg'}}
        engine.selected={'x':{'sources':[source]}}
        self.assertTrue(engine.fragments([{'source':s,'text':h.text,'table_rows':[row]}]))
        source['field_spans'].update(frequency='qd',end='停用')
        self.assertFalse(engine.fragments([{'source':s,'text':h.text,'table_rows':[row]}]))
        self.assertTrue(engine.fragments([{'source':s,'text':h.text}]))


class RecordingTests(unittest.IsolatedAsyncioTestCase):
    async def test_offline_round_trip_and_tamper_rejected(self):
        import tempfile
        from pathlib import Path
        from app.services.patient_record_qa_replay import Recording,replay
        h=Harness();context={'qa_run_id':'run','user_id':'u','version_id':'v','parse_run_id':'p','encounter_id':'e'}
        with tempfile.TemporaryDirectory() as folder:
            record=Recording(folder,context,{'question':'问题','focus':[],'recent':[]})
            async def tool(name,**params):
                result=await h.tool(name,**params);record.tool(name,params,result);return result
            async def model(task,payload,schema,**limits):
                result=await h.model(task,payload,schema,**limits);record.model(task,payload,schema,result=result);return result
            engine=QAService(context,tool,model,h.publish,h.cancelled)
            result=await engine.run('问题');record.finish(result)
            again=await replay(record.path)
            self.assertTrue(again['replay']['complete']);self.assertEqual(result['facts'],again['result']['facts'])
            record.path.write_text(record.path.read_text().replace('问题','篡改'))
            with self.assertRaisesRegex(ValueError,'CORRUPT'):await replay(record.path)

class StoreTests(unittest.TestCase):
    def setUp(self):
        from contextlib import contextmanager
        from unittest.mock import MagicMock
        from app.schemas.auth import CurrentUser
        from app.schemas.chat import SendMessageRequest
        self.conn=MagicMock()
        @contextmanager
        def connection():yield self.conn
        self.connection=connection;self.user=CurrentUser('u','member','U','test')
        self.request=SendMessageRequest(content='问题',client_message_id='client',patient_record_binding_revision=1)
    def test_duplicate_request_reads_existing_run_without_models(self):
        import json
        from unittest.mock import patch
        from app.services import patient_record_qa_store as store
        identity=store.encoded({'revision':1,'focus':[]})
        old={'content':'问题','tool_args_json':identity,'message_id':'user-message'}
        answer={'tool_result_json':json.dumps({'qa_run_id':'existing'})}
        with patch.object(store,'get_conn',self.connection),patch.object(store.chat,'session_owner'),patch.object(store.chat,'binding'),patch.object(store,'fetch_one',side_effect=[old,answer]),patch.object(store.chat,'start_context') as start:
            run,created,accepted=store.accept('s',self.user,self.request)
            self.assertEqual(run,'existing');self.assertFalse(created);self.assertIsNone(accepted);start.assert_not_called()
    def test_same_key_changed_focus_rejected(self):
        from unittest.mock import patch
        from fastapi import HTTPException
        from app.services import patient_record_qa_store as store
        with patch.object(store,'get_conn',self.connection),patch.object(store.chat,'session_owner'),patch.object(store.chat,'binding'),patch.object(store,'fetch_one',return_value={'content':'问题','tool_args_json':'different'}):
            with self.assertRaises(HTTPException) as raised:store.accept('s',self.user,self.request)
            self.assertEqual(raised.exception.status_code,409)
    def test_read_disconnected_run_cannot_launch(self):
        from unittest.mock import patch
        from app.services import patient_record_qa_store as store
        state={'status':'complete','message_id':'a','result':{'facts':[]}}
        with patch.object(store,'get_conn',self.connection),patch.object(store.chat,'binding',return_value=({'binding_id':'b'},{})),patch.object(store,'fetch_one',return_value={'state_json':store.encoded(state),'cancel_requested':False}),patch.object(store,'launch') as launch:
            self.assertEqual(store.load('s',self.user,'r'),state);launch.assert_not_called()
    def test_cancel_is_persisted(self):
        from unittest.mock import patch
        from app.services import patient_record_qa_store as store
        with patch.object(store,'get_conn',self.connection),patch.object(store.chat,'binding',return_value=({'binding_id':'b'},{})),patch.object(store,'fetch_one',return_value={'state_json':'{"status":"running"}'}),patch.object(store,'execute') as write:
            store.cancel('s',self.user,'r')
            self.assertIn('cancel_requested=true',write.call_args.args[1]);self.conn.commit.assert_called_once()
    def test_interrupted_run_partial_no_restart(self):
        from unittest.mock import patch
        from app.services import patient_record_qa_store as store
        state={'status':'running','accepted_at':0,'message_id':'a'}
        with patch.object(store,'get_conn',self.connection),patch.object(store.chat,'binding',return_value=({'binding_id':'b','version_id':'v'},{})),patch.object(store,'fetch_one',return_value={'state_json':store.encoded(state),'cancel_requested':False}),patch.object(store,'write_terminal') as write:
            r=store.load('s',self.user,'r');self.assertEqual(r['status'],'partial');write.assert_called_once()


class QAIngressTests(unittest.IsolatedAsyncioTestCase):
    async def test_qa_with_pi_disabled_and_disconnect(self):
        from contextlib import contextmanager
        from unittest.mock import patch,MagicMock
        from app.api.v1 import chat
        from app.schemas.chat import SendMessageRequest
        from app.schemas.auth import CurrentUser
        from app.services import patient_record_qa_store as store
        @contextmanager
        def connection():yield MagicMock()
        request=SendMessageRequest(content='问题',client_message_id='x',patient_record_binding_revision=1)
        with patch.object(chat,'get_conn',connection),patch.object(chat,'_require_session_owner',return_value={'session_type':'patient_record'}),patch('app.services.auth_service.get_user_by_id',return_value={'role':'member'}),patch.object(store,'accept',return_value=('r',False,None)),patch.object(store,'load',return_value={'status':'complete','message_id':'m','result':{'qa_run_id':'r','facts':[]}}),patch.object(store,'launch') as launch,patch('app.services.agent_runtime_chat_adapter.require_default_agent_runtime_ready',side_effect=AssertionError('pi')) as pi:
            response=await chat.api_send_message('s',request,MagicMock(),CurrentUser('u','member','U','test'))
            parts=[part async for part in response.body_iterator]
            self.assertIn('patient_record_result',''.join(parts));pi.assert_not_called();launch.assert_not_called()
    async def test_background_lifetime_independent_of_stream(self):
        from unittest.mock import patch
        from app.services import patient_record_qa_store as store
        started=asyncio.Event();finish=asyncio.Event()
        async def run(*args):started.set();await finish.wait()
        with patch.object(store,'execute_run',run):
            store.launch('s',None,'r',None);await started.wait()
            self.assertEqual(len(store.TASKS),1)
            finish.set();await asyncio.gather(*store.TASKS);await asyncio.sleep(0)
            self.assertFalse(store.TASKS)


class RouteTests(unittest.TestCase):
    def test_all_six_routes_reject_wrong_provider_model(self):
        from unittest.mock import patch,Mock
        from app.services import patient_record_models as models,llm_registry_service as registry
        self.assertEqual(len(models.QA_TASKS),6)
        for task in models.QA_TASKS:
            for name in ('MiniMax-M2.7',):
                with patch.object(models,'ensure_patient_record_task_routes'),patch.object(registry,'resolve_provider_for_exact_task_route',return_value=Mock(model_name=name,api_base='http://local')):
                    with self.assertRaises((ValueError,RuntimeError)):models.resolve_model(None,task)
    def test_transport_one_attempt_no_thinking_with_exact_limit(self):
        import httpx
        from contextlib import contextmanager
        from unittest.mock import patch,Mock
        from app.services import patient_record_qa_model as model,patient_record_models as models
        from app.llm.client import LLMClient
        from app.services.patient_record_qa_contract import QAExpand
        target=Mock(model_name='qwen3.8-27b',model_id='m',provider_id='p',config_version=1,model_alias='q',api_base='http://local/v1',api_key='dummy')
        @contextmanager
        def conn():yield Mock()
        received=[]
        def respond(req):
            import json
            received.append(json.loads(req.content))
            return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':'{"terms":["药"],"categories":["medication_order"]}'}}],'usage':{'prompt_tokens':50,'completion_tokens':20}})
        original=httpx.Client
        def client(**kwargs):return original(transport=httpx.MockTransport(respond),**kwargs)
        with patch('app.core.database.get_conn',conn),patch.object(models,'resolve_model',return_value=target),patch('app.services.patient_record_identity._authorize_transmission'),patch.object(LLMClient,'_record_attempt_audit'),patch('app.llm.client.assert_exact_resolved_provider',side_effect=lambda task,resolved:resolved),patch('httpx.Client',client),patch.object(model,'call_once',wraps=model.call_once):
            from app.core.config import get_settings
            from dataclasses import replace
            settings=replace(get_settings(),llm_mock_mode=False,llm_enabled=True)
            with patch('app.core.config.get_settings',return_value=settings):
                data,meta=model.call_once(models.QA_TASKS[0],{'question':'x'},QAExpand,'v',{},max_tokens=2000,timeout=2)
        self.assertEqual(len(received),1);self.assertEqual(received[0]['max_tokens'],2000)
        self.assertIs(received[0]['enable_thinking'],False);self.assertEqual(meta['prompt_tokens'],50)

if __name__=='__main__':unittest.main()
