"""Per-attempt transport slots and atomic PG budget, all HTTP replaced in-process."""
from tests.support import test_env  # noqa: F401
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
import asyncio
import json
import threading
import time
import unittest

import httpx
from tests.unit import test_packet_v2_pg as fixtures
from tests.support.packet_v2 import ROUTE, CAPACITY
from app.core.config import get_settings
from app.services import general_task_service as tasks, runtime_limits as limits
from app.services.packet_capacity import slot_key
from app.services.packet_v2_input import input_upper
from app.services.tool_loop_budget import ToolLoopBudgetExceeded


class PacketV2TransportPG(unittest.TestCase):
    setUpClass=classmethod(fixtures.PacketV2PG.setUpClass.__func__)
    tearDownClass=classmethod(fixtures.PacketV2PG.tearDownClass.__func__)
    connection=fixtures.PacketV2PG.connection
    client=fixtures.PacketV2PG.client
    upload=fixtures.PacketV2PG.upload
    encounter=fixtures.PacketV2PG.encounter
    readable=fixtures.PacketV2PG.readable
    install_original=fixtures.PacketV2PG.install_original
    preview=fixtures.PacketV2PG.preview
    create_version=fixtures.PacketV2PG.create_version
    seed=fixtures.PacketV2PG.seed
    read=fixtures.PacketV2PG.read
    freeze=fixtures.PacketV2PG.freeze
    confirm=fixtures.PacketV2PG.confirm
    set_rows=fixtures.PacketV2PG.set_rows

    def setUp(self):
        fixtures.PacketV2PG.setUp(self)
        self.enterContext(patch('app.core.database.get_conn',self.connection))
        with self.connection() as conn,patch.object(tasks,'resolve_runtime_policy',return_value=dict(can_run=True,skill=self.skill,version=self.version)):
            row=tasks._create_general_task_internal(conn,dict(skill_id=self.sid,
                general_input=dict(encounter=dict(encounter_id=self.eid,version_id=self.vid))),
                user_id=self.owner,is_admin=True,skill_version_id=self.version_id,defer_execution=True)
            self.rid=row['run_id']
            parent=conn.execute("UPDATE general_runs SET status='running' WHERE run_id=%s RETURNING *",(self.rid,)).fetchone()
            self.frozen=json.loads(parent['options_json'])['_packet_execution']
            limits.freeze_packet_pool(conn,self.rid,self.frozen['runtime_config'])
        resolved=SimpleNamespace(**ROUTE,model_capacity=deepcopy(CAPACITY))
        self.target=SimpleNamespace(model_name=ROUTE['model_name'],resolved=resolved,source_context=dict(general_run_id=self.rid),
            api_key='',api_base='http://127.0.0.1:9',url='http://127.0.0.1:9/v1/chat/completions')
        self.messages=[dict(role='user',content='合成运输请求')]
        self.payload=dict(messages=self.messages,max_tokens=16384)
        self.enterContext(patch('app.services.packet_v2_contract.resolve_target',return_value=self.target))
        self.enterContext(patch.object(tasks,'get_settings',return_value=replace(get_settings(),llm_enabled=True,llm_mock_mode=False)))
        self.audits=[]
        self.enterContext(patch('app.llm.registry_runtime.record_chat_completion_attempt',side_effect=lambda *a,**kw:self.audits.append(kw)))
        self.enterContext(patch.object(tasks.httpx,'Client'))

    def call(self, *, deadline=None, stage='check_packet_v2'):
        return tasks._call_llm_with_tools(self.messages,[],packet_v2_snapshot=self.frozen,
            source_context=dict(general_run_id=self.rid, stage=stage), deadline=deadline)

    def reserve(self,target,payload,attempt_id):
        from app.services.packet_v2_capacity import count_request
        return limits.reserve_packet_attempt(target,payload,attempt_id,count_receipt=count_request(self.frozen,payload['messages']))

    def pool(self):
        with self.connection() as conn:
            return json.loads(conn.execute('SELECT options_json FROM general_runs WHERE run_id=%s',(self.rid,)).fetchone()['options_json'])['_runtime_input_pool']

    def set_limit(self,value):
        with self.connection() as conn:
            row=conn.execute('SELECT options_json FROM general_runs WHERE run_id=%s',(self.rid,)).fetchone()
            options=json.loads(row['options_json']);options['_runtime_input_pool']['packet_limits']={'total_token_limit':value}
            conn.execute('UPDATE general_runs SET options_json=%s WHERE run_id=%s',(json.dumps(options),self.rid))

    def response(self,status=200,body=None,headers=None,*,reasoning_tokens=10):
        return httpx.Response(status,request=httpx.Request('POST','http://127.0.0.1:9/v1/chat/completions'),
            headers=headers,json=body or dict(choices=[dict(message=dict(content='{"items":[]}'),finish_reason='stop')],
                usage=dict(prompt_tokens=80,completion_tokens=20,prompt_tokens_details={'cached_tokens':50},completion_tokens_details={'reasoning_tokens':reasoning_tokens})))

    def slots_free(self):
        with self.connection() as conn:
            free=[]
            try:
                for i in range(4):
                    if conn.execute('SELECT pg_try_advisory_lock(%s) AS held',(slot_key(i),)).fetchone()['held']:free.append(i)
                return len(free)
            finally:
                for i in free:conn.execute('SELECT pg_advisory_unlock(%s)',(slot_key(i),))

    def test_429_uses_new_attempt_releases_slots_in_backoff_and_preserves_config(self):
        calls=[];waits=[];sleep=time.sleep
        def send(*a,**kw):
            self.assertEqual(self.slots_free(),3)
            self.assertEqual(kw['json']['temperature'],.3);self.assertEqual(kw['json']['top_p'],.95)
            self.assertEqual(kw['json']['chat_template_kwargs']['enable_thinking'],True)
            self.assertNotIn('tools',kw['json'])
            calls.append(kw)
            return self.response(429,dict(error='Too Many Requests'),{'Retry-After':'0.01'}) if len(calls)<3 else self.response()
        def wait(seconds):
            waits.append(seconds);self.assertEqual(self.slots_free(),4);sleep(seconds)
        with patch.object(tasks,'guarded_post',side_effect=send),patch.object(tasks.time,'sleep',side_effect=wait):
            result=self.call()
        self.assertEqual(len(calls),3);self.assertTrue(waits);self.assertEqual(result['transport_attempts'],3)
        pool=self.pool();self.assertEqual(len(pool['packet_attempts']),3)
        self.assertEqual(limits.packet_occupancy(pool),dict(known=100,unknown=0,inflight=0))
        self.assertEqual([a['status_code'] for a in self.audits],[429,429,200])
        self.assertEqual([a['usage'] for a in self.audits[:2]],[{},{}])
        self.assertEqual(len({a['logical_call_id'] for a in self.audits}),1)
        self.assertEqual(len({a['request_hash_value'] for a in self.audits}),1)

    def test_retry_after_precedence_and_exponential_jitter_cap(self):
        from datetime import datetime, timedelta, timezone
        from email.utils import format_datetime
        from app.llm.http_retry import retry_delay
        body = {'error': 'Too Many Requests'}
        with patch('random.uniform',return_value=.5):
            self.assertEqual(retry_delay(self.response(429,body,{'Retry-After':'80'}),0,replay_safe=True),30)
            self.assertEqual(retry_delay(self.response(429,body,{'Retry-After':'0'}),0,replay_safe=True),0)
            date=format_datetime(datetime.now(timezone.utc)+timedelta(minutes=3),usegmt=True)
            self.assertEqual(retry_delay(self.response(429,body,{'Retry-After':date}),0,replay_safe=True),30)
            self.assertEqual(retry_delay(self.response(429,body,{'Retry-After':'NaN'}),0,replay_safe=True),2.5)
            self.assertEqual([retry_delay(self.response(429,body),i,replay_safe=True) for i in range(3)],[2.5,4.5,None])

    def test_mid_system_normalization_reaches_http_and_same_count_audit(self):
        from app.llm.registry_runtime import request_hash
        from app.services.packet_v2_capacity import count_request
        from app.services.per_check_packet_contract import digest
        for obj in ('用药','医保/收费','检查检验'):
            with self.subTest(obj=obj):
                self.messages = [dict(role='system',content='固定'),dict(role='user',content=obj),
                    dict(role='system',content='仅修复格式')]
                before = deepcopy(self.messages)
                calls = []
                def send(*args, **kw):
                    calls.append(deepcopy(kw['json']))
                    if len(calls) == 1:
                        return self.response(429, {'error': 'Too Many Requests'}, {'Retry-After': '0'})
                    return self.response()
                with patch.object(tasks,'guarded_post',side_effect=send):
                    self.call()
                payload = calls[0]
                self.assertEqual(calls, [payload, payload])
                self.assertEqual([m['role'] for m in payload['messages']],['system','user','user'])
                self.assertEqual(payload['messages'][-1]['content'],'【系统提示】\n仅修复格式')
                self.assertEqual(self.messages,before)
                self.assertEqual(self.audits[-1]['request_hash_value'],request_hash(payload))
                self.assertEqual(count_request(self.frozen,before)['messages_hash'],digest(payload['messages']))

    def test_judgment_429_exhaustion_is_rejected_and_next_call_can_send(self):
        def rejected(*args, **kwargs):
            return self.response(429,dict(error=dict(code='rate_limit_exceeded')),{'Retry-After':'0'})
        with patch.object(tasks,'guarded_post',side_effect=rejected) as sender:
            with self.assertRaises(httpx.HTTPStatusError):self.call()
        self.assertEqual(sender.call_count,3)
        self.assertEqual(len(self.audits),3)
        self.assertEqual([a['retry_index'] for a in self.audits],[0,1,2])
        self.assertEqual(limits.packet_occupancy(self.pool()),dict(known=0,unknown=0,inflight=0))
        self.assertTrue(all(a['state']=='settled' and a['actual']==0 for a in self.pool()['packet_attempts'].values()))
        with patch.object(tasks,'guarded_post',return_value=self.response()) as sender:
            result=self.call()
        self.assertEqual(sender.call_count,1)
        self.assertEqual(result['transport_attempts'],1)
        self.assertEqual(len(self.pool()['packet_attempts']),4)
        self.assertEqual(limits.packet_occupancy(self.pool()),dict(known=100,unknown=0,inflight=0))

    def test_retry_after_that_does_not_fit_deadline_keeps_original_failure(self):
        response=self.response(429,dict(error=dict(code='rate_limit_exceeded')),{'Retry-After':'30'})
        with patch.object(tasks,'guarded_post',return_value=response) as sender, patch.object(tasks.time,'sleep') as sleep:
            with self.assertRaises(httpx.HTTPStatusError) as raised:
                self.call(deadline=time.monotonic()+10)
        self.assertIs(raised.exception.response,response)
        self.assertEqual(sender.call_count,1)
        sleep.assert_not_called()
        self.assertEqual(limits.packet_occupancy(self.pool()),dict(known=0,unknown=0,inflight=0))

    def test_explicit_503_can_replay_with_unknown_reservation_preserved(self):
        unavailable=self.response(503,dict(error=dict(code='service_unavailable')),{'Retry-After':'0'})
        with patch.object(tasks,'guarded_post',side_effect=[unavailable,self.response()]) as sender:
            result=self.call()
        self.assertEqual(sender.call_count,2)
        self.assertEqual(result['transport_attempts'],2)
        self.assertEqual([a['status_code'] for a in self.audits],[503,200])
        self.assertEqual(limits.packet_occupancy(self.pool()),
            dict(known=100,unknown=input_upper(self.messages)+16384,inflight=0))

    def test_generic_429_without_processing_markers_required_for_retry(self):
        from app.llm.http_retry import retry_delay
        response=self.response(429,dict(error='Too Many Requests'))
        self.assertIsNone(retry_delay(response,0,replay_safe=True,streaming=True))
        self.assertIsNone(retry_delay(response,0,replay_safe=False))
        self.assertIsNone(retry_delay(self.response(429,{'id':'computed'}),0,replay_safe=True))
        self.assertIsNone(retry_delay(self.response(503,{'error':'Temporary'}),0,replay_safe=True))

    def test_retry_deadline_cancels_slow_chunks_before_releasing_slot(self):
        from app.llm import provider_quota as quota
        from app.services.packet_capacity import PacketBudget
        from app.services.tool_loop_budget import ToolLoopBudget

        closed = []
        class SlowBody(httpx.AsyncByteStream):
            async def __aiter__(self):
                while True:
                    await asyncio.sleep(.01)
                    yield b' '

            async def aclose(self):
                closed.append(True)

        async def handle(request):
            self.assertEqual(self.slots_free(),3)
            return httpx.Response(200,stream=SlowBody())

        requests=[]
        original_async = httpx.AsyncClient
        def send(*args,**kwargs):
            requests.append(kwargs)
            if len(requests)==1:
                return self.response(429,{'error':'Too Many Requests'},{'Retry-After':'0'})
            return quota.guarded_post(*args,**kwargs)

        budget=PacketBudget(ToolLoopBudget(SimpleNamespace()))
        delivered=[]
        budget.input_observer=delivered.append
        breaker=quota.QuotaCircuit()
        breaker.local={}
        deadline=time.monotonic()+2.0
        with (budget.activate(),patch.object(quota,'circuit',return_value=breaker),
              patch.object(tasks,'guarded_post',side_effect=send),
              patch('app.llm.http_retry.httpx.AsyncClient',side_effect=lambda:original_async(
                  transport=httpx.MockTransport(handle)))):
            with self.assertRaisesRegex(httpx.ReadTimeout,'llm_retry_deadline'):
                self.call(deadline=deadline)
        self.assertEqual(len(requests),2)
        self.assertLessEqual(requests[1]['hard_deadline'],deadline+.01)
        self.assertEqual(closed,[True])
        self.assertEqual(delivered,[])
        self.assertEqual(self.slots_free(),4)
        self.assertEqual([a['status_code'] for a in self.audits],[429,None])
        self.assertEqual(limits.packet_occupancy(self.pool()),
            dict(known=0,unknown=input_upper(self.messages)+16384,inflight=0))

    def test_sent_timeouts_and_5xx_never_replay_and_cost_stays_unknown(self):
        for failure in (httpx.ReadTimeout('synthetic timeout'),self.response(503)):
            with self.subTest(type=type(failure).__name__):
                def send(*a,**kw):
                    if isinstance(failure,Exception):raise failure
                    return failure
                with patch.object(tasks,'guarded_post',side_effect=send) as sender:
                    with self.assertRaises((httpx.ReadTimeout,httpx.HTTPStatusError)):self.call()
                self.assertEqual(sender.call_count,1)
        pool=self.pool();self.assertEqual(len(pool['packet_attempts']),2)
        self.assertEqual(limits.packet_occupancy(pool)['unknown'],2*(input_upper(self.messages)+16384))

    def test_quota_or_processing_signs_in_429_are_not_replayed(self):
        for body in (dict(error=dict(code='insufficient_quota')),dict(error=dict(code='rate_limit_exceeded'),usage={'prompt_tokens':3}),
                     dict(error=dict(code='context_length_exceeded'))):
            with patch.object(tasks,'guarded_post',return_value=self.response(429,body)) as sender:
                with self.assertRaises(httpx.HTTPStatusError):self.call()
            self.assertEqual(sender.call_count,1)
        self.assertEqual(sum(a['state']=='unknown' for a in self.pool()['packet_attempts'].values()),1)

    def test_actual_http_inflight_never_exceeds_four_shared_slots(self):
        active=0;maximum=0;lock=threading.Lock()
        def send(*a,**kw):
            nonlocal active,maximum
            with lock:active+=1;maximum=max(maximum,active)
            try:
                time.sleep(.03)
                return self.response()
            finally:
                with lock:active-=1
        with patch.object(tasks,'guarded_post',side_effect=send),ThreadPoolExecutor(max_workers=8) as workers:
            result=list(workers.map(lambda _:self.call(),range(8)))
        self.assertEqual(len(result),8)
        self.assertLessEqual(maximum,4)
        self.assertGreater(maximum,1)

    def test_extract_and_judge_share_slots_attempt_budget_and_frozen_counts(self):
        from app.services.packet_v2_contract import extract_profile,extraction_snapshot
        from app.services.packet_v2_capacity import count_request
        extract=deepcopy(self.frozen)
        extract['runtime_config']['narrative_preparation']['thinking']='disabled'
        extract['extract_profile']=extract_profile(extract)
        extract=extraction_snapshot(extract)
        active=maximum=0;lock=threading.Lock();seen=[]
        def send(*a,**kw):
            nonlocal active,maximum
            payload=kw['json']
            with lock:
                active+=1;maximum=max(maximum,active);seen.append(payload['chat_template_kwargs']['enable_thinking'])
            try:
                time.sleep(.02)
                return self.response(reasoning_tokens=10 if payload['chat_template_kwargs']['enable_thinking'] else 0)
            finally:
                with lock:active-=1
        def call(index):
            frozen=extract if index%2 else self.frozen
            return tasks._call_llm_with_tools(self.messages,[],packet_v2_snapshot=frozen,
                source_context=dict(general_run_id=self.rid,stage='narrative_prepare/v1' if index%2 else 'check_packet_v2'))
        with patch.object(tasks,'guarded_post',side_effect=send),ThreadPoolExecutor(max_workers=8) as workers:
            results=list(workers.map(call,range(8)))
        self.assertEqual(len(results),8);self.assertLessEqual(maximum,4)
        self.assertEqual(Counter(seen),Counter({True:4,False:4}))
        self.assertEqual(len(self.pool()['packet_attempts']),8)
        self.assertEqual(limits.packet_occupancy(self.pool()),dict(known=800,unknown=0,inflight=0))
        for audit in self.audits:
            receipt=audit['generation_params']['count_receipt']
            stage=extract if audit['generation_params']['thinking']=='disabled' else self.frozen
            self.assertEqual(receipt,count_request(stage,self.messages))

    def test_reservation_idempotent_settlement_unknown_cost_and_overrun_disclosure(self):
        size=input_upper(self.messages)+16384
        self.set_limit(size)
        a=self.reserve(self.target,self.payload,'one')
        with self.assertRaises(ToolLoopBudgetExceeded):self.reserve(self.target,self.payload,'two')
        limits.settle_packet_attempt(a,outcome='unknown')
        with self.assertRaises(ToolLoopBudgetExceeded):self.reserve(self.target,self.payload,'two')
        limits.settle_packet_attempt(a,dict(prompt_tokens=40,completion_tokens=60),outcome='success')
        limits.settle_packet_attempt(a,dict(prompt_tokens=40,completion_tokens=60),outcome='success')
        self.assertEqual(limits.packet_occupancy(self.pool())['known'],100)
        self.set_limit(2*size)
        b=self.reserve(self.target,self.payload,'two')
        limits.settle_packet_attempt(b,dict(prompt_tokens=size,completion_tokens=1),outcome='success')
        self.assertTrue(self.pool()['packet_overrun'])
        self.set_limit(3*size)
        self.reserve(self.target,self.payload,'three')
        with self.assertRaises(ToolLoopBudgetExceeded):self.reserve(self.target,self.payload,'four')
        with self.assertRaisesRegex(ValueError,'already_reserved'):self.reserve(self.target,self.payload,'one')

    def test_atomic_parent_pool_does_not_oversubscribe_concurrent_attempts(self):
        size=input_upper(self.messages)+16384;self.set_limit(2*size)
        barrier=threading.Barrier(8)
        def reserve(n):
            barrier.wait()
            try:return self.reserve(self.target,self.payload,f'parallel-{n}')
            except ToolLoopBudgetExceeded:return None
        with ThreadPoolExecutor(max_workers=8) as pool:results=list(pool.map(reserve,range(8)))
        self.assertEqual(sum(r is not None for r in results),2)
        self.assertEqual(limits.packet_occupancy(self.pool())['inflight'],2*size)

    def test_child_attempts_share_parent_and_tighter_stage_batch_ceiling(self):
        size=input_upper(self.messages)+16384
        with self.connection() as conn,patch.object(tasks,'resolve_runtime_policy',return_value=dict(can_run=True,skill=self.skill,version=self.version)):
            child=tasks._create_general_task_internal(conn,dict(skill_id=self.sid,
                general_input=dict(encounter=dict(encounter_id=self.eid,version_id=self.vid))),user_id=self.owner,
                is_admin=True,skill_version_id=self.version_id,defer_execution=True)['run_id']
            conn.execute('UPDATE general_runs SET parent_run_id=%s WHERE run_id=%s',(self.rid,child))
            limits.freeze_packet_pool(conn,child,dict(total_token_limit=size,stage_token_limit=None,authorized_batch_token_limit=None))
            row=conn.execute('SELECT options_json FROM general_runs WHERE run_id=%s',(self.rid,)).fetchone()
            options=json.loads(row['options_json']);options['_runtime_input_pool']['packet_limits']=dict(
                total_token_limit=3*size,stage_token_limit=size,authorized_batch_token_limit=2*size)
            conn.execute('UPDATE general_runs SET options_json=%s WHERE run_id=%s',(json.dumps(options),self.rid))
        child_target=deepcopy(self.target);child_target.source_context={'general_run_id':child}
        first=self.reserve(self.target,self.payload,'parent-attempt')
        with self.assertRaises(ToolLoopBudgetExceeded):self.reserve(child_target,self.payload,'child-attempt')
        limits.settle_packet_attempt(first,outcome='rejected')
        second=self.reserve(child_target,self.payload,'child-attempt')
        self.assertEqual(second['run_id'],self.rid)
        self.assertEqual(second['run_ids'],[self.rid,child])
        self.assertEqual(self.pool()['packet_attempts']['child-attempt']['run_id'],child)
        self.set_limit(3*size)
        with self.assertRaises(ToolLoopBudgetExceeded):self.reserve(child_target,self.payload,'child-blocked')
        self.assertNotIn('child-blocked',self.pool()['packet_attempts'])
        limits.settle_packet_attempt(second,dict(prompt_tokens=50,completion_tokens=50),outcome='success')
        with self.connection() as conn:
            pool=json.loads(conn.execute('SELECT options_json FROM general_runs WHERE run_id=%s',(child,)).fetchone()['options_json'])['_runtime_input_pool']
        self.assertEqual(limits.packet_occupancy(pool)['known'],100)

    def test_p2_2_real_quota_guard_explicit_rejection_and_local_open_are_zero(self):
        from app.llm import provider_quota as quota
        breaker=quota.QuotaCircuit();breaker.local={}
        with patch.object(quota,'circuit',return_value=breaker),patch.object(tasks,'guarded_post',side_effect=quota.guarded_post):
            client=tasks.httpx.Client.return_value.__enter__.return_value
            client.post.return_value=self.response(429,dict(error=dict(code='insufficient_quota')))
            for _ in range(2):
                with self.assertRaises(quota.ProviderQuotaExhausted):self.call()
        self.assertEqual(client.post.call_count,1)
        self.assertEqual(limits.packet_occupancy(self.pool()),dict(known=0,unknown=0,inflight=0))
        self.assertEqual([a['status_code'] for a in self.audits],[429,None])

    def test_frozen_nonbaseline_params_retry_receipt_and_total_reserve_agree(self):
        from app.services.packet_v2_capacity import freeze_capacity, count_request
        from app.services.per_check_packet_contract import digest
        from app.services.packet_capacity import PacketBudget
        from app.services.tool_loop_budget import ToolLoopBudget
        cfg=self.frozen['runtime_config'];cfg.update(temperature=.8,top_p=.8,thinking='disabled',max_tokens=8192,output_reserve_tokens=20000)
        self.frozen['capacity_contract']=freeze_capacity(self.target,cfg)
        self.frozen['packet_spec_hash']=digest({k:v for k,v in self.frozen.items() if k not in ('run_id','packet_spec_hash','snapshot_hash')})
        self.frozen['snapshot_hash']=digest({k:v for k,v in self.frozen.items() if k!='snapshot_hash'})
        receipt=count_request(self.frozen,self.messages)
        budget=PacketBudget(ToolLoopBudget(SimpleNamespace()));budget.packet_v2_snapshot=self.frozen;budget.packet_count_receipt=receipt
        requests=[]
        def send(*a,**kw):
            requests.append(deepcopy(kw['json']))
            return self.response(429,dict(error=dict(code='rate_limit_exceeded')),{'Retry-After':'0'}) if len(requests)==1 else self.response(reasoning_tokens=0)
        with budget.activate(),patch.object(tasks,'guarded_post',side_effect=send):self.call()
        self.assertEqual(requests[0],requests[1]);wire=requests[0]
        self.assertEqual((wire['temperature'],wire['top_p'],wire['max_tokens']),(.8,.8,8192))
        self.assertFalse(wire['chat_template_kwargs']['enable_thinking'])
        for a in self.pool()['packet_attempts'].values():
            self.assertEqual(a['count_receipt'],receipt)
            self.assertEqual(a['reserved'],receipt['input_upper_tokens']+20000)
        self.assertEqual(budget.total_input,2*receipt['input_upper_tokens'])

    def test_p2_3_actual_transport_uses_same_tokenizer_receipt_as_admission(self):
        import hashlib,tempfile
        from pathlib import Path
        from tokenizers import Tokenizer,models,pre_tokenizers
        from app.services.packet_v2_capacity import freeze_capacity,count_request
        from app.services.per_check_packet_contract import digest
        from app.services.packet_capacity import PacketBudget
        from app.services.tool_loop_budget import ToolLoopBudget
        encoder=Tokenizer(models.WordLevel({'[UNK]':0,'hello':1,'world':2},unk_token='[UNK]'));encoder.pre_tokenizer=pre_tokenizers.Whitespace()
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'tokenizer.json';encoder.save(str(path))
            self.frozen['tokenizer_artifact']=dict(path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest())
            self.target.resolved.model_capacity['effective_input_tokens']=100000
            self.target.resolved.model_capacity['packet_v2']['tokenizer_sha256']=self.frozen['tokenizer_artifact']['sha256']
            self.frozen['runtime_config']['tokenizer']=dict(bundle_path='tokenizer.json',sha256=self.frozen['tokenizer_artifact']['sha256'])
            self.frozen['capacity_contract']=freeze_capacity(self.target,self.frozen['runtime_config'])
            self.frozen['packet_spec_hash']=digest({k:v for k,v in self.frozen.items() if k not in ('run_id','packet_spec_hash','snapshot_hash')})
            self.frozen['snapshot_hash']=digest({k:v for k,v in self.frozen.items() if k!='snapshot_hash'})
            self.messages=[dict(role='user',content='hello world '*40000)]
            payload=dict(messages=self.messages,max_tokens=16384)
            old=PacketBudget(ToolLoopBudget(SimpleNamespace(skill_tool_loop_max_input_tokens=100000)))
            with self.assertRaisesRegex(ToolLoopBudgetExceeded,'input_cap'):old.reserve_attempt(payload)
            receipt=count_request(self.frozen,self.messages)
            old.packet_v2_snapshot=self.frozen;old.packet_count_receipt=receipt
            with old.activate(),patch.object(tasks,'guarded_post',return_value=self.response()) as sender:self.call()
            self.assertEqual(sender.call_count,1)
            attempt=next(iter(self.pool()['packet_attempts'].values()))
            self.assertEqual(attempt['count_receipt'],receipt)
            self.assertEqual(attempt['reserved'],receipt['reserved_tokens'])

    def test_narrative_ledger_failure_does_not_erase_existing_transport_audit(self):
        from app.services.packet_capacity import PacketBudget
        from app.services.tool_loop_budget import ToolLoopBudget
        from app.services.packet_v2_capacity import count_request
        budget=PacketBudget(ToolLoopBudget(SimpleNamespace()))
        budget.packet_v2_snapshot=self.frozen;budget.packet_count_receipt=count_request(self.frozen,self.messages)
        def observer(event):
            if event['event']=='settled':raise RuntimeError('synthetic ledger failure after response')
        budget.packet_transport_observer=observer
        with budget.activate(),patch.object(tasks,'guarded_post',return_value=self.response()):
            with self.assertRaisesRegex(RuntimeError,'synthetic ledger failure'):self.call()
        self.assertEqual(len(self.audits),1)
        self.assertGreater(limits.packet_occupancy(self.pool())['known'],0)
