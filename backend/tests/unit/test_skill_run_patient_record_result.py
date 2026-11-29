"""S3 real test-PG persistence/reopen and replayed deep-agent finalization."""
from tests.support import test_env  # noqa: F401
import asyncio
import copy
import json
import unittest
import threading
from unittest.mock import patch
from app.services import patient_record_result_contract as gate, patient_record_run_context as contexts
from app.services import patient_record_qa_evidence as evidence, general_task_service as tasks, skill_run_service as streams
from tests.unit import test_skill_run_encounter_contract as s2
from tests.unit import test_patient_record_result_contract as contract


class PatientReportSavingPG(unittest.TestCase):
    setUpClass = classmethod(s2.EncounterInputPGContracts.setUpClass.__func__)
    tearDownClass = classmethod(s2.EncounterInputPGContracts.tearDownClass.__func__)
    connection = s2.EncounterInputPGContracts.connection
    client = s2.EncounterInputPGContracts.client
    upload = s2.EncounterInputPGContracts.upload
    encounter = s2.EncounterInputPGContracts.encounter
    readable = s2.EncounterInputPGContracts.readable
    setUp = s2.EncounterInputPGContracts.setUp
    raw = s2.EncounterInputPGContracts.raw
    launch = s2.EncounterInputPGContracts.launch

    def test_disconnected_preview_finalizes_after_current_step(self):
        started, release, finished = threading.Event(), threading.Event(), threading.Event()
        result = {'status': 'cancelled', 'output': '', 'artifacts': [],
                  'warnings': ['tool_runtime_cancelled'],
                  'trace': {'steps': [{'tool': 'cancel_check'}], 'cancelled': True}}
        def execute(*args, **kwargs):
            started.set()
            if not release.wait(5):
                raise AssertionError('test did not release current step')
            return result
        real_finish = streams._update_run_success
        def finish(*args, **kwargs):
            try:
                real_finish(*args, **kwargs)
            finally:
                finished.set()
        async def scenario(conn):
            run_id, stream = await streams.stream_skill_run(conn, self.skill, self.version,
                user_id=self.owner, is_admin=False, inputs=self.raw(), run_purpose='studio_eval')
            async def next_report_packet():
                async for packet in stream:
                    if 'keepalive' not in packet:
                        return packet
            consumer = asyncio.create_task(next_report_packet())
            self.assertTrue(await asyncio.to_thread(started.wait, 5))
            with self.connection() as cancel_conn:
                from app.api.v1.skill_test import _cancel_saved_version_preview_run
                _cancel_saved_version_preview_run(cancel_conn, run_id, user_id=self.owner, is_admin=False)
            consumer.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await consumer
            with self.connection() as check:
                self.assertEqual(check.execute('SELECT status FROM general_runs WHERE run_id=%s',
                    (run_id,)).fetchone()['status'], 'running')
            release.set()
            self.assertTrue(await asyncio.to_thread(finished.wait, 5), 'thread must own terminal persistence')
            return run_id
        with self.connection() as conn, patch.object(streams, 'get_conn', self.connection), \
             patch.object(streams, '_update_run_success', side_effect=finish), \
             patch.object(tasks, '_execute_deep_agent', side_effect=execute):
            try:
                run_id = asyncio.run(scenario(conn))
            finally:
                release.set()
        with self.connection() as conn:
            row = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            self.assertEqual(row['status'], 'cancelled')
            self.assertIsNotNone(row['ended_at'])
            self.assertIsNotNone(row['duration_ms'])
            self.assertTrue(json.loads(row['agent_trace_json'])['cancelled'])
            events = conn.execute("SELECT * FROM general_run_events WHERE run_id=%s AND status='cancelled'",
                                  (run_id,)).fetchall()
            self.assertEqual(len(events), 1)
            with patch.object(streams, 'get_conn', self.connection):
                real_finish(run_id, result, runtime_mode='deep_agent')
            self.assertEqual(conn.execute("SELECT count(*) AS n FROM general_run_events WHERE run_id=%s AND status='cancelled'",
                (run_id,)).fetchone()['n'], 1)

    def test_preview_cancel_request_wins_success_and_step_error(self):
        for runtime_status in ('success', 'failed', 'cancelled'):
            with self.subTest(runtime_status=runtime_status), self.connection() as conn:
                run_id = self.launch(conn, True)
                conn.execute('UPDATE general_runs SET cancel_requested_at=NOW() WHERE run_id=%s', (run_id,))
                conn.commit()
                with patch.object(streams, 'get_conn', self.connection):
                    streams._update_run_success(run_id, {'status': runtime_status, 'trace': {'steps': []}},
                                                runtime_mode='deep_agent')
                row = conn.execute('SELECT status,ended_at,duration_ms,error_text FROM general_runs WHERE run_id=%s',
                                   (run_id,)).fetchone()
                self.assertEqual(row['status'], 'cancelled')
                self.assertEqual(row['error_text'], 'user_stop')
                self.assertIsNotNone(row['ended_at'])
                self.assertIsNotNone(row['duration_ms'])

    def test_host_report_without_success_receipt_is_not_saved_as_success(self):
        with self.connection() as conn:
            run_id = self.launch(conn, True)
            conn.commit()
            with patch.object(streams, 'get_conn', self.connection):
                streams._update_run_success(run_id, {'patient_record_report_active': True}, runtime_mode='deep_agent')
            self.assertEqual(conn.execute('SELECT status FROM general_runs WHERE run_id=%s',
                (run_id,)).fetchone()['status'], 'failed')

    def draft(self, conn, run_id, *, delivered=True, eligible=True):
        context, _, _ = contexts.new_qa_context(conn, run_id)
        text='未使用阿司匹林；剂量待核对。'
        source=evidence.register(conn,context,'read',unit_id='unit',page_no=1,representation='full_text',
            start=0,end=len(text),text=text,quality='needs_review',citation_eligible=eligible,
            scan_origin=True,recognition='low_confidence',page_handwriting_signal=True)
        if delivered: evidence.mark_returned(conn,context,'read',{'source':source})
        _,_,registry,draft=contract.fixture(run_id)
        draft['encounter_ref']={'encounter_id':self.eid,'version_id':self.vid}
        draft['facts'][0]['record_refs']=[{'source_ref':source['source_ref'],'excerpt':text}]
        return context, registry, draft

    def safe(self, conn, run_id, draft, registry):
        result=gate.validate_report(conn,run_id,json.dumps(draft),registry)
        result['artifacts']=[]
        result['trace']={'steps':[result.pop('audit')]}
        result['trace']['patient_record_report']=result['trace']['steps'][0]
        return result

    def consume(self, generator):
        async def collect(): return ''.join([x async for x in generator])
        return asyncio.run(collect())

    def reopen(self, run_id, expected):
        from app.services.common_result_exit_service import submit_result
        expected = submit_result(expected, run_id=run_id)
        from app.services.skill_run_router_service import get_skill_run_detail
        with self.connection() as conn:
            row=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(run_id,)).fetchone()
            self.assertEqual(json.loads(row['output_object_json']), expected['output_object'])
            self.assertEqual(row['output'],expected['output'])
            self.assertEqual(row['status'],expected['status'])
            self.assertEqual(json.loads(row['warnings_json'] or '[]'),expected['warnings'])
            self.assertEqual(json.loads(row['trace_json'])['patient_record_report'], expected['trace']['patient_record_report'])
            detail=tasks.get_general_task(conn,run_id)
            self.assertIsNotNone(detail)
            with patch('app.services.skill_run_router_service._ensure_general_engine_enabled'):
                normalized=get_skill_run_detail(conn,run_id,user_id=self.owner,role='member',
                    department=None,is_department_head=False)
            report = normalized['analysis_result']['output_object']
            self.assertEqual(report['encounter_ref'], expected['output_object']['encounter_ref'])
            self.assertEqual(len(report['issues']), len(expected['output_object']['issues']))
            from app.services.author_result_edits import result_hash
            self.assertEqual(normalized['item_review_report_hash'], result_hash(expected['output_object']))
            self.assertNotIn('trace', normalized)
            for fact in report['facts']:
                self.assertTrue(all('quality' not in ref for ref in fact['record_refs']))
            self.assertNotIn('patient_record_report', normalized['analysis_result'])
            return row

    def test_stream_save_reopen_success_and_failed_without_raw_draft(self):
        for invalid in (False, True, 'partial', 'broken', 'no_facts'):
            expected={}
            with self.connection() as conn, patch.object(streams,'get_conn',self.connection):
                with patch.object(tasks,'_execute_deep_agent',side_effect=lambda *a,**kw: execute(*a,**kw)):
                    run_id,generator=asyncio.run(streams.stream_skill_run(conn,self.skill,self.version,
                        user_id=self.owner,is_admin=False,inputs=self.raw()))
                _,registry,draft=self.draft(conn,run_id)
                if invalid is True: draft['issues'][0]['fact_ids']=['missing']
                if invalid == 'partial': draft['issues'][0]['problem']='患者体温999摄氏度'
                if invalid == 'no_facts': draft['facts']=[]
                conn.commit()
                def execute(*args,**kwargs):
                    result=self.safe(kwargs['conn'],run_id,'broken' if invalid == 'broken' else draft,registry)
                    kwargs['conn'].commit()
                    expected.update(result)
                    return result
                with patch.object(tasks,'_execute_deep_agent',side_effect=execute):
                    output=self.consume(generator)
                if invalid == 'partial':
                    stream_text=''.join(json.loads(line[2:]) for line in output.splitlines() if line.startswith('0:'))
                    self.assertIn('999摄氏度【未核实】',stream_text)
                    self.assertEqual(expected['output_object']['issues'][0]['record_evidence_status'],'partial')
                else:
                    # Random page-link UUIDs may contain 999; they are source
                    # identity, not the fabricated clinical value under test.
                    self.assertNotIn('999',output.replace(self.vid, 'record-version'))
                self.assertNotIn('"facts"',output)
                self.assertIn('error' if invalid and invalid != 'partial' else 'stop',output)
            self.reopen(run_id,expected)

    def test_queued_save_reopen_success_and_failed(self):
        for invalid in (False,True,'partial','broken','no_facts'):
            with self.connection() as conn:
                run_id=self.launch(conn,False)
                _,registry,draft=self.draft(conn,run_id)
                if invalid is True: draft['facts'][0]['record_refs'][0]['excerpt']='伪造体温999'
                if invalid == 'partial': draft['issues'][0]['problem']='阿司匹林999mg'
                if invalid == 'no_facts': draft['facts']=[]
                conn.commit()
            expected={}
            def execute(*args,**kwargs):
                result=self.safe(kwargs['conn'],run_id,'broken' if invalid == 'broken' else draft,registry)
                expected.update(result)
                return result
            with patch.object(tasks,'get_conn',self.connection), patch.object(tasks,'_execute_deep_agent',side_effect=execute):
                tasks._run_task(run_id,{'skill_id':self.sid,'input_text':'分析'},self.version)
            row=self.reopen(run_id,expected)
            if invalid == 'partial':
                self.assertIn('999mg【未核实】',row['output'])
                self.assertEqual(expected['output_object']['record_evidence_status'],'partial')
                self.assertEqual(row['status'],'success')
            else:
                self.assertNotIn('999',row['output'].replace(self.vid, 'record-version'))

    def test_real_receipt_scope_candidates_delivery_hash_and_permission(self):
        with self.connection() as conn:
            run_id=self.launch(conn,False)
            for delivered,eligible,reason in ((False,True,'ref_not_delivered'),(True,False,'candidate_not_citable')):
                _,registry,draft=self.draft(conn,run_id,delivered=delivered,eligible=eligible)
                result=self.safe(conn,run_id,draft,registry)
                self.assertEqual(result['status'],'failed')
                self.assertIn(reason,str(result['trace']['patient_record_report']))
            _,registry,draft=self.draft(conn,run_id)
            foreign=self.launch(conn,False)
            result=self.safe(conn,foreign,draft,registry)
            self.assertEqual(result['status'],'failed')
            source_ref=draft['facts'][0]['record_refs'][0]['source_ref']
            conn.execute("UPDATE patient_record_returned_sources SET payload_json=(payload_json::jsonb || %s::jsonb)::text WHERE source_ref=%s",
                         (json.dumps({'content_hash':'forged'}),source_ref))
            self.assertEqual(self.safe(conn,run_id,draft,registry)['status'],'failed')
            conn.execute('UPDATE users SET is_active=false WHERE user_id=%s',(self.owner,))
            self.assertEqual(self.safe(conn,run_id,draft,registry)['status'],'failed')

    def test_deep_agent_gate_runs_before_text_projection_with_fake_model(self):
        from app.services import deep_agent_tool_runtime_service as agent
        from app.services.tool_runtime.run_tool_context import RunToolContext
        with self.connection() as conn:
            run_id=self.launch(conn,True)
            context,registry,draft=self.draft(conn,run_id)
            unused = registry.mint(document_id='unused-kb', document_name='未采用的指南',
                chunk_id='unused-chunk', parse_run_id='unused-parse', projection_id='unused-projection',
                excerpt='本次检索过但报告未采用', runtime_owner='tool_runtime',
                usage='citation', origin_run_id=run_id, channel='search_skill_kb')
            events=[]
            drafts=[]
            with patch.object(tasks,'_call_llm_with_tools',return_value={'content':json.dumps(draft),'tool_calls':[]}) as model, \
                 patch.object(agent,'project_marker_citations',side_effect=AssertionError('must not rewrite report JSON')), \
                 patch.object(agent,'audit_kb_citations',side_effect=AssertionError('must not audit report as prose')), \
                 patch.object(agent,'_build_tool_runtime_tool_set',wraps=agent._build_tool_runtime_tool_set):
                # Registry is host-only; inject the replayed search receipt at the
                # same dispatch context seam as the real search tool minter.
                real_builder=agent._build_tool_runtime_tool_set
                def build(**kwargs):
                    tools=real_builder(**kwargs)
                    kwargs['dispatch_ctx'].knowledge_receipt_registry=registry
                    kwargs['dispatch_ctx'].emit_transient({'draft':'unvalidated999'})
                    return tools
                with patch.object(agent,'_build_tool_runtime_tool_set',side_effect=build):
                    result=agent.run_tool_runtime_agent(run_id=run_id,system_prompt='fixture',user_input='分析',
                        bound_files=[],agent_policy={'max_steps':2},version_meta={'runtime_adapter':'deep_agent',
                            'execution_protocol':'tool_runtime_v1'},host_conn=conn,
                        run_tool_context=RunToolContext(run_id=run_id,user_id=self.owner,is_admin=False,encounter_context=context),
                        progress_callback=events.append,transient_event_callback=drafts.append)
            self.assertEqual(result['status'],'success',result)
            self.assertTrue(result['patient_record_report_active'])
            self.assertEqual(result['output_object']['basis_status'],'source_verified')
            from app.services.chat_artifact_service import validate_knowledge_grounding
            from app.services.knowledge_source_projection_service import verify_persisted_source_receipt_seal
            grounding = result.get('knowledge_grounding')
            self.assertIsNotNone(grounding, 'verified report references must be reopenable')
            self.assertIsNotNone(validate_knowledge_grounding(grounding))
            adopted = result['output_object']['issues'][0]['basis_refs'][0]['source_ref']
            self.assertEqual([s['source_ref'] for s in grounding['sources']], [adopted])
            self.assertTrue(verify_persisted_source_receipt_seal(grounding['sources'][0]))
            conn.commit()
            with patch.object(streams, 'get_conn', self.connection):
                streams._update_run_success(run_id, result, runtime_mode='deep_agent')
            from app.services.general_run_knowledge_source_service import _find_grounding_source, ERR_SOURCE_NOT_FOUND
            saved, managed = _find_grounding_source(conn, run_id=run_id, source_ref=adopted)
            self.assertIs(managed, False)
            self.assertEqual(saved, grounding['sources'][0])
            with self.assertRaisesRegex(ValueError, ERR_SOURCE_NOT_FOUND):
                _find_grounding_source(conn, run_id=run_id, source_ref=unused.source_ref)
            with self.assertRaisesRegex(ValueError, ERR_SOURCE_NOT_FOUND):
                _find_grounding_source(conn, run_id=run_id, source_ref='kb')
            self.assertIn('病历报告宿主契约',model.call_args.args[0][0]['content'])
            self.assertNotIn('"facts"',str(events))
            self.assertEqual(result['artifacts'],[])
            self.assertEqual(drafts,[])

    def test_non_patient_stream_write_does_not_touch_object_or_status(self):
        from app.services.skill_run_router_service import _normalize_general_run_detail
        with self.connection() as conn:
            run_id=self.launch(conn,True, {'focus':'普通'}, version={**self.version,'input_schema_json':'{}','bundle_root_path':'/fixture'})
            # Sentinel proves the general write does not add an incidental NULL.
            conn.execute("UPDATE general_runs SET output_object_json='{}' WHERE run_id=%s",(run_id,));conn.commit()
        result={'output':'普通输出','warnings':[],'trace':{'steps':[]}}
        with patch.object(streams,'get_conn',self.connection): streams._update_run_success(run_id,result,runtime_mode='deep_agent')
        with self.connection() as conn:
            row=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(run_id,)).fetchone()
            self.assertEqual(row['output_object_json'],'{}');self.assertEqual(row['status'],'success')
            detail=_normalize_general_run_detail(tasks.get_general_task(conn,run_id),self.skill)
            self.assertNotIn('patient_record_report',detail['analysis_result'])

    def test_authoring_json_does_not_reparse_host_rendered_report(self):
        version = {**self.version, 'authoring_meta_json': json.dumps({
            'schema_version':'general_authoring_apply_v1', 'result_contract':{'kind':'json','required_keys':['facts']}})}
        tasks._validate_general_authoring_result_contract(version, {
            'output':'病历分析报告', 'output_object':{'facts':[]}, 'patient_record_report_active':True})
        with self.assertRaises(ValueError):
            tasks._validate_general_authoring_result_contract(version, {'output':'普通正文'})

    def test_non_patient_queue_and_finalize_do_not_run_report_gate(self):
        from app.services import deep_agent_tool_runtime_service as agent
        version = {**self.version, 'input_schema_json':'{}','bundle_root_path':'/fixture'}
        with self.connection() as conn:
            run_id=self.launch(conn,False,{'focus':'普通'},version=version)
            conn.execute("UPDATE general_runs SET output_object_json='{}' WHERE run_id=%s",(run_id,));conn.commit()
        with patch.object(tasks,'get_conn',self.connection), patch.object(tasks,'_execute_deep_agent',
                return_value={'output':'普通输出','warnings':[],'artifacts':[],'trace':{'steps':[]}}):
            tasks._run_task(run_id,{'input_text':'普通'},version)
        with self.connection() as conn:
            row=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(run_id,)).fetchone()
            self.assertEqual(row['status'],'success');self.assertEqual(row['output'],'普通输出')
            self.assertEqual(row['output_object_json'],'{}')
        with patch.object(tasks,'_call_llm_with_tools',return_value={'content':'普通输出','tool_calls':[]}), \
             patch.object(gate,'validate_report',side_effect=AssertionError('non-patient gate invoked')):
            result=agent.run_tool_runtime_agent(run_id='non-patient-fixture',system_prompt='fixture',user_input='普通',
                bound_files=[],agent_policy={'max_steps':2},version_meta={})
        self.assertEqual(result['output'],'普通输出')
        self.assertNotIn('patient_record_report_active',result)
        self.assertNotIn('patient_record_report',result['trace'])

    def test_long_rendered_report_is_preserved_by_both_saves(self):
        for stream in (True,False):
            with self.connection() as conn:
                run_id=self.launch(conn,stream)
                context,registry,draft=self.draft(conn,run_id)
                text='阿司匹林；' * 7000
                source=evidence.register(conn,context,'long',unit_id='long',page_no=1,representation='full_text',
                    start=0,end=len(text),text=text,quality='needs_review',citation_eligible=True)
                evidence.mark_returned(conn,context,'long',{'source':source})
                draft['facts'][0].update(assertion=text,record_refs=[{'source_ref':source['source_ref'],'excerpt':text}])
                result=self.safe(conn,run_id,draft,registry);conn.commit()
                self.assertGreater(len(result['output']),32000)
            if stream:
                with patch.object(streams,'get_conn',self.connection): streams._update_run_success(run_id,result,runtime_mode='deep_agent')
            else:
                with patch.object(tasks,'get_conn',self.connection),patch.object(tasks,'_execute_deep_agent',return_value=result):
                    tasks._run_task(run_id,{'input_text':'分析'},self.version)
            self.reopen(run_id,result)

    def test_stream_save_error_cannot_close_as_success(self):
        with patch.object(streams,'get_conn',side_effect=RuntimeError('test-only-write-failed')):
            with self.assertRaisesRegex(RuntimeError,'test-only-write-failed'):
                streams._update_run_success('fixture',{'patient_record_report_active':True})

    def test_v03_wrapper_and_partial_ledger_save_reopen_both_paths(self):
        for stream in (True, False):
            with self.connection() as conn:
                run_id = self.launch(conn, stream)
                context, registry, draft = self.draft(conn, run_id)
                draft['facts'][0].pop('raw_fields'); draft['facts'][0].pop('assertion')
                draft['facts'][0]['record_refs'][0].pop('excerpt')
                draft['ledger'] = []
                deliveries = [{**{k: context[k] for k in ('general_run_id', 'encounter_id', 'version_id', 'parse_run_id')},
                    'ok': True, 'items': [{'entry_id': 'm1', 'name': '合成药', 'classification': 'drug', 'source_role': 'order'}]}]
                result = gate.validate_report(conn, run_id, json.dumps({'report': draft}), registry,
                    medication_deliveries=deliveries)
                result.update(artifacts=[], trace={'patient_record_report': result['audit'], 'steps': [result['audit']]})
                self.assertEqual(result['status'], 'success')
                self.assertEqual(result['output_object']['ledger_status'], 'partial')
                self.assertEqual(result['output_object']['facts'][0]['assertion'], '未使用阿司匹林；剂量待核对。')
                self.assertIn('wrapped_output_unwrapped', result['warnings'])
                conn.commit()
            if stream:
                with patch.object(streams, 'get_conn', self.connection):
                    streams._update_run_success(run_id, result, runtime_mode='deep_agent')
            else:
                with patch.object(tasks, 'get_conn', self.connection), patch.object(tasks, '_execute_deep_agent', return_value=result):
                    tasks._run_task(run_id, {'input_text': '分析'}, self.version)
            self.reopen(run_id, result)

    def test_runtime_collects_only_delivered_medication_pages(self):
        from app.services import deep_agent_tool_runtime_service as agent
        from app.services.tool_runtime.run_tool_context import RunToolContext
        from app.services.tool_runtime.registry import ToolDispatchResult
        with self.connection() as conn:
            run_id = self.launch(conn, False)
            context, registry, draft = self.draft(conn, run_id)
            draft['facts'][0].pop('raw_fields'); draft['facts'][0].pop('assertion')
            draft['facts'][0]['record_refs'][0].pop('excerpt')
            draft['ledger'] = [{'entry_id': 'm1', 'verdict': 'no_concern', 'reason': '检查已完成'}]
            page1 = {**{k: context[k] for k in ('general_run_id', 'encounter_id', 'version_id', 'parse_run_id')},
                'ok': True, 'items': [{'entry_id': 'm1', 'source_role': 'order', 'classification': 'drug', 'name': '合成药甲'}],
                'next_cursor': 1}
            page2 = {**page1, 'items': [{'entry_id': 'm2', 'source_role': 'discharge_medication', 'classification': 'drug', 'name': '合成药乙'},
                {'entry_id': 'billing', 'source_role': 'billing', 'classification': 'drug', 'name': '参考药'}], 'next_cursor': None}
            def tool_call(cursor):
                return {'content': '', 'tool_calls': [{'id': f'call-{cursor}', 'type': 'function',
                    'function': {'name': 'patient_record_medication_list', 'arguments': json.dumps({'cursor': cursor})}}],
                    'parsed_tool_args': [{'cursor': cursor}]}
            replies = [tool_call(0), tool_call(1), {'content': json.dumps(draft), 'tool_calls': []}]
            real_builder = agent._build_tool_runtime_tool_set
            def build(**kwargs):
                tool_set = real_builder(**kwargs)
                kwargs['dispatch_ctx'].knowledge_receipt_registry = registry
                # Keep real tool schemas/budgets/redaction; replay only host dispatch.
                patcher = patch.object(tool_set, 'dispatch', side_effect=[ToolDispatchResult(page1), ToolDispatchResult(page2)])
                patcher.start(); self.addCleanup(patcher.stop)
                return tool_set
            with patch.object(tasks, '_call_llm_with_tools', side_effect=replies) as model, \
                 patch.object(agent, '_build_tool_runtime_tool_set', side_effect=build):
                result = agent.run_tool_runtime_agent(run_id=run_id, system_prompt='fixture', user_input='分析',
                    bound_files=[], agent_policy={'max_steps': 5}, version_meta={'runtime_adapter': 'deep_agent',
                        'execution_protocol': 'tool_runtime_v1', 'tool_runtime_tools_json': json.dumps({
                            'schema_version': 'tool_runtime_tools_v1', 'enabled_tools': ['patient_record_medication_list']})},
                    host_conn=conn, run_tool_context=RunToolContext(run_id=run_id, user_id=self.owner,
                        is_admin=False, encounter_context=context))
            self.assertEqual(result['status'], 'success', result)
            self.assertEqual(result['output_object']['ledger_status'], 'partial')
            self.assertEqual([e['entry_id'] for e in result['output_object']['ledger_missing_entries']], ['m2'])
            messages = model.call_args.args[0]
            returned = [json.loads(m['content']) for m in messages if m['role'] == 'tool']
            self.assertEqual([p['items'][0]['entry_id'] for p in returned], ['m1', 'm2'])
            self.assertNotIn('billing', str(result['output_object']['ledger']))
