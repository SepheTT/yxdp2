"""Actual isolated PG/record/packet owners; synthetic sources and model stubs."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from tests.unit import test_packet_v2_pg as fixture
from tests.unit.test_packet_narrative import column, proposal, response
from app.services import packet_narrative_preparation as narrative, packet_narrative_runtime as runtime
from app.services import per_check_packet_service as packets, general_task_service as tasks, workflow_v2_iteration_store as store
from app.services.check_items_contract import validate_saved
from app.services.tool_loop_budget import ACTIVE_TOOL_LOOP_BUDGET
from app.services.tool_loop_budget import ToolLoopBudgetExceeded


class NarrativeDispatchEvidenceTests(unittest.TestCase):
    def dispatch(self, attempts, pool, **transport):
        item=dict(attempts_json=json.dumps([dict(narrative_transport=dict(attempts=attempts,**transport))]))
        with patch.object(store,'fetch_one',return_value=dict(options_json=json.dumps(pool))):
            return store.narrative_dispatch_state(None,item)

    def test_rejected_http_send_requires_a_zero_settled_fee_receipt(self):
        attempt=dict(attempt_id='a',run_id='synthetic',sent=True,settlement='rejected')
        for fee in (None,dict(state='inflight',actual=None),dict(state='unknown',actual=None),
                    dict(state='settled',actual=1),dict(state='settled',actual=0)):
            with self.subTest(fee=fee):
                pool=dict(_runtime_input_pool=dict(packet_attempts={'a':fee} if fee else {}))
                self.assertEqual(self.dispatch([attempt],pool),'not_sent' if fee and fee.get('actual')==0 else 'sent_unknown')
        self.assertEqual(self.dispatch([attempt],{}),'sent_unknown')

    def test_zero_fee_cannot_override_unknown_send_or_observed_delivery(self):
        rejected=dict(attempt_id='a',run_id='synthetic',sent=True,settlement='rejected')
        pool=dict(_runtime_input_pool=dict(packet_attempts={'a':dict(state='settled',actual=0)}))
        for settlement in (None,'unknown','success'):
            with self.subTest(settlement=settlement):
                unknown=dict(rejected,settlement=settlement)
                self.assertEqual(self.dispatch([rejected,unknown],pool),'sent_unknown')
        self.assertEqual(self.dispatch([rejected],pool,delivery_observed=True),'sent_unknown')


class NarrativePG(unittest.TestCase):
    setUpClass=classmethod(fixture.PacketV2PG.setUpClass.__func__)
    tearDownClass=classmethod(fixture.PacketV2PG.tearDownClass.__func__)
    connection=fixture.PacketV2PG.connection
    client=fixture.PacketV2PG.client
    upload=fixture.PacketV2PG.upload
    encounter=fixture.PacketV2PG.encounter
    readable=fixture.PacketV2PG.readable
    install_original=fixture.PacketV2PG.install_original
    preview=fixture.PacketV2PG.preview
    create_version=fixture.PacketV2PG.create_version
    seed=fixture.PacketV2PG.seed
    read=fixture.PacketV2PG.read
    freeze=fixture.PacketV2PG.freeze
    confirm=fixture.PacketV2PG.confirm
    set_rows=fixture.PacketV2PG.set_rows
    exercise=fixture.PacketV2PG.exercise

    def setUp(self):
        fixture.PacketV2PG.setUp(self)
        self.content['skill_config']['material_plan']['fact_preparation']['columns']=[column()]
        self.content['skill_config']['packet_runtime']['narrative_preparation']=dict(material_serialized_char_cap=220)
        self.create_version()
        self.extract_calls=[];self.extract_mode=None;self.judge_mode=None
        self.call_lock=threading.Lock()

    def model(self,messages,tools,**kwargs):
        stage=kwargs.get('source_context',{}).get('stage')
        if stage != store.NARRATIVE_PROFILE:
            result=fixture.PacketV2PG.model(self,messages,tools,**kwargs)
            if self.judge_mode:
                body=json.loads(result['content']);request=json.loads(messages[1]['content'])
                if not request.get('repair_requests'):
                    body['items'][0]['scope_code']='文字场景'
                    if self.judge_mode=='evidence':body['items'][0]['basis'][0]['ref']='E9999'
                result['content']=json.dumps(body,ensure_ascii=False)
            return result
        budget=ACTIVE_TOOL_LOOP_BUDGET.get()
        budget.reserve_attempt(budget.payload(messages,tools,kwargs));budget.input_sent(messages)
        body=json.loads(messages[1]['content'])
        with self.call_lock:
            index=len(self.extract_calls);self.extract_calls.append(deepcopy(body))
        if self.extract_mode=='first_failure' and index==0:
            return dict(content='{"facts":[]}',finish_reason='length',usage=dict(prompt_tokens=10,completion_tokens=10))
        if self.extract_mode=='cancel' and index==1:
            with self.connection() as conn:
                conn.execute('UPDATE general_runs SET cancel_requested_at=now() WHERE run_id=%s',(kwargs['source_context']['general_run_id'],))
            raise InterruptedError('cancelled')
        if self.extract_mode=='race':time.sleep(.05)
        if self.extract_mode=='fatal':
            import httpx
            raise httpx.HTTPStatusError('synthetic auth refusal',request=httpx.Request('POST','http://127.0.0.1:9'),response=httpx.Response(401))
        values=[proposal(u['text'],ref=u['ref'],columns=u.get('column_ids',[c['id'] for c in body['columns']])) for u in body['materials']]
        answer = dict(schema_version=narrative.SCHEMA,facts=values)
        if 'segment_id' in body:
            answer['segment_id'] = body['segment_id']
        if self.extract_mode=='wrong_segment_id':answer['segment_id']='f'*63
        return dict(content=json.dumps(answer,ensure_ascii=False),
            finish_reason='stop',usage=dict(prompt_tokens=10,completion_tokens=10))

    def test_real_preparation_checkpoint_manifest_readback_and_cross_run_cache(self):
        parent,report,ledger=self.exercise(resume=True)
        self.assertEqual(report['completion']['model_pairs'],15)
        self.assertGreater(len(self.extract_calls),1)
        first_count=len(self.extract_calls);ref=report['preparation_ref']
        with self.connection() as conn:
            rows=store.narrative_items(conn,ref['preparation_key'])
        self.assertEqual(len(rows),first_count)
        self.assertTrue(all(json.loads(r['attempts_json'])[-1]['narrative_response'] for r in rows))
        self.assertTrue(all(r['status']=='success' for r in rows))
        self.assertTrue(all(r['profile']==store.NARRATIVE_PROFILE for r in rows))
        for item in ledger:
            resource=json.loads(item['frozen_input_json'])
            sent=[m for m in resource['request']['manifest']['host_map'].values() if m['kind']=='narrative']
            self.assertTrue(sent)
            self.assertTrue(all('annotations' in m and m['text'] for m in sent))
        _,again,_=self.exercise()
        self.assertEqual(len(self.extract_calls),first_count)
        self.assertEqual(again['preparation_ref']['preparation_key'],ref['preparation_key'])
        self.assertEqual(again['preparation_ref']['new_calls'],0)
        validate_saved(again)

    def test_host_identity_mismatch_is_audited_and_cache_resume_do_not_resend(self):
        self.extract_mode='wrong_segment_id'
        parent,report,_=self.exercise(resume=True)
        self.assertEqual(report['completion']['model_pairs'],15)
        self.assertTrue(all('segment_id' not in call for call in self.extract_calls))
        segments=report['preparation_coverage']['narrative']['segments']
        self.assertTrue(all(s['identity_warnings'][0]['code']=='narrative_segment_id_mismatch_ignored' for s in segments))
        with self.connection() as conn:
            before=store.narrative_items(conn,report['preparation_ref']['preparation_key'])
        calls=len(self.extract_calls)
        _,again,_=self.exercise()
        self.assertEqual(len(self.extract_calls),calls)
        self.assertEqual(again['preparation_ref']['new_calls'],0)
        self.assertEqual(again['preparation_coverage']['narrative']['segments'],segments)
        with self.connection() as conn:
            after=store.narrative_items(conn,report['preparation_ref']['preparation_key'])
        self.assertEqual([r['attempts_json'] for r in before],[r['attempts_json'] for r in after])

    def test_narrative_time_is_charged_to_the_frozen_whole_record_budget(self):
        from app.services.tool_loop_budget import ToolLoopBudget
        elapsed = [0]
        seen = []
        original_init, original_model = ToolLoopBudget.__init__, self.model
        def initialize(budget,*args,**kwargs):
            original_init(budget,*args,**kwargs)
            clock = budget.clock
            budget.clock = lambda:clock()+elapsed[0]
        def model(messages,tools,**kwargs):
            stage = kwargs.get('source_context',{}).get('stage')
            if stage == store.NARRATIVE_PROFILE and not elapsed[0]:
                elapsed[0] = 1200  # No sleep/model: advance only the owning clock.
            budget = ACTIVE_TOOL_LOOP_BUDGET.get()
            seen.append((stage,budget.started,budget.remaining(),budget.frozen_limits['T']))
            return original_model(messages,tools,**kwargs)
        with patch.object(ToolLoopBudget,'__init__',initialize), patch.object(self,'model',side_effect=model):
            parent,report,_ = self.exercise()
        self.assertTrue(self.extract_calls)
        self.assertTrue(self.requests)
        self.assertEqual((report['completion']['expected_pairs'],report['completion']['model_pairs']),(15,15))
        self.assertEqual(len({started for _,started,_,_ in seen}),1)
        self.assertTrue(all(3000 < remaining < 3300 and cap == 5100 for _,_,remaining,cap in seen))
        self.assertIn(store.NARRATIVE_PROFILE,{stage for stage,_,_,_ in seen})
        self.assertIn('check_packet_v2',{stage for stage,_,_,_ in seen})
        frozen = json.loads(parent['skill_version_snapshot_json'])['_runtime_limits']
        self.assertEqual((frozen['object_count'],frozen['T']),(5,5100))

    def test_policy_reprocesses_signed_raw_response_without_new_extraction_or_attempt(self):
        # Model stubs still use the real preparation/ledger/budget owners.
        self.set_rows(2)
        process=narrative.process
        def legacy(segment,raw):
            result=process(segment,raw)
            result.pop('result_policy',None)
            return result
        with patch.object(narrative,'RESULT_POLICY','legacy-test-policy'),patch.object(narrative,'process',side_effect=legacy):
            _,first,_=self.exercise()
        key=first['preparation_ref']['preparation_key'];calls=len(self.extract_calls)
        with self.connection() as conn:before=store.narrative_items(conn,key)
        _,later,_=self.exercise()
        with self.connection() as conn:after=store.narrative_items(conn,key)
        self.assertEqual(later['preparation_ref']['preparation_key'],key)
        self.assertEqual(later['preparation_ref']['new_calls'],0)
        self.assertEqual(later['preparation_coverage']['narrative']['result_policy'],narrative.RESULT_POLICY)
        self.assertEqual(len(self.extract_calls),calls)
        self.assertEqual(later['completion']['model_pairs'],6)
        for a,b in zip(before,after):
            self.assertEqual(a['attempt'],b['attempt'])
            self.assertEqual(json.loads(a['attempts_json'])[-1]['narrative_response'],json.loads(b['attempts_json'])[-1]['narrative_response'])
        validate_saved(later)

    def test_rejected_only_proposals_warn_items_and_judgment_still_runs(self):
        self.set_rows(2)
        original=self.model
        def with_bad_point(messages,tools,**kwargs):
            raw=original(messages,tools,**kwargs)
            if kwargs.get('source_context',{}).get('stage')==store.NARRATIVE_PROFILE:
                body=json.loads(raw['content'])
                body['facts']=[dict(body['facts'][0],quote='不在原文的合成文字')]
                raw['content']=json.dumps(body,ensure_ascii=False)
            return raw
        with patch.object(self,'model',side_effect=with_bad_point):
            _,report,ledger=self.exercise()
        self.assertEqual(report['completion']['expected_pairs'],6)
        self.assertEqual(report['completion']['model_pairs'],6)
        self.assertEqual(report['completion']['uncompleted_pairs'],0)
        self.assertTrue(ledger)
        col=report['preparation_coverage']['columns'][0]
        self.assertEqual(col['observation_state'],'undetermined')
        self.assertTrue(col['quality_warnings'])
        self.assertTrue(all(i['preparation_warnings'] for i in report['items'] if i['check_id']=='c1'))
        self.assertTrue(all(not i['preparation_warnings'] for i in report['items'] if i['check_id']!='c1'))
        validate_saved(json.loads(json.dumps(report)))

    def test_boundary_stops_before_between_and_after_segments_seal_partial_results(self):
        from app.services.general_run_lifecycle_service import request_cancel_intent

        original=runtime.prepare
        for boundary in ('before','between','after'):
            reasons = ('cancelled','time_cap','time_budget') if boundary == 'after' else ('cancelled','time_cap')
            for reason in reasons:
                with self.subTest(boundary=boundary,reason=reason):
                    self.set_rows(5);self.extract_calls=[];self.requests=[]
                    fired=[];key=[]
                    def wrapped(conn,host,frozen,snapshot,preparation,parent_budget,call_model,kwargs,check):
                        def boundary_check():
                            rows=conn.execute('SELECT * FROM workflow_v2_iteration_items WHERE profile=%s AND parent_run_id=%s ORDER BY item_index',
                                (store.NARRATIVE_PROFILE,host.run_id)).fetchall()
                            complete=sum(r['status']=='success' for r in rows)
                            target=0 if boundary=='before' else 1 if boundary=='between' else len(rows)
                            if rows and not fired and complete==target and not any(r['status']=='running' for r in rows):
                                fired.append(1);key.append(rows[0]['iteration_node_id'][8:])
                                if reason == 'time_budget':
                                    with self.connection() as stop_conn:
                                        request_cancel_intent(stop_conn, host.run_id, source='time_budget')
                                elif reason=='cancelled':
                                    raise InterruptedError('cancelled')
                                else:
                                    raise ToolLoopBudgetExceeded('time_cap')
                            check()
                        return original(conn,host,frozen,snapshot,preparation,parent_budget,call_model,kwargs,boundary_check)
                    with patch.object(runtime,'prepare',side_effect=wrapped):
                        parent,report,ledger=self.exercise()
                    self.assertEqual(fired,[1])
                    self.assertEqual(report['completion']['stop_reason'],'time_cap' if reason=='time_budget' else reason)
                    self.assertEqual(parent['status'],'cancelled' if reason in ('cancelled','time_budget') else 'success')
                    if reason == 'time_budget':
                        self.assertEqual(json.loads(parent['options_json'])['_cancel_source'], 'time_budget')
                        self.assertEqual(ledger, [])
                        self.assertEqual(self.requests, [])
                        self.assertTrue(report['preparation_ref']['segment_refs'])
                    with self.connection() as conn:rows=store.narrative_items(conn,key[0])
                    self.assertGreater(len(rows),1)
                    completed=0 if boundary=='before' else 1 if boundary=='between' else len(rows)
                    self.assertEqual(sum(r['status']=='success' for r in rows),completed)
                    self.assertEqual(len(self.extract_calls),completed)
                    c=report['completion']
                    self.assertEqual(c['expected_pairs'],c['model_pairs']+c['host_pairs']+c['uncompleted_pairs'])

    def test_pre_send_refusal_can_resume_across_runs_but_sent_timeout_cannot(self):
        original=self.model
        for mode in ('budget','queue_cancel','sent_timeout'):
            with self.subTest(mode=mode):
                self.set_rows(3);self.extract_calls=[];self.requests=[];failed=[]
                def first(messages,tools,**kwargs):
                    if kwargs.get('source_context',{}).get('stage')==store.NARRATIVE_PROFILE and not failed:
                        failed.append(1)
                        if mode=='budget':raise ToolLoopBudgetExceeded('total_token_cap')
                        if mode=='queue_cancel':raise InterruptedError('cancelled')
                        ACTIVE_TOOL_LOOP_BUDGET.get().input_sent(messages)
                        import httpx
                        raise httpx.ReadTimeout('synthetic sent timeout')
                    return original(messages,tools,**kwargs)
                with patch.object(self,'model',side_effect=first):
                    _,report,_=self.exercise()
                key=report['preparation_ref']['preparation_key']
                with self.connection() as conn:before=store.narrative_items(conn,key)
                _,later,_=self.exercise()
                with self.connection() as conn:after=store.narrative_items(conn,key)
                self.assertEqual(later['preparation_ref']['preparation_key'],key)
                if mode=='sent_timeout':
                    self.assertEqual(after[0]['attempt'],1)
                    self.assertEqual(after[0]['error_code'],'narrative_attempt_outcome_unknown')
                    self.assertEqual(later['completion']['uncompleted_pairs'],3)
                else:
                    self.assertEqual(after[0]['attempt'],2)
                    self.assertNotEqual(after[0]['parent_run_id'],before[0]['parent_run_id'])
                    self.assertEqual(after[0]['status'],'success')
                    self.assertEqual(later['completion']['model_pairs'],9)

    def test_invalid_incomplete_aggregate_rebuilds_from_ledger_and_preserves_rejected_cache(self):
        from app.services.check_items_contract import digest
        self.content['skill_config']['packet_runtime']['narrative_preparation']['thinking']='disabled'
        self.create_version()
        self.set_rows(3)
        original = self.model
        refused = []
        def not_sent(messages, tools, **kwargs):
            if kwargs.get('source_context',{}).get('stage') == store.NARRATIVE_PROFILE and not refused:
                refused.append(1)
                raise ToolLoopBudgetExceeded('total_token_cap')
            return original(messages, tools, **kwargs)
        with patch.object(self, 'model', side_effect=not_sent):
            _, first, _ = self.exercise()
        key = first['preparation_ref']['preparation_key']
        with self.connection() as conn:
            row = conn.execute('SELECT * FROM record_narrative_preparations WHERE preparation_key=%s', (key,)).fetchone()
            saved = json.loads(row['result_json'])
            saved['submission']['output_object']['untrusted_probe'] = True
            self.assertFalse(saved['submission']['output_object']['complete'])
            with patch('app.services.knowledge_source_projection_service._receipt_seal_secret',return_value=b'expired-synthetic-seal'):
                saved = runtime.seal(saved['submission']['output_object'],run_id=saved['run_id'],version_id=saved['version_id'],
                    original_input=dict(preparation_key=key,plan_hash=json.loads(row['plan_json'])['plan_hash']))
            conn.execute('UPDATE record_narrative_preparations SET result_json=%s WHERE preparation_key=%s', (json.dumps(saved),key))
            before = store.narrative_items(conn,key)
        _, later, _ = self.exercise()
        self.assertEqual(later['completion']['model_pairs'], 9)
        self.assertEqual(later['preparation_ref']['preparation_key'], key)
        self.assertEqual(later['preparation_ref']['cache_recovery'], dict(code='invalid_incomplete_aggregate_rebuilt',previous_hash=digest(saved)))
        with self.connection() as conn:
            after = store.narrative_items(conn,key)
            replacement = json.loads(conn.execute('SELECT result_json FROM record_narrative_preparations WHERE preparation_key=%s',(key,)).fetchone()['result_json'])
        self.assertEqual(len(before),len(after))
        self.assertEqual(after[0]['attempt'],2)
        old_attempt = json.loads(before[0]['attempts_json'])[0]
        self.assertEqual({k:json.loads(after[0]['attempts_json'])[0][k] for k in old_attempt},old_attempt)
        recovered = replacement['submission']['output_object']['cache_recovery']
        self.assertEqual(recovered['previous_cache'],saved)
        self.assertNotIn('untrusted_probe',replacement['submission']['output_object'])

    def test_invalid_complete_aggregate_is_still_a_hard_identity_failure(self):
        self.set_rows(2)
        _, first, _ = self.exercise()
        calls = len(self.extract_calls)
        key = first['preparation_ref']['preparation_key']
        with self.connection() as conn:
            row = conn.execute('SELECT * FROM record_narrative_preparations WHERE preparation_key=%s',(key,)).fetchone()
            saved = json.loads(row['result_json'])
            saved['submission']['output_object']['untrusted_probe'] = True
            conn.execute('UPDATE record_narrative_preparations SET result_json=%s WHERE preparation_key=%s',(json.dumps(saved),key))
        preview = self.preview(self.version_id)
        with self.connection() as conn:
            parent = conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(preview.headers['X-Run-Id'],)).fetchone()
        self.assertEqual(parent['status'],'failed')
        self.assertEqual(parent['error_text'],'narrative_checkpoint_seal_invalid')
        self.assertEqual(len(self.extract_calls),calls)

    def test_invalid_incomplete_aggregate_cannot_resend_unknown_segment(self):
        import httpx
        self.set_rows(3)
        original = self.model
        sent = []
        def unknown(messages,tools,**kwargs):
            if kwargs.get('source_context',{}).get('stage') == store.NARRATIVE_PROFILE and not sent:
                sent.append(1)
                ACTIVE_TOOL_LOOP_BUDGET.get().input_sent(messages)
                raise httpx.ReadTimeout('synthetic sent timeout')
            return original(messages,tools,**kwargs)
        with patch.object(self,'model',side_effect=unknown):
            _, first, _ = self.exercise()
        key = first['preparation_ref']['preparation_key']
        calls = len(self.extract_calls)
        with self.connection() as conn:
            row = conn.execute('SELECT result_json FROM record_narrative_preparations WHERE preparation_key=%s',(key,)).fetchone()
            saved = json.loads(row['result_json'])
            saved['submission']['output_object']['untrusted_probe'] = True
            conn.execute('UPDATE record_narrative_preparations SET result_json=%s WHERE preparation_key=%s',(json.dumps(saved),key))
        _, later, _ = self.exercise()
        with self.connection() as conn:
            rows = store.narrative_items(conn,key)
        self.assertEqual(rows[0]['attempt'],1)
        self.assertEqual(rows[0]['error_code'],'narrative_attempt_outcome_unknown')
        self.assertEqual(len(self.extract_calls),calls)
        self.assertEqual(later['completion']['uncompleted_pairs'],3)

    def test_gate_replacement_admission_uses_fresh_contract_same_input_and_original_pool(self):
        from tests.unit.test_b2_gate_policy import gate
        from app.services.packet_v2_contract import ANSWER_SCOPE_POLICY
        self.set_rows(3)
        parent, original_report, ledger = self.exercise()
        calls = len(self.extract_calls)
        plan = dict(owner=self.owner, skill_id=parent['skill_id'], skill_versions={'enabled':self.version_id},root_budget_run_id=parent['run_id'])
        case = dict(run_id=parent['run_id'], extract_thinking='enabled',requires_replacement=True)
        new = gate.admit_replacement(self.connection,plan,case)
        self.assertNotEqual(new['run_id'],parent['run_id'])
        with self.connection() as conn:
            row = conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(new['run_id'],)).fetchone()
            self.assertEqual(row['parent_run_id'],parent['run_id'])
            self.assertEqual(json.loads(row['inputs_json']),json.loads(parent['inputs_json']))
            self.assertEqual(json.loads(row['options_json'])['_packet_execution']['answer_scope_policy'],ANSWER_SCOPE_POLICY)
            self.assertEqual(store.packet_items(conn,new['run_id']),[])
            self.assertEqual(store.packet_items(conn,parent['run_id']),ledger)
        self.assertEqual(len(self.extract_calls),calls)
        gate.start_clock(self.connection,new['run_id'])
        with patch.object(tasks,'_call_llm_with_tools',side_effect=self.model),patch.object(tasks._EXECUTOR,'submit',side_effect=lambda fn,*a:fn(*a)):
            with self.connection() as conn:packets.continue_parent(conn,new['run_id'],user_id=self.owner)
        with self.connection() as conn:
            row = conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(new['run_id'],)).fetchone()
            old = conn.execute('SELECT output_object_json FROM general_runs WHERE run_id=%s',(parent['run_id'],)).fetchone()
        self.assertEqual(row['status'],'success',row['error_text'])
        report = json.loads(row['output_object_json'])
        self.assertEqual(report['preparation_ref']['new_calls'],0)
        self.assertEqual(report['completion']['model_pairs'],9)
        self.assertEqual(json.loads(old['output_object_json']),original_report)

    def test_page_plan_atomic_commit_and_legacy_half_commit_recovery(self):
        from app.services import packet_v2_input as inputs
        self.set_rows(2)
        prepare=inputs.prepare;read=store.packet_items;insert=store.insert_table
        inserted=[];crashed=[]
        def with_gap(*args):
            prep=prepare(*args);s=args[2]
            prep['pair_input_gaps'].append(dict(object_id=s['object_ids'][0],check_id='c1',gaps=[dict(code='synthetic_gap')]))
            return prep
        def inserting(*args,**kwargs):
            value=insert(*args,**kwargs)
            if kwargs.get('profile')=='per_check_packet/v2':inserted.append(1)
            return value
        def after_commit(*args):
            rows=read(*args)
            if inserted and not crashed:
                crashed.append(1);raise RuntimeError('synthetic crash after page plan commit')
            return rows
        with patch.object(inputs,'prepare',side_effect=with_gap),patch.object(store,'insert_table',side_effect=inserting),\
                patch.object(store,'packet_items',side_effect=after_commit),patch.object(tasks,'_call_llm_with_tools',side_effect=self.model),\
                patch('app.services.record_per_object_fanout.finish_terminal_run'),patch.object(packets,'finish_terminal_run'):
            # Simulate process loss: no graceful failure/cancellation cleanup.
            preview=self.preview(self.version_id)
        rid=preview.headers['X-Run-Id']
        self.assertEqual(crashed,[1]);self.assertEqual(self.requests,[])
        with self.connection() as conn:
            parent=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
            options=json.loads(parent['options_json'])
            self.assertEqual(len(options.get('_packet_v2_blocked',[])),1)
            self.assertIn('_packet_v2_plan',options)
            # Historical crash left precisely these two fields absent.
            conn.execute("UPDATE general_runs SET options_json=(options_json::jsonb-'_packet_v2_blocked'-'_packet_v2_plan')::text WHERE run_id=%s",(rid,))
        with patch.object(tasks,'_call_llm_with_tools',side_effect=self.model),patch.object(tasks._EXECUTOR,'submit',side_effect=lambda fn,*a:fn(*a)):
            with self.connection() as conn:packets.continue_parent(conn,rid,user_id=self.owner)
        with self.connection() as conn:
            parent=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
            options=json.loads(parent['options_json']);report=json.loads(parent['output_object_json'] or '{}')
        self.assertEqual(parent['status'],'success',parent['error_text'])
        self.assertEqual(len(options['_packet_v2_blocked']),1)
        self.assertIn('_packet_v2_plan',options)
        c=report['completion']
        self.assertEqual((c['expected_pairs'],c['model_pairs'],c['host_pairs'],c['uncompleted_pairs']),(6,5,0,1),
            dict(completion=c,requests=self.requests,errors=[i.get('execution_reason') or i.get('reason') for i in report['items']]))
        validate_saved(report)

    def test_transport_fee_evidence_controls_cross_run_resume(self):
        from contextlib import contextmanager
        from dataclasses import replace
        from types import SimpleNamespace
        import httpx
        from tests.support.packet_v2 import ROUTE,CAPACITY
        from app.core.config import get_settings
        from app.services import packet_capacity
        self.content['skill_config']['material_plan']['fact_preparation']['columns'][0]['check_ids']=['c1','c2','c3']
        self.create_version()
        original=self.model
        for mode in ('budget','queue_cancel','rate_limit','rate_limit_cancel','gateway_429','sent_timeout','sent_5xx','processed_429'):
            with self.subTest(mode=mode):
                unknown=mode in ('sent_timeout','sent_5xx','processed_429')
                self.set_rows(3);self.extract_calls=[];self.requests=[]
                first=[];sends=[];audits=[]
                @contextmanager
                def queue_cancel(*args):
                    raise InterruptedError('cancelled')
                    yield
                def wire(messages,tools,**kwargs):
                    if kwargs.get('source_context',{}).get('stage')!=store.NARRATIVE_PROFILE:
                        return original(messages,tools,**kwargs)
                    fail=not first;first.append(1)
                    rid=kwargs['source_context']['general_run_id']
                    if fail and mode=='budget':
                        with self.connection() as conn:
                            options=json.loads(conn.execute('SELECT options_json FROM general_runs WHERE run_id=%s',(rid,)).fetchone()['options_json'])
                            options['_runtime_input_pool']['packet_limits']={k:1 for k in options['_runtime_input_pool']['packet_limits']}
                            conn.execute('UPDATE general_runs SET options_json=%s WHERE run_id=%s',(json.dumps(options),rid))
                    target=SimpleNamespace(model_name=ROUTE['model_name'],resolved=SimpleNamespace(**ROUTE,model_capacity=deepcopy(CAPACITY)),
                        api_key='',api_base='http://127.0.0.1:9',url='http://127.0.0.1:9/v1/chat/completions',source_context=dict(general_run_id=rid))
                    def post(*args,**kw):
                        sends.append(1)
                        if fail and mode=='sent_timeout':raise httpx.ReadTimeout('synthetic sent timeout')
                        if fail and mode in ('rate_limit','rate_limit_cancel','gateway_429','sent_5xx','processed_429'):
                            error=dict(error=dict(code='rate_limit_exceeded')) if mode!='gateway_429' else dict(error='Too Many Requests')
                            if mode=='processed_429':error['usage']=dict(prompt_tokens=3)
                            return httpx.Response(503 if mode=='sent_5xx' else 429,json=error,headers={'Retry-After':'0'},request=httpx.Request('POST',target.url))
                        body=json.loads(messages[1]['content'])
                        facts=[proposal(u['text'],ref=u['ref'],columns=u.get('column_ids',[c['id'] for c in body['columns']])) for u in body['materials']]
                        answer=dict(schema_version=narrative.SCHEMA,facts=facts)
                        if 'segment_id' in body:answer['segment_id']=body['segment_id']
                        content=json.dumps(answer,ensure_ascii=False)
                        return httpx.Response(200,json=dict(choices=[dict(message=dict(content=content),finish_reason='stop')],usage=dict(prompt_tokens=10,completion_tokens=10)),request=httpx.Request('POST',target.url))
                    with patch('app.services.packet_v2_contract.resolve_target',return_value=target),\
                            patch('app.core.database.get_conn',self.connection),\
                            patch.object(tasks,'get_settings',return_value=replace(get_settings(),llm_enabled=True,llm_mock_mode=False)),\
                            patch.object(tasks.httpx,'Client'),patch.object(tasks,'guarded_post',side_effect=post),\
                            patch('app.llm.registry_runtime.record_chat_completion_attempt',side_effect=lambda *a,**kw:audits.append(kw)):
                        if fail and mode=='queue_cancel':
                            with patch.object(packet_capacity,'transport_slot',side_effect=queue_cancel):
                                return tasks._call_packet_v2_json(messages,kwargs['packet_v2_snapshot'],source_context=kwargs['source_context'],
                                    deadline=None,should_stop=None,check=kwargs['packet_transport_check'])
                        return tasks._call_packet_v2_json(messages,kwargs['packet_v2_snapshot'],source_context=kwargs['source_context'],
                            deadline=None,should_stop=lambda:mode=='rate_limit_cancel' and fail and bool(sends),check=kwargs['packet_transport_check'])
                with patch.object(self,'model',side_effect=wire):
                    parent,report,_=self.exercise()
                    key=report['preparation_ref']['preparation_key']
                    with self.connection() as conn:
                        before=store.narrative_items(conn,key)
                        transport=json.loads(before[0]['attempts_json'])[-1]['narrative_transport']
                        pool=json.loads(conn.execute('SELECT options_json FROM general_runs WHERE run_id=%s',(parent['run_id'],)).fetchone()['options_json'])['_runtime_input_pool']
                    self.assertEqual(transport['state'],'sent_unknown' if unknown else 'not_sent')
                    if mode=='queue_cancel':self.assertEqual(transport['attempts'],[])
                    else:
                        attempt=transport['attempts'][0]
                        self.assertEqual(attempt['attempt_id'],attempt['logical_call_id']+':0')
                        if mode=='budget':self.assertNotIn(attempt['attempt_id'],pool['packet_attempts'])
                        elif unknown:
                            self.assertEqual(pool['packet_attempts'][attempt['attempt_id']]['state'],'unknown')
                            self.assertEqual(attempt['reservation']['attempt_id'],attempt['attempt_id'])
                        else:
                            self.assertEqual(len(transport['attempts']),4 if mode=='rate_limit' else 1)
                            for attempt in transport['attempts']:
                                self.assertTrue(attempt['sent'])  # Preserve the actual HTTP-send evidence.
                                self.assertEqual(attempt['settlement'],'rejected')
                                fee=pool['packet_attempts'][attempt['attempt_id']]
                                self.assertEqual((fee['state'],fee['actual']),('settled',0))
                            self.assertEqual(before[0]['error_code'],'narrative_not_sent')
                            self.assertIsNone(before[0]['result_json'])
                            self.assertEqual(report['completion']['model_pairs'],0)
                            self.assertEqual(report['completion']['uncompleted_pairs'],9)
                            self.assertEqual(self.requests,[])
                    _,later,_=self.exercise()
                with self.connection() as conn:after=store.narrative_items(conn,key)
                self.assertEqual(after[0]['attempt'],1 if unknown else 2)
                self.assertEqual(later['completion']['uncompleted_pairs'],9 if unknown else 0)
                if not unknown:
                    self.assertEqual(after[0]['status'],'success')
                    self.assertNotEqual(after[0]['parent_run_id'],before[0]['parent_run_id'])
                    self.assertEqual(later['completion']['model_pairs'],9)
                expected_sends=5 if mode=='rate_limit' else 2 if mode in ('gateway_429','rate_limit_cancel') else 1
                self.assertEqual(len(sends),expected_sends)
                self.assertEqual(len(audits),expected_sends)

    def test_half_commit_recovery_rejects_page_or_preparation_drift(self):
        from app.services.check_items_contract import digest
        for kind in ('request','preparation'):
            with self.subTest(kind=kind):
                self.set_rows(2);parent,report,rows=self.exercise();rid=parent['run_id']
                with self.connection() as conn:
                    conn.execute("UPDATE general_runs SET options_json=(options_json::jsonb-'_packet_v2_blocked'-'_packet_v2_plan')::text WHERE run_id=%s",(rid,))
                    resource=json.loads(rows[0]['frozen_input_json'])
                    if kind=='request':resource['request']['messages'][1]['content']+=' '
                    else:resource['preparation']['coverage']['gaps'].append(dict(code='synthetic_drift'))
                    resource['packet_hash']=digest({k:v for k,v in resource.items() if k!='packet_hash'})
                    conn.execute('UPDATE workflow_v2_iteration_items SET frozen_input_json=%s WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s',
                        (json.dumps(resource),rid,rows[0]['iteration_node_id'],rows[0]['item_index']))
                calls=len(self.requests)
                with patch.object(tasks,'_call_llm_with_tools',side_effect=self.model),patch.object(tasks._EXECUTOR,'submit',side_effect=lambda fn,*a:fn(*a)):
                    with self.connection() as conn:packets.continue_parent(conn,rid,user_id=self.owner)
                with self.connection() as conn:
                    live=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
                self.assertEqual(live['status'],'failed')
                self.assertIn('packet_v2_plan_',live['error_text'])
                self.assertNotIn('_packet_v2_blocked',json.loads(live['options_json']))
                self.assertEqual(len(self.requests),calls)

    def test_page_insert_failure_rolls_back_pages_and_plan_metadata(self):
        execute=packets.execute
        def before_metadata(conn,sql,*args):
            if "jsonb_build_object('_packet_v2_blocked'" in sql:raise RuntimeError('synthetic transaction interruption')
            return execute(conn,sql,*args)
        with patch.object(packets,'execute',side_effect=before_metadata),patch.object(tasks,'_call_llm_with_tools',side_effect=self.model):
            preview=self.preview(self.version_id)
        rid=preview.headers['X-Run-Id']
        with self.connection() as conn:
            rows=store.packet_items(conn,rid)
            parent=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
        self.assertEqual(rows,[]);self.assertEqual(self.requests,[])
        self.assertEqual(parent['status'],'failed')
        self.assertNotIn('_packet_v2_plan',json.loads(parent['options_json']))

    def test_failed_shared_column_blocks_only_its_checks_and_denominator_balances(self):
        self.extract_mode='first_failure'
        _,report,ledger=self.exercise()
        c=report['completion']
        self.assertEqual((c['expected_pairs'],c['model_pairs'],c['host_pairs'],c['uncompleted_pairs']),(15,10,0,5))
        self.assertEqual({i['check_id'] for i in report['items'] if i['execution_status']=='uncompleted'},{'c1'})
        self.assertTrue(all(c!='c1' for item in ledger for o,c in json.loads(item['frozen_input_json'])['target_pairs']))
        col=report['preparation_coverage']['columns'][0]
        self.assertIsNone(col['observation_state']);self.assertEqual(col['preparation_status'],'incomplete')
        self.assertEqual(c['expected_pairs'],c['model_pairs']+c['host_pairs']+c['uncompleted_pairs'])

    def test_all_shared_dependencies_failed_is_zero_judgment_not_unmentioned(self):
        self.content['skill_config']['material_plan']['fact_preparation']['columns'][0]['check_ids']=['c1','c2','c3']
        self.create_version();self.extract_mode='first_failure'
        _,report,ledger=self.exercise()
        self.assertEqual(self.requests,[]);self.assertEqual(ledger,[])
        self.assertEqual(report['completion']['uncompleted_pairs'],15)
        self.assertIsNone(report['preparation_coverage']['columns'][0]['observation_state'])

    def test_no_eligible_pairs_and_host_excluded_only_columns_skip_narrative(self):
        for mode in ('empty','all_excluded','column_excluded'):
            with self.subTest(mode=mode):
                self.set_rows(1)
                spec=self.content['skill_config']['material_plan']['fact_preparation']
                selection=self.content['output_schema']['result_contract']['source_rows']['selections'][0]
                selection.pop('exact_names',None)
                if mode=='empty':
                    selection['exact_names']=dict(deepcopy(spec['value_sets']['names']),values=['丙'],aliases={})
                spec['scope_annotation']['excluded_check_ids_by_shape']['verified_single_member']=(['c1','c2','c3'] if mode=='all_excluded' else ['c2','c3'])
                spec['columns'][0]['check_ids']=['c2'] if mode=='column_excluded' else ['c1']
                self.create_version();self.extract_calls=[];self.requests=[]
                _,report,_=self.exercise()
                self.assertEqual(self.extract_calls,[])
                self.assertEqual(report['preparation_coverage']['columns'],[])
                self.assertIsNone(report['preparation_ref'])
                c=report['completion']
                self.assertEqual(c['expected_pairs'],c['model_pairs']+c['host_pairs']+c['uncompleted_pairs'])
                self.assertEqual(c['model_pairs'],1 if mode=='column_excluded' else 0)

    def test_format_followup_uses_one_repair_and_saved_first_answer_survives_readback(self):
        self.judge_mode='format';self.set_rows(2)
        parent,report,ledger=self.exercise(resume=True)
        self.assertEqual(report['completion']['model_pairs'],6)
        repaired=[i for i in report['items'] if i.get('prior_answers')]
        self.assertEqual(len(repaired),1)
        self.assertEqual(repaired[0]['prior_answers'][0]['raw_answer']['scope_code'],'文字场景')
        self.assertEqual(len(self.requests),2)
        with self.connection() as conn:
            live=conn.execute('SELECT status,error_text FROM general_runs WHERE run_id=%s',(parent['run_id'],)).fetchone()
        self.assertEqual(live['status'],'success',live['error_text'])
        validate_saved(json.loads(json.dumps(report)))

    def test_simultaneous_evidence_error_has_no_format_followup(self):
        self.judge_mode='evidence';self.set_rows(2)
        _,report,_=self.exercise()
        self.assertEqual(len(self.requests),1)
        self.assertEqual(report['completion']['model_pairs'],5)
        self.assertEqual(report['completion']['uncompleted_pairs'],1)

    def test_cancel_preserves_completed_segments_and_never_replays_unknown(self):
        self.extract_mode='cancel'
        parent,report,_=self.exercise()
        self.assertEqual(parent['status'],'cancelled')
        self.assertEqual(len(self.extract_calls),2)
        key=report['preparation_ref']['preparation_key']
        with self.connection() as conn:before=store.narrative_items(conn,key)
        self.assertEqual(before[0]['status'],'success')
        self.extract_mode=None
        _,later,_=self.exercise()
        self.assertEqual(later['preparation_ref']['preparation_key'],key)
        with self.connection() as conn:after=store.narrative_items(conn,key)
        self.assertEqual(after[0],before[0])
        self.assertEqual(after[1]['attempt'],1)
        self.assertIn('unknown',after[1]['error_code'])
        self.assertLess(len(self.extract_calls),2+len(after))

    def test_competing_runs_prepare_each_segment_only_once(self):
        self.extract_mode='race'
        with patch.object(tasks,'_call_llm_with_tools',side_effect=self.model):
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures=[pool.submit(self.preview,self.version_id) for _ in range(2)]
                responses=[f.result(timeout=45) for f in futures]
        self.assertTrue(all(r.status_code==200 for r in responses))
        with self.connection() as conn:
            reports=[json.loads(conn.execute('SELECT output_object_json FROM general_runs WHERE run_id=%s',(r.headers['X-Run-Id'],)).fetchone()['output_object_json']) for r in responses]
            rows=store.narrative_items(conn,reports[0]['preparation_ref']['preparation_key'])
        self.assertEqual(reports[0]['preparation_ref']['preparation_key'],reports[1]['preparation_ref']['preparation_key'])
        self.assertEqual(len(self.extract_calls),len(rows))
        self.assertEqual(sorted(r['preparation_ref']['new_calls'] for r in reports),[0,len(rows)])

    def test_crash_after_response_checkpoint_recovers_without_resend(self):
        process=narrative.process;processed=[]
        def crash_once(*args):
            processed.append(1)
            if len(processed)==2:raise RuntimeError('synthetic processing crash after durable raw response')
            return process(*args)
        with patch.object(tasks,'_call_llm_with_tools',side_effect=self.model),patch.object(narrative,'process',side_effect=crash_once):
            preview=self.preview(self.version_id)
        self.assertEqual(preview.status_code,200)
        rid=preview.headers['X-Run-Id']
        with self.connection() as conn:
            failed=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
            self.assertEqual(failed['status'],'failed')
            prep=conn.execute('SELECT * FROM record_narrative_preparations WHERE owner_run_id=%s',(rid,)).fetchone()
            before=store.narrative_items(conn,prep['preparation_key'])
        self.assertEqual(before[0]['status'],'success');self.assertIsNone(before[1]['result_json'])
        self.assertIn('narrative_response',json.loads(before[1]['attempts_json'])[-1])
        with patch.object(tasks,'_call_llm_with_tools',side_effect=self.model),patch.object(tasks._EXECUTOR,'submit',side_effect=lambda fn,*a:fn(*a)):
            with self.connection() as conn:packets.continue_parent(conn,rid,user_id=self.owner)
        with self.connection() as conn:
            live=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
            after=store.narrative_items(conn,prep['preparation_key'])
        self.assertEqual(live['status'],'success',live['error_text'])
        self.assertEqual(len(self.extract_calls),len(after));self.assertEqual(after[0],before[0])
        self.assertEqual(after[1]['attempt'],1)
        validate_saved(json.loads(live['output_object_json']))

    def test_crash_before_response_commit_never_reissues_that_segment(self):
        save=store.save_narrative_response;seen=[]
        def crash_once(*args):
            seen.append(1)
            if len(seen)==2:raise RuntimeError('synthetic crash before raw response persistence')
            return save(*args)
        with patch.object(store,'save_narrative_response',side_effect=crash_once):
            _,report,_=self.exercise()
        key=report['preparation_ref']['preparation_key'];calls=len(self.extract_calls)
        _,later,_=self.exercise()
        self.assertEqual(len(self.extract_calls),calls)
        with self.connection() as conn:rows=store.narrative_items(conn,key)
        self.assertEqual(rows[1]['error_code'],'narrative_attempt_outcome_unknown')
        self.assertEqual(later['completion']['uncompleted_pairs'],5)

    def test_fatal_extraction_stops_all_new_dispatch_and_preserves_denominator(self):
        self.extract_mode='fatal'
        _,report,_=self.exercise()
        self.assertEqual(len(self.extract_calls),1);self.assertEqual(self.requests,[])
        self.assertEqual(report['completion']['stop_reason'],'packet_auth_rejected')
        self.assertEqual(report['completion']['uncompleted_pairs'],15)

    def test_cancel_with_all_shared_checks_blocked_still_marks_parent_cancelled(self):
        self.content['skill_config']['material_plan']['fact_preparation']['columns'][0]['check_ids']=['c1','c2','c3']
        self.create_version();self.extract_mode='cancel'
        parent,report,_=self.exercise()
        self.assertEqual(parent['status'],'cancelled');self.assertEqual(self.requests,[])
        self.assertEqual(report['completion']['stop_reason'],'cancelled')
