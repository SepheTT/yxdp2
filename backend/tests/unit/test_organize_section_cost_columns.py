"""#763: bounded original delivery, frozen columns, partial rows and preview cancel."""
from tests.support import test_env  # noqa: F401
import copy
import json
import unittest
from collections import Counter
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from fastapi import HTTPException

from app.services import document_section_organize as org
from app.services import deep_agent_tool_runtime_service as runtime
from app.services import workflow_v2_iteration_store as store
from app.services.tool_runtime.run_tool_context import RunToolContext
from app.services.material_blocks.run_budget import estimate_tokens
from app.api.v1.skill_test import _cancel_saved_version_preview_run
from tests.unit import test_authoring_gaps_batch1 as fixture
from tests.unit import test_document_organize_route as legacy
from tests.unit.test_deep_agent_runtime import _tool_call

COLUMNS = legacy.COLUMNS


class SectionCostPG(unittest.TestCase):
    setUpClass = classmethod(fixture.AuthoringGapsPG.setUpClass.__func__)
    tearDownClass = classmethod(fixture.AuthoringGapsPG.tearDownClass.__func__)
    connection = fixture.AuthoringGapsPG.connection
    setUp = fixture.AuthoringGapsPG.setUp
    guide = fixture.AuthoringGapsPG.guide
    draft = legacy.DocumentOrganizePG.draft
    assets = legacy.DocumentOrganizePG.assets

    def launch(self, conn):
        fid, did, version = self.draft(conn)
        version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (version['skill_version_id'],)).fetchone()
        version['system_prompt'] = (Path(version['bundle_root_path'])/'SKILL.md').read_text()
        parent = json.loads(version['authoring_meta_json'])['document_batch_intent']['entry']
        texts = [f'条目{i:02d}：合成药推荐原文。'+('内容'*30) for i in range(48)]
        run, ids = self.assets(conn, fid, did, version, texts=texts, page_start=1)
        conn.execute('UPDATE kb_chunks SET page_no=1 WHERE doc_id=%s', (did,))
        conn.execute('UPDATE retrieval_chunks SET page_no=1 WHERE doc_id=%s', (did,))
        conn.execute('UPDATE document_blocks SET page_no=1 WHERE parse_run_id=(SELECT active_parse_run_id FROM kb_documents WHERE doc_id=%s)', (did,))
        conn.execute('UPDATE general_runs SET skill_id=%s,skill_version_id=%s WHERE run_id=%s', (parent['skill_id'],parent['version_id'],run))
        conn.commit()
        items = org.freeze_document(conn,run_id=run,user_id=self.user,skill_id=parent['skill_id'],is_admin=True)
        self.assertEqual(len(items),1)
        self.assertEqual(len(items[0]['primary']),48)
        store.insert_table(conn,run,0,items[0],profile=org.PROFILE,iteration_node_id=org.ITERATION_ID)
        child = run+'-child'
        options = {'_document_section':items[0],'kb_scope':{'doc_ids':[did]}}
        conn.execute('UPDATE general_runs SET inputs_json=%s WHERE run_id=%s', (json.dumps({'_document_sections':{'columns':COLUMNS}}),run))
        conn.execute('''INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,status,input_text,
            parent_run_id,options_json,inputs_json,run_purpose,created_at) VALUES(%s,%s,%s,%s,'running','',%s,%s,%s,'studio_eval','test')''',
            (child,version['skill_id'],version['skill_version_id'],self.user,run,json.dumps(options),json.dumps({'input_text':'','options':options})))
        conn.commit()
        row = store.items(conn,run)[0]
        store.update_table(conn,row,status='running',retry=True,result={'child_run':{'run_id':child}})
        return version,run,child,items[0],texts

    def execute(self, conn, version, child, model):
        with TemporaryDirectory() as tmp:
            cfg=replace(self.settings,storage_root=Path(tmp),sandbox_staged_dir=Path(tmp))
            with patch.object(runtime,'get_settings',return_value=cfg),patch.object(runtime,'stage_input_files',return_value=Path(tmp)), \
                 patch.object(runtime,'cleanup_staged_dir'),patch('app.services.sandbox_backend_adapter.resolve_effective_backend',return_value='none'), \
                 patch('app.services.general_task_service._call_llm_with_tools',side_effect=model), \
                 patch('app.services.general_agent_runtime_service._get_artifacts_dir',return_value=Path(tmp)/'artifacts'):
                return runtime.run_tool_runtime_agent(run_id=child,system_prompt=version['system_prompt'],user_input='整理本段',
                    bound_files=[],agent_policy={'max_steps':30},version_meta=version,host_conn=conn,
                    run_tool_context=RunToolContext.from_run(run_id=child,user_id=self.user,is_admin=True))

    def test_48_units_delivered_once_columns_repaired_and_two_calls(self):
        with self.connection() as conn:
            version,run,child,item,texts=self.launch(conn)
            seen=[]
            def model(messages,tools,**kwargs):
                seen.append(copy.deepcopy(messages))
                payload=json.loads(next(m['content'] for m in messages if m['role']=='tool' and m['tool_call_id']=='host-section'))
                self.assertEqual([r['content'] for r in payload['results']],texts)
                self.assertTrue(payload['complete']);self.assertIsNone(payload['continuation'])
                self.assertNotIn('unmapped_units',messages[0]['content'])
                self.assertEqual({t['function']['name'] for t in tools},{'read_skill_kb_section','append_table_rows'})
                hit=payload['results'][0]
                columns=['整理内容'] if len(seen)==1 else COLUMNS
                row={'cells':dict.fromkeys(columns,'原文未说明'),'basis':[dict(source_ref=hit['source_ref'],quote=hit['content'],page_no=1)]}
                if len(seen)==2:
                    repair=json.loads(messages[-1]['content'])
                    self.assertEqual(repair['expected_columns'],COLUMNS)
                    self.assertEqual(repair['error'],'columns_mismatch')
                    self.assertTrue(repair['issues'][0]['fix'])
                return {'content':json.dumps(dict(columns=columns,rows=[row]),ensure_ascii=False),'tool_calls':[]}
            result=self.execute(conn,version,child,model)
            self.assertEqual(result['output_object']['columns'],COLUMNS)
            self.assertEqual(result['output_object']['completion']['status'],'complete')
            self.assertEqual(len(seen),2)
            tokens=sum(estimate_tokens({'messages':m}) for m in seen)
            self.assertLess(tokens,20000)  # baseline item 0: 255480 actual prompt tokens
            print(f'#763 synthetic: 48 units, 2 calls, estimated message tokens={tokens}',flush=True)

    def test_no_progress_preserves_submitted_rows_and_records_partial(self):
        with self.connection() as conn:
            version,run,child,item,texts=self.launch(conn)
            calls=[]
            def model(messages,tools,**kwargs):
                calls.append(1)
                payload=json.loads(next(m['content'] for m in messages if m['role']=='tool' and m['tool_call_id']=='host-section'))
                hit=payload['results'][0]
                if len(calls)==1:
                    return {'tool_calls':[_tool_call('append_table_rows',dict(start_row=0,columns=COLUMNS,rows=[
                        dict(cells=dict.fromkeys(COLUMNS,'原文未说明'),basis=[dict(source_ref=hit['source_ref'],quote=hit['content'],page_no=1)])]))]}
                return {'content':'继续思考','tool_calls':[]}
            result=self.execute(conn,version,child,model)
            table=result['output_object']
            # One accepted batch, then two replies without accepted progress.
            # The retired four-call allowance must not drive this closeout.
            self.assertEqual(len(calls),3)
            self.assertEqual(len(table['rows']),1)
            self.assertEqual(table['completion']['status'],'partial')
            self.assertEqual(table['completion']['reason'],'submission_no_progress')
            state,code,reason=org.section_outcome(table)
            self.assertEqual(state,'pending');self.assertTrue(code);self.assertTrue(reason)
            row=store.items(conn,run)[0]
            saved=store.update_table(conn,row,status=state,result={'result':{'table':table}},error_code=code,safe_reason=reason)
            self.assertEqual(saved['status'],'pending')
            self.assertEqual(json.loads(saved['attempts_json'])[-1]['error_code'],code)

    def test_call_cap_preserves_submitted_rows_and_records_partial(self):
        from app.services.tool_loop_budget import ACTIVE_TOOL_LOOP_BUDGET
        with self.connection() as conn:
            version,run,child,item,texts=self.launch(conn)
            calls=[]
            def model(messages,tools,**kwargs):
                calls.append(1)
                # A real finite attempt cap, including its reserved closing
                # attempt. Every paid response makes accepted row progress.
                ACTIVE_TOOL_LOOP_BUDGET.get().max_attempts = 5
                payload=json.loads(next(m['content'] for m in messages if m.get('tool_call_id')=='host-section'))
                hit=payload['results'][0]
                return dict(tool_calls=[_tool_call('append_table_rows',dict(start_row=len(calls)-1,
                    columns=COLUMNS,rows=[dict(cells=dict.fromkeys(COLUMNS,'原文未说明'),
                        basis=[dict(source_ref=hit['source_ref'],quote=hit['content'],page_no=1)])]))])
            result=self.execute(conn,version,child,model)
            table=result['output_object']
            self.assertEqual(len(calls),4)
            self.assertEqual(len(table['rows']),4)
            self.assertTrue(all(row['status']=='已核对依据' for row in table['rows']))
            self.assertEqual(table['completion']['status'],'partial')
            self.assertEqual(table['completion']['reason'],'model_attempt_cap')
            self.assertEqual(org.section_outcome(table)[0],'pending')
            saved=store.update_table(conn,store.items(conn,run)[0],status='pending',result={'result':{'table':table}},
                error_code='document_section_model_attempt_cap',safe_reason=org.section_outcome(table)[2])
            self.assertEqual(len(json.loads(saved['result_json'])['result']['table']['rows']),4)
            self.assertEqual(json.loads(saved['attempts_json'])[-1]['error_code'],'document_section_model_attempt_cap')

    def test_normal_append_then_ack_completes_in_two_calls(self):
        with self.connection() as conn:
            version,run,child,item,texts=self.launch(conn)
            calls=[]
            def model(messages,tools,**kwargs):
                calls.append(1)
                if len(calls)==2:
                    return dict(content='{"complete":true}',tool_calls=[])
                hit=json.loads(next(m['content'] for m in messages if m['role']=='tool'))['results'][0]
                return dict(tool_calls=[_tool_call('append_table_rows',dict(start_row=0,columns=COLUMNS,rows=[
                    dict(cells=dict.fromkeys(COLUMNS,'原文未说明'),basis=[dict(source_ref=hit['source_ref'],quote=hit['content'],page_no=1)])]))])
            result=self.execute(conn,version,child,model)
            self.assertEqual(len(calls),2)
            self.assertEqual(org.section_outcome(result['output_object']),('success',None,None))
            self.assertEqual(result['output_object']['rows'][0]['status'],'已核对依据')

    def test_final_json_replay_after_append_does_not_duplicate_or_fail(self):
        with self.connection() as conn:
            version,run,child,item,texts=self.launch(conn)
            calls=[]
            def model(messages,tools,**kwargs):
                calls.append(1)
                hit=json.loads(next(m['content'] for m in messages if m['role']=='tool'))['results'][0]
                args=dict(start_row=0,columns=COLUMNS,rows=[dict(cells=dict.fromkeys(COLUMNS,'原文未说明'),
                    basis=[dict(source_ref=hit['source_ref'],quote=hit['content'],page_no=1)])])
                if len(calls)==1:
                    return dict(tool_calls=[_tool_call('append_table_rows',args)])
                args.pop('start_row')
                return dict(content=json.dumps(args),tool_calls=[])
            result=self.execute(conn,version,child,model)
            self.assertEqual(len(calls),2)
            self.assertEqual(len(result['output_object']['rows']),1)
            self.assertEqual(org.section_outcome(result['output_object']),('success',None,None))

    def test_explicit_no_entries_and_failed_empty_are_distinct(self):
        with self.connection() as conn:
            version,run,child,item,texts=self.launch(conn)
            result=self.execute(conn,version,child,lambda *a,**kw:dict(content=json.dumps(dict(columns=COLUMNS,rows=[],
                no_entries_reason='本段仅为目录',checked_ranges=[dict(range_index=i) for i in range(len(item['primary']))])),tool_calls=[]))
            self.assertEqual(result['output_object']['completion']['status'],'no_entries_declared')
            self.assertEqual(org.section_outcome(result['output_object']),('success',None,None))
            failed=org.section_outcome({'rows':[],'completion':{'status':'failed','reason':'protocol_error'}})
            self.assertEqual(failed[0],'failed');self.assertTrue(failed[1]);self.assertTrue(failed[2])

    def test_preview_cancel_owner_admin_and_descendant(self):
        with self.connection() as conn:
            version,run,child,*_=self.launch(conn)
            with self.assertRaises(HTTPException) as denied:
                _cancel_saved_version_preview_run(conn,run,user_id='other',is_admin=False)
            self.assertEqual(denied.exception.status_code,404)
            self.assertIsNone(conn.execute('SELECT cancel_requested_at FROM general_runs WHERE run_id=%s',(child,)).fetchone()['cancel_requested_at'])
            for actor,admin in [(self.user,False),('administrator',True)]:
                reply=_cancel_saved_version_preview_run(conn,run,user_id=actor,is_admin=admin)
                self.assertTrue(reply['cancel_requested'])
            rows=conn.execute('SELECT status,ended_at,cancel_requested_at FROM general_runs WHERE run_id=ANY(%s)',([run,child],)).fetchall()
            self.assertTrue(all(r['status']=='running' and r['ended_at'] is None and r['cancel_requested_at'] for r in rows))


class SectionCostContracts(unittest.TestCase):
    def test_columns_copied_from_immutable_legacy_requirement_or_explicit_declaration(self):
        cols=['药名','超说明书类型','具体内容','推荐用法','证据等级/推荐强度','原文页码']
        version={'authoring_meta_json':json.dumps({'brief':{'raw_text':'按原文顺序列出：'+ '、'.join(cols)+'。未说明写原文未说明。'}})}
        self.assertEqual(org.declared_columns(version),cols)
        with self.assertRaisesRegex(ValueError,'columns_required'):
            org.declared_columns({'authoring_meta_json':'{}'})
        with self.assertRaisesRegex(ValueError,'columns_required'):
            org.declared_columns({'authoring_meta_json':json.dumps({'document_batch_intent':{'columns':['甲','甲']}})})

    def test_estimate_available_before_any_child_model_and_no_invented_price(self):
        estimate=org.estimate_work([{'primary':[{'start':0,'end':3500}]}]*50)
        self.assertEqual((estimate['section_count'],estimate['calls_min'],estimate['calls_max']),(50,100,200))
        self.assertEqual(estimate['primary_chars'],175000)
        self.assertIsNone(estimate['monetary_cost'])
        table=org.merge_results([dict(item_key='x',pages=[1],section_path=[],gaps=[])],[],frozen_columns=COLUMNS)
        self.assertEqual(table['columns'],COLUMNS)
