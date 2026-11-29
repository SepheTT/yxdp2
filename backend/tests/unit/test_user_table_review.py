"""Generic route contracts: synthetic files, real isolated PG, mocked model only."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from io import BytesIO
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import json
import uuid
import time
from openpyxl import Workbook, load_workbook
from app.services import user_table_review as table
from app.services.table_prescription_material import prepare_table_prescriptions, TableMaterialError
from app.services.table_review_entry_service import inspect_table
from app.services.table_review_result_contract import bind_guideline_delivery, TableReviewProtocolError
from app.services.general_workflow_v2_executors import WorkflowReceiptRegistry, ExecutionContext, ValueResolver, RuntimeValue, exec_knowledge_retrieval, exec_llm
from app.services.general_workflow_v2_service import validate_general_workflow_v2_definition
from app.services.table_review_export_service import workbook_bytes
from tests.unit import test_patient_record_api as pg_fixture


def response(verdict='不合理',basis=(),**fields):
    return {'result_json':json.dumps({'findings':[dict(verdict=verdict,reason='用户检查说明',basis=list(basis),**fields)]},ensure_ascii=False)}


class GenericTableTests(TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'table.csv'
        self.path.write_text('订单,项目,价格\nx,a,1\ny,b,2\nx,c,3\n,z,4\n',encoding='utf-8')
        self.registry=WorkflowReceiptRegistry(run_id='run',request_id='item')
        self.receipt=self.registry.mint(document_id='doc',document_name='用户依据',usage='formal_evidence',runtime_owner='workflow',
            chunk_id='chunk',page_no=1,parse_run_id='parse',projection_id='projection',excerpt='价格应为三元。未交付尾段。',origin_run_id='run')
        self.obj={'item_key':'item','gaps':[]}
        self.delivery=bind_guideline_delivery(registry=self.registry,run_id='run',item_key='item',source_ref=self.receipt.source_ref,
            delivered_text='价格应为三元。',allowed_document_ids=frozenset({'doc'}))
    def parse(self,**kw):
        return prepare_table_prescriptions(self.path,file_id='file',sheet='CSV',header_rows=[1],data_start_row=2,
            column_mapping={'订单':'A','项目':'B','价格':'C'},**kw)
    def validate(self,r,**kw):
        return table.validate_result(self.obj,r,registry=self.registry,run_id='run',deliveries=kw.get('deliveries',(self.delivery,)))
    def test_compile_with_and_without_bound_documents(self):
        for refs in ([],[{'kind':'document','id':'doc'}]):
            graph=table.definition('按用户口径核对价格',refs)
            self.assertTrue(table.qualified_definition(graph))
            status,messages,_=validate_general_workflow_v2_definition(workflow_definition=graph)
            self.assertEqual(status,'pass',messages)
    def test_admission_refuses_bypass_mutations(self):
        graph=table.definition('核对')
        for mutation in ('gate','mode','concurrency','output'):
            g=deepcopy(graph)
            if mutation=='gate': g['nodes'][2]['config']['body']['nodes'].pop()
            if mutation=='mode': g['nodes'][1]['config'].pop('mode')
            if mutation=='concurrency': g['nodes'][2]['config']['max_concurrency']=9
            if mutation=='output': g['nodes'][2]['config']['body']['output_ref']['node_id']='judge'
            self.assertFalse(table.qualified_definition(g))
            self.assertNotEqual(validate_general_workflow_v2_definition(workflow_definition=g)[0],'pass')
    def test_publish_requires_current_full_proof_and_uses_ordinary_route(self):
        from app.services import general_workflow_v2_service as service
        from tests.unit.test_workflow_v2_publish_proof import _proof, _run_row, _assert_publish
        graph=table.definition('用户说明'); graph['frozen_dependencies']={}
        snapshot={'used':True,'model_id':'synthetic-ordinary-route'}
        with patch.object(service,'resolve_workflow_v2_model',return_value=(None,snapshot)) as ordinary:
            _assert_publish(graph,[_run_row(_proof(graph,resolved_model_snapshot=snapshot))])
            self.assertEqual(ordinary.call_count,1)
            for proof in (_proof(graph,resolved_model_snapshot=snapshot,test_scope='selected_step'),_proof(graph,resolved_model_snapshot={'used':False})):
                with self.assertRaises(ValueError): _assert_publish(graph,[_run_row(proof)])
            with self.assertRaises(ValueError): _assert_publish(graph,[])

    def test_library_editor_allows_user_table_and_keeps_legacy_fixed_readonly(self):
        from app.services.capability_library_service import _workflow_requires_fixed_view
        self.assertFalse(_workflow_requires_fixed_view({'compiled_dsl':table.definition('用户说明')}))
        self.assertTrue(_workflow_requires_fixed_view({'compiled_dsl':{'nodes':[{'type':'table_prepare','config':{}}]}}))

    def test_brief_cannot_drop_selected_resources_or_collection_scopes(self):
        from app.services.skill_brief import choice_errors
        brief={'choices':{'object':'table','source':'bound'},'collection_refs':[{'collection_id':'collection'}],
               'resource_refs':[{'file_id':'reference','role':'reference'}]}
        candidate={'object_type':'workflow','workflow_spec':{'workflow_definition':table.definition('用户说明',[{'kind':'collection','id':'collection'}])},'resources':brief['resource_refs']}
        self.assertEqual(choice_errors(brief,candidate),[])
        candidate['resources']=[]; self.assertIn('brief_source_not_connected',choice_errors(brief,candidate))
        candidate['resources']=brief['resource_refs']; candidate['workflow_spec']['workflow_definition']=table.definition('用户说明')
        self.assertIn('brief_source_not_connected',choice_errors(brief,candidate))

    def test_csv_group_user_key_across_noncontiguous_rows_blank_separate(self):
        objects=self.parse(group_key_field='订单')['objects']
        self.assertEqual([o['row_indices'] for o in objects],[[2,4],[3],[5]])
        self.assertEqual(objects[0]['rows'][1]['fields']['项目'],'c')
        self.assertEqual(objects[2]['gaps'][0]['reason'],'group_key_missing')
        self.assertNotIn('ppi_medication_ids',objects[0])
    def test_no_group_key_is_one_object_per_row(self):
        self.assertEqual(len(self.parse()['objects']),4)
    def test_xlsx_merged_key_and_source_anchor(self):
        self.path=Path(self.tmp.name)/'table.xlsx'; wb=Workbook(); ws=wb.active; ws.title='CSV'
        for row in [['订单','项目','价格'],['x','a',1],[None,'b',2]]: ws.append(row)
        ws.merge_cells('A2:A3'); wb.save(self.path); wb.close()
        obj=self.parse(group_key_field='订单')['objects'][0]
        self.assertEqual(obj['row_indices'],[2,3])
        ref=next(r for r in obj['cell_refs'].values() if r['coordinate']=='A3')
        self.assertEqual(ref['anchor'],'A2')
    def test_formula_and_invalid_key_refused(self):
        with self.assertRaises(TableMaterialError): self.parse(group_key_field='不存在')
        self.path=Path(self.tmp.name)/'formula.xlsx'; wb=Workbook(); ws=wb.active; ws.title='CSV'
        ws.append(['订单','项目','价格']); ws.append(['x','a','=1+1']); wb.save(self.path); wb.close()
        with self.assertRaises(TableMaterialError): self.parse()
    def test_inspection_exposes_user_columns_not_prescription_fields(self):
        view=inspect_table(self.path)
        self.assertEqual(view['fields'],{'订单':'订单','项目':'项目','价格':'价格'})
        self.assertEqual(view['mapping']['mapping_version'],'user-table-coordinates/v1')
    def test_no_basis_hard_claim_downgrades(self):
        self.assertEqual(self.validate(response())['verdict'],'需人工')
    def test_real_delivered_quote_allows_negative(self):
        r=self.validate(response(basis=[{'source_ref':self.receipt.source_ref,'quote':'价格应为三元'}],核对项='价格'))
        self.assertEqual(r['verdict'],'不合理'); self.assertEqual(r['findings'][0]['核对项'],'价格')
    def test_fabricated_quote_tail_foreign_ref_or_item_downgrades(self):
        for ref,quote,deliveries in [(self.receipt.source_ref,'伪造', (self.delivery,)),(self.receipt.source_ref,'未交付尾段',(self.delivery,)),
                                    ('foreign','价格应为三元',(self.delivery,)),(self.receipt.source_ref,'价格应为三元',())]:
            r=self.validate(response(basis=[{'source_ref':ref,'quote':quote}]),deliveries=deliveries)
            self.assertEqual(r['verdict'],'需人工'); self.assertEqual(r['findings'][0]['basis'],[])
    def test_uncertainty_and_missing_key_force_manual(self):
        self.assertEqual(self.validate(response(verdict='有问题'))['verdict'],'需人工')
        self.obj['gaps']=[{'reason':'group_key_missing'}]
        self.assertEqual(self.validate(response(verdict='合理'))['verdict'],'需人工')
    def test_empty_findings_cannot_be_all_normal(self):
        with self.assertRaises(ValueError): self.validate({'result_json':'{"findings":[]}'})
    def test_export_dynamic_fields_and_formula_safe(self):
        result=self.validate(response(verdict='合理',用户列='=1+1'))
        data=workbook_bytes({'kind':table.PROFILE,'counts':{'total':1,'合理':1},'items':[dict(item_index=0,
            row_indices=[2],group_key='x',status='合理',result=result,tool_calls=[],deliveries=[])]})
        wb=load_workbook(BytesIO(data)); ws=wb['点评结果']; headers=[c.value for c in ws[1]]
        self.assertNotIn('PPI',str(headers))
        self.assertIn('用户列', ''.join(str(c.value) for row in wb['技术明细'] for c in row))
        for sheet in wb:
            for row in sheet:
                self.assertTrue(all(c.data_type != 'f' for c in row))
        wb.close()
    def test_file_input_catalog_and_brief_route(self):
        from app.services.runtime_capability_catalog_service import build_runtime_capability_catalog
        from app.services.skill_brief import make_brief,options_from_catalog
        from app.core.config import get_settings
        get_settings.cache_clear()
        with patch.dict('os.environ',{'FEATURE_GENERAL_WORKFLOW_V2':'true','FEATURE_GENERAL_ENGINE':'true'}):
            get_settings.cache_clear()
            catalog=build_runtime_capability_catalog(role='admin',include_resources=False)
        get_settings.cache_clear()
        self.assertTrue(next(o for o in options_from_catalog(catalog)['objects'] if o['id']=='table')['available'])
        catalog['table_children']=[dict(skill_id='reviewer',skill_version_id='v1',display_name='单对象核对')]
        b=make_brief('核对价格',dict(object='table',source='runtime',result='json',multiple_steps=False,batch_child={'skill_id':'reviewer','skill_version_id':'v1'}),catalog)
        self.assertFalse(b['platform_gaps']); self.assertEqual(b['route']['object_type'],'workflow')


class GenericTablePG(TestCase):
    setUpClass=classmethod(pg_fixture.PatientRecordApiTests.setUpClass.__func__)
    tearDownClass=classmethod(pg_fixture.PatientRecordApiTests.tearDownClass.__func__)
    connection=pg_fixture.PatientRecordApiTests.connection
    def setUp(self):
        self.run_id=uuid.uuid4().hex; self.user=uuid.uuid4().hex; self.sid=uuid.uuid4().hex
        self.tmp=TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'table.csv'; self.path.write_text('组,值\nx,1\nx,2\ny,3\n')
        self.mapping=dict(sheet='CSV',header_rows=[1],data_start_row=2,column_mapping={'组':'A','值':'B'},group_key_field='组',mapping_version='user-table-coordinates/v1')
        self.inputs={'file':'file','mapping':json.dumps(self.mapping)}
        with self.connection() as conn:
            conn.execute("INSERT INTO users(user_id,username,password_hash,role,created_at,updated_at) VALUES(%s,%s,'test','member','test','test')",(self.user,self.user))
            conn.execute("INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,applicable_review_type,status,created_at,updated_at) VALUES(%s,'table',%s,'general','general','published','test','test')",(self.sid,self.sid))
            conn.execute("INSERT INTO skill_versions(skill_version_id,skill_id,version_label,created_at) VALUES(%s,%s,'v1','test')",(self.sid,self.sid))
            conn.execute("INSERT INTO general_runs(run_id,skill_id,skill_version_id,user_id,input_text,status,created_at,inputs_json) VALUES(%s,%s,%s,%s,'','running','test','{}')",(self.run_id,self.sid,self.sid,self.user))
        self.enterContext(patch('app.services.table_review_entry_service.file_path',return_value=self.path))
        self.ctx=ExecutionContext(parent_skill_id=self.sid,parent_run_id=self.run_id,user_id=self.user,is_admin=False,
            run_purpose='studio_eval',safe_mode=False,lifecycle_enforcement='enforce',registry=WorkflowReceiptRegistry(run_id=self.run_id,request_id='run'),
            manifest={},runtime_file_ids=['file'],runtime_files=[],workflow_inputs=self.inputs,input_text='',runtime_options={},
            conn_factory=self.connection,user_table_definition=table.definition('用户口径'),deadline=time.monotonic()+1000)
    def test_prepare_execute_mock_persist_summary_export(self):
        from app.services.general_workflow_v2_executors import exec_table_review_result
        prepared=table.prepare(self.ctx,self.inputs); objects=prepared.outputs['items'].value
        calls=[]
        def callback(index,ctx):
            calls.append(index)
            obj=objects[index]['object']; graph=ctx.user_table_definition['nodes'][2]['config']['body']['nodes']
            resolver=ValueResolver({},iteration_vars={'item':RuntimeValue(objects[index])})
            def model(**kwargs):
                self.assertIn('用户口径',kwargs['user_message']); self.assertIn(obj['item_key'],kwargs['user_message'])
                return json.dumps(response('不合理' if index==0 else '合理'))
            ctx.llm_invoke=model
            judge=exec_llm(ctx,graph[0],resolver); resolver.outputs['judge']=judge.outputs
            result=exec_table_review_result(ctx,graph[1],resolver).outputs['object'].value
            return index,result,frozenset(),{}
        values=table.execute_items(self.ctx,callback)
        self.assertEqual(sorted(calls),[0,1]);  # items run concurrently; results stay in item order
        self.assertEqual([v['result']['verdict'] for v in values],['需人工','合理'])
        with self.connection() as conn:
            summary=table.summary(conn,self.run_id,user_id=self.user)
            self.assertEqual(summary['counts'],{'total':2,'需人工':1,'合理':1})
            self.assertEqual(len(summary['items']),2); self.assertGreater(len(workbook_bytes(summary)),100)
            self.assertEqual(summary['items'][0]['rows'], objects[0]['object']['rows'])
            wb = load_workbook(BytesIO(workbook_bytes(summary)))
            audit = ''.join(str(c.value) for row in wb['技术明细'] for c in row)
            self.assertIn('"组": "x", "值": "1"', audit)
            self.assertIn('"组": "x", "值": "2"', audit)
            wb.close()
    def test_full_v2_coordinator_calls_per_object(self):
        from tests.support.workflow_v2_graphs import workflow_v2_harness,run
        from app.services.general_workflow_v2_service import workflow_v2_hashes
        graph=table.definition('用户口径')
        with workflow_v2_harness(model_snapshot={'mode':'mock'}) as h, patch('app.services.general_workflow_v2_service.prepare_workflow_v2_run',return_value=(graph,{},workflow_v2_hashes(graph))),patch('app.services.general_task_service._call_llm_raw',return_value=json.dumps(response('合理'))) as model:
            result=run(h,graph,parent_skill_id=self.sid,parent_run_id=self.run_id,user_id=self.user,workflow_inputs=self.inputs,conn_factory=self.connection,runtime_file_ids=['file'],runtime_files=[{'file_id':'file','stored_path':str(self.path)}])
        self.assertIsNone(result['error'],result)
        self.assertEqual(model.call_count,2)
        self.assertEqual(len(result['output_object']['reports']),2)

    def test_aliased_real_headers_reach_a_matching_full_workflow_proof(self):
        from app.core.database import dumps_json
        from app.services.authoring_workspace_table import InputPolicy
        from app.services.fixed_batch_authoring import table_execution_settings
        from app.services.general_workflow_v2_service import match_workflow_v2_proof_runs, workflow_v2_hashes
        from app.services.general_workflow_v2_studio_projection import read_workflow_v2_draft
        from app.services.table_review_entry_service import inspect_table, preview
        from tests.support.workflow_v2_graphs import workflow_v2_harness, run

        self.path.write_text('业务号,实际列\n甲,2\n甲,3\n', encoding='utf-8')
        policy = InputPolicy(grouping='group', group_key_field='组号', group_continuation='previous',
                             check_fields={'quantity': ['应查数量']}).model_dump(mode='json', exclude_none=True)
        schema = dict(table_input_policy=policy, batch_report={'requirement': ''})
        frozen = dict(batch_execution_settings=table_execution_settings({'output_schema': schema}),
                      batch_grouping='group', batch_report=schema['batch_report'])
        graph = table.definition('核对数量')
        write = 'app.services.general_workflow_v2_service'
        inspected = inspect_table(self.path)['mapping']
        mapping = {**inspected, 'column_mapping': {'组号': 'A', '应查数量': 'B'},
                   'group_key_field': '组号', 'group_continuation': 'previous'}
        inputs = {'file': 'file', 'mapping': json.dumps(mapping)}
        with self.connection() as conn:
            conn.execute('UPDATE skills SET owner_user_id=%s WHERE skill_id=%s', (self.user, self.sid))
            conn.execute('UPDATE skill_versions SET compiled_dsl_json=%s,output_schema_json=%s WHERE skill_version_id=%s',
                         (dumps_json(graph), dumps_json(schema), self.sid))
            conn.execute('UPDATE general_runs SET skill_version_snapshot_json=%s WHERE run_id=%s',
                         (dumps_json(frozen), self.run_id))
            with patch(f'{write}.workflow_v2_enabled', return_value=True):
                draft = read_workflow_v2_draft(conn, skill_id=self.sid, version_id=self.sid, user_id=self.user, is_admin=False)
            self.assertEqual(draft['table_preparation']['table_input_policy'], policy)
            with self.assertRaisesRegex(ValueError, 'workspace_material_mapping_changed'):
                preview(conn, file_id='file', mapping=inspected, user_id=self.user, policy=policy)
            prepared = preview(conn, file_id='file', mapping=mapping, user_id=self.user, policy=policy)
        self.assertTrue(prepared['ready'])
        model_snapshot = {'mode': 'mock'}
        with workflow_v2_harness(model_snapshot=model_snapshot, run_snapshot=frozen) as harness, \
                patch(f'{write}.prepare_workflow_v2_run', return_value=(graph, {}, workflow_v2_hashes(graph))), \
                patch('app.services.general_task_service._call_llm_raw', return_value=json.dumps(response('合理'))):
            finished = run(harness, graph, parent_skill_id=self.sid, parent_run_id=self.run_id, user_id=self.user,
                skill_version_id=self.sid, workflow_inputs=inputs, conn_factory=self.connection, runtime_file_ids=['file'],
                runtime_files=[{'file_id': 'file', 'stored_path': str(self.path)}],
                runtime_options={'table_material_hash': prepared['material_hash']})
        self.assertIsNone(finished['error'])
        self.assertEqual(len(finished['output_object']['reports']), 1)
        proof_snapshot, = harness['record'].snapshot_writes
        from app.services.workflow_v2_iteration_store import items
        from app.core.database import loads_json
        with self.connection() as conn:
            row, = items(conn, self.run_id)
            frozen_object = loads_json(row['frozen_input_json'], {})
            self.assertEqual(frozen_object['row_indices'], [2, 3])
            self.assertEqual(frozen_object['rows'][0]['fields'], {'组号': '甲', '应查数量': '2'})
            self.assertEqual(row['status'], 'success')
            conn.execute("UPDATE general_runs SET status='success',run_purpose='studio_eval',skill_version_snapshot_json=%s WHERE run_id=%s",
                         (dumps_json(proof_snapshot), self.run_id))
            with patch(f'{write}.resolve_workflow_v2_model', return_value=(None, model_snapshot)):
                proof = match_workflow_v2_proof_runs(conn, skill_id=self.sid, version_id=self.sid,
                    workflow_definition=graph, owner_user_id=self.user)
        self.assertEqual(proof['matched_runs'], [self.run_id])


    def test_timeout_releases_slot_but_preserves_live_item_for_recovery(self):
        import threading
        from app.services.workflow_item_dispatch import dispatch_items
        table.prepare(self.ctx,self.inputs)
        release=threading.Event()
        self.addCleanup(release.set)
        def callback(index,ctx):
            release.wait(5)
            raise RuntimeError('released test executor')
        def short_dispatch(*args, **kwargs):
            self.assertEqual(kwargs['timeout_seconds'],480)
            kwargs.update(timeout_seconds=0,grace_seconds=0,poll_seconds=0)
            return dispatch_items(*args,**kwargs)
        try:
            with patch('app.services.workflow_item_dispatch.dispatch_items',side_effect=short_dispatch):
                values=table.execute_items(self.ctx,callback)
            self.assertEqual(len(values),2)
            self.assertTrue(all(v['status'] in ('pending','running') for v in values))
            with self.connection() as conn:
                projection=table.summary(conn,self.run_id,user_id=self.user)
                self.assertTrue(projection['unfinished'])
        finally:
            release.set()
            # Wait only for this fixture's executors to unwind before class DB cleanup.
            deadline=time.monotonic()+5
            while time.monotonic()<deadline:
                with self.connection() as conn:
                    rows=conn.execute('SELECT status FROM workflow_v2_iteration_items WHERE parent_run_id=%s',(self.run_id,)).fetchall()
                if all(r['status']=='failed' for r in rows):break
                time.sleep(.01)

    def test_child_cancel_row_lock_keeps_stop_signal_and_next_row_runs(self):
        import threading
        from app.services import batch_check_service as batch
        from app.services.material_blocks import transaction
        from app.services.workflow_item_dispatch import dispatch_items
        objects = table.prepare(self.ctx, self.inputs).outputs['items'].value
        child_id = uuid.uuid4().hex
        with self.connection() as conn:
            conn.execute("""INSERT INTO general_runs(run_id,skill_id,user_id,input_text,status,created_at,parent_run_id)
                VALUES(%s,%s,%s,'','running','test',%s)""", (child_id,self.sid,self.user,self.run_id))
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        contexts, futures, attempted = {}, [], []
        actual_cancel = batch.request_child_cancel
        def callback(index, ctx):
            contexts[index] = ctx
            if index == 0:
                ctx.user_table_child = {'run_id':child_id}
                entered.set()
                release.wait(5)
                try:
                    raise RuntimeError('released synthetic executor')
                finally:
                    finished.set()
            return index, {'item_key':objects[index]['object']['item_key'], 'verdict':'合理', 'findings':[]}, frozenset(), {}
        def cancel(conn, identity):
            attempted.append(identity)
            return actual_cancel(conn, identity)
        def short_dispatch(*args, **kwargs):
            actual_start = kwargs['start']
            def start(row, pool):
                task = actual_start(row, pool)
                futures.append(task.future)
                if row['item_index'] == 0:
                    self.assertTrue(entered.wait(3))
                else:
                    task.future.result(timeout=3)
                return task
            kwargs.update(start=start, concurrency=1, timeout_seconds=0, grace_seconds=0)
            return dispatch_items(*args, **kwargs)
        try:
            with self.connection() as holder, patch.object(transaction, 'LOCK_WAIT_MS', 30):
                holder.execute('SELECT run_id FROM general_runs WHERE run_id=%s FOR UPDATE', (child_id,))
                with patch.object(batch, 'request_child_cancel', side_effect=cancel), \
                        patch('app.services.workflow_item_dispatch.dispatch_items', side_effect=short_dispatch):
                    values = table.execute_items(self.ctx, callback)
                self.assertEqual(attempted, [child_id])
                self.assertFalse(finished.is_set(), 'the stop signal must precede executor cleanup')
                self.assertTrue(contexts[0].user_table_stop.is_set())
                self.assertEqual([value['status'] for value in values], ['running', 'success'])
                with self.connection() as conn:
                    child = conn.execute('SELECT status,cancel_requested_at,ended_at FROM general_runs WHERE run_id=%s', (child_id,)).fetchone()
                    self.assertEqual(child['status'], 'running')
                    self.assertIsNone(child['cancel_requested_at'])
                    self.assertIsNone(child['ended_at'])
        finally:
            release.set()
            for future in futures:
                future.result(timeout=5)

    def test_child_cancel_non_lock_database_error_still_stops_table(self):
        import threading
        from psycopg import OperationalError
        from app.services import batch_check_service as batch
        from app.services.workflow_item_dispatch import dispatch_items
        table.prepare(self.ctx, self.inputs)
        child_id = uuid.uuid4().hex
        with self.connection() as conn:
            conn.execute("""INSERT INTO general_runs(run_id,skill_id,user_id,input_text,status,created_at,parent_run_id)
                VALUES(%s,%s,%s,'','running','test',%s)""", (child_id,self.sid,self.user,self.run_id))
        entered, release = threading.Event(), threading.Event()
        contexts, futures = {}, []
        failure = OperationalError('synthetic cancel connection failure')
        def callback(index, ctx):
            contexts[index] = ctx
            ctx.user_table_child = {'run_id':child_id}
            entered.set()
            release.wait(5)
            raise RuntimeError('released synthetic executor')
        def short_dispatch(*args, **kwargs):
            actual_start = kwargs['start']
            def start(row, pool):
                task = actual_start(row, pool)
                futures.append(task.future)
                self.assertTrue(entered.wait(3))
                return task
            kwargs.update(start=start, concurrency=1, timeout_seconds=0, grace_seconds=0)
            return dispatch_items(*args, **kwargs)
        try:
            with patch('app.services.general_run_lifecycle_service.request_cancel_intent', side_effect=failure), \
                    patch('app.services.workflow_item_dispatch.dispatch_items', side_effect=short_dispatch):
                with self.assertRaises(OperationalError) as raised:
                    table.execute_items(self.ctx, callback)
            self.assertIs(raised.exception, failure)
            self.assertEqual(list(contexts), [0])
            self.assertTrue(contexts[0].user_table_stop.is_set())
        finally:
            release.set()
            for future in futures:
                future.result(timeout=5)

    def test_authoring_confirm_compiles_and_preserves_original_without_model(self):
        from dataclasses import replace
        from unittest.mock import MagicMock
        from app.core.config import get_settings
        from tests.unit.test_general_authoring_session import _store
        from app.services import general_authoring_session_service as authoring
        settings=replace(get_settings(),feature_general_engine=True,feature_general_workflow_v2=True)
        with self.connection() as conn:
            from tests.support.s4_reviewer import seed_reviewer
            reviewer=seed_reviewer(conn,self.user)
            conn.execute("UPDATE users SET role='admin' WHERE user_id=%s",(self.user,)); conn.commit()
            with patch('app.core.config.get_settings',return_value=settings),patch('app.services.runtime_capability_catalog_service.get_settings',return_value=settings),\
                 patch.object(authoring,'_resolve_route',return_value=MagicMock()),patch.object(authoring,'route_is_available',return_value=True),\
                 patch.object(authoring,'route_provenance',return_value={'model_id':'offline-route'}),patch.object(authoring,'_runtime_model_ready',return_value=True),patch('app.services.general_authoring_service._runtime_model_ready',return_value=True),\
                 patch.object(authoring,'_run_workflow_v2_turn',side_effect=AssertionError('no authoring model')):
                store=_store(); requirements='每个订单核对价格，不确定需人工。\n输出核对项与差额；不得估算。'
                session=authoring.create_session(conn,payload=dict(request_id='generic-table',object_type='workflow',operation='create',description=requirements,
                    brief_choices=dict(object='table',source='runtime',result='json',multiple_steps=False,batch_child=reviewer),resources=[],collections=[]),user_id=self.user,is_admin=True,store=store)
                self.assertFalse(session['brief']['platform_gaps'])
                result=authoring.confirm_brief(conn,session_id=session['session_id'],payload=dict(expected_revision=0,expected_brief_revision=1,
                    content_hash=session['brief']['content_hash'],turn_id='table-turn'),user_id=self.user,is_admin=True,store=store)
                self.assertEqual(result['validation']['blocking'],[],result)
                self.assertEqual(result['coverage']['structural_check'],'passed')
                graph=result['current']['workflow_spec']['workflow_definition']
                self.assertTrue(table.qualified_definition(graph))
                self.assertIn(requirements,json.dumps(graph,ensure_ascii=False).replace('\\n','\n'))
                applied=authoring.apply_session(conn,session_id=session['session_id'],expected_revision=result['revision'],apply_request_id='table-apply',user_id=self.user,is_admin=True,store=store,brief_review_hash=result['coverage']['candidate_hash'])
                self.assertEqual(applied['state'],'applied_unpublished')

    def test_draft_inspection_requires_owner_public_start_requires_published(self):
        from app.services.table_review_entry_service import require_workflow
        from fastapi import HTTPException
        from app.core.config import get_settings
        from dataclasses import replace
        settings=replace(get_settings(),feature_general_workflow_v2=True)
        with self.connection() as conn:
            conn.execute("UPDATE skills SET owner_user_id=%s,execution_profile='general_flexible' WHERE skill_id=%s",(self.user,self.sid))
            conn.execute("UPDATE skill_versions SET compiled_dsl_json=%s,runtime_mode='workflow',runtime_adapter='workflow',runtime_status='ready',is_published=0 WHERE skill_version_id=%s",(json.dumps(table.definition('用户要求')),self.sid)); conn.commit()
            with patch('app.services.skill_run_service.resolve_public_run_target',return_value={'can_run':False,'block_reason':'not_published'}),patch('app.core.config.get_settings',return_value=settings):
                self.assertEqual(require_workflow(conn,self.sid,self.sid,self.user,False,allow_draft=True)['version']['skill_version_id'],self.sid)
                with self.assertRaises(HTTPException): require_workflow(conn,self.sid,self.sid,'other',False,allow_draft=True)
                with self.assertRaises(HTTPException): require_workflow(conn,self.sid,self.sid,self.user,False)

    def test_existing_profile_constraint_removes_retired_profile_and_is_idempotent(self):
        from sqlalchemy import text
        from app.core.database_pg import _ensure_workflow_iteration_table_profile
        from app.services import workflow_v2_iteration_store as store
        with self.connection() as conn:
            store.insert_table(conn,self.run_id,0,{'item_key':'current'},profile='user_table_review/v1',iteration_node_id='review_objects')
        with self.engine.begin() as conn:
            conn.execute(text('ALTER TABLE workflow_v2_iteration_items DROP CONSTRAINT workflow_iteration_profile_check'))
            conn.execute(text("ALTER TABLE workflow_v2_iteration_items ADD CONSTRAINT workflow_iteration_profile_check CHECK (profile IN ('ppi_table_review/v1','encounter_batch_v1')) NOT VALID"))
            _ensure_workflow_iteration_table_profile(conn); _ensure_workflow_iteration_table_profile(conn)
        with self.connection() as conn:
            self.assertEqual(store.items(conn,self.run_id)[0]['profile'],'user_table_review/v1')
            check = conn.execute("SELECT pg_get_constraintdef(oid) AS definition FROM pg_constraint WHERE conrelid='workflow_v2_iteration_items'::regclass AND conname='workflow_iteration_profile_check'").fetchone()
            self.assertNotIn('ppi_table_review/v1', check['definition'])


class GenericCalculatorTests(TestCase):
    def test_opt_in_calculation_uses_mapped_columns_and_retains_refs(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'table.csv';path.write_text('客户,强度,个数,单次,频率\nx,20mg,14,20mg,bid\ny,20mg,14,20mg,prn\n')
            result=prepare_table_prescriptions(path,file_id='file',sheet='CSV',header_rows=[1],data_start_row=2,
                column_mapping={'客户':'A','强度':'B','个数':'C','单次':'D','频率':'E'},
                supply_days_mapping={'specification':'强度','quantity':'个数','dose':'单次','frequency':'频率'})
            row=result['objects'][0]['rows'][0]
            self.assertEqual(row['calculations']['supply_days']['days'],'7')
            self.assertEqual(row['calculations']['daily_dose_mg'],'40')
            self.assertEqual(len(row['calculations']['supply_days']['input_refs']),4)
            self.assertEqual(result['objects'][1]['rows'][0]['calculations']['supply_days']['status'],'gap')
