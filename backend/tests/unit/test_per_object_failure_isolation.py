"""Unknown object failures are local; host checks and durable writes stay fatal."""
from tests.support import test_env  # noqa: F401
import unittest
from concurrent.futures import Future
from unittest.mock import patch
from fastapi import HTTPException
from app.services.workflow_item_dispatch import ItemTask, dispatch_items
from app.services.tool_runtime.bound_document_input import BoundDocumentInput
from app.services import record_per_object_fanout as fanout, general_task_service as tasks
from tests.unit import test_per_object_context_txn as fixtures


class SharedDispatchIsolation(unittest.TestCase):
    def test_arbitrary_start_and_future_errors_do_not_cancel_siblings(self):
        for error in (ValueError('unknown'), RuntimeError('new_fault'), HTTPException(422,'new_code')):
            with self.subTest(error=type(error).__name__):
                admitted, closed, cancelled = [], [], []
                def start(i,pool):
                    admitted.append(i)
                    if i == 1: raise error
                    f=Future()
                    if i == 2: f.set_exception(error)
                    else: f.set_result(None)
                    return ItemTask(i,i,f)
                def observe(task,stopping):
                    task.future.result();closed.append((task.key,'success'));return True
                dispatch_items(range(5),concurrency=1,start=start,observe=observe,
                    cancel=lambda t,b:cancelled.append(t.key),check=lambda:None,poll_seconds=0,
                    on_item_error=lambda item,exc,**kw:closed.append((item,'failed')))
                self.assertEqual(admitted,list(range(5)))
                self.assertEqual(closed,[(0,'success'),(1,'failed'),(2,'failed'),(3,'success'),(4,'success')])
                self.assertFalse(cancelled)

    def test_parent_identity_and_failure_persistence_are_not_isolated(self):
        for where in ('check','persist'):
            seen=[]
            def start(i,p):
                seen.append(i);raise RuntimeError('object')
            def check():
                if where=='check':raise HTTPException(404,'PATIENT_RECORD_SCOPE_INVALID')
            def persist(i,e):raise RuntimeError('storage_unavailable')
            with self.subTest(where=where), self.assertRaises((HTTPException,RuntimeError)):
                dispatch_items(range(3),concurrency=1,start=start,observe=lambda *a:True,
                    cancel=lambda *a:None,check=check,grace_seconds=0,on_item_error=persist)
            self.assertEqual(seen,[] if where=='check' else [0])


class UnknownObjectFailuresPG(unittest.TestCase):
    setUpClass=classmethod(fixtures.ObjectSQLIsolationPG.setUpClass.__func__)
    tearDownClass=classmethod(fixtures.ObjectSQLIsolationPG.tearDownClass.__func__)
    for _helper in ('connection','client','upload','encounter','readable','install_original','preview','setUp','exercise'):
        locals()[_helper]=getattr(fixtures.ObjectSQLIsolationPG,_helper)
    adapter=fixtures.fixtures.FanoutEntriesPG.adapter

    def test_unknown_and_misclassified_identity_child_failures_leave_partial_parent(self):
        original=BoundDocumentInput._prefetch_scoped_originals
        for error in (RuntimeError('unknown_object_exception'),HTTPException(422,'PATIENT_RECORD_REPRESENTATION_INVALID')):
            self.calls={};self.budgets={}
            def prepare(a,tokens):
                if a.object_scope['object']['entry_id']=='o1':raise error
                return original(a,tokens)
            with self.subTest(error=str(error)),patch.object(BoundDocumentInput,'_prefetch_scoped_originals',prepare):
                run_id,report=self.exercise('ordinary')
            self.assertEqual(report['completion']['status'],'partial')
            self.assertTrue(report['evidence_floor']['needs_manual'])
            with self.connection() as c:
                items=c.execute('SELECT status,error_code,safe_reason FROM workflow_v2_iteration_items WHERE parent_run_id=%s ORDER BY item_index',(run_id,)).fetchall()
            self.assertEqual([i['status'] for i in items],['success','failed','success'])
            self.assertTrue(items[1]['error_code']);self.assertTrue(items[1]['safe_reason'])

    def test_model_can_correct_tool_parameters_in_same_child(self):
        for failure in ('tool_parameters','tool_page','tool_cursor',
                        'tool_parameters_slim','tool_page_slim','tool_cursor_slim'):
            self.calls={};self.budgets={}
            with self.subTest(failure=failure):
                run_id,report=self.exercise(failure)
                self.assertEqual(report['completion']['status'],'complete')
                self.assertEqual(set(self.calls),{'o0','o1','o2'})
                self.assertTrue(all(len(calls)==4 for calls in self.calls.values()))
                with self.connection() as c:
                    self.assertTrue(all(i['attempt']==1 and i['status']=='success'
                        for i in c.execute('SELECT attempt,status FROM workflow_v2_iteration_items WHERE parent_run_id=%s',(run_id,)).fetchall()))

    def test_real_parent_identity_error_still_terminates(self):
        self.exercise('identity')

    def test_old_inherited_identity_stage_does_not_block_valid_parent_retry(self):
        run_id,_=self.exercise('ordinary')
        with self.connection() as c:
            c.execute("UPDATE general_runs SET status='failed',error_stage='source_identity',error_text='PATIENT_RECORD_REPRESENTATION_INVALID' WHERE run_id=%s",(run_id,));c.commit()
            with patch.object(tasks._EXECUTOR,'submit') as submit:
                result=fanout.continue_parent(c,run_id,user_id=self.owner)
            self.assertEqual(result['status'],'queued');submit.assert_called_once()

    def test_unadoptable_cached_child_retries_only_that_object(self):
        run_id,_=self.exercise()
        original=fanout.adopt
        def adopt(c,snapshot,item):
            if item['item_key']=='o1':raise RuntimeError('unadoptable_saved_child')
            return original(c,snapshot,item)
        with self.connection() as c:
            adapter,acc,inputs=self.adapter(c,run_id)
            old=fanout.store.items(c,run_id)
            with patch.object(fanout,'adopt',side_effect=adopt),patch.object(fanout,'execute_child',side_effect=RuntimeError('retry_execution_error')):
                result=fanout.run(adapter,acc,self.version,original_input=inputs)
            new=fanout.store.items(c,run_id)
        self.assertEqual([i['attempt'] for i in new],[1,2,1])
        self.assertNotEqual(new[1]['child_run_id'],old[1]['child_run_id'])
        self.assertEqual([new[i]['child_run_id'] for i in (0,2)],[old[i]['child_run_id'] for i in (0,2)])
        self.assertEqual(result['output_object']['completion']['resolved_pairs'],8)
        self.assertEqual(result['output_object']['completion']['status'],'partial')

    def test_recovered_terminal_child_without_local_future_is_isolated(self):
        run_id,_=self.exercise()
        def observe_recovered(items,**callbacks):
            item=items[1]
            callbacks['on_item_error'](item,RuntimeError('recovered_adoption_error'),
                task=ItemTask(item['item_key'],item,None))
        with self.connection() as c:
            adapter,acc,inputs=self.adapter(c,run_id)
            with patch.object(fanout,'dispatch_items',side_effect=observe_recovered):
                result=fanout.run(adapter,acc,self.version,original_input=inputs)
            rows=fanout.store.items(c,run_id)
        self.assertEqual([i['status'] for i in rows],['success','failed','success'])
        self.assertEqual(result['output_object']['completion']['status'],'partial')
