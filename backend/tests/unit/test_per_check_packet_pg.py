"""Real isolated PG owners and transports carrying only synthetic originals."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import hashlib
import json
import threading
import time
import unittest
from unittest.mock import patch
from app.services import per_check_packet_service as packets, general_task_service as tasks, deep_agent_tool_runtime_service as runtime
from app.services import workflow_v2_iteration_store as store
from app.services.check_items_contract import COLUMNS, digest
from app.services.common_result_exit_service import verify_submission
from app.services.tool_runtime.registry import ToolDispatchResult
from tests.unit import test_record_per_object_fanout as fixtures


class PacketPG(unittest.TestCase):
    setUpClass=classmethod(fixtures.FanoutEntriesPG.setUpClass.__func__)
    tearDownClass=classmethod(fixtures.FanoutEntriesPG.tearDownClass.__func__)
    connection=fixtures.FanoutEntriesPG.connection
    client=fixtures.FanoutEntriesPG.client
    upload=fixtures.FanoutEntriesPG.upload
    encounter=fixtures.FanoutEntriesPG.encounter
    readable=fixtures.FanoutEntriesPG.readable
    install_original=fixtures.FanoutEntriesPG.install_original
    preview=fixtures.FanoutEntriesPG.preview

    def setUp(self):
        fixtures.FanoutEntriesPG.setUp(self)
        self.content['skill_config'].update(packet_execution=dict(mode=packets.PROFILE,packet_spec_version=1),shared_instructions='合成共用口径')
        for c in self.content['output_schema']['result_contract']['checks']:
            c.update(source_quote='合成检查原文',input_scope=dict(complete_object=True),references=[])
        self.calls={};self.scope_calls=[];self.failure=None;self.scope_ids=None;self.raw=None
        self.create_version()

    def create_version(self):
        response=self.http.post(f'/api/v1/skills/{self.sid}/versions',json={**self.content,'version_label':'synthetic-packets','logic_notes':self.content.get('logic_notes','合成检查原文')})
        self.assertEqual(response.status_code,200,response.text)
        self.version_id=response.json()['data']['version_id']
        with self.connection() as conn:
            conn.execute("UPDATE skill_versions SET runtime_status='ready' WHERE skill_version_id=%s",(self.version_id,))
            self.version=conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(self.version_id,)).fetchone()
        self.enterContext(patch.object(packets,'get_conn',self.connection))

    def model(self,messages,tools,**kwargs):
        from app.services.tool_loop_budget import ACTIVE_TOOL_LOOP_BUDGET
        budget=ACTIVE_TOOL_LOOP_BUDGET.get()
        budget.reserve_attempt(budget.payload(messages,tools,kwargs));budget.input_sent(messages)
        body=json.loads(messages[1]['content'])
        self.assertEqual(len(tools),1)
        if tools[0]['function']['name']=='submit_object_scope':
            self.scope_calls.append(deepcopy(messages))
            rows=[dict(object_id=o['object_id'],decision='uncertain' if o['object_id'] in self.scope_ids else 'out_of_scope',
                scope_quote='排除范围外对象',reason='合成对象在范围外',basis=[dict(source_ref=r['source']['source_ref'],quote=r['text']) for r in o['rows'] if not r.get('header')]) for o in body['objects']]
            return dict(tool_calls=[dict(id='scope',function=dict(name='submit_object_scope',arguments=json.dumps(dict(decisions=rows),ensure_ascii=False)))])
        self.assertEqual(tools[0]['function']['name'],'append_table_rows')
        key=(body['object_id'],body['check']['check_id'])
        self.calls.setdefault(key,[]).append(deepcopy(messages))
        self.assertNotIn('coverage_snapshot',json.dumps(messages));self.assertNotIn('other-check',json.dumps(messages))
        if self.failure in ('cancel','cancel_retry'):
            with self.connection() as conn:
                conn.execute('UPDATE general_runs SET cancel_requested_at=now() WHERE run_id=%s',(kwargs['source_context']['general_run_id'],));conn.commit()
            if self.failure=='cancel_retry':
                # Same admission point used before each legacy HTTP retry.
                with self.assertRaises(InterruptedError):
                    budget.reserve_attempt(budget.payload(messages,tools,kwargs))
            return dict(tool_calls=[])
        if self.failure in ('shape_once','shape_twice') and (len(self.calls[key])==1 or self.failure=='shape_twice'):
            return dict(tool_calls=[])
        if self.failure=='transport':raise RuntimeError('synthetic_transport_failure')
        originals=[r for r in body['originals'] if not r.get('header')]
        self.assertTrue(originals)
        code='no_concern' if self.failure=='missing_reference' else 'not_applicable'
        cells=dict(object_id=key[0],check_id=key[1],conclusion_code=code,conclusion='未见可疑' if code=='no_concern' else '不适用',
            reason='【未见可疑】材料不足' if code=='no_concern' else '【不适用】合成对象在范围外',recommendation='请人工核对')
        basis=[dict(source_ref=originals[0]['source']['source_ref'],quote=originals[0]['text'])]
        if self.failure in ('basis_once','basis_then_miswrapped') and len(self.calls[key])==1:basis=[]
        args=dict(columns=COLUMNS,start_row=0,rows=[dict(cells=cells,basis=basis)])
        if self.failure=='basis_then_miswrapped' and len(self.calls[key])==2:
            args['rows']='[{"cells":'+json.dumps(cells)+', '+json.dumps(dict(basis=basis))+']'
        return dict(tool_calls=[dict(id='packet',type='function',function=dict(name='append_table_rows',arguments=json.dumps(args,ensure_ascii=False)))])

    def exercise(self,entry='stream',resume=False):
        real_build=runtime._build_tool_runtime_tool_set
        def build(**kwargs):
            tools=real_build(**kwargs);c=kwargs['run_ctx'].encounter_context
            tools.executors['patient_record_medication_list']=lambda args:ToolDispatchResult(dict(ok=True,
                **{k:c[k] for k in ('general_run_id','encounter_id','version_id','parse_run_id')},
                items=[dict(entry_id=f'o{i}',name='合成病历',source_role='order',
                    sources=[dict(page_no=1,unit_id='1:blocks:0',char_start=0,char_end=len('合成病历原文：用药信息待核对。'))]) for i in range(3)],
                next_cursor=None,status='complete'))
            return tools
        with patch.object(runtime,'_build_tool_runtime_tool_set',side_effect=build),patch.object(tasks,'_call_llm_with_tools',side_effect=self.model):
            if entry=='stream':
                response=self.preview(self.version_id)
                self.assertEqual(response.status_code,200,response.text)
                run_id=response.headers['X-Run-Id']
            else:
                with self.connection() as conn,patch.object(tasks,'resolve_runtime_policy',return_value=dict(can_run=True,skill=self.skill,version=self.version)):
                    row=tasks._create_general_task_internal(conn,dict(skill_id=self.sid,general_input=dict(encounter=dict(encounter_id=self.eid,version_id=self.vid))),
                        user_id=self.owner,is_admin=True,skill_version_id=self.version_id,defer_execution=True)
                    run_id=row['run_id'];conn.execute("UPDATE general_runs SET run_purpose='studio_eval' WHERE run_id=%s",(run_id,));conn.commit()
                    data=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(run_id,)).fetchone()
                payload=dict(skill_id=self.sid,input_text=data['input_text'],options=json.loads(data['options_json']))
                if entry=='worker':tasks._run_task(run_id,payload,self.version)
                else:
                    with self.connection() as conn:tasks.run_skill_sync(conn,skill_id=self.sid,version=self.version,input_text=data['input_text'],
                        lifecycle_enforcement='allow_non_active',run_purpose='studio_eval',user_id=self.owner,is_admin=True,run_id_override=run_id,options_override=payload['options'])
            if resume:
                counts={k:len(v) for k,v in self.calls.items()}
                scope_count=len(self.scope_calls)
                with self.connection() as conn:
                    if resume=='expired':
                        conn.execute("UPDATE general_runs SET options_json=(options_json::jsonb || jsonb_build_object('_packet_parent_started_at','2000-01-01T00:00:00+00:00'))::text WHERE run_id=%s",(run_id,));conn.commit()
                    if resume=='unknown':
                        row=store.packet_items(conn,run_id)[0]
                        conn.execute("UPDATE workflow_v2_iteration_items SET status='running',result_json=NULL WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s",(run_id,packets.NODE,row['item_index']));conn.commit()
                    with patch.object(tasks._EXECUTOR,'submit',side_effect=lambda fn,*args:fn(*args)):
                        response=packets.continue_parent(conn,run_id,user_id=self.owner)
                    self.assertEqual(response['status'],'queued')
                self.assertEqual({k:len(v) for k,v in self.calls.items()},counts)
                self.assertEqual(len(self.scope_calls),scope_count)
        with self.connection() as conn:
            parent=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(run_id,)).fetchone()
            self.assertIsNotNone(parent['output_object_json'],parent['error_text'])
            report=json.loads(parent['output_object_json']);trace=json.loads(parent['agent_trace_json'])
            self.assertTrue(verify_submission(dict(output=parent['output'],output_object=report,trace=trace),run_id=run_id,version_id=self.version_id,original_input=json.loads(parent['inputs_json']),check_input=True))
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs WHERE parent_run_id=%s',(run_id,)).fetchone()['n'],0)
        return run_id,report,parent

    def test_real_stream_saves_each_pair_artifact_and_common_seal(self):
        rid,report,parent=self.exercise()
        self.assertEqual(len(self.calls),12)
        self.assertTrue(all(len(c)==1 for c in self.calls.values()))
        self.assertEqual(report['completion']['resolved_pairs'],12)
        self.assertEqual(report['packet_execution']['sealed_packets'],12)
        self.assertTrue(json.loads(parent['output_artifacts_json']))

    def test_sync_and_worker_have_same_frozen_dispatch(self):
        for entry in ('sync','worker'):
            self.calls={};rid,report,parent=self.exercise(entry)
            self.assertEqual(len(self.calls),12)
            self.assertEqual(parent['status'],'success')
            self.assertEqual(report['packet_execution']['sealed_packets'],12)

    def test_single_shape_correction_no_ack_or_history(self):
        self.failure='shape_once';rid,report,_=self.exercise()
        self.assertTrue(all(len(v)==2 for v in self.calls.values()))
        self.assertEqual(report['completion']['resolved_pairs'],12)
        with self.connection() as conn:
            for item in store.packet_items(conn,rid):self.assertEqual(json.loads(item['attempts_json'])[-1]['logical_calls'],2)

    def test_one_basis_correction_reuses_v1_qualification(self):
        self.failure='basis_once';rid,report,_=self.exercise()
        self.assertTrue(all(len(v)==2 for v in self.calls.values()))
        self.assertTrue(all(i['submission_correction']['attempts']==1 for i in report['items']))
        self.assertEqual(report['completion']['resolved_pairs'],12)

    def test_last_round_real_wrapper_keeps_qualified_pair_and_common_seal(self):
        self.failure='basis_then_miswrapped';rid,report,_=self.exercise()
        self.assertTrue(all(len(v)==2 for v in self.calls.values()))
        self.assertEqual(report['completion']['resolved_pairs'],12)
        self.assertEqual(report['completion']['host_missing_pairs'],0)
        with self.connection() as conn:
            rows=store.packet_items(conn,rid)
            self.assertTrue(all(r['status']=='success' and not r['error_code'] for r in rows))

    def test_missing_reference_preserves_proposed_decision_and_manual(self):
        self.failure='missing_reference';rid,report,_=self.exercise()
        self.assertEqual(report['completion']['resolved_pairs'],0)
        self.assertTrue(all(i['conclusion_code']=='manual_required' and i['proposed_conclusion_code']=='no_concern' for i in report['items']))
        self.assertTrue(all(len(v)==2 for v in self.calls.values()))

    def test_second_shape_failure_is_technical_incomplete(self):
        self.failure='shape_twice';rid,report,_=self.exercise()
        self.assertEqual(report['completion']['model_submitted_pairs'],0)
        self.assertEqual(report['completion']['host_missing_pairs'],12)
        self.assertTrue(all(len(v)==2 for v in self.calls.values()))

    def test_transport_failure_isolated_without_replay(self):
        self.failure='transport';rid,report,_=self.exercise()
        self.assertEqual(report['completion']['host_missing_pairs'],12)
        with self.connection() as conn:
            rows=store.packet_items(conn,rid)
            self.assertTrue(all(r['status']=='failed' for r in rows))
            self.assertTrue(all(json.loads(r['attempts_json'])[-1]['logical_calls']==1 for r in rows))

    def test_scope_exclusion_only_dispatches_uncertain(self):
        text='排除范围外对象；无法判清时继续检查。'
        self.content['logic_notes']=text
        self.content['skill_config']['object_scope']=dict(mode='scope_first/v1',text=text,
            source_locator=dict(path='logic_notes',start=0,end=len(text),text_hash=hashlib.sha256(text.encode()).hexdigest()),
            check_ids=['c0','c1','c2','c3'],input_scope='object_original_rows')
        self.create_version();self.scope_ids={'o1'}
        rid,report,_=self.exercise()
        self.assertEqual(len(self.scope_calls),1)
        self.assertEqual(set(o for o,c in self.calls),{'o1'})
        self.assertEqual(report['completion']['host_scope_pairs'],8)
        self.assertEqual(report['completion']['model_submitted_pairs'],4)
        self.assertEqual(report['completion']['expected_pairs'],12)

    def test_cancel_late_response_does_not_replace_cancelled_ledger(self):
        for failure in ('cancel','cancel_retry'):
            with self.subTest(failure=failure):
                self.failure=failure;self.calls={}
                cancelled=threading.Event()
                real_model=self.model
                real_cancel=store.cancel_packets
                def cancel(conn,run_id,**kwargs):
                    real_cancel(conn,run_id,**kwargs)
                    if kwargs.get('reason')=='cancelled' and not cancelled.is_set():
                        conn.commit()
                        cancelled.set()
                def late_response(*args,**kwargs):
                    response=real_model(*args,**kwargs)
                    # A slow transport can return only after the host has durably
                    # cancelled its attempt. Force that ordering without sleeps.
                    self.assertTrue(cancelled.wait(10),'host did not cancel the ledger')
                    return response
                with patch.object(store,'cancel_packets',side_effect=cancel),patch.object(self,'model',side_effect=late_response):
                    rid,report,parent=self.exercise()
                self.assertEqual(parent['status'],'cancelled')
                with self.connection() as conn:
                    rows=store.packet_items(conn,rid)
                    self.assertEqual(len(rows),12)
                    self.assertTrue(all(r['status']=='failed' and json.loads(r['result_json'])['execution_state']=='cancelled' for r in rows))
                    self.assertTrue(all(not any(a.get('packet_responses') for a in json.loads(r['attempts_json'])) for r in rows))
                self.assertEqual(report['completion']['model_submitted_pairs'],0)
                self.assertEqual(report['completion']['host_missing_pairs'],12)

    def test_cancel_late_response_retains_completed_packet_in_all_entries(self):
        for entry in ('stream','sync','worker'):
            with self.subTest(entry=entry):
                self.calls={};self.failure=None
                cancelled=threading.Event();completed=[]
                real_model=self.model;real_cancel=store.cancel_packets
                def cancel(conn,run_id,**kwargs):
                    real_cancel(conn,run_id,**kwargs)
                    if kwargs.get('reason')=='cancelled' and not cancelled.is_set():
                        conn.commit();cancelled.set()
                def late_response(*args,**kwargs):
                    if self.calls:
                        with self.connection() as conn:
                            rows=store.packet_items(conn,kwargs['source_context']['general_run_id'])
                            completed[:]=[r for r in rows if r['status']=='success']
                        self.assertEqual(len(completed),1)
                        self.failure='cancel'
                    response=real_model(*args,**kwargs)
                    if self.failure=='cancel':
                        self.assertTrue(cancelled.wait(10),'host did not cancel the ledger')
                    return response
                # One slot ensures the first packet is completed and consumed
                # before the next transport asks to stop the parent.
                with patch.object(packets,'CONCURRENCY',1),patch.object(store,'cancel_packets',side_effect=cancel),patch.object(self,'model',side_effect=late_response):
                    rid,report,parent=self.exercise(entry)
                self.assertEqual(parent['status'],'cancelled')
                self.assertEqual(report['completion']['model_submitted_pairs'],1)
                self.assertEqual(report['completion']['resolved_pairs'],1)
                self.assertEqual(report['completion']['host_missing_pairs'],11)
                self.assertEqual(report['packet_execution']['sealed_packets'],1)
                with self.connection() as conn:
                    rows=store.packet_items(conn,rid)
                self.assertEqual(len(rows),12)
                self.assertEqual(rows[0]['result_json'],completed[0]['result_json'])
                self.assertTrue(all(r['status']=='failed' and json.loads(r['result_json'])['execution_state']=='cancelled' for r in rows[1:]))

    def test_cancel_during_input_freeze_has_full_sealed_denominator_without_calls(self):
        with patch.object(packets.PacketInput,'read',side_effect=InterruptedError('cancelled')):
            rid,report,parent=self.exercise()
        self.assertEqual(parent['status'],'cancelled')
        self.assertEqual(report['completion']['expected_pairs'],12)
        self.assertEqual(report['completion']['host_missing_pairs'],12)
        self.assertEqual(self.calls,{})
        with self.connection() as conn:self.assertEqual(store.packet_items(conn,rid),[])

    def test_restore_successes_no_model_reissue(self):
        for resume in (True,'expired'):
            with self.subTest(resume=resume):
                self.calls={};rid,report,parent=self.exercise(resume=resume)
                self.assertEqual(report['completion']['resolved_pairs'],12)

    def test_restore_unknown_call_closes_without_reissue(self):
        rid,report,parent=self.exercise(resume='unknown')
        self.assertEqual(report['completion']['resolved_pairs'],11)
        self.assertEqual(report['completion']['host_missing_pairs'],1)
        with self.connection() as conn:
            self.assertEqual(store.packet_items(conn,rid)[0]['error_code'],'packet_attempt_outcome_unknown')

    def test_packet_attempt_status_and_profile_cas_across_connections(self):
        rid,report,parent=self.exercise()
        with self.connection() as conn:
            row=store.packet_items(conn,rid)[0]
            conn.execute("UPDATE workflow_v2_iteration_items SET status='pending',attempt=0,attempts_json='[]',result_json=NULL WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s",(rid,packets.NODE,row['item_index']));conn.commit()
            pending=store.packet_items(conn,rid)[0]
        with self.connection() as first:
            running=store.claim_packet(first,pending)
            self.assertEqual(store.begin_packet_call(first,running),0)
            store.save_packet_attempt(first,running,dict(content='合成响应'),round_index=0)
            self.assertEqual(store.begin_packet_call(first,running),1)
            with self.assertRaisesRegex(RuntimeError,'correction_exhausted'):store.begin_packet_call(first,running)
            first.rollback()
        with self.connection() as second:
            with self.assertRaises(RuntimeError):store.claim_packet(second,pending)
            second.rollback()
            store.cancel_packets(second,rid);second.commit()
        with self.connection() as first:
            with self.assertRaisesRegex(RuntimeError,'attempt_conflict'):store.save_packet_attempt(first,running,{},round_index=1)
            first.rollback()
            row=store.packet_items(first,rid)[0]
            self.assertEqual(row['status'],'failed');self.assertEqual(json.loads(row['result_json'])['execution_state'],'cancelled')
            self.assertEqual(json.loads(row['attempts_json'])[-1]['logical_calls'],2)

    def test_four_transport_slots_shared_by_scope_and_packets_across_connections(self):
        from app.services.packet_capacity import transport_slot, CONCURRENCY
        from concurrent.futures import ThreadPoolExecutor
        release=threading.Event();ready=threading.Event();lock=threading.Lock()
        active=0;peak=0;entered=0
        def transport(stage):
            nonlocal active,peak,entered
            with self.connection() as conn,transport_slot(conn,lambda:conn.execute('SELECT 1')):
                from psycopg.pq import TransactionStatus
                self.assertEqual(conn.info.transaction_status,TransactionStatus.IDLE)
                with lock:
                    active+=1;entered+=1;peak=max(peak,active)
                    if active==4:ready.set()
                release.wait(5)
                with lock:active-=1
        with ThreadPoolExecutor(max_workers=7) as pool:
            jobs=[pool.submit(transport,'scope' if n<3 else 'packet') for n in range(7)]
            self.assertTrue(ready.wait(5))
            time.sleep(.1)
            with lock:self.assertEqual(entered,4)
            release.set()
            for job in jobs:job.result(timeout=5)
        self.assertEqual(peak,CONCURRENCY)

    def test_parent_cancel_latch_rejects_terminal_result_before_ledger_cascade(self):
        rid,report,parent=self.exercise()
        with self.connection() as conn:
            item=store.packet_items(conn,rid)[0]
            conn.execute("UPDATE general_runs SET status='running' WHERE run_id=%s",(rid,))
            conn.execute("UPDATE workflow_v2_iteration_items SET status='running' WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s",(rid,packets.NODE,item['item_index']));conn.commit()
            running=store.packet_items(conn,rid)[0]
        with self.connection() as second:
            second.execute('UPDATE general_runs SET cancel_requested_at=now() WHERE run_id=%s',(rid,));second.commit()
        with self.connection() as conn:
            with self.assertRaises(InterruptedError):store.finish_packet(conn,running,result=dict(execution_state='technical_complete'))
            conn.rollback()
            self.assertEqual(store.packet_items(conn,rid)[0]['result_json'],item['result_json'])

    def test_scope_all_excluded_no_packets_and_full_sealed_matrix(self):
        text='排除范围外对象；无法判清时继续检查。'
        self.content['logic_notes']=text
        self.content['skill_config']['object_scope']=dict(mode='scope_first/v1',text=text,
            source_locator=dict(path='logic_notes',start=0,end=len(text),text_hash=hashlib.sha256(text.encode()).hexdigest()),
            check_ids=['c0','c1','c2','c3'],input_scope='object_original_rows')
        self.create_version();self.scope_ids=set()
        rid,report,parent=self.exercise()
        self.assertEqual(self.calls,{})
        self.assertEqual(report['completion']['host_scope_pairs'],12)
        self.assertEqual(report['completion']['model_submitted_pairs'],0)
        self.assertEqual(report['overall_verdict'],'本技能无范围内对象')
        with self.connection() as conn:self.assertEqual(store.packet_items(conn,rid),[])

    def test_scope_partial_cancel_retains_already_sealed_exclusions(self):
        text='排除范围外对象；无法判清时继续检查。'
        self.content['logic_notes']=text
        self.content['skill_config']['object_scope']=dict(mode='scope_first/v1',text=text,
            source_locator=dict(path='logic_notes',start=0,end=len(text),text_hash=hashlib.sha256(text.encode()).hexdigest()),
            check_ids=['c0','c1','c2','c3'],input_scope='object_original_rows')
        self.create_version();self.scope_ids=set()
        original=self.model
        def late_cancel(messages,tools,**kwargs):
            result=original(messages,tools,**kwargs)
            if tools[0]['function']['name']=='submit_object_scope' and len(self.scope_calls)==2:
                with self.connection() as conn:
                    conn.execute('UPDATE general_runs SET cancel_requested_at=now() WHERE run_id=%s',(kwargs['source_context']['general_run_id'],));conn.commit()
            return result
        self.model=late_cancel
        with patch('app.services.per_object_scope_service.batches',side_effect=lambda scope,rows,**kwargs:([rows[:1],rows[1:]],{})):
            rid,report,parent=self.exercise()
        self.assertEqual(parent['status'],'cancelled')
        self.assertEqual(report['completion']['expected_pairs'],12)
        self.assertEqual(report['completion']['host_scope_pairs'],4)
        self.assertEqual(report['completion']['host_missing_pairs'],8)
        self.assertEqual(self.calls,{})
        self.assertEqual(report['completion']['model_submitted_pairs'],0)
        with self.connection() as conn:self.assertEqual(store.packet_items(conn,rid),[])

    def test_scope_cancel_still_seals_full_denominator_without_packets(self):
        text='排除范围外对象；无法判清时继续检查。'
        self.content['logic_notes']=text
        self.content['skill_config']['object_scope']=dict(mode='scope_first/v1',text=text,
            source_locator=dict(path='logic_notes',start=0,end=len(text),text_hash=hashlib.sha256(text.encode()).hexdigest()),
            check_ids=['c0','c1','c2','c3'],input_scope='object_original_rows')
        self.create_version();self.scope_ids=set()
        original=self.model
        def cancel(messages,tools,**kwargs):
            if tools[0]['function']['name']=='submit_object_scope':
                with self.connection() as conn:
                    conn.execute('UPDATE general_runs SET cancel_requested_at=now() WHERE run_id=%s',(kwargs['source_context']['general_run_id'],));conn.commit()
            return original(messages,tools,**kwargs)
        self.model=cancel
        rid,report,parent=self.exercise()
        self.assertEqual(parent['status'],'cancelled')
        self.assertEqual(report['completion']['expected_pairs'],12)
        self.assertEqual(report['completion']['host_missing_pairs'],12)
        self.assertEqual(self.calls,{})
