"""Offline contracts and real PostgreSQL synthetic tool-loop fanout."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
from unittest.mock import patch
from fastapi import HTTPException

from app.services import record_per_object_fanout as fanout
from app.services.consistency_review_service import PROMPT as REVIEW_PROMPT
from app.services import deep_agent_tool_runtime_service as runtime
from app.services import general_task_service as tasks
from app.services.check_items_contract import COLUMNS, PER_OBJECT_MARKER, declaration, digest
from app.services.common_result_exit_service import verify_submission
from app.services.tool_runtime.bound_document_input import BoundDocumentInput
from app.services.tool_runtime.registry import ToolDispatchResult
from tests.unit.test_check_items_contract import version as item_version
from tests.unit import test_check_items_streamed_run as item_fixtures


class FanoutContracts(unittest.TestCase):
    def test_new_marker_opt_in_and_legacy_unchanged(self):
        old = item_version(4)
        new = deepcopy(old)
        new['skill_config']['record_reading_contract'] = PER_OBJECT_MARKER
        self.assertEqual(declaration(new), declaration(old))
        self.assertTrue(fanout.enabled(new))
        self.assertFalse(fanout.enabled(old))

    def test_physical_rows_keep_header_and_target_without_sibling_body(self):
        text = '表头\n甲药 1g\n乙药 2g\n'
        payload = dict(items=[dict(text=text,source=dict(source_ref='r',start=0,end=len(text),page_no=1,unit_id='u'),
            table_rows=[dict(row_no=1,start=3,end=9),dict(row_no=2,start=9,end=len(text))])],
            results=[dict(content=text)],continuation=None)
        scoped = BoundDocumentInput._object_windows(payload,[dict(page_no=1,unit_id='u',row_no=1)])
        self.assertEqual([i['text'] for i in scoped['items']],['表头\n','甲药 1g\n'])
        self.assertEqual(scoped['results'],[])
        self.assertNotIn('乙药',json.dumps(scoped,ensure_ascii=False))
        self.assertEqual(payload['items'][0]['text'],text)

    def test_unknown_row_offsets_preserve_physical_unit_without_fabrication(self):
        payload=dict(items=[dict(text='甲药原文',source=dict(start=0,end=4,page_no=1,unit_id='u'))])
        self.assertEqual(BoundDocumentInput._object_windows(payload,[])['items'],payload['items'])

    def test_context_or_sibling_row_cannot_replace_object_original(self):
        from types import SimpleNamespace
        from app.services.check_items_contract import object_basis_present
        snapshot=dict(objects=[dict(object_id='o',name='甲药',sources=[dict(page_no=1,unit_id='u',row_no=1)])])
        registry=SimpleNamespace(delivery_windows={'ref':dict(source=dict(table_rows=[
            dict(row_no=1,start=10,end=20),dict(row_no=2,start=20,end=30)]))})
        claim=dict(role='object_original',source_ref='ref',page_no=1,unit_id='u',start=20,end=30,quote='乙药原文')
        self.assertFalse(object_basis_present(snapshot,'o',[claim],registry))
        claim.update(start=10,end=20,quote='甲药原文')
        self.assertTrue(object_basis_present(snapshot,'o',[claim],registry))
        claim.update(unit_id='weight')
        self.assertFalse(object_basis_present(snapshot,'o',[claim],registry))

    def test_child_reference_restored_only_in_original_child_registry(self):
        from app.services.knowledge_source_projection_service import HostReceiptRegistry,SCOPE_SKILL_KB
        reg=HostReceiptRegistry(request_id='child',scope=SCOPE_SKILL_KB,run_id='child')
        receipt=reg.mint(document_id='guide',document_name='规范',locator_kind='chunk',chunk_id='c',
            page_no=1,usage='citation',runtime_owner='tool_runtime',origin_run_id='child',excerpt='规范原文',
            exact_evidence_scope=dict(doc_id='guide',retrieval_tier='canonical',active_parse_run_id='p',active_projection_id='x'))
        reg.prepare_window(receipt.source_ref,start=0,end=4,text='规范原文',source=dict(receipt.to_public(),source_role='reference'))
        reg.return_window(receipt.source_ref);reg.send_window(receipt.source_ref,0,'规范原文')
        result=dict(trace=dict(document_delivery_snapshot=reg.export_delivery_windows()),
            output_object=dict(items=[dict(basis=[dict(source_ref=receipt.source_ref)])]))
        calls=[]
        def authorize(source,ref,**kwargs):
            restored=kwargs['registry'].get(ref)
            self.assertEqual(restored.origin_run_id,'child')
            self.assertEqual(restored.exact_evidence_scope,receipt.exact_evidence_scope)
            self.assertEqual(kwargs['registry'].run_id,'child')
            calls.append(ref)
        with patch('app.services.patient_record_run_context.start_run_context',return_value=({'user_id':'owner'},None,None)), \
             patch('app.services.check_items_contract.authorize_source',side_effect=authorize):
            fanout.reauthorize_child(None,{'run_id':'child'},result)
        self.assertEqual(calls,[receipt.source_ref])
        result['trace']['document_delivery_snapshot']['seal']='tampered'
        with self.assertRaisesRegex(ValueError,'host_delivery_restore_invalid'):
            fanout.reauthorize_child(None,{'run_id':'child'},result)

    def test_capacity_limit_rejects_before_dispatch(self):
        from types import SimpleNamespace
        with self.assertRaisesRegex(ValueError,'record_object_capacity_exceeded'):
            fanout.run(SimpleNamespace(conn=None,run_id='parent'),
                SimpleNamespace(item_snapshot=dict(object_ids=list(map(str,range(301))))),{},original_input={})

    def test_waves_keep_full_51_object_denominator(self):
        ids = list(map(str, range(51)))
        fanout.admit_objects(ids)
        waves = list(fanout.object_waves(ids))
        self.assertEqual([len(w) for w in waves], [50, 1])
        self.assertEqual([oid for wave in waves for oid in wave], ids)
        self.assertEqual(len(ids), 51)
        self.assertEqual(fanout.dispatch_concurrency(None), 3)

    def test_300_admitted_and_301_retains_all_not_started_ids(self):
        fanout.admit_objects(list(map(str, range(300))))
        ids = list(map(str, range(301)))
        with self.assertRaises(ValueError) as raised:
            fanout.admit_objects(ids, run_id='parent')
        entry = raised.exception.partial_trace['limit_hits'][0]
        self.assertEqual(entry['effective_value'], 300)
        self.assertEqual(entry['attempted'], 301)
        self.assertEqual(entry['unfinished'][0]['scope_ref']['object_ids'], ids)
        self.assertEqual(entry['unfinished'][0]['remaining'], 301)

    def test_real_owner_enrichment_retains_all_occurrences_rows_and_shared_fields(self):
        from app.services.patient_record_medication_tool import complete_material_entries
        sources=[dict(page_no=n+1,unit_id=f'u{n}',row_no=n,citation_eligible=False) for n in range(10)]
        result=dict(items=[dict(item_id='item',field_sources=dict(dose=[dict(page_no=1,unit_id='u0',row_no=2)]))],
            unresolved_items=[],excluded_items=[])
        full=dict(items=[dict(entry_id='entry',name='药品',occurrences=[dict(item_id='item',sources=sources)])])
        with patch('app.services.patient_record_medication_tool.material_list',return_value=result), \
             patch('app.services.patient_record_medication_tool.slim_list',return_value=full):
            enriched=complete_material_entries({},[dict(entry_id='entry',name='药品',groups=['group'],sources=sources[:8],source_locations_pending=2)])
            self.assertEqual(enriched[0]['sources'],sources)
            self.assertEqual(enriched[0]['source_locations_pending'],0)
            self.assertEqual(enriched[0]['field_sources']['dose'][0]['row_no'],2)
            self.assertEqual(enriched[0]['groups'],['group'])
            with self.assertRaisesRegex(ValueError,'navigation_identity_drift'):
                complete_material_entries({},[dict(entry_id='foreign',name='药品')])

    def test_narrative_char_scope_excludes_same_unit_neighbor(self):
        from types import SimpleNamespace
        from app.services.check_items_contract import object_basis_present
        text='head|drugA|drugB|tail'
        location=dict(page_no=1,unit_id='u',char_start=5,char_end=10)
        payload=dict(items=[dict(text=text,source=dict(source_ref='r',start=0,end=len(text),page_no=1,unit_id='u'))])
        narrowed=BoundDocumentInput._object_windows(payload,[location])
        self.assertEqual([i['text'] for i in narrowed['items']],['drugA'])
        snapshot=dict(objects=[dict(object_id='o',name='drugA',sources=[location])])
        registry=SimpleNamespace(delivery_windows={})
        claim=dict(role='object_original',source_ref='r',page_no=1,unit_id='u',start=11,end=16,quote='drugB')
        self.assertFalse(object_basis_present(snapshot,'o',[claim],registry))
        claim.update(start=5,end=10,quote='drugA')
        self.assertTrue(object_basis_present(snapshot,'o',[claim],registry))

    def test_same_name_same_unit_without_row_or_char_identity_is_manual(self):
        from types import SimpleNamespace
        from app.services.check_items_contract import object_basis_present
        objects=[dict(object_id=f'o{i}',name='同药',sources=[dict(page_no=1,unit_id='u')]) for i in range(2)]
        claim=dict(role='object_original',source_ref='r',page_no=1,unit_id='u',start=0,end=5,quote='同药 1g')
        self.assertFalse(object_basis_present(dict(objects=objects[:1]),'o0',[claim],
            SimpleNamespace(delivery_windows={}),parent_snapshot=dict(objects=objects)))


class FanoutEntriesPG(unittest.TestCase):
    setUpClass = classmethod(item_fixtures.CheckItemsEntriesPG.setUpClass.__func__)
    tearDownClass = classmethod(item_fixtures.CheckItemsEntriesPG.tearDownClass.__func__)
    connection = item_fixtures.CheckItemsEntriesPG.connection
    client = item_fixtures.CheckItemsEntriesPG.client
    upload = item_fixtures.CheckItemsEntriesPG.upload
    encounter = item_fixtures.CheckItemsEntriesPG.encounter
    readable = item_fixtures.CheckItemsEntriesPG.readable
    install_original = item_fixtures.CheckItemsEntriesPG.install_original
    preview = item_fixtures.CheckItemsEntriesPG.preview

    def setUp(self):
        item_fixtures.CheckItemsEntriesPG.setUp(self)
        self.content['skill_config']['record_reading_contract'] = PER_OBJECT_MARKER
        self.content['output_schema'] = item_version(4)['output_schema']
        response = self.http.post(f'/api/v1/skills/{self.sid}/versions',json={**self.content,
            'version_label':'synthetic-per-object','logic_notes':'合成逐对象检查'})
        self.assertEqual(response.status_code,200,response.text)
        self.version_id = response.json()['data']['version_id']
        with self.connection() as conn:
            conn.execute("UPDATE skill_versions SET runtime_status='ready' WHERE skill_version_id=%s",(self.version_id,))
            self.version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(self.version_id,)).fetchone()
        self.enterContext(patch.object(fanout, 'get_conn', self.connection))
        # Synthetic navigation transport supplies the full host source shape.
        self.enterContext(patch('app.services.patient_record_medication_tool.complete_material_entries',
            side_effect=lambda context,entries:entries))
        self.calls = {}
        self.budgets = {}

    def exercise(self, failure=None, entry='stream', resume=False, object_count=3):
        phase = {'failure':failure}
        reference_trial = failure in ('valid_reference', 'reference_revoked')
        object_count = 5 if failure == 'preclaim' else object_count
        real_build = runtime._build_tool_runtime_tool_set
        def build(**kwargs):
            tools = real_build(**kwargs)
            c = kwargs['run_ctx'].encounter_context
            tools.executors['patient_record_medication_list'] = lambda args: ToolDispatchResult(dict(ok=True,
                **{k:c[k] for k in ('general_run_id','encounter_id','version_id','parse_run_id')},
                items=[dict(entry_id=f'o{i}',name='合成病历',source_role='order',
                    sources=[dict(page_no=1,unit_id='1:blocks:0',char_start=0,char_end=len('合成病历原文：用药信息待核对。'))]) for i in range(object_count)],
                total=object_count,next_cursor=None,status='complete'))
            if reference_trial:
                registry = kwargs['dispatch_ctx'].knowledge_receipt_registry
                def search(args):
                    receipt = registry.mint(document_id='guide',document_name='合成指南',usage='citation',
                        runtime_owner='tool_runtime',origin_run_id=c['general_run_id'],chunk_id='chunk',page_no=1,
                        excerpt='合成规范原文',delivery_window=(0,6),channel='search_skill_kb',
                        exact_evidence_scope=dict(doc_id='guide',retrieval_tier='canonical',
                            active_parse_run_id='parse',active_projection_id='projection'))
                    return ToolDispatchResult(dict(results=[dict(source_ref=receipt.source_ref,content='合成规范原文',
                        delivered_start=0,delivered_end=6)],total=1))
                tools.executors['search_skill_kb'] = search
                # This synthetic skill has no library transport/bindings. Its
                # host search fixture supplies safe metadata instead of the
                # empty-scope builder's record-only progress projection.
                tools.redact_result_table['search_skill_kb'] = lambda payload: {'total':payload['total']}
            return tools
        def model(messages, tools, **kwargs):
            if messages[0].get('content') == REVIEW_PROMPT:  # the post-save consistency review, not a loop turn
                return dict(content='{"items":[]}', finish_reason='stop')
            if tools and tools[0]['function']['name']=='submit_object_scope' and hasattr(self,'scope_model'):
                return self.scope_model(messages,tools,kwargs)
            child_id = kwargs['patient_record_run_id']
            with self.connection() as conn:
                scope = fanout.child_scope(conn,child_id)
            self.assertIsNotNone(scope)
            oid = scope['object']['entry_id']
            self.calls.setdefault(oid,[]).append(deepcopy(messages))
            # No parent/other object's conversation or whole-object denominator.
            user_data = [json.loads(m['content']) for m in messages if m['role']=='user' and m.get('content','').startswith('{')]
            snapshots = [v['coverage_snapshot'] for v in user_data if 'coverage_snapshot' in v]
            self.assertEqual(snapshots[0]['object_ids'],[oid])
            self.assertEqual(snapshots[0]['skill_version_id'],self.version_id)
            originals = [i for p in user_data for i in p.get('items',[]) if i.get('text')]
            self.assertTrue(originals, 'object original must be in the initial request')
            results = [json.loads(m['content']) for m in messages if m.get('role')=='tool']
            from app.services.tool_loop_budget import ACTIVE_TOOL_LOOP_BUDGET
            budget = ACTIVE_TOOL_LOOP_BUDGET.get()
            self.budgets.setdefault(oid, []).append((budget.attempts,budget.max_total_input,budget.max_attempts))
            budget.reserve_attempt(budget.payload(messages,tools,kwargs))
            if oid == 'o1' and phase['failure'] == 'identity':
                # A real host freeze failure, not a child's self-reported stage.
                with self.connection() as conn:
                    binding=conn.execute('SELECT context_json FROM encounter_run_bindings WHERE run_id=%s',
                        (scope['snapshot']['run_id'],)).fetchone()
                    context=json.loads(binding['context_json']);context['version_revision']=-1
                    conn.execute('UPDATE encounter_run_bindings SET context_json=%s WHERE run_id=%s',
                        (json.dumps(context),scope['snapshot']['run_id']));conn.commit()
                raise HTTPException(404,'PATIENT_RECORD_SCOPE_INVALID')
            if oid == 'o1' and phase['failure'] == 'ordinary':
                raise RuntimeError('synthetic_object_execution_failure')
            if oid == 'o1' and phase['failure'] == 'quota':
                from app.llm.provider_quota import ProviderQuotaExhausted
                raise ProviderQuotaExhausted('insufficient_quota')
            parameter_trial = phase['failure'] and phase['failure'].startswith('tool_')
            if parameter_trial and results and not results[0].get('ok'):
                self.assertTrue(results[0]['retryable'])
                # An unknown continuation gets the continuation fix; other argument errors the location hint.
                self.assertIn('continuation' if 'cursor' in phase['failure'] else 'full_text',results[0]['notice'])
                self.assertNotIn('next_cursor',results[0]['notice'])
                results=results[1:]
            if not results:
                name,args = 'read_skill_kb_section',dict(source_kind='record',page_no=1)
                if parameter_trial:
                    if phase['failure'].endswith('_slim'):
                        name='patient_record_read_original';args=dict(page_no=1)
                    if len(self.calls[oid])==1:
                        if 'page' in phase['failure']:
                            args['page_no']=999
                        elif 'cursor' in phase['failure']:
                            args.pop('page_no');args['continuation']='unknown-continuation'
                        else:
                            args['representation']='table_text'
            elif len(results)==1 and reference_trial:
                name,args='search_skill_kb',dict(query='合成检查')
            elif len(results)==1 or reference_trial and len(results)==2:
                original=results[0]['items'][0]
                name,args='append_table_rows',dict(start_row=0,columns=COLUMNS,rows=[dict(cells=dict(
                    object_id=oid,check_id=f'c{i}',conclusion_code='no_concern' if failure=='missing_reference' or reference_trial else 'not_applicable',
                    conclusion='未见可疑' if failure=='missing_reference' or reference_trial else '本检查不适用',reason=('【未见可疑】' if failure=='missing_reference' or reference_trial else '【不适用】')+'合成对象在检查范围外',recommendation=''),
                    basis=[dict(source_ref=original['source']['source_ref'],quote=original['text'])]+
                        ([dict(source_ref=results[1]['results'][0]['source_ref'],quote='合成规范原文')] if reference_trial else [])) for i in range(4)])
            else:
                return dict(content='{"complete":true}',finish_reason='stop')
            return dict(content='',tool_calls=[dict(id='call'+str(len(results)),type='function',
                function=dict(name=name,arguments=json.dumps(args,ensure_ascii=False)))])
        from contextlib import nullcontext
        from app.services.document_version_scope_service import CanonicalDocumentScope
        from types import SimpleNamespace
        def reference_scope(conn, auth, requested):
            from app.services.material_blocks.label_catalog import _PURPOSE
            self.assertIsNone(_PURPOSE.get(), 'guide must not use the confirmed-label purpose')
            self.assertEqual(auth.kind,'skill_run')
            scope=fanout.child_scope(conn,auth.persisted_run_id)
            self.assertEqual(scope['snapshot']['skill_version_id'],self.version_id)
            denied=failure=='reference_revoked' and scope['object']['entry_id']=='o1'
            return SimpleNamespace(canonical_scopes=[] if denied else [CanonicalDocumentScope('guide','parse','projection')],
                approved_derived_scopes=[],seed_scopes=[])
        with patch.object(runtime,'_build_tool_runtime_tool_set',side_effect=build),patch.object(tasks,'_call_llm_with_tools',side_effect=model), \
             (patch('app.services.document_retrieval_gateway.resolve_retrieval_scope',side_effect=reference_scope) if reference_trial else nullcontext()), \
             (patch('app.services.material_blocks.label_sections.LabelReader.general_references',side_effect=lambda hits:hits) if reference_trial else nullcontext()):
            if entry=='stream':
                response=self.preview(self.version_id)
                self.assertEqual(response.status_code,200,response.text)
                run_id=response.headers['X-Run-Id']
            else:
                with self.connection() as conn:
                    from app.services.skill_run_service import stream_skill_run
                    import asyncio
                    run_id=asyncio.run(stream_skill_run(conn,self.skill,self.version,user_id=self.owner,is_admin=True,
                        inputs={'encounter':dict(encounter_id=self.eid,version_id=self.vid)},run_purpose='studio_eval',
                        lifecycle_enforcement='allow_non_active'))[0]
                    conn.execute("UPDATE general_runs SET status='queued' WHERE run_id=%s",(run_id,))
                    conn.commit()
                    row=conn.execute('SELECT input_text,options_json FROM general_runs WHERE run_id=%s',(run_id,)).fetchone()
                    if entry == 'worker':
                        conn.commit()
                        tasks._run_task(run_id, {'skill_id': self.sid, 'input_text': row['input_text'],
                            'options': json.loads(row['options_json'] or '{}')}, self.version)
                    else:
                        tasks.run_skill_sync(conn,skill_id=self.sid,version=self.version,input_text=row['input_text'],
                            lifecycle_enforcement='allow_non_active',run_purpose='studio_eval',user_id=self.owner,is_admin=True,
                            run_id_override=run_id,options_override=json.loads(row['options_json'] or '{}'))
            if resume:
                from types import SimpleNamespace
                from app.services.patient_record_run_context import start_run_context
                with self.connection() as conn:
                    parent=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(run_id,)).fetchone()
                    report=json.loads(parent['output_object_json'])
                    ctx, _, _ = start_run_context(conn,run_id)
                    ledger=fanout.store.items(conn,run_id)
                    objects={r['item_key']:json.loads(r['frozen_input_json'])['object'] for r in ledger}
                    adapter=SimpleNamespace(conn=conn,run_id=run_id,context=ctx,
                        delivery=SimpleNamespace(expected=objects),plan=json.loads(self.version['skill_config_json'])['material_plan'])
                    counts={k:len(v) for k,v in self.calls.items()}
                    phase['failure']=None
                    if resume == 'api':
                        with patch.object(tasks._EXECUTOR,'submit',side_effect=lambda fn,*args:fn(*args)):
                            reply=fanout.continue_parent(conn,run_id,user_id=self.owner)
                        self.assertEqual(reply['status'],'queued')
                        updated=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(run_id,)).fetchone()
                        rebuilt=dict(output_object=json.loads(updated['output_object_json']))
                    else:
                        rebuilt=fanout.run(adapter,SimpleNamespace(item_snapshot=report['coverage_snapshot']),self.version,
                            original_input=json.loads(parent['inputs_json']))
                    self.assertEqual(len(self.calls['o0']),counts['o0'])
                    self.assertEqual(len(self.calls['o2']),counts['o2'])
                    self.assertEqual(len(self.calls['o1']),counts['o1']+(3 if failure=='ordinary' else 0), rebuilt['output_object']['object_execution'])
                    self.assertEqual(rebuilt['output_object']['completion']['resolved_pairs'],12)
                    if failure=='ordinary':
                        newledger=fanout.store.items(conn,run_id)
                        self.assertEqual([r['attempt'] for r in newledger],[1,2,1])
                        self.assertEqual(json.loads(newledger[1]['attempts_json'])[0]['child_run_id'],ledger[1]['child_run_id'])
        with self.connection() as conn:
            row=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(run_id,)).fetchone()
            ledger=[r for r in fanout.store.items(conn,run_id) if r['profile']==fanout.PROFILE]
        if failure == 'identity':
            self.assertEqual(row['status'],'failed',row['error_text'])
            self.assertIsNone(row['output_object_json'])
            return run_id, None
        self.assertEqual(row['status'],'success',row['error_text'])
        report=json.loads(row['output_object_json'])
        c=report['completion']
        if hasattr(self,'scope_model'):
            return run_id,report
        if failure=='preclaim':
            self.assertEqual(c['expected_pairs'],20)
            self.assertEqual(c['resolved_pairs'],0)
            self.assertTrue(report['evidence_floor']['needs_manual'])
            return run_id,report
        if failure == 'quota':
            with self.connection() as conn:
                child=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',
                    (ledger[1]['child_run_id'],)).fetchone()
            self.assertEqual(child['error_stage'],'provider_quota_exhausted')
            self.assertEqual(c['expected_pairs'],12)
            return run_id,report
        if resume == 'api':
            failure = None
        expected = 4 * object_count
        self.assertEqual(c['expected_pairs'],expected)
        self.assertEqual(c['model_submitted_pairs'],expected - 4 if failure in ('ordinary','admission_sql') else expected,
                         report['object_execution'])
        self.assertEqual(c['host_missing_pairs'],4 if failure in ('ordinary','admission_sql') else 0)
        self.assertEqual(c['resolved_pairs'],0 if failure=='missing_reference' else expected - 4
                         if failure in ('ordinary','admission_sql','reference_revoked') else expected)
        self.assertEqual(report['object_execution']['called_objects'],object_count - int(failure=='admission_sql'))
        self.assertEqual([r['object_id'] for r in report['items']],
                         [f'o{i}' for i in range(object_count) for _ in range(4)])
        trace=json.loads(row['agent_trace_json'])
        self.assertTrue(verify_submission(dict(output=row['output'],output_object=report,trace=trace),run_id=run_id,
            version_id=self.version_id,original_input=json.loads(row['inputs_json']),check_input=True))
        self.assertEqual(len(ledger),object_count)
        self.assertEqual(len({r['child_run_id'] for r in ledger}),object_count)
        for i in report['items']:
            if i['basis']:
                child = next(r['child_run_id'] for r in ledger if r['item_key']==i['object_id'])
                self.assertTrue(all(b['origin_run_id']==child for b in i['basis']))
        if not resume:
            for oid, attempts in self.budgets.items():
                self.assertEqual([a[0] for a in attempts],list(range(len(attempts))))
                self.assertEqual(len({a[1:] for a in attempts}),1)
        return run_id,report

    def test_three_objects_independent_same_version_and_12_pairs(self): self.exercise()

    def test_two_objects_generate_blueprint_prose_only_on_the_parent(self):
        from unittest.mock import Mock

        from app.schemas.report_blueprint import default_blueprint

        blueprint = default_blueprint().model_dump()
        blueprint['single']['parts'].append(dict(kind='prose', id='summary', title='说明', requirement='概述检查'))
        schema = json.loads(self.version['output_schema_json'])
        schema['report_blueprint'] = blueprint
        self.version['output_schema_json'] = json.dumps(schema)
        with self.connection() as conn:
            conn.execute('UPDATE skill_versions SET output_schema_json=%s WHERE skill_version_id=%s',
                         (self.version['output_schema_json'], self.version_id))
            conn.commit()
        response = {'content': json.dumps({'summary': [dict(text='以上为本次检查。', refs=[], judgments=[])]})}
        call_model = Mock(return_value=response)
        with patch.object(tasks, '_result_text_model', return_value=call_model) as prepare:
            parent_id, _ = self.exercise(object_count=2)
        self.assertEqual([call.kwargs['run_id'] for call in prepare.call_args_list], [parent_id])
        call_model.assert_called_once()
        with self.connection() as conn:
            parent = conn.execute('SELECT author_result_json FROM general_runs WHERE run_id=%s', (parent_id,)).fetchone()
            self.assertIn('summary', json.loads(parent['author_result_json'])['prose'])
            children = conn.execute('SELECT author_result_json FROM general_runs WHERE parent_run_id=%s',
                                    (parent_id,)).fetchall()
            self.assertEqual([child['author_result_json'] for child in children], [None, None])

    def test_bound_guidelines_pass_all_children_and_parent_adoption(self):
        self.exercise('valid_reference')

    def test_reference_revocation_keeps_child_parent_and_sibling_results(self):
        run_id,report=self.exercise('reference_revoked')
        self.assertEqual([i['conclusion_code'] for i in report['items']],['no_concern']*4+['manual_required']*4+['no_concern']*4)
        with self.connection() as conn:
            children=conn.execute('SELECT status FROM general_runs WHERE parent_run_id=%s',(run_id,)).fetchall()
        self.assertEqual([c['status'] for c in children],['success']*3)

    def test_draft_trial_children_execute_without_ready_status(self):
        with self.connection() as conn:
            conn.execute('UPDATE skill_versions SET runtime_status=NULL WHERE skill_version_id=%s', (self.version_id,))
            self.version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (self.version_id,)).fetchone()
        run_id, _ = self.exercise()
        with self.connection() as conn:
            children = conn.execute('SELECT * FROM general_runs WHERE parent_run_id=%s', (run_id,)).fetchall()
        self.assertEqual(len(children), 3)
        self.assertTrue(all(c['status'] == 'success' and c['run_purpose'] == 'studio_eval'
                            and c['skill_version_id'] == self.version_id for c in children))

    def test_formal_draft_still_rejected_before_execution(self):
        from app.services.skill_runtime_policy import resolve_runtime_policy
        with self.connection() as conn, patch.object(tasks, '_call_llm_with_tools') as model, \
                patch.object(tasks, 'resolve_runtime_policy', side_effect=resolve_runtime_policy):
            with self.assertRaisesRegex(ValueError, 'no_published_version'):
                tasks.run_skill_sync(conn, skill_id=self.sid, version=self.version, input_text='test',
                    lifecycle_enforcement='active_published', run_purpose='production_review',
                    user_id=self.owner, is_admin=True)
            model.assert_not_called()

    def test_arbitrary_preclaim_failures_close_objects_without_failing_parent(self):
        for entry in ('stream', 'sync', 'worker'):
            with self.subTest(entry=entry), patch.object(fanout, 'execute_child', side_effect=ValueError('synthetic_preclaim_failure')):
                run_id, _ = self.exercise('preclaim', entry=entry)
            with self.connection() as conn:
                parent = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
                children = conn.execute('SELECT * FROM general_runs WHERE parent_run_id=%s', (run_id,)).fetchall()
                ledger = fanout.store.items(conn, run_id)
            self.assertEqual(parent['status'], 'success')
            self.assertEqual(len(children), 5)
            self.assertEqual(len(ledger), 5)
            self.assertTrue(all(c['status'] == 'failed' and c['ended_at'] and not c['cancel_requested_at'] for c in children))
            self.assertTrue(all(i['status'] == 'failed' and i['error_code'] and i['safe_reason'] for i in ledger))

    def test_formal_published_not_ready_still_rejected(self):
        from app.services.skill_runtime_policy import resolve_runtime_policy
        with self.connection() as conn, patch.object(tasks, '_call_llm_with_tools') as model, \
                patch.object(tasks, 'resolve_runtime_policy', side_effect=resolve_runtime_policy):
            conn.execute('UPDATE skill_versions SET is_published=1,runtime_status=NULL WHERE skill_version_id=%s', (self.version_id,))
            conn.commit()
            with self.assertRaisesRegex(ValueError, 'runtime_not_ready'):
                tasks.run_skill_sync(conn, skill_id=self.sid, version=self.version, input_text='test',
                    lifecycle_enforcement='active_published', run_purpose='production_review',
                    user_id=self.owner, is_admin=True)
            model.assert_not_called()

    def test_trial_child_rechecks_current_admin_permission(self):
        run_id, _ = self.exercise()
        with self.connection() as conn:
            child = fanout.store.items(conn, run_id)[0]['child_run_id']
            conn.execute("UPDATE general_runs SET status='queued' WHERE run_id=%s", (child,))
            conn.execute("UPDATE users SET role='member' WHERE user_id=%s", (self.owner,))
            conn.commit()
        with patch.object(tasks, '_call_llm_with_tools') as model:
            with self.assertRaisesRegex(ValueError, 'trial_admin_required|BATCH_ADMIN_TRIAL_REQUIRED'):
                fanout.execute_child(child)
            model.assert_not_called()

    def test_terminal_preview_cancel_cleans_residue_and_preserves_live_writer(self):
        from app.api.v1.skill_test import _cancel_saved_version_preview_run
        run_id, _ = self.exercise()
        with self.connection() as conn:
            ledger = fanout.store.items(conn, run_id)
            conn.execute("UPDATE general_runs SET status='failed',error_text='original_failure' WHERE run_id=%s", (run_id,))
            for item, status in zip(ledger[:2], ('queued', 'running')):
                conn.execute('UPDATE general_runs SET status=%s,ended_at=NULL WHERE run_id=%s', (status, item['child_run_id']))
                conn.execute("UPDATE workflow_v2_iteration_items SET status='running' WHERE parent_run_id=%s AND item_index=%s", (run_id, item['item_index']))
            fanout.store.insert_table(conn, run_id, 3, {'item_key': 'pending'}, profile=fanout.PROFILE, iteration_node_id=fanout.NODE)
            conn.commit()
            # A child may commit after the cascade's first descendant read.
            with patch('app.services.general_run_lifecycle_service._collect_cancel_descendant_run_ids', return_value=[run_id]):
                reply = _cancel_saved_version_preview_run(conn, run_id, user_id=self.owner, is_admin=False)
            self.assertEqual(reply['status'], 'failed')
            self.assertFalse(reply['cancelled'])
            parent = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            self.assertEqual(parent['error_text'], 'original_failure')
            closed = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (ledger[0]['child_run_id'],)).fetchone()
            live = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (ledger[1]['child_run_id'],)).fetchone()
            self.assertEqual(closed['status'], 'cancelled')
            self.assertEqual(live['status'], 'running')
            self.assertIsNone(live['ended_at'])
            self.assertIsNotNone(live['cancel_requested_at'])
            latest = fanout.store.items(conn, run_id)
            self.assertEqual([i['status'] for i in latest], ['failed', 'running', 'success', 'failed'])
            self.assertEqual(latest[2]['result_json'], ledger[2]['result_json'])
            # The real worker's terminal boundary, after observing durable stop.
            conn.execute("UPDATE general_runs SET status='cancelled',ended_at=NOW() WHERE run_id=%s", (live['run_id'],))
            conn.commit()
            fanout.finish_terminal_run(conn, live['run_id'])
            self.assertEqual(fanout.store.items(conn, run_id)[1]['status'], 'failed')
            _cancel_saved_version_preview_run(conn, run_id, user_id=self.owner, is_admin=False)
            self.assertEqual([i['status'] for i in fanout.store.items(conn, run_id)], ['failed', 'failed', 'success', 'failed'])
    def test_non_streamed_entry_uses_same_fanout(self): self.exercise(entry='sync')
    def test_one_object_failure_isolated_and_other_objects_complete(self): self.exercise('ordinary')
    def test_normative_conclusion_without_reference_stays_manual(self): self.exercise('missing_reference')
    def test_identity_failure_fails_parent(self): self.exercise('identity')
    def test_quota_classification_survives_interrupted_child_result(self): self.exercise('quota')

    def test_success_recovery_rebuilds_without_model_calls(self): self.exercise(resume=True)
    def test_failed_object_retry_preserves_successes_and_attempt_history(self): self.exercise('ordinary',resume=True)
    def test_child_tampering_and_foreign_object_are_rejected(self):
        run_id,report=self.exercise()
        with self.connection() as conn:
            item=fanout.store.items(conn,run_id)[0]
            child=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(item['child_run_id'],)).fetchone()
            changed=json.loads(child['output_object_json'])
            changed['items'][0]['reason']='tampered'
            conn.execute('UPDATE general_runs SET output_object_json=%s WHERE run_id=%s',
                (json.dumps(changed),child['run_id']));conn.commit()
            with self.assertRaisesRegex(ValueError,'child_result_submission_invalid'):
                fanout.adopt(conn,report['coverage_snapshot'],item)
            with self.assertRaisesRegex(ValueError,'snapshot_invalid'):
                snapshot=deepcopy(report['coverage_snapshot']);snapshot['object_ids'].reverse()
                fanout.aggregate(snapshot,{}, {})
    def test_synthetic_fanout_cannot_satisfy_real_publish_gate(self):
        run_id,_=self.exercise()
        from app.services.patient_record_publish_service import trial_proof
        with self.connection() as conn:
            with self.assertRaisesRegex(ValueError,'encounter_trial_real_model_required'):
                trial_proof(conn,self.sid,self.version_id,run_id)

    def test_called_count_excludes_unclaimed_child_and_retains_prior_started_attempt(self):
        run_id,_=self.exercise()
        with self.connection() as conn:
            items=fanout.store.items(conn,run_id)
            self.assertEqual(fanout.started_object_count(conn,items),3)
            # A queued child cancelled before run_skill_sync claims it has no start.
            conn.execute("UPDATE general_runs SET status='queued',started_at=NULL WHERE run_id=%s",
                (items[1]['child_run_id'],));conn.commit()
            self.assertEqual(fanout.started_object_count(conn,items),2)
            parent=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(run_id,)).fetchone()
            fanout.clone_child(conn,parent,items[0])
            # An unclaimed retry cannot erase the object's earlier real start.
            self.assertEqual(fanout.started_object_count(conn,fanout.store.items(conn,run_id)),2)

    def adapter(self, conn, run_id):
        from types import SimpleNamespace
        from app.services.patient_record_run_context import start_run_context
        parent=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(run_id,)).fetchone()
        report=json.loads(parent['output_object_json'])
        context,_,_=start_run_context(conn,run_id)
        ledger=fanout.store.items(conn,run_id)
        objects={r['item_key']:json.loads(r['frozen_input_json'])['object'] for r in ledger}
        adapter=SimpleNamespace(conn=conn,run_id=run_id,context=context,delivery=SimpleNamespace(expected=objects),
            plan=json.loads(self.version['skill_config_json'])['material_plan'])
        return adapter,SimpleNamespace(item_snapshot=report['coverage_snapshot']),json.loads(parent['inputs_json'])

    def test_timeout_retains_live_child_and_other_successes(self):
        import time
        run_id,_=self.exercise()
        with self.connection() as conn:
            adapter,acc,inputs=self.adapter(conn,run_id)
            item=fanout.store.items(conn,run_id)[1]
            conn.execute("UPDATE general_runs SET status='failed' WHERE run_id=%s",(item['child_run_id'],));conn.commit()
            # Use a short original parent clock only in this synthetic timeout fixture.
            for row in fanout.store.items(conn,run_id):
                frozen=json.loads(row['frozen_input_json']);frozen['parent_started_at']=fanout.utc_now_iso()
                conn.execute('UPDATE workflow_v2_iteration_items SET frozen_input_json=%s WHERE parent_run_id=%s AND item_index=%s',
                    (json.dumps(frozen),run_id,row['item_index']))
            conn.commit()
            adapter.plan['limits']['max_run_seconds']=1
            for item in fanout.store.items(conn,run_id):
                frozen=json.loads(item['frozen_input_json'])
                if frozen.get('runtime_limits'):
                    frozen['runtime_limits']['item_seconds']=1
                    conn.execute('UPDATE workflow_v2_iteration_items SET frozen_input_json=%s WHERE parent_run_id=%s AND item_index=%s', (json.dumps(frozen),run_id,item['item_index']))
            conn.commit()
            def executor(child):
                with self.connection() as c:
                    c.execute("UPDATE general_runs SET status='running' WHERE run_id=%s",(child,));c.commit()
                    while not c.execute('SELECT cancel_requested_at FROM general_runs WHERE run_id=%s',(child,)).fetchone()['cancel_requested_at']:
                        time.sleep(.02)
                # Executor ignores terminal writeback: dispatcher must preserve the live truth.
            with patch.object(fanout,'execute_child',side_effect=executor):
                result=fanout.run(adapter,acc,self.version,original_input=inputs)
            self.assertEqual(result['output_object']['completion']['resolved_pairs'],8)
            live=fanout.store.items(conn,run_id)[1]
            child=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(live['child_run_id'],)).fetchone()
            self.assertEqual(live['status'],'running')
            self.assertEqual(child['status'],'running')
            self.assertIsNotNone(child['cancel_requested_at'])
            self.assertIn('object_timeout',result['output_object']['object_execution']['gaps']['o1'])

    def test_child_quota_error_is_local_and_retains_success(self):
        run_id,_=self.exercise()
        with self.connection() as conn:
            adapter,acc,inputs=self.adapter(conn,run_id)
            original=fanout.store.items(conn,run_id)
            for item in original[:2]:
                conn.execute("UPDATE general_runs SET status='failed' WHERE run_id=%s",(item['child_run_id'],))
            conn.commit()
            called=[]
            def executor(child):
                called.append(child)
                with self.connection() as c:
                    c.execute("UPDATE general_runs SET status='failed',error_stage='provider_quota_exhausted',error_text=%s WHERE run_id=%s",
                        ('模型账号额度不足，已暂停，充值后可继续',child));c.commit()
            dispatcher=fanout.dispatch_items
            def serial(items,**kwargs):
                kwargs['concurrency']=1
                return dispatcher(items,**kwargs)
            with patch.object(fanout,'execute_child',side_effect=executor),patch.object(fanout,'dispatch_items',side_effect=serial):
                result=fanout.run(adapter,acc,self.version,original_input=inputs)
            latest=fanout.store.items(conn,run_id)
            self.assertEqual(len(called),2)
            self.assertNotEqual(latest[1]['child_run_id'],original[1]['child_run_id'])
            self.assertEqual(result['output_object']['completion']['expected_pairs'],12)
            self.assertEqual(result['output_object']['completion']['resolved_pairs'],4)
            self.assertEqual(result['output_object']['object_execution']['gaps']['o1'],'模型账号额度不足，已暂停，充值后可继续')

    def test_parent_cancel_keeps_sealed_results_and_denominator(self):
        run_id,_=self.exercise()
        with self.connection() as conn:
            adapter,acc,inputs=self.adapter(conn,run_id)
            conn.execute('UPDATE general_runs SET cancel_requested_at=NOW() WHERE run_id=%s',(run_id,));conn.commit()
            with patch.object(fanout,'execute_child',side_effect=AssertionError('must not restart')):
                result=fanout.run(adapter,acc,self.version,original_input=inputs)
            self.assertEqual(result['status'],'cancelled')
            self.assertEqual(result['output_object']['completion']['expected_pairs'],12)
            self.assertEqual(result['output_object']['completion']['resolved_pairs'],12)

            self.assertTrue(verify_submission(result,run_id=run_id,version_id=self.version_id,original_input=inputs,check_input=True))

    def test_budget_expired_recovery_preserves_completed_objects(self):
        run_id,_=self.exercise()
        with self.connection() as conn:
            adapter,acc,inputs=self.adapter(conn,run_id)
            for row in fanout.store.items(conn,run_id):
                frozen=json.loads(row['frozen_input_json']);frozen['parent_started_at']='2000-01-01T00:00:00+00:00'
                conn.execute('UPDATE workflow_v2_iteration_items SET frozen_input_json=%s WHERE parent_run_id=%s AND item_index=%s',
                    (json.dumps(frozen),run_id,row['item_index']))
            conn.commit()
            with patch.object(fanout,'execute_child',side_effect=AssertionError('budget must not restart')):
                result=fanout.run(adapter,acc,self.version,original_input=inputs)
            self.assertEqual(result['output_object']['completion']['resolved_pairs'],12)
            self.assertEqual(result['trace']['limit_hits'][0]['code'], 'time_cap')
            self.assertEqual(result['trace']['limit_hits'][0]['unfinished'][0]['remaining'], 0)

    def test_continue_surface_retries_only_failed_object_through_original_worker(self): self.exercise('ordinary',resume='api')
    def test_continue_completed_parent_does_not_queue(self):
        run_id,_=self.exercise()
        with self.connection() as conn,patch.object(tasks._EXECUTOR,'submit',side_effect=AssertionError('no new task')):
            response=fanout.continue_parent(conn,run_id,user_id=self.owner)
        self.assertEqual(response,dict(run_id=run_id,status='success',executor_active=False))

    def test_continue_refuses_changed_exact_version(self):
        from fastapi import HTTPException
        run_id,_=self.exercise()
        with self.connection() as conn:
            conn.execute('UPDATE skill_versions SET logic_notes=%s WHERE skill_version_id=%s',('changed',self.version_id));conn.commit()
            with self.assertRaises(HTTPException) as raised:
                fanout.continue_parent(conn,run_id,user_id=self.owner)
            self.assertEqual(raised.exception.detail,'RECORD_OBJECT_FREEZE_DRIFT')
