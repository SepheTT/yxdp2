"""Offline deadline/failure regressions; no provider calls or live app writes."""
import asyncio
import json
import time
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from tests.support.model_targets import exact_target
from unittest.mock import MagicMock, patch

from app.services import source_qa_service as qa
from app.services import patient_record_sourceqa_service as patient
from app.services import patient_record_sourceqa_reading as reading
from app.services.source_qa_contract import DEADLINE_SECONDS, digest, freeze, validate_frozen
from app.services.source_qa_failure import failure_notice


class RecordConsistencyNotices(unittest.TestCase):
    def test_record_mismatch_and_directory_drift_are_precise_without_ids(self):
        for code,text in (
            ('medication_generation_scope_mismatch','读取的用药整理与这份病历对不上'),
            ('PATIENT_RECORD_CONTENT_CHANGED_RETRY','病历刚刚更新'),
            ('PATIENT_RECORD_INDEX_STRUCTURE_CHANGED','病历刚刚更新')):
            notice=failure_notice(code+':private-technical-id',{'stage':'retrieving'})
            self.assertEqual(notice['kind'],'reading_consistency')
            self.assertIn(text,notice['message'])
            self.assertNotIn('后台任务出现异常',notice['message']);self.assertNotIn('private-technical-id',notice['message'])
from app.services.patient_record_qa_store import recovery_deadline


def frozen():
    return freeze(question='问题', actor='u', session_id='s',
                  context={'documents':[{'source_document_id':'d'}]}, history=[], scope={})


class DeadlineTests(unittest.TestCase):
    def test_default_and_patient_override_preserve_non_time_budgets(self):
        base=frozen()
        self.assertEqual(DEADLINE_SECONDS,360)
        self.assertEqual(base['deadline_seconds'],360)
        context=dict(user_id='u',session_id='s',document_id='d',parse_run_id='p',
                     version_id='v',version_revision=1,page_manifest='m',file_sha256='sha')
        with patch.dict('os.environ',{'PATIENT_RECORD_SOURCEQA_DEADLINE_SECONDS':'360'}):
            record=reading.freeze_context(context,'问题',[])
        validate_frozen(record)
        self.assertEqual(record['deadline_seconds'],360)
        for key,value in dict(max_calls=3,max_supplements=1,max_corrections=1,
                              max_read_bytes=24000,max_input_bytes=96000).items():
            self.assertEqual(base[key],value)
            self.assertEqual(record[key],value)

    def test_worker_has_room_and_material_budget_is_not_expanded(self):
        from app.worker import WorkerSettings
        from app.services.material_blocks.run_budget import RunBudget
        self.assertGreater(WorkerSettings.job_timeout,DEADLINE_SECONDS)
        budget=RunBudget(clock=lambda:600,started=0)
        self.assertEqual(budget.remaining(),300)
        self.assertEqual(min(DEADLINE_SECONDS,budget.remaining()),300)
        self.assertEqual(budget.limits['max_run_seconds'],900)

    def test_patient_recovery_uses_running_deadline_and_preserves_other_engine(self):
        self.assertEqual(recovery_deadline({'engine':'source_qa','accepted_at':100}),465)
        self.assertEqual(recovery_deadline({'engine':'source_qa','accepted_at':100,
                                          'source_qa_execution':{'deadline_epoch':500}}),505)
        self.assertEqual(recovery_deadline({'engine':'source_qa','accepted_at':100,
                                          'source_qa_context':{'deadline_seconds':180}}),285)
        self.assertEqual(recovery_deadline({'engine':'six_step','accepted_at':100}),405)

    def test_queue_and_running_expiry_respect_frozen_deadline(self):
        from datetime import timedelta
        for elapsed,expired in ((181,False),(359,False),(360,True)):
            turn={'state':'accepted','created_at':qa.now()-timedelta(seconds=elapsed)}
            with patch.object(qa,'load_turn',return_value=(turn,frozen())), \
                 patch.object(qa,'enqueue',new_callable=unittest.mock.AsyncMock), \
                 patch.object(qa,'finish') as finish,patch.object(qa,'snapshot'):
                qa.dispatch('t')
            self.assertEqual(finish.called,expired)
        for remaining,expired in ((179,False),(-1,True)):
            turn={'state':'running','dispatch_context_json':{'source_qa_execution':
                  {'token':'token','deadline_epoch':time.time()+remaining}}}
            with patch.object(qa,'load_turn',return_value=(turn,frozen())), \
                 patch.object(qa,'finish') as finish,patch.object(qa,'snapshot'):
                qa.dispatch('t')
            self.assertEqual(finish.called,expired)


class FailureTests(unittest.TestCase):
    def test_timeout_explains_each_actual_step(self):
        for stage,label in [('retrieving','检索'),('reading','阅读资料'),
                            ('generating','写答案'),('verifying','核验引用')]:
            for code in ['TimeoutError:','ReadTimeout:','source_qa_deadline',
                         'source_qa_worker_expired_consumption_unknown',
                         'ValueError:source_qa_cancelled_or_expired']:
                got=failure_notice(code,{'stage':stage})
                self.assertEqual(got['kind'],'timeout')
                self.assertIn('模型服务当前较慢，本次在规定时间内没有完成',got['message'])
                self.assertIn('停在'+label,got['message'])
                self.assertIn('把问题拆成几次问',got['message'])
                self.assertNotIn(code,got['message'])
        queue=failure_notice('source_qa_queue_expired',{'stage':'queued'})
        self.assertIn('还没有开始检索',queue['message'])
        self.assertNotIn('模型服务',queue['message'])

    def test_verification_background_and_cancel_are_distinct(self):
        for code in ['ValueError:source_qa_unknown_citation','ValueError:PATIENT_RECORD_CITATION_CHANGED',
                     '修订后核验明确否决，未发布正文。','JSONDecodeError:bad JSON']:
            self.assertEqual(failure_notice(code,{})['kind'],'verification')
        got=failure_notice('RuntimeError:private SQL secret',{'stage':'verifying'})
        self.assertEqual(got['kind'],'background')
        self.assertIn('后台任务出现异常',got['message'])
        self.assertNotIn('secret',got['message'])
        self.assertEqual(failure_notice('source_qa_cancelled',{})['kind'],'cancelled')

    def test_chat_publication_sse_and_history_share_human_failure(self):
        for code,kind in [('TimeoutError:','timeout'),('ValueError:source_qa_unknown_citation','verification'),
                          ('RuntimeError:worker failed','background')]:
            context={'source_qa':frozen(),'runtime_run_id':'r','source_qa_execution':
                     {'stage':'generating','token':'token','deadline_epoch':time.time()+360}}
            row={'turn_id':'t','state':'running','chat_session_id':'s','client_message_id':'c',
                 'runtime_session_id':'rs','dispatch_context_json':context}
            def fetch(conn,sql,args):
                return {'user_id':'u','runtime_lifecycle_state':'open'} if 'chat_sessions' in sql else row
            with patch.object(qa,'get_conn',return_value=MagicMock()), \
                 patch.object(qa,'fetch_one',side_effect=fetch),patch.object(qa,'execute'), \
                 patch('app.services.agent_runtime_chat_adapter._insert_message') as insert:
                qa.finish('t','token',None,error=code)
                self.assertEqual(insert.call_count,2)
                saved=json.loads(insert.call_args.kwargs['artifact_json'])['source_qa']
                self.assertEqual(saved['status'],'failed')
                self.assertEqual(saved['failure']['kind'],kind)
                self.assertEqual(saved['body'],insert.call_args.kwargs['content'])
                self.assertEqual(saved['technical_details']['error_code'],code)
                self.assertNotIn('未发布未经完整接收',saved['body'])
                row['state']='terminal'
                snap=qa.snapshot('t')
                self.assertEqual(snap['final_text'],saved['body'])
                self.assertEqual(snap['sourceQa']['failure'],saved['failure'])
                self.assertEqual(snap['events'][-1]['detail'],saved['body'])

    def test_shared_loop_checkpoints_reading_and_verifying(self):
        state={};ended=[]
        def checkpoint(*args,**kwargs):state.update(kwargs)
        def retrieve(*args,**kwargs):
            kwargs['progress'](stage='reading',label='读取资料中')
            raise TimeoutError()
        with patch.object(qa,'retrieve',side_effect=retrieve):
            asyncio.run(qa.execute_source_qa(frozen(),turn_id='t',token='token',runtime_run_id='r',
                checkpoint_fn=checkpoint,finish_fn=lambda *a,**k:ended.append(k)))
        self.assertEqual(state['stage'],'reading')
        self.assertEqual(failure_notice(ended[0]['error'],state)['kind'],'timeout')
        state={}
        async def stream(*args,**kwargs):
            yield SimpleNamespace(type='text',data=json.dumps({'kind':'answer','body':'没有找到','completeness':'insufficient'}))
            yield SimpleNamespace(type='terminal_receipt',data={'stop_reason':'stop'})
        def finish(*args,**kwargs):
            if args[2] is not None:
                self.assertEqual(state['stage'],'verifying')
        with patch.object(qa,'retrieve',return_value=([],{'reads':[]})), \
             patch.object(qa,'revalidate'),patch.object(qa,'get_conn',return_value=MagicMock()), \
             patch('app.llm.chat_stream.stream_chat_completion_to_target',side_effect=stream):
            got=asyncio.run(qa.execute_source_qa(frozen(),turn_id='t',token='token',runtime_run_id='r',
                checkpoint_fn=checkpoint,finish_fn=finish,resolve_target=lambda **k:exact_target(
                    model_name='qwen3.8-27b',qwen36_thinking_mode='off',api_base='offline',task_name='offline',resolved=None)))
        self.assertTrue(got['completed'])

    def test_patient_failure_publication_keeps_answer_withheld(self):
        from app.services.material_blocks.run_budget import ACTIVE, RunBudget
        for code,kind in [('TimeoutError:','timeout'),('source_qa_unknown_citation','verification'),('RuntimeError:secret','background')]:
            context=dict(user_id='u',session_id='s',document_id='d',parse_run_id='p',version_id='v',revision=1,version_revision=1,page_manifest='m',file_sha256='sha')
            state=dict(question='问题',recent=[],upload_sequence=1,uploaded_at='t')
            async def run(frozen,**kwargs):
                self.assertEqual(frozen['deadline_seconds'],300)
                self.assertEqual(frozen['hash'],digest({k:v for k,v in frozen.items() if k!='hash'}))
                kwargs['checkpoint_fn']('r','r',stage='generating')
                kwargs['finish_fn']('r','r',None,error=code)
            token=ACTIVE.set(RunBudget(clock=lambda:600,started=0))
            try:
                with ExitStack() as stack:
                    stack.enter_context(patch.object(patient,'get_conn',return_value=MagicMock()))
                    stack.enter_context(patch.object(patient,'fetch_one',return_value={'cancel_requested':False,'state_json':'{"status":"running"}'}))
                    stack.enter_context(patch.object(patient,'execute'))
                    stack.enter_context(patch.object(reading,'live'))
                    stack.enter_context(patch.object(reading,'warm_reranker'))
                    stack.enter_context(patch.object(patient,'Enhanced',return_value=MagicMock()))
                    write=stack.enter_context(patch('app.services.patient_record_qa_store.write_terminal'))
                    asyncio.run(patient.execute_run('s','u','r',(context,state,{}),execute_source_qa_fn=run))
                self.assertEqual(write.call_count,1)
                result=state['result']
                self.assertEqual(result['status'],'failed')
                self.assertEqual(result['failure']['kind'],kind)
                self.assertEqual(result['answer_body'],'')
                self.assertEqual(result['citations'],[])
                self.assertNotIn(code,result['gaps'][0]['reason'])
            finally:ACTIVE.reset(token)


class PreparationFailureNotices(unittest.TestCase):
    def test_exact_preparation_and_lookup_reasons_win_over_generic_timeout(self):
        cases = [
            ('prefetch_time_cap', 'timeout', '准备这次问题所需的资料用时过长'),
            ('prefetch_response_cap', 'capacity', '读取次数上限'),
            ('prefetch_storage_cap', 'capacity', '读取容量'),
            ('source_qa_lookup_entry_limit', 'lookup', '条目过多'),
            ('source_qa_lookup_entry_not_in_index', 'lookup', '索引对不上'),
            ('source_qa_lookup_shape', 'lookup', '请求格式不正确'),
            ('source_qa_lookup_not_text', 'lookup', '请求格式不正确'),
            ('patient_record_initial_delivery_target_exceeded', 'capacity', '资料目录已超出单次问答容量')]
        for stage in ('retrieving', 'supplementing'):
            for code, kind, text in cases:
                with self.subTest(stage=stage, code=code):
                    notice = failure_notice('BudgetExceeded:' + code, {'stage': stage, 'calls': 1})
                    self.assertEqual(notice['kind'], kind)
                    self.assertIn(text, notice['message'])
                    for false_claim in ('模型服务当前较慢', '后台任务出现异常', '尚未调用模型', '按药类', '药类拆开'):
                        self.assertNotIn(false_claim, notice['message'])
        self.assertIn('模型服务当前较慢', failure_notice('TimeoutError:', {})['message'])
        self.assertIn('后台任务等待时间过长', failure_notice('source_qa_queue_expired', {})['message'])
        self.assertEqual(failure_notice('other_prefetch_time_cap_suffix', {})['kind'], 'timeout')
        self.assertNotIn('准备这次', failure_notice('other_prefetch_time_cap_suffix', {})['message'])
