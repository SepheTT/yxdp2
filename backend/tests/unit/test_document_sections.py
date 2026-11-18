"""Offline document-object contracts and actual Python read/row loop on PG."""
from tests.support import test_env  # noqa: F401
import copy
import json
import uuid
import unittest
from pathlib import Path
from types import SimpleNamespace
from dataclasses import replace
from tempfile import TemporaryDirectory
from io import BytesIO
from unittest.mock import patch
from openpyxl import load_workbook
from app.services import document_section_organize as org
from app.services import deep_agent_tool_runtime_service as runtime
from app.services import general_authoring_session_service as authoring
from app.services import general_workflow_v2_runtime as workflow
from app.services.tool_runtime.run_tool_context import RunToolContext
from app.services.common_result_exit_service import seal_submission, verify_submission
from tests.unit import test_document_organize_route as legacy
TITLE,COLUMNS=legacy.TITLE,legacy.COLUMNS
from tests.unit.test_deep_agent_runtime import _tool_call
from tests.unit import test_authoring_gaps_batch1 as fixture


class SectionContracts(unittest.TestCase):
    def test_51_unmergeable_sections_report_full_not_started_range(self):
        units=[dict(kb_chunk_id=f'c{i}',source_unit_id=f'u{i}',page_no=i+1,text='合成原文',
            section_path_json='[]',gaps=['structure_gap']) for i in range(51)]
        with self.assertRaisesRegex(ValueError,'document_section_object_limit') as error:
            org.split_units(units,{})
        entry,=error.exception.limit_hits
        self.assertEqual((entry['effective_value'],entry['attempted']),(50,51))
        self.assertEqual(entry['unfinished'][0]['remaining'],51)

    def material(self):
        return [dict(kb_chunk_id=f'c{i}',source_unit_id=f'u{i}',page_no=i+1,text='原文'+str(i)*400,
            section_path_json=json.dumps(['章'+str(i//6)]),gaps=[]) for i in range(36)]

    def test_36_page_disjoint_complete_stable_freeze(self):
        units=self.material();objects=org.split_units(units,{'exact':{'doc_id':'d'}})
        self.assertLessEqual(len(objects),50)
        self.assertEqual(sum(p['end']-p['start'] for o in objects for p in o['primary']),sum(len(u['text']) for u in units))
        self.assertEqual([p['chunk_id'] for o in objects for p in o['primary']],[u['kb_chunk_id'] for u in units])
        self.assertEqual(objects,org.split_units(units,{'exact':{'doc_id':'d'}}))
        changed=org.split_units(units,{'exact':{'doc_id':'other'}})
        self.assertNotEqual(objects[0]['item_key'],changed[0]['item_key'])
        objects[0]['identity']['exact']['doc_id']='changed'
        self.assertEqual(objects[1]['identity']['exact']['doc_id'],'d')

    def test_boundary_windows_and_table_gap_are_explicit(self):
        units=self.material()[:1];units[0]['text']='跨段条目'*2000
        objects=org.split_units(units,{})
        self.assertGreater(len(objects),1)
        self.assertEqual(objects[0]['primary'][-1]['end'],objects[1]['primary'][0]['start'])
        self.assertEqual(objects[0]['supplemental'],objects[1]['primary'])
        units=self.material()[:3];units[1]['gaps']=['table_alignment_unknown']
        objects=org.split_units(units,{})
        self.assertEqual(len(objects),3)
        self.assertIn('table_alignment_unknown',objects[1]['gaps'])

    def test_empty_requires_complete_actual_ranges_and_reason(self):
        item=org.split_units(self.material()[:1],{})[0]
        progress=[dict(primary=True,item_key=item['item_key'],complete=True)]
        sources=[dict(source_ref='s',chunk_id='c0',delivery_window=[0,item['primary'][0]['end']],excerpt='原文')]
        def finish(**extra): return org.finish_section(dict(columns=['条目'],rows=[]),dict(findings=[],needs_manual=False),item=item,sources=sources,reading_progress=progress,**extra)[0]
        self.assertEqual(finish()['completion']['status'],'failed')
        self.assertEqual(finish(no_entries_reason='只有参考文献',checked_ranges=item['primary'])['completion']['status'],'no_entries_declared')
        sources[0]['delivery_window'][1]-=1
        self.assertEqual(finish(no_entries_reason='无条目',checked_ranges=item['primary'])['completion']['reason'],'unread_source')
        from app.services.structured_table_result_service import TableRowAccumulator
        accumulator=TableRowAccumulator();accumulator.section_item=item;accumulator.reads_since_submit=3
        self.assertIsNone(accumulator.before_read('read_skill_kb_section',{}))
        self.assertFalse(accumulator.append(dict(start_row=0,columns=['条目'],rows=[]))['ok'])
        reply=accumulator.append(dict(start_row=0,columns=['条目'],rows=[],no_entries_reason='参考文献',checked_ranges=item['primary']))
        self.assertTrue(reply['ok']);self.assertFalse(reply['read_batch_closed'])

    def test_merge_exact_span_dedup_keeps_distinct_use_and_manual_floor_excel(self):
        objects=org.split_units(self.material()[:2],{},target=1)
        row=dict(cells={'药名':'药甲','用途':'用途一'},basis=[dict(source_ref='s',document_id='d',document_name='资料',page_no=1,quote='逐字原文')],status='已核对依据',review_reasons=[],source_spans=[dict(document_id='d',chunk_id='c0',start=0,end=4)])
        floor=dict(schema_version='evidence_floor/v1',findings=[],needs_manual=False)
        values=[]
        for i,o in enumerate(objects):
            rows=[copy.deepcopy(row)]
            if i:
                other=copy.deepcopy(row);other['cells']['用途']='用途二';other['status']='需人工';other['review_reasons']=['缺口'];rows.append(other)
            values.append(dict(item_index=i,status='success',result=dict(item_key=o['item_key'],child_run_id=f'child{i}',table=dict(columns=['药名','用途'],rows=rows,completion=dict(status='complete')),evidence_floor=floor)))
        merged=org.merge_results(objects,list(reversed(values)))
        self.assertEqual(len(merged['rows']),2)
        self.assertEqual(len(merged['rows'][0]['origins']),2)
        self.assertEqual(merged['rows'][1]['status'],'需人工')
        self.assertTrue(merged['evidence_floor']['needs_manual'])
        from app.services.table_review_export_service import structured_workbook_bytes
        book=load_workbook(BytesIO(structured_workbook_bytes(merged)))
        self.assertIn('逐段完成',book.sheetnames)
        self.assertEqual(book['逐段完成'].max_row,3)
        self.assertIn('逐字原文',book['整理结果'].cell(2,3).value)

    def test_input_seal_rejects_different_object(self):
        result=seal_submission(dict(output='x',output_object={},trace=dict(evidence_floor=dict(schema_version='evidence_floor/v1',findings=[],needs_manual=False))),run_id='child',version={'skill_version_id':'v'},original_input={'item_key':'one'})
        self.assertTrue(verify_submission(result,run_id='child',version_id='v',original_input={'item_key':'one'},check_input=True))
        self.assertFalse(verify_submission(result,run_id='child',version_id='v',original_input={'item_key':'two'},check_input=True))

    def test_cross_boundary_repair_is_bounded_and_retains_primary_ownership(self):
        units=self.material()[:1];units[0]['text']='甲'*5998+'药甲'+'继续推荐'
        objects=org.split_units(units,{})
        item=objects[0]
        previous=dict(result=dict(child_run_id='incomplete',table=dict(completion=dict(reason='boundary_pending'))))
        row=dict(frozen_input_json=json.dumps(item),result_json=json.dumps(previous))
        repair=org.repair_object(row)
        self.assertEqual(repair['primary'],item['primary'])
        self.assertEqual(repair['repair_ranges'],item['primary']+item['supplemental'])
        self.assertEqual(repair['repair_of']['child_run_id'],'incomplete')
        table=dict(columns=['条目'],rows=[dict(cells={'条目':'药甲继续推荐'},status='已核对依据',review_reasons=[],basis=[
            dict(source_ref='primary',document_id='d',page_no=1,quote='药甲'),
            dict(source_ref='next',document_id='d',page_no=1,quote='继续推荐')])])
        sources=[dict(source_ref='primary',chunk_id='c0',excerpt=units[0]['text'][:6000],delivery_window=[0,6000]),
                 dict(source_ref='next',chunk_id='c0',excerpt=units[0]['text'][6000:],delivery_window=[6000,len(units[0]['text'])])]
        floor=dict(findings=[dict(verdict='已核对依据',gap_reasons=[])],needs_manual=False)
        result,_=org.finish_section(table,floor,item=repair,sources=sources,reading_progress=[dict(primary=True,item_key=item['item_key'],complete=True)])
        self.assertEqual(result['completion']['status'],'complete')
        self.assertEqual(result['rows'][0]['source_spans'][0]['start'],5998)
        self.assertEqual(len(result['section']['supplemental_deliveries']),1)
        self.assertEqual(result['section']['repair_of']['child_run_id'],'incomplete')
        # A continuation-only row belongs to the neighboring object's primary.
        table['rows'][0]['basis']=table['rows'][0]['basis'][1:]
        result,_=org.finish_section(table,floor,item=repair,sources=sources,reading_progress=[dict(primary=True,item_key=item['item_key'],complete=True)])
        self.assertEqual(result['completion']['reason'],'boundary_pending')


class SectionPG(unittest.TestCase):
    setUpClass=classmethod(fixture.AuthoringGapsPG.setUpClass.__func__)
    tearDownClass=classmethod(fixture.AuthoringGapsPG.tearDownClass.__func__)
    connection=fixture.AuthoringGapsPG.connection
    setUp=fixture.AuthoringGapsPG.setUp
    guide=fixture.AuthoringGapsPG.guide
    draft=legacy.DocumentOrganizePG.draft
    assets=legacy.DocumentOrganizePG.assets

    def test_create_linked_draft_and_36_page_python_section_loop(self):
        with self.connection() as conn, TemporaryDirectory() as tmp:
            fid,did,child=self.draft(conn,is_admin=False)
            child=conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(child['skill_version_id'],)).fetchone()
            child['system_prompt']=(Path(child['bundle_root_path'])/'SKILL.md').read_text()
            meta=json.loads(child['authoring_meta_json']);entry=meta['document_batch_intent']['entry']
            parent=conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',(entry['version_id'],)).fetchone()
            graph=json.loads(parent['compiled_dsl_json'])
            self.assertTrue(org.qualified_definition(graph))
            self.assertFalse(parent['is_published']);self.assertFalse(child['is_published'])
            with self.assertRaisesRegex(ValueError,'child_publish_required'): org.assert_published_child(conn,graph)
            texts=[f'第{i+1}页：条目{i+1}的原文与推荐。'+('附文'*180) for i in range(36)]
            run,ids=self.assets(conn,fid,did,child,texts=texts,page_start=1)
            conn.execute("UPDATE general_runs SET skill_id=%s,skill_version_id=%s,inputs_json=%s,run_purpose='studio_eval' WHERE run_id=%s",(entry['skill_id'],entry['version_id'],json.dumps({'notes':''}),run));conn.commit()
            # The synthetic projection supplies six reliable chapter paths.
            for i,chunk in enumerate(ids): conn.execute('UPDATE kb_chunks SET section_path_json=%s WHERE kb_chunk_id=%s',(json.dumps(['章'+str(i//6)]),chunk))
            conn.commit()
            from app.services.general_workflow_v2_service import prepare_workflow_v2_run
            _,manifest,_=prepare_workflow_v2_run(conn,parent_skill_id=entry['skill_id'],workflow_definition=graph,user_id=self.user,is_admin=True,skill_version_id=entry['version_id'])
            self.assertEqual(manifest['skills']['organize']['skill_version_id'],child['skill_version_id'])
            objects=org.freeze_document(conn,run_id=run,user_id=self.user,skill_id=entry['skill_id'],is_admin=True)
            self.assertEqual(sum(len(o['primary']) for o in objects),36)
            seen={}
            fail_once=[True];boundary_once=[True];failed_child=[None];call_counts={}
            def model(messages,tools,**kwargs):
                child_id=kwargs['source_context']['source_id']
                call_counts[child_id]=call_counts.get(child_id,0)+1
                self.assertLessEqual(call_counts[child_id],4)
                tool_messages=[m for m in messages if m['role']=='tool']
                # Every new child starts with its own blank history.
                if not tool_messages:
                    self.assertFalse(any(text in m.get('content','') for text in texts for m in messages))
                    return {'tool_calls':[_tool_call('read_skill_kb_section',{})]}
                payload=json.loads(tool_messages[-1]['content'])
                self.assertTrue(payload['ok'],payload)
                self.assertTrue(payload['complete'])
                if payload['results'][0]['page_no']==3 and (fail_once[0] or failed_child[0]==child_id):
                    fail_once[0]=False;failed_child[0]=child_id
                    return {'content':'{"complete":true}','tool_calls':[]}
                selected=[r for r in payload['results'] if 'range_index' in r]
                rows=[dict(cells=dict(zip(COLUMNS,[r['content'].split('：')[1].split('的')[0],'内容','原文未说明','原文未说明',f'《{TITLE}》第{r["page_no"]}页'])),basis=[dict(source_ref=r['source_ref'],quote=r['content'],page_no=r['page_no'])]) for r in selected]
                if selected[0]['page_no']==7 and boundary_once[0]:
                    boundary_once[0]=False
                    rows[0]['basis'][0]['quote']='附文'  # literal but non-unique: boundary pending
                self.assertLessEqual(len(rows),8)
                return {'content':json.dumps(dict(columns=COLUMNS,rows=rows),ensure_ascii=False),'tool_calls':[]}
            def child_run(host,**kwargs):
                child_id=kwargs['run_id_override'];kwargs['options_override']['kb_scope']={'doc_ids':[did]}
                inputs={'input_text':kwargs['input_text'],'options':kwargs['options_override']}
                host.execute('''INSERT INTO general_runs(run_id,status,skill_id,skill_version_id,user_id,options_json,inputs_json,parent_run_id,input_text,created_at,run_purpose)
                    VALUES(%s,'running',%s,%s,%s,%s,%s,%s,%s,'test','studio_eval')''',(child_id,kwargs['skill_id'],child['skill_version_id'],self.user,json.dumps(kwargs['options_override']),json.dumps(inputs),run,kwargs['input_text']));host.commit()
                result=runtime.run_tool_runtime_agent(run_id=child_id,system_prompt=child['system_prompt'],user_input=kwargs['input_text'],bound_files=[],agent_policy={'max_steps':5},version_meta=child,run_tool_context=RunToolContext.from_run(run_id=child_id,user_id=self.user,is_admin=True),host_conn=host)
                host.execute('UPDATE general_runs SET status=%s,output=%s,output_object_json=%s,trace_json=%s WHERE run_id=%s',('success',result['output'],json.dumps(result['output_object']),json.dumps({'agent_trace':result['trace']}),child_id));host.commit()
                seen[child_id]=result
                return {**result,'run_id':child_id}
            cfg=replace(self.settings,storage_root=Path(tmp),sandbox_staged_dir=Path(tmp),feature_general_workflow_v2=True)
            with patch.object(runtime,'get_settings',return_value=cfg),patch('app.core.config.get_settings',return_value=cfg), \
                 patch.object(runtime,'stage_input_files',return_value=Path(tmp)),patch.object(runtime,'cleanup_staged_dir'), \
                 patch('app.services.sandbox_backend_adapter.resolve_effective_backend',return_value='none'), \
                 patch('app.services.sandbox_build_service.get_active_packages_for_prompt',return_value={'python':[],'npm':[]}), \
                 patch('app.services.general_task_service._call_llm_with_tools',side_effect=model), \
                 patch('app.services.general_task_service.run_skill_sync',side_effect=child_run), \
                 patch('app.services.general_agent_runtime_service._get_artifacts_dir',return_value=Path(tmp)/'artifacts'), \
                 patch('app.services.general_workflow_v2_service.resolve_workflow_v2_model',return_value=(None,{})), \
                 patch('app.services.general_workflow_v2_service.record_workflow_v2_run_proof'):
                def execute_workflow():
                    return workflow.execute_general_workflow_v2(conn,parent_skill_id=entry['skill_id'],parent_run_id=run,skill_version_id=entry['version_id'],workflow_definition=graph,workflow_inputs={},input_text='',user_id=self.user,is_admin=True,safe_mode=True,runtime_file_ids=[],run_purpose='studio_eval',conn_factory=self.connection)
                partial=execute_workflow()
                self.assertEqual(partial['status'],'success')
                self.assertFalse(partial.get('error_stage'))
                self.assertEqual(partial['output_object']['completion']['status'],'partial')
                self.assertEqual(len(partial['output_object']['rows']),34)
                self.assertTrue(partial['trace']['evidence_floor']['needs_manual'])
                before=len(seen)
                result=execute_workflow()
                self.assertEqual(len(seen),before+2)  # no completed segment is rerun
                from app.services import workflow_v2_iteration_store as store
                ledger=store.items(conn,run)
                self.assertEqual([r['attempt'] for r in ledger],[1,2,1,2]+[1]*(len(objects)-4))
                repaired=json.loads(ledger[3]['result_json'])['result']['table']['section']
                self.assertIsNotNone(repaired['repair_of'])
                self.assertEqual(len(repaired['supplemental_deliveries']),2)
                first=ledger[0]
                current_child=json.loads(first['result_json'])['child_run']['run_id']
                self.assertEqual(first['child_run_id'],current_child)
                self.assertTrue(json.loads(first['result_json'])['child_run']['trace'])
                self.assertTrue(json.loads(first['attempts_json'])[-1]['trace'])
                call,registry=legacy.DocumentOrganizePG.context(self,conn,child,current_child)
                outside=call({'source_chunk_id':ids[-1]}).payload
                self.assertTrue(outside['ok']);self.assertFalse(outside['reading_progress']['primary'])
                self.assertLessEqual(outside['delivered_chars'],2000)
                self.assertTrue(call({}).payload['complete'])
                active,error=org.read_access(conn,run,self.user);self.assertTrue(active);self.assertIsNone(error)
                conn.execute('UPDATE kb_documents SET active_retrieval_projection_id=NULL WHERE doc_id=%s',(did,));conn.commit()
                with self.assertRaises(org.SectionIdentityError): call({})
                self.assertIsNone(org.read_access(conn,run,self.user)[1])
                self.assertEqual(org.execution_access(conn,run,self.user)[1],'DOCUMENT_SECTION_SOURCE_CHANGED_OR_UNAVAILABLE')
                conn.execute('UPDATE kb_documents SET active_retrieval_projection_id=%s WHERE doc_id=%s',(objects[0]['identity']['exact']['active_projection_id'],did));conn.commit()
            self.assertEqual(result['status'],'success',result)
            table=result['output_object']
            self.assertEqual(len(table['rows']),36,table)
            self.assertEqual(table['completion']['status'],'complete',table)
            self.assertEqual(len(seen),len(objects)+2)
            self.assertTrue(all(r['status']=='已核对依据' for r in table['rows']))
            self.assertEqual(len(result['artifacts']),1)
            book=load_workbook(result['artifacts'][0]['stored_path'])
            self.assertEqual(book['整理结果'].max_row,37)
            self.assertEqual(book['逐段完成'].max_row,len(objects)+1)

    def test_quota_stops_admission_refunds_attempt_and_resume_excludes_pause(self):
        from app.services import workflow_v2_iteration_store as store
        from app.services.user_table_review import execute_items
        from app.services import general_task_service as tasks
        from app.llm.provider_quota import ProviderQuotaExhausted
        from datetime import datetime,timezone,timedelta
        with self.connection() as conn:
            fid,did,child=self.draft(conn,is_admin=False)
            persisted=conn.execute('SELECT authoring_meta_json FROM skill_versions WHERE skill_version_id=%s',(child['skill_version_id'],)).fetchone()
            entry=json.loads(persisted['authoring_meta_json'])['document_batch_intent']['entry']
            run,_=self.assets(conn,fid,did,child)
            conn.execute('UPDATE general_runs SET skill_id=%s,skill_version_id=%s WHERE run_id=%s',(entry['skill_id'],entry['version_id'],run));conn.commit()
            objects=org.freeze_document(conn,run_id=run,user_id=self.user,skill_id=entry['skill_id'],is_admin=True)
            self.assertGreater(len(objects),1)
            for i,obj in enumerate(objects): store.insert_table(conn,run,i,obj,profile=org.PROFILE,iteration_node_id=org.ITERATION_ID)
            started=datetime.now(timezone.utc).isoformat()
            marker=dict(material_hash=org.digest(objects),inputs={},skills={},started_at=started,budget_seconds=5000)
            conn.execute('UPDATE general_runs SET inputs_json=%s WHERE run_id=%s',(json.dumps({'_document_sections':marker}),run));conn.commit()
            graph=org.definition(child['skill_id'],child['skill_version_id'])
            # One-slot probe makes the "no subsequent admission" observation deterministic;
            # the 36-page real V2 test exercises the production three-slot composition.
            graph['nodes'][2]['config']['max_concurrency']=1
            ctx=SimpleNamespace(conn_factory=self.connection,parent_run_id=run,check_budget=lambda:None,
                document_section_definition=graph,llm_invoke_factory=None,cancel_probe=None,table_journal_drain=None)
            called=[]
            def quota(index,context):
                called.append(index)
                raise ProviderQuotaExhausted()
            with self.assertRaises(ProviderQuotaExhausted):
                execute_items(ctx,quota,definition=graph,iteration_id=org.ITERATION_ID)
            self.assertEqual(called,[0])
            self.assertTrue(all(r['attempt']==0 and r['status']=='pending' for r in store.items(conn,run)))
            inputs=json.loads(conn.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s',(run,)).fetchone()['inputs_json'])
            self.assertIn('quota_paused_at',inputs['_document_sections'])
            inputs['_document_sections']['quota_paused_at']=(datetime.now(timezone.utc)-timedelta(seconds=60)).isoformat()
            conn.execute("UPDATE general_runs SET status='failed',inputs_json=%s WHERE run_id=%s",(json.dumps(inputs),run));conn.commit()
            with patch.object(tasks,'_ensure_skill_runs_create_accept'),patch.object(tasks._EXECUTOR,'submit') as submit:
                reply=org.continue_sections(conn,run,user_id=self.user)
                self.assertEqual(reply['status'],'queued');submit.assert_called_once()
            marker=json.loads(conn.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s',(run,)).fetchone()['inputs_json'])['_document_sections']
            self.assertNotIn('quota_paused_at',marker)
            self.assertGreaterEqual((datetime.fromisoformat(marker['started_at'])-datetime.fromisoformat(started)).total_seconds(),60)
