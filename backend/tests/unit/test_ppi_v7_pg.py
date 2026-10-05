"""Real isolated PG ledger and V2 scheduler, fake model transports only."""
from tests.support import test_env  # noqa: F401
import json
import threading
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from app.core.database import loads_json
from app.services import table_review_service as table, workflow_v2_iteration_store as store
from app.services.ppi_review_workflow import fixed_definition
from app.services.general_workflow_v2_executors import NodeFailure, RunCancelled
from tests.unit import test_table_review_pg as base
from tests.unit.test_ppi_review_s1s2 import workbook, MAPPING
from app.services.table_prescription_material import prepare_table_prescriptions


class ConcurrentTablePG(unittest.TestCase):
    setUpClass = base.TableLedgerPG.__dict__['setUpClass']
    tearDownClass = base.TableLedgerPG.__dict__['tearDownClass']
    connection = base.TableLedgerPG.connection
    setUp = base.TableLedgerPG.setUp
    rows = base.TableLedgerPG.rows

    def configure(self, count=8, concurrency=6):
        workbook(self.path, (1,)*count)
        self.material = prepare_table_prescriptions(self.path,file_id='synthetic',sheet='synthetic',
            header_rows=[1],data_start_row=2,column_mapping=MAPPING)
        self.definition = fixed_definition(['synthetic-guideline'],content_version='v7',max_concurrency=concurrency)
        self.ctx.table_definition = self.definition
        with self.connection() as conn:
            conn.execute('DELETE FROM workflow_v2_iteration_items WHERE parent_run_id=%s',(self.parent,))
            conn.execute("UPDATE general_runs SET inputs_json='{}' WHERE run_id=%s",(self.parent,))
            conn.execute('UPDATE skill_versions SET compiled_dsl_json=%s WHERE skill_version_id=%s',
                         (json.dumps(self.definition),self.svid))
        table.freeze(self.ctx,self.material)

    def value(self, index, ctx):
        return index, {'item_key':ctx.table_item['item_key'],'run_id':self.parent,'verdict':'需人工'}, frozenset(), {}

    def test_six_overlap_private_response_cost_deliveries_order_and_resume(self):
        self.configure()
        barrier = threading.Barrier(6)
        locals_seen = []
        released = [threading.Event() for _ in range(6)]
        completed = []
        def run(index, ctx):
            locals_seen.append(ctx)
            if index < 6: barrier.wait(10)
            if index < 5: self.assertTrue(released[index+1].wait(10))
            ctx.table_deliveries = (SimpleNamespace(item=index),)
            ctx.table_guideline_refs = frozenset({str(index)})
            ctx.table_guideline_passages = ({'index': index},)
            table.invoke_model(ctx, lambda:{'choices':[{'message':{'content':'private-'+str(index)}}],
                                           'usage':{'prompt_tokens':index+10,'completion_tokens':index+1}})
            self.assertEqual(ctx.table_guideline_refs, frozenset({str(index)}))
            completed.append(index)
            if index < 6: released[index].set()
            return self.value(index,ctx)
        projection = table.execute_items(self.ctx,run)
        self.assertLess(completed.index(5),completed.index(0))
        self.assertEqual([p['item_index'] for p in projection],list(range(8)))
        self.assertEqual([r['status'] for r in self.rows()],['success']*8)
        self.assertEqual(len({id(c) for c in locals_seen}),8)
        self.assertEqual(len({id(c.table_cost) for c in locals_seen}),8)
        for index,row in enumerate(self.rows()):
            self.assertEqual(loads_json(row['result_json'], {})['deliveries'],[{'item':index}])
            self.assertEqual(loads_json(row['cost_json'], {})['prompt_tokens'],index+10)
            self.assertEqual(loads_json(row['attempts_json'], {})[-1]['model_response']['content'],'private-'+str(index))
        self.assertIsNone(self.ctx.table_item)
        table.execute_items(self.ctx,lambda *a:self.fail('saved success re-executed'))

    def test_item_failure_isolated_and_only_failed_item_resumed(self):
        self.configure()
        def run(index,ctx):
            if index == 2: raise NodeFailure('synthetic-failure')
            return self.value(index,ctx)
        table.execute_items(self.ctx,run)
        self.assertEqual([r['status'] for r in self.rows()],['success','success','failed']+['success']*5)
        called=[]
        table.execute_items(self.ctx,lambda i,c:(called.append(i) or self.value(i,c)))
        self.assertEqual(called,[2])

    def test_cancel_during_first_window_stops_dispatch_and_records_finished_cost(self):
        self.configure()
        barrier = threading.Barrier(6)
        entered=[]
        def run(index,ctx):
            entered.append(index);barrier.wait(10)
            if index == 0:
                with self.connection() as conn:
                    conn.execute("UPDATE general_runs SET cancel_requested_at=now() WHERE run_id=%s",(self.parent,))
            while not ctx.table_stop.wait(.01): pass
            ctx.check_budget()
        with self.assertRaises(RunCancelled): table.execute_items(self.ctx,run)
        self.assertEqual(sorted(entered),list(range(6)))
        self.assertEqual([r['status'] for r in self.rows()][6:],['pending']*2)
        self.assertTrue(all(not loads_json(r['cost_json'], {}).get('inflight') for r in self.rows()))

    def test_cancel_before_dispatch_has_no_attempts(self):
        self.configure()
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET cancel_requested_at=now() WHERE run_id=%s",(self.parent,))
        with self.assertRaises(RunCancelled): table.execute_items(self.ctx,lambda *a:self.fail('cancelled dispatch'))
        self.assertEqual([r['attempt'] for r in self.rows()],[0]*8)

    def test_quota_refunds_only_its_attempt_and_stops_new_items(self):
        from app.llm.provider_quota import ProviderQuotaExhausted
        self.configure()
        barrier = threading.Barrier(6);entered=[]
        def run(index,ctx):
            entered.append(index);barrier.wait(10)
            if index==0: raise ProviderQuotaExhausted('Arrearage',400)
            while not ctx.table_stop.wait(.01): pass
            ctx.check_budget()
        with self.assertRaises(ProviderQuotaExhausted): table.execute_items(self.ctx,run)
        self.assertEqual(sorted(entered),list(range(6)))
        self.assertEqual(self.rows()[0]['attempt'],0)
        self.assertEqual([r['attempt'] for r in self.rows()][6:],[0,0])
        table.execute_items(self.ctx,self.value)
        self.assertEqual([r['status'] for r in self.rows()],['success']*8)

    def test_query_quota_signal_survives_waiting_for_other_query_workers(self):
        from app.llm.provider_quota import ProviderQuotaExhausted
        self.configure()
        barrier = threading.Barrier(6)
        def run(index,ctx):
            barrier.wait(10)
            if index == 0:
                quota = ProviderQuotaExhausted('Arrearage',400)
                ctx.table_stop_errors.append(quota)
                ctx.table_stop.set()
                # Simulate query-pool teardown after its first quota exception.
                time.sleep(.2)
                raise quota
            ctx.table_stop.wait(5)
            ctx.check_budget()
        with self.assertRaises(ProviderQuotaExhausted): table.execute_items(self.ctx,run)
        self.assertEqual(self.rows()[0]['attempt'],0)
        self.assertEqual([r['attempt'] for r in self.rows()][6:],[0,0])

    def test_cancel_waits_for_live_provider_calls_and_keeps_actual_cost_and_response(self):
        self.configure()
        barrier = threading.Barrier(7)
        release = threading.Event()
        errors=[]
        def run(index,ctx):
            def provider():
                barrier.wait(10)
                self.assertTrue(release.wait(10))
                return {'choices':[{'message':{'content':'private-finished-'+str(index)}}],
                        'usage':{'prompt_tokens':10,'completion_tokens':2}}
            table.invoke_model(ctx,provider)
            return self.value(index,ctx)
        def execute():
            try: table.execute_items(self.ctx,run)
            except Exception as exc: errors.append(exc)
        worker=threading.Thread(target=execute)
        worker.start()
        try:
            barrier.wait(10)
            with self.connection() as conn:
                conn.execute('UPDATE general_runs SET cancel_requested_at=now() WHERE run_id=%s',(self.parent,))
            self.assertTrue(self.ctx.table_stop.wait(5))
            self.assertTrue(worker.is_alive())
            self.assertTrue(table.run_models_active(self.parent))
        finally:
            release.set()
            worker.join(10)
        self.assertFalse(worker.is_alive())
        self.assertIsInstance(errors[0],RunCancelled)
        self.assertFalse(table.run_models_active(self.parent))
        for row in self.rows()[:6]:
            cost=loads_json(row['cost_json'],{})
            self.assertEqual(cost['logical_calls'],1)
            self.assertEqual(cost['prompt_tokens'],10)
            self.assertFalse(cost['inflight'])
            self.assertFalse(cost['outcome_unknown'])
            self.assertIn('model_response',loads_json(row['attempts_json'],[])[-1])
        self.assertEqual([r['attempt'] for r in self.rows()][6:],[0,0])

    def test_atomic_result_store_failure_stops_dispatch_and_can_recover(self):
        self.configure(concurrency=1)
        original=store.update_table
        def fail(conn, saved, **kwargs):
            if kwargs.get('status')=='success': raise RuntimeError('synthetic-atomic-fault')
            return original(conn,saved,**kwargs)
        with patch.object(store,'update_table',side_effect=fail):
            with self.assertRaises(RuntimeError): table.execute_items(self.ctx,self.value)
        self.assertEqual([r['attempt'] for r in self.rows()],[1]+[0]*7)
        self.assertTrue(all(r['result_json'] is None for r in self.rows()))
        table.execute_items(self.ctx,self.value)
        self.assertEqual([r['status'] for r in self.rows()],['success']*8)

    def test_storage_failure_signals_stop_and_prevents_next_window(self):
        self.configure()
        barrier = threading.Barrier(6);entered=[]
        def run(index,ctx):
            entered.append(index);barrier.wait(10)
            if index==0:
                return table.invoke_model(ctx,lambda:{'choices':[{'message':{'content':'synthetic'}}]})
            while not ctx.table_stop.wait(.01): pass
            ctx.check_budget()
        with patch.object(store,'save_table_model_response',side_effect=RuntimeError('synthetic-store-fault')):
            with self.assertRaises(NodeFailure): table.execute_items(self.ctx,run)
        self.assertEqual(sorted(entered),list(range(6)))
        self.assertEqual([r['attempt'] for r in self.rows()][6:],[0,0])
        self.assertFalse(table.run_models_active(self.parent))

    def test_budget_and_freeze_drift_stop_new_dispatch(self):
        self.configure()
        def run(index,ctx):
            if index==0: raise NodeFailure('workflow_table_freeze_drift')
            return self.value(index,ctx)
        with self.assertRaises(NodeFailure): table.execute_items(self.ctx,run)
        self.assertTrue(all(r['attempt']==0 for r in self.rows()[6:]))
        self.ctx.check_budget=lambda:(_ for _ in ()).throw(NodeFailure('workflow_run_budget_exceeded'))
        with self.assertRaises(NodeFailure): table.execute_items(self.ctx,self.value)

    def test_exclusive_executor_and_attempt_cas_remain_enforced(self):
        self.configure(concurrency=1)
        with self.connection() as conn, store.executor_lock(conn,self.parent+':table-items') as acquired:
            self.assertTrue(acquired)
            with self.assertRaises(NodeFailure): table.execute_items(self.ctx,self.value)
        with self.connection() as conn:
            saved=store.update_table(conn,self.rows()[0],status='running',retry=True)
            newer=store.update_table(conn,saved,status='running',retry=True)
            with self.assertRaises(RuntimeError): store.update_table(conn,saved,status='success',result={'result':{}})
            table.persist_cost(self.ctx,saved,{'late':'cost'})
            self.assertNotEqual(loads_json(self.rows()[0]['cost_json'], {}),{'late':'cost'})

    def test_full_v2_item_local_llm_closure_and_shared_node_budget(self):
        from app.services import general_workflow_v2_runtime as runtime, general_workflow_v2_service as v2
        from app.services import general_workflow_v2_executors as ex, general_task_service as tasks
        self.configure(count=6)
        barrier=threading.Barrier(6);contexts=[]
        def retrieval(ctx,node,resolver):
            contexts.append(ctx)
            return ex.NodeResult(outputs={'text':ex.RuntimeValue('[]')})
        def model(*args,**kwargs):
            barrier.wait(10)
            return json.dumps({'checks':[{'check_key':'drug_choice','verdict':'合理','reason':'合成'}]})
        manifest={'knowledge_scopes':{'guidelines':{'resolved_doc_ids':['synthetic-guideline']}}}
        def execute():
            with self.connection() as conn,patch.object(v2,'require_workflow_v2_enabled'), \
                 patch.object(v2,'prepare_workflow_v2_run',return_value=(self.definition,manifest,v2.workflow_v2_hashes(self.definition))), \
                 patch.dict(runtime.NODE_EXECUTORS,{'knowledge_retrieval':retrieval}),patch.object(tasks,'_call_llm_raw',side_effect=model):
                return runtime.execute_general_workflow_v2(conn,parent_skill_id=self.sid,workflow_definition=self.definition,
                    input_text='',user_id=self.owner,is_admin=False,parent_run_id=self.parent,safe_mode=False,
                    runtime_file_ids=['synthetic'],runtime_files=[{'file_id':'synthetic'}],skill_version_id=self.svid,
                    version_is_published=True,workflow_inputs=self.inputs,conn_factory=self.connection)
        result=execute()
        self.assertEqual([r['status'] for r in self.rows()],['success']*6)
        self.assertEqual(len({id(c.llm_invoke) for c in contexts}),6)
        self.assertTrue(all(loads_json(r['cost_json'], {})['logical_calls']==1 for r in self.rows()))
        trace=result['workflow_trace'] if 'workflow_trace' in result else None
        with self.connection() as conn:
            trace=loads_json(conn.execute('SELECT workflow_trace_json FROM general_runs WHERE run_id=%s',(self.parent,)).fetchone()['workflow_trace_json'], {})
        iteration=next(n for n in trace['nodes'] if n['node_id']=='review_prescriptions')
        self.assertEqual(iteration['max_concurrency'],6)
        # The run counter must include sibling nodes; a low test-only ceiling
        # cannot be evaded by making six copied scalar counters.
        self.configure(count=6)
        with patch.object(runtime,'MAX_NODE_EXECUTIONS',8):
            with self.assertRaises(runtime.WorkflowV2RunError): execute()


if __name__=='__main__': unittest.main()
