"""Synthetic capacity, actual settlement, ancestor admission and wire audit."""
from tests.support import test_env  # noqa: F401
from contextlib import contextmanager, nullcontext
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import httpx
from tests.support.packet_v2 import version, frozen, ROUTE
from tests.unit.test_packet_v2_capacity import approved
from app.services import packet_v2_capacity as capacity, runtime_limits as limits
from app.services.tool_loop_budget import ToolLoopBudgetExceeded


class Capacity11Tests(unittest.TestCase):
    def freeze(self,policy=None,**cfg):
        route=approved();route['packet_v2'].update(policy or {})
        runtime=version()['skill_config']['packet_runtime'];runtime.update(cfg)
        return capacity.freeze_capacity(SimpleNamespace(model_capacity=route),runtime)

    def visible(self):
        return dict(max_tokens_semantics='visible_output',thinking_transport='top_level_enable_thinking',
            thinking_output_limit_tokens=131072,output_bound_source='synthetic verified route policy')

    def test_visible_and_thinking_are_separately_bounded_and_frozen(self):
        on=self.freeze(self.visible());off=self.freeze(self.visible(),thinking='disabled')
        self.assertEqual((on['output_reserve_tokens'],on['input_budget']),(147456,114688))
        self.assertEqual((off['output_reserve_tokens'],off['input_budget']),(16384,180000))
        self.assertEqual(on['total_output_limit_tokens'],16384+131072)
        self.assertFalse(off['request_options']['enable_thinking'])
        self.assertNotIn('chat_template_kwargs',off['request_options'])
        with self.assertRaisesRegex(ValueError,'reserve_invalid'):
            self.freeze(self.visible(),output_reserve_tokens=16384)

    def test_verified_optional_budget_top_level_and_no_unsupported_silent_send(self):
        policy=self.visible()
        with self.assertRaisesRegex(ValueError,'thinking_budget_unsupported'):
            self.freeze(policy,thinking_budget=128)
        policy.update(thinking_budget_transport='top_level_thinking_budget',thinking_budget_max_tokens=131072)
        cap=self.freeze(policy,thinking_budget=128)
        self.assertEqual(cap['output_reserve_tokens'],16512)
        self.assertEqual(cap['request_options']['thinking_budget'],128)
        self.assertEqual(cap['generation_params']['thinking_budget'],128)
        for cfg in (dict(thinking_budget=131073),dict(thinking_budget=128,thinking='disabled')):
            with self.assertRaises(ValueError):self.freeze(policy,**cfg)
        policy.pop('output_bound_source')
        with self.assertRaisesRegex(ValueError,'source_required'):self.freeze(policy)

    def test_response_absence_is_separate_from_unknown_reasoning_usage(self):
        body=dict(choices=[dict(message=dict(content='{}'),finish_reason='stop')])
        meta=capacity.response_thinking_metadata(body)
        self.assertTrue(meta['returned_reasoning_absent']);self.assertIsNone(meta['reasoning_tokens'])
        body['choices'][0]['message']['reasoning_content']='synthetic private reasoning'
        self.assertFalse(capacity.response_thinking_metadata(body)['returned_reasoning_absent'])
        body['choices'][0]['message'].pop('reasoning_content')
        body['usage']=dict(completion_tokens_details=dict(reasoning_tokens=1))
        self.assertFalse(capacity.response_thinking_metadata(body)['returned_reasoning_absent'])
        self.assertNotIn('private',json.dumps(meta))
        body['usage']={}
        body['choices'][0]['message']['content']='<think>private</think>{}'
        self.assertFalse(capacity.response_thinking_metadata(body)['returned_reasoning_absent'])


class Pool11Tests(unittest.TestCase):
    def setUp(self):
        self.rows={name:dict(_runtime_input_pool=dict(packet_limits=dict(total_token_limit=4202000,stage_token_limit=4202000),
            packet_attempts={},packet_overrun=False)) for name in ('root','stage')}
        self.target=SimpleNamespace(source_context=dict(general_run_id='stage'))
        self.messages=[dict(role='user',content='synthetic')];self.payload=dict(messages=self.messages)
        from app.services.check_items_contract import digest
        self.receipt=dict(messages_hash=digest(self.messages),reserved_tokens=34560,input_upper_tokens=18176)
        self.commits=0
        conn=SimpleNamespace(commit=lambda:setattr(self,'commits',self.commits+1))
        def fetch_one(conn,query,args):return dict(options_json=json.dumps(self.rows[args[0]]))
        def execute(conn,query,args):
            data,rid=args
            if 'jsonb_set' in query:self.rows[rid]['_packet_budget_last_block']=json.loads(data)
            else:self.rows[rid]=json.loads(data)
        for name,value in [('app.core.database.get_conn',lambda:nullcontext(conn)),
            ('app.core.database.fetch_one',fetch_one),('app.core.database.fetch_all',lambda *a:[dict(run_id=rid,lineage_invalid=False) for rid in self.rows]),
            ('app.services.runtime_limits.execute',execute)]:self.enterContext(patch(name,value))

    def reserve(self,name):return limits.reserve_packet_attempt(self.target,self.payload,name,count_receipt=self.receipt)
    def pool(self,name='root'):return self.rows[name]['_runtime_input_pool']

    def test_observed_overrun_settles_actual_discloses_and_continues_in_all_scopes(self):
        a=self.reserve('overshot');limits.settle_packet_attempt(a,dict(prompt_tokens=15764,completion_tokens=22888),outcome='success')
        for rid in self.rows:
            pool=self.pool(rid)
            self.assertEqual(limits.packet_occupancy(pool)['known'],38652)
            self.assertEqual(pool['packet_attempts']['overshot']['overrun'],4092)
            self.assertTrue(pool['packet_overrun'])
        limits.settle_packet_attempt(a,dict(prompt_tokens=15764,completion_tokens=22888),outcome='success')
        self.reserve('next');self.assertEqual(limits.packet_occupancy(self.pool())['inflight'],34560)
        with self.assertRaisesRegex(ValueError,'already_reserved'):self.reserve('next')

    def test_historical_latch_does_not_block_and_exact_remaining_boundary(self):
        for pool in map(self.pool,self.rows):
            pool['packet_overrun']=True
            pool['packet_limits']['stage_token_limit']=34560
        self.reserve('boundary')
        with self.assertRaises(ToolLoopBudgetExceeded) as caught:self.reserve('too_much')
        self.assertEqual(caught.exception.reason,'total_token_cap')
        block=self.rows['stage']['_packet_budget_last_block']
        self.assertEqual(block['reason'],'remaining_tokens_insufficient')
        self.assertEqual(block['violated_limits']['stage_token_limit']['deficit'],34560)
        self.assertNotIn('too_much',self.pool()['packet_attempts'])

    def test_stage_insufficient_does_not_partially_reserve_ancestor(self):
        self.pool('stage')['packet_limits']['stage_token_limit']=34559
        with self.assertRaises(ToolLoopBudgetExceeded) as caught:self.reserve('blocked')
        self.assertEqual(caught.exception.budget_details['owner_run_id'],'stage')
        self.assertFalse(self.pool('root')['packet_attempts'])
        self.assertFalse(self.pool('stage')['packet_attempts'])
        self.assertEqual(self.rows['stage']['_packet_budget_last_block']['violated_limits']['stage_token_limit']['deficit'],1)

    def test_unknown_stays_reserved_until_known_and_actual_can_exhaust_ancestor(self):
        self.pool()['packet_limits']['total_token_limit']=34560
        a=self.reserve('unknown');limits.settle_packet_attempt(a,outcome='unknown')
        with self.assertRaises(ToolLoopBudgetExceeded):self.reserve('blocked')
        limits.settle_packet_attempt(a,dict(prompt_tokens=100,completion_tokens=0),outcome='success')
        self.assertEqual(limits.packet_occupancy(self.pool()),dict(known=100,unknown=0,inflight=0))
        self.pool()['packet_limits']['total_token_limit']=34660
        b=self.reserve('fits');limits.settle_packet_attempt(b,dict(prompt_tokens=34560,completion_tokens=4092),outcome='success')
        with self.assertRaises(ToolLoopBudgetExceeded):self.reserve('really_exhausted')
        self.assertEqual(limits.packet_occupancy(self.pool())['known'],38752)


class Transport11Tests(unittest.TestCase):
    def run_transport(self,*,reasoning=None,tokens=None,disabled=True):
        from app.services import general_task_service as tasks
        from app.services.packet_v2_transport import PacketRunStopped
        f=frozen();f['capacity_contract']['generation_params']['thinking']='disabled' if disabled else 'enabled'
        f['capacity_contract']['request_options']=dict(response_format=dict(type='json_object'),enable_thinking=not disabled)
        body=dict(choices=[dict(message=dict(content='{"items":[]}'),finish_reason='stop')],usage=dict(prompt_tokens=15764,completion_tokens=22888))
        if reasoning is not None:body['choices'][0]['message']['reasoning_content']=reasoning
        if tokens is not None:body['usage']['completion_tokens_details']=dict(reasoning_tokens=tokens)
        response=httpx.Response(200,request=httpx.Request('POST','http://127.0.0.1:9'),json=body)
        target=SimpleNamespace(url='http://127.0.0.1:9',api_key='',api_base='http://127.0.0.1:9',resolved=None,model_name=ROUTE['model_name'])
        audit=[];wire=[];settles=[];latches=[]
        def send(*a,**kw):wire.append(kw['json']);return response
        patches=[patch('app.services.per_check_packet_contract.validate_packet_snapshot'),
            patch('app.services.packet_v2_contract.resolve_target',return_value=target),
            patch('app.core.database.get_conn',return_value=nullcontext(None)),
            patch('app.services.packet_capacity.transport_slot',side_effect=lambda *a:nullcontext()),
            patch.object(tasks,'get_settings',return_value=SimpleNamespace(llm_enabled=True,llm_mock_mode=False,llm_timeout_seconds=60)),
            patch.object(tasks.httpx,'Client'),patch.object(tasks,'guarded_post',side_effect=send),
            patch('app.services.runtime_limits.reserve_packet_attempt',return_value=dict(reserved=34560)),
            patch('app.services.runtime_limits.settle_packet_attempt',side_effect=lambda *a,**kw:settles.append(kw)),
            patch('app.services.packet_v2_transport.latch_stop',side_effect=lambda *a:latches.append(a[-1])),
            patch('app.llm.registry_runtime.record_chat_completion_attempt',side_effect=lambda *a,**kw:audit.append(kw))]
        from contextlib import ExitStack
        error=None
        with ExitStack() as stack:
            for p in patches:stack.enter_context(p)
            try:tasks._call_packet_v2_json([dict(role='user',content='synthetic')],f,source_context=dict(general_run_id=f['run_id']),deadline=None,should_stop=None,check=lambda:None)
            except PacketRunStopped as exc:error=exc.reason
        return dict(audit=audit,wire=wire,settles=settles,latches=latches,error=error)

    def test_real_wire_shape_and_returned_absence_are_audited(self):
        out=self.run_transport()
        self.assertIsNone(out['error']);self.assertFalse(out['wire'][0]['enable_thinking'])
        params=out['audit'][0]['generation_params']
        self.assertEqual(params['request_options'],dict(response_format=dict(type='json_object'),enable_thinking=False))
        self.assertTrue(params['response_thinking']['returned_reasoning_absent'])
        self.assertIsNone(params['response_thinking']['reasoning_tokens'])
        self.assertEqual(params['reservation_settlement']['actual_tokens'],38652)

    def test_returned_reasoning_on_disabled_is_charged_then_stopped_without_retry(self):
        for cfg in (dict(reasoning='private'),dict(tokens=1)):
            out=self.run_transport(**cfg)
            self.assertEqual(out['error'],'packet_thinking_disable_violated')
            self.assertEqual(out['latches'],['packet_thinking_disable_violated'])
            self.assertEqual(len(out['wire']),1)
            self.assertEqual(out['settles'][0]['outcome'],'success')
            self.assertNotIn('private',json.dumps(out['audit'][0]['generation_params']))
