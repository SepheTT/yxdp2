"""Progress-only regressions. Store/model boundaries are explicit substitutes."""
import asyncio
import copy
import json
import time
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from tests.support.model_targets import exact_target
from unittest.mock import MagicMock, patch
from app.services import source_qa_service as qa
from app.services.source_qa_progress import append_event, events_for_state, source_summary
from app.services.source_qa_contract import freeze


class ProgressTests(unittest.TestCase):
    def test_old_history_is_read_only_and_contains_no_private_evidence(self):
        state = {'stage':'completed', 'traces':[{'retrieval':{'ranking_degraded':True},
            'reads':[{'complete':False}]}], 'sources':{'S1':{'doc_title':'设备制度', 'page_no':2,
            'text':'private text', 'source_identity':{'secret':'private hash'}}},
            'attempts':[{'messages':['private prompt'], 'raw':'private output', 'elapsed_seconds':1.25}],
            'result':{'status':'failed'}}
        before = copy.deepcopy(state)
        events = events_for_state(state, terminal=True)
        self.assertEqual(state, before)
        encoded=json.dumps(events,ensure_ascii=False)
        self.assertNotIn('private', encoded)
        self.assertNotIn('created_at', encoded)
        self.assertIn('未记录逐步时间',encoded)
        self.assertIn('设备制度',encoded)
        self.assertEqual(events[-1]['status'],'failed')
        self.assertEqual(events_for_state({}),[])

    def test_sequences_do_not_alias_supplement_and_generation(self):
        state={}
        for label in ['检索','生成','补查','生成','格式纠正','生成']:
            append_event(state,label)
        append_event(state,'已取消',terminal='cancelled')
        got=events_for_state(state,terminal=True)
        self.assertEqual([e['seq'] for e in got],list(range(1,8)))
        self.assertEqual(got[-1]['status'],'cancelled')
        self.assertFalse(any(e['status']=='success' for e in got))

    def execute_worker(self, outputs, *, cancel=False, transport=True):
        frozen=freeze(question='设备制度是什么？', actor='u',session_id='s',
            context={'documents':[{'source_document_id':'d'}]},history=[],scope={})
        row={'turn_id':'t','chat_session_id':'s','client_message_id':'c','runtime_session_id':'rs',
            'runtime_run_id':'r','state':'accepted','dispatch_context_json':{'source_qa':frozen,'runtime_run_id':'r'}}
        conn=MagicMock();cm=MagicMock();cm.__enter__.return_value=conn
        def fetch(conn,sql,args):
            return {'user_id':'u','runtime_lifecycle_state':'open'} if 'chat_sessions' in sql else row
        def execute(conn,sql,args=None):
            if sql.startswith('UPDATE chat_agent_turns'):
                row['dispatch_context_json']=json.loads(args[0])
                if "state='running'" in sql:row['state']='running'
                if "state='terminal'" in sql:row['state']='terminal'
        def retrieve(*args,**kwargs):
            kwargs['progress'](label='检索完成',detail='定位候选，不等于已读取')
            kwargs['progress'](label='资料读取完成',detail='设备制度，第2页')
            return [], {'retrieval':{'ranking_degraded':True},'reads':[]}
        queue=iter(outputs)
        async def model(*args,**kwargs):
            yield SimpleNamespace(type='text',data=next(queue))
            if cancel:row['dispatch_context_json']['source_qa_execution']['cancelled']=True
            if transport:yield SimpleNamespace(type='terminal_receipt',data={'stop_reason':'stop'})
        with ExitStack() as stack:
            for name,value in [('get_conn',lambda:cm),('fetch_one',fetch),('execute',execute),('retrieve',retrieve),('revalidate',lambda *a,**k:None)]:
                stack.enter_context(patch.object(qa,name,value))
            stack.enter_context(patch.object(qa,'resolve_source_qa_target',return_value=exact_target(model_name='qwen3.8-27b',qwen36_thinking_mode='off',api_base='test',task_name='test',resolved=None)))
            outbound=stack.enter_context(patch('app.llm.chat_stream.stream_chat_completion_to_target',side_effect=model))
            insert=stack.enter_context(patch('app.services.agent_runtime_chat_adapter._insert_message'))
            asyncio.run(qa.run_source_qa_job({},'t'))
            snap=qa.snapshot('t')
            # Authoritative history API adapter uses the same snapshot events.
            from app.services import agent_runtime_chat_adapter as adapter
            with patch.object(adapter,'fetch_all',return_value=[row]):
                history=adapter.session_progress(conn,chat_session_id='s',node=MagicMock())
            self.assertEqual(history['default-agent:c']['events'],snap['events'])
            for call in outbound.call_args_list:
                payload=json.dumps(call.kwargs['messages'],ensure_ascii=False)
                self.assertNotIn('progress_events',payload)
                self.assertNotIn('定位候选，不等于已读取',payload)
            before=outbound.call_count
            self.assertEqual(asyncio.run(qa.run_source_qa_job({},'t')),{'claimed':False})
            self.assertEqual(outbound.call_count,before)
            self.assertEqual(insert.call_count,2)
            # Terminal flush must include events before tool result and body.
            request=SimpleNamespace(is_disconnected=asyncio.AsyncMock()) if False else MagicMock()
            from unittest.mock import AsyncMock
            request.is_disconnected=AsyncMock(return_value=False)
            async def collect():return [part async for part in qa.stream_turn('t','c',request)]
            with patch.object(qa,'dispatch'):
                parts=asyncio.run(collect())
            progress=[json.loads(p[2:])[0] for p in parts if p.startswith('2:')]
            self.assertEqual(progress[0]['events'],snap['events'])
            self.assertLess(next(i for i,p in enumerate(parts) if p.startswith('2:')),next(i for i,p in enumerate(parts) if p.startswith('a:')))
        self.assertEqual(row['dispatch_context_json']['source_qa'],frozen)
        return snap

    def test_worker_sse_history_supplement_replay_share_events(self):
        answer=json.dumps({'kind':'answer','body':'未取得具体规定。','completeness':'insufficient'})
        got=self.execute_worker([json.dumps({'kind':'lookup','query':'器材期限'}),answer])
        labels=[e['label'] for e in got['events']]
        self.assertIn('开始补充检索与读取',labels)
        self.assertEqual(labels.count('生成回答中'),2)
        self.assertEqual(got['status'],'success')
        self.assertEqual(got['sourceQa']['semantic_review'],'not_performed')
        self.assertEqual([e['seq'] for e in got['events']],list(range(1,len(labels)+1)))

    def test_cancelled_and_incomplete_transport_never_show_success(self):
        answer=json.dumps({'kind':'answer','body':'未取得具体规定。','completeness':'insufficient'})
        for kwargs,expected in [({'cancel':True},'cancelled'),({'transport':False},'failed')]:
            with self.subTest(expected=expected):
                got=self.execute_worker([answer],**kwargs)
                self.assertEqual(got['status'],expected)
                self.assertEqual(got['events'][-1]['status'],expected)
                self.assertNotIn('回答已生成',[e['label'] for e in got['events']])

    def test_actual_retrieve_reports_only_after_reader_checks(self):
        from app.services.document_source_reading_service import ReadingBudget
        cm=MagicMock(); events=[]
        frozen=freeze(question='依据第2页说明规定',actor='u',session_id='s',context={'documents':[{'source_document_id':'d'}]},history=[],scope={})
        units=[{'doc_title':'设备制度','page_no':2,'text':'private actual source'}]
        with patch.object(qa,'get_conn',return_value=cm), patch('app.services.document_retrieval_gateway._deadline_connection',side_effect=lambda c,b:c),patch('app.services.document_source_reading_service.read_exact_source_pages',return_value={'citeable_units':units,'status':'partial_page_members'}):
            got,trace=qa.retrieve(frozen,frozen['question'],ReadingBudget(),time.monotonic()+60,lambda:None,progress=lambda **e:events.append(e))
        self.assertEqual(got,units)
        self.assertEqual(trace['reads'][0]['status'],'partial_page_members')
        self.assertEqual(events[-1]['label'],'指定位置读取完成')
        self.assertNotIn('private actual source',json.dumps(events))

if __name__=='__main__':unittest.main()
