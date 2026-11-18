"""Frozen record budget owners and real-PG cancellation races; no models."""
from tests.support import test_env  # noqa: F401
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from app.services import runtime_limits as limits, batch_check_service as batch
from app.services import general_task_service as tasks, general_workflow_v2_runtime as workflow
from app.services import workflow_item_dispatch as dispatch
from app.services.tool_loop_budget import ToolLoopBudget, ToolLoopBudgetExceeded
from app.services.general_workflow_v2_executors import NodeFailure, RunCancelled
from tests.unit import test_batch_check_s3s4_pg as fixture


def pending(check_count=4):
    value=limits.derive_budget(dict(S=180000,O=16384,capacity_source='synthetic'),route='record',
        checks=[dict(check_id=f'c{i}',label=f'合成检查{i}') for i in range(check_count)],objects=1,concurrency=4)
    value.update(packet_v2=True,C=1000000,C_base=1000000)
    return value


class PacketBudgetClock(unittest.TestCase):
    def test_pending_owner_does_not_stop_at_one_object_lower_bound(self):
        clock=[0.]
        loop=ToolLoopBudget(SimpleNamespace(),clock=lambda:clock[0])
        original=pending()
        limits.apply_budget(loop,original)
        clock[0]=1000
        with loop.probe_limits():
            loop.admit(dict(messages=[],model='',max_tokens=1))
        self.assertGreater(loop.remaining(),0)
        self.assertEqual((loop.frozen_limits['T'],loop.frozen_limits['object_count']),(1500,1))
        self.assertNotIn('T_source',loop.frozen_limits)
        self.assertEqual((loop.max_input,loop.max_output,loop.max_total_input),(180000,16384,1000000))

    def test_anchor_is_not_final_and_original_clock_is_not_restarted(self):
        for objects,remaining in ((8,800),(1,-100)):
            with self.subTest(objects=objects):
                base=pending(); saved=dict(_runtime_limits=base,preserved=dict(exact=True))
                anchor='2026-01-01T00:00:00+00:00'
                row=dict(skill_version_snapshot_json=json.dumps(saved),options_json=json.dumps(dict(_packet_parent_started_at=anchor)))
                loop=ToolLoopBudget(SimpleNamespace(),clock=lambda:1000,started=0)
                limits.apply_budget(loop,base)
                with patch('app.core.database.fetch_one',return_value=row),patch.object(limits,'execute') as write:
                    final=limits.freeze_packet_record_time_budget(None,'synthetic',objects=objects)
                limits.apply_budget(loop,final,objects=objects)
                self.assertEqual(loop.started,0)
                self.assertEqual(loop.remaining(),remaining)
                self.assertEqual(final.get('T_source'),'record_object_formula')
                self.assertEqual(final['object_count'],objects)
                self.assertEqual(final['C'],base['C'])
                self.assertEqual(json.loads(write.call_args.args[2][0])['preserved'],saved['preserved'])
                if objects==1:
                    with self.assertRaisesRegex(ToolLoopBudgetExceeded,'time_cap'):
                        loop.admit(dict(messages=[],model='',max_tokens=1))

    def test_formal_once_and_non_v2_are_unchanged(self):
        for value in ({**pending(), 'packet_v2':False},
                      {**pending(), 'T_source':'record_object_formula','object_count':8,'T':2400}):
            row=dict(skill_version_snapshot_json=json.dumps(dict(_runtime_limits=value)),options_json='{}')
            with patch('app.core.database.fetch_one',return_value=row),patch.object(limits,'execute') as write:
                self.assertEqual(limits.freeze_packet_record_time_budget(None,'synthetic',objects=25),value)
            write.assert_not_called()

    def test_pending_still_obeys_parent_hard_deadline(self):
        value=pending();value['parent_deadline_at']='2000-01-01T00:00:00+00:00'
        loop=ToolLoopBudget(SimpleNamespace(),clock=lambda:1000,started=0)
        limits.apply_budget(loop,value)
        with self.assertRaisesRegex(ToolLoopBudgetExceeded,'time_cap'):
            loop.admit(dict(messages=[],model='',max_tokens=1))

    def test_pending_running_and_queued_keep_their_original_clocks(self):
        now=2000.
        task=dispatch.ItemTask('child',{},started_at=17.)
        started=(datetime.now(timezone.utc)-timedelta(seconds=1000)).isoformat()
        row=dict(status='running',started_at=started,skill_version_snapshot_json=json.dumps(dict(_runtime_limits=pending())))
        with patch.object(batch,'time',SimpleNamespace(monotonic=lambda:now)):
            batch._sync_child_task_clock(task,row)
        self.assertEqual(task.timeout_seconds,432000)
        self.assertGreater(task.timeout_seconds-(now-task.started_at),430999)
        self.assertLess(task.timeout_seconds-(now-task.started_at),431001)
        task.started_at=17.
        queued={**row,'status':'queued'}
        with patch.object(batch,'time',SimpleNamespace(monotonic=lambda:now)):
            batch._sync_child_task_clock(task,queued)
        self.assertEqual(task.timeout_seconds,float('inf'))
        self.assertEqual(task.started_at,17.)
        self.assertEqual(queued['started_at'],started)
        self.assertEqual(batch.child_wait_budget(dict(_runtime_limits=pending())),905)


class DispatcherBudgetVeto(unittest.TestCase):
    def test_only_explicit_false_preserves_task_and_none_legacy_still_releases(self):
        for decision in (None,True,False):
            with self.subTest(decision=decision):
                clock=[0.];events=[];cancelled=[];tasks_started=[]
                def start(item,pool):
                    task=dispatch.ItemTask(item,item,started_at=clock[0],timeout_seconds=1)
                    tasks_started.append(task);events.append(('start',item))
                    return task
                def observe(task,stopping=False):
                    complete=(task.key==2 or decision is False and bool(cancelled))
                    if complete:events.append(('complete',task.key))
                    return complete
                def cancel(task,timed_out):
                    self.assertTrue(timed_out)
                    cancelled.append(task)
                    events.append(('cancel',task.key))
                    return decision
                def check():
                    self.assertLess(clock[0],20,'deterministic loop did not finish')
                def sleep(seconds):clock[0]+=2
                with patch.object(dispatch,'time',SimpleNamespace(monotonic=lambda:clock[0],sleep=sleep)):
                    dispatch.dispatch_items([1,2],concurrency=1,start=start,observe=observe,cancel=cancel,
                        check=check,grace_seconds=0,poll_seconds=1)
                self.assertEqual(len(cancelled),1)
                self.assertEqual([task.key for task in tasks_started],[1,2])
                if decision is False:
                    self.assertIsNone(tasks_started[0].cancel_at)
                    self.assertLess(events.index(('complete',1)),events.index(('start',2)))
                else:
                    self.assertEqual(tasks_started[0].cancel_at,2)
                    self.assertNotIn(('complete',1),events)


class PacketBudgetRacePG(unittest.TestCase):
    setUpClass=classmethod(fixture.BatchLedgerPG.setUpClass.__func__)
    tearDownClass=classmethod(fixture.BatchLedgerPG.tearDownClass.__func__)
    setUp=fixture.BatchLedgerPG.setUp
    connection=fixture.BatchLedgerPG.connection
    client=fixture.BatchLedgerPG.client
    upload=fixture.BatchLedgerPG.upload
    encounter=fixture.BatchLedgerPG.encounter
    readable=fixture.BatchLedgerPG.readable
    raw=fixture.BatchLedgerPG.raw
    freeze=fixture.BatchLedgerPG.freeze
    rows=fixture.BatchLedgerPG.rows
    saved_report=fixture.BatchLedgerPG.saved_report

    def set_limits(self,conn,run_id,value,*,elapsed=1000):
        row=conn.execute('SELECT skill_version_snapshot_json,options_json FROM general_runs WHERE run_id=%s',(run_id,)).fetchone()
        self.assertFalse(json.loads(row['options_json'] or '{}').get('_packet_parent_started_at'))
        snapshot=json.loads(row['skill_version_snapshot_json'] or '{}')
        snapshot['_runtime_limits']=value
        conn.execute('UPDATE general_runs SET skill_version_snapshot_json=%s,started_at=%s WHERE run_id=%s',
            (json.dumps(snapshot),(datetime.now(timezone.utc)-timedelta(seconds=elapsed)).isoformat(),run_id))
        conn.commit()

    def test_stale_timeout_callback_rechecks_freeze_commit_before_writing_cancel(self):
        """Real execute_iteration callbacks; only loop scheduling is Event-controlled.

        This injects a stale-task timeout entrance for the final cancellation
        guard. New normal pending sync has 432000s and does not naturally time
        out at 900s. SQL/writes, independent freeze commit and cancel callback
        remain real; this is not a complete generic-dispatch production race.
        """
        self.freeze(count=1)
        child_id=self.rows()[0]['child_run_id']
        with self.connection() as writer:
            writer.execute('UPDATE general_runs SET started_at=%s WHERE run_id=%s',
                ((datetime.now(timezone.utc)-timedelta(seconds=1504.9)).isoformat(),self.parent))
        clock=[1504.9]
        self.ctx.encounter_batch_active=True
        self.ctx.deadline=1505
        state=SimpleNamespace(ctx=self.ctx,run_id=self.parent,batch_check_active=True)
        self.ctx.check_budget=workflow._make_budget_check(state)
        observed=threading.Event();frozen=threading.Event();release=threading.Event()
        original_row=batch.child_row
        held=False
        callback_results=[]
        def child(run_id,*a,**kw):
            with self.connection() as writer:
                self.set_limits(writer,run_id,pending())
            self.assertTrue(observed.wait(5))
            with self.connection() as writer:
                final=limits.freeze_packet_record_time_budget(writer,run_id,objects=8)
                self.assertEqual((final['T'],final['object_count']),(2400,8))
                writer.commit()
            frozen.set()
            self.assertTrue(release.wait(5))
            return self.saved_report(run_id,*a,**kw)
        def stale_row(conn,identity):
            nonlocal held
            row=original_row(conn,identity)
            value=json.loads(row.get('skill_version_snapshot_json') or '{}').get('_runtime_limits') or {}
            if identity==child_id and row['status']=='running' and value.get('packet_v2') and not held:
                held=True
                observed.set()
                self.assertTrue(frozen.wait(5))
            return row
        def controlled_dispatch(items,**callbacks):
            with ThreadPoolExecutor(max_workers=1) as pool:
                callbacks['check']()  # 1504.9: old parent estimate has not expired.
                task=callbacks['start'](list(items)[0],pool)
                try:
                    # Wait until the actual stale observe has been held across
                    # the independent freeze commit, not a guessed sleep.
                    until=time.monotonic()+5
                    while not held and time.monotonic()<until:
                        callbacks['observe'](task)
                        time.sleep(.005)
                    self.assertTrue(held)
                    clock[0]=1505.1  # Cross the OLD parent deadline after fresh child freeze.
                    task.timeout_seconds=900  # Explicit stale-task entrance injection.
                    decision=callbacks['cancel'](task,True)
                    callback_results.append(decision)
                    with self.connection() as probe:
                        durable=probe.execute('SELECT cancel_requested_at FROM general_runs WHERE run_id=%s',(child_id,)).fetchone()
                    self.assertIsNone(durable['cancel_requested_at'])
                    self.assertIs(decision,False)
                    self.assertIsNone(task.cancel_at)
                    callbacks['check']()  # Formal parent formula is now synchronized.
                finally:
                    release.set()
                task.future.result(timeout=5)
                self.assertTrue(callbacks['observe'](task))
        with patch.object(tasks,'_execute_deep_agent',side_effect=child), \
                patch.object(batch,'child_row',side_effect=stale_row), \
                patch.object(batch,'time',SimpleNamespace(monotonic=lambda:clock[0],sleep=time.sleep)), \
                patch.object(workflow,'time',SimpleNamespace(monotonic=lambda:clock[0],sleep=time.sleep)), \
                patch.object(dispatch,'dispatch_items',side_effect=controlled_dispatch):
            result=batch.execute_iteration(self.ctx)
        self.assertEqual(callback_results,[False])
        self.assertEqual(result[0]['status'],'success')
        self.assertIsNone(self.rows()[0]['error_code'])

    def test_historical_pending_parent_marker_is_validated_without_new_growth(self):
        resources=self.freeze(count=1)
        child_id=self.rows()[0]['child_run_id']
        value=pending(check_count=5)
        self.assertEqual((value['item_seconds'],value['T']),(991,1591))
        with self.connection() as writer:
            self.set_limits(writer,child_id,value)
            row=writer.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s',(self.parent,)).fetchone()
            saved=json.loads(row['inputs_json'])
            marker=saved['_batch_check']
            marker.update(child_wait_seconds=996,child_wait_source='frozen_child_runtime_limits',
                budget_seconds=batch.batch_budget(1,child_seconds=996,concurrency=marker['concurrency']))
            writer.execute('UPDATE general_runs SET inputs_json=%s WHERE run_id=%s',(json.dumps(saved),self.parent))
            writer.commit()
            self.assertEqual(batch.frozen_children_wait_budget(writer,self.parent,905),996)
            restored=batch.freeze_batch_if_eligible(writer,self.parent,self.definition,
                {'encounters':resources,'focus':'固定范围'},user_id=self.owner)
            self.assertEqual((restored['child_wait_seconds'],restored['budget_seconds']),(996,1596))
            writer.commit()

    def test_pending_five_checks_cannot_grow_parent_905_to_996(self):
        self.freeze(count=1)
        child_id=self.rows()[0]['child_run_id']
        with self.connection() as writer:
            self.set_limits(writer,child_id,pending(check_count=5))
            writer.execute('UPDATE general_runs SET started_at=%s WHERE run_id=%s',
                ((datetime.now(timezone.utc)-timedelta(seconds=1506)).isoformat(),self.parent))
            writer.commit()
        state=SimpleNamespace(ctx=SimpleNamespace(deadline=time.monotonic()-1,encounter_batch_active=True,
            conn_factory=self.connection),run_id=self.parent,batch_check_active=True)
        with self.assertRaises(NodeFailure):workflow._make_budget_check(state)()
        with self.connection() as probe:
            marker=json.loads(probe.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s',
                (self.parent,)).fetchone()['inputs_json'])['_batch_check']
        self.assertEqual((marker['child_wait_seconds'],marker['budget_seconds']),(905,1505))

    def test_locked_child_is_unconfirmed_and_never_a_false_veto(self):
        # The new helper must distinguish lock failure from a verified live budget.
        self.freeze(count=1)
        child_id=self.rows()[0]['child_run_id']
        with self.connection() as holder,self.connection() as probe:
            self.set_limits(holder,child_id,pending())
            holder.execute('SELECT run_id FROM general_runs WHERE run_id=%s FOR NO KEY UPDATE',(child_id,)).fetchone()
            self.assertIsNone(batch._request_timed_child_cancel(probe,self.ctx,child_id))
            self.assertEqual(probe.execute('SELECT 1 AS ready').fetchone()['ready'],1)
            holder.rollback()
            row=probe.execute('SELECT cancel_requested_at FROM general_runs WHERE run_id=%s',(child_id,)).fetchone()
            self.assertIsNone(row['cancel_requested_at'])

    def test_cancel_first_is_not_erased_by_later_formal_freeze(self):
        # The first committed intent keeps its user provenance.
        from app.services.general_run_lifecycle_service import request_cancel_intent
        self.freeze(count=1)
        child_id=self.rows()[0]['child_run_id']
        with self.connection() as first:
            self.set_limits(first,child_id,pending())
            request_cancel_intent(first,child_id,source='user');first.commit()
        with self.connection() as second:
            limits.freeze_packet_record_time_budget(second,child_id,objects=8);second.commit()
            self.assertIsNone(batch._request_timed_child_cancel(second,self.ctx,child_id))
            row=second.execute('SELECT cancel_requested_at,options_json,skill_version_snapshot_json FROM general_runs WHERE run_id=%s',
                (child_id,)).fetchone()
        self.assertIsNotNone(row['cancel_requested_at'])
        self.assertEqual(json.loads(row['options_json'])['_cancel_source'],'user')
        self.assertEqual(json.loads(row['skill_version_snapshot_json'])['_runtime_limits']['object_count'],8)

    def test_parent_check_refreshes_formal_child_before_old_deadline_raises(self):
        self.freeze(count=1)
        child_id=self.rows()[0]['child_run_id']
        with self.connection() as writer:
            self.set_limits(writer,child_id,pending())
            final=limits.freeze_packet_record_time_budget(writer,child_id,objects=8)
            writer.commit()
            self.assertEqual(final['T'],2400)
            parent=writer.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s',(self.parent,)).fetchone()
            marker=json.loads(parent['inputs_json'])['_batch_check']
            self.assertEqual((marker['child_wait_seconds'],marker['budget_seconds']),(905,1505))
            writer.execute('UPDATE general_runs SET started_at=%s WHERE run_id=%s',
                ((datetime.now(timezone.utc)-timedelta(seconds=1506)).isoformat(),self.parent))
            writer.commit()
        state=SimpleNamespace(ctx=SimpleNamespace(deadline=time.monotonic()-1,encounter_batch_active=True,
            conn_factory=self.connection),run_id=self.parent,batch_check_active=True)
        workflow._make_budget_check(state)()
        with self.connection() as probe:
            saved=json.loads(probe.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s',(self.parent,)).fetchone()['inputs_json'])['_batch_check']
        self.assertEqual((saved['child_wait_seconds'],saved['budget_seconds']),(1805,2405))
        self.assertGreater(state.ctx.deadline-time.monotonic(),890)
        self.assertLess(state.ctx.deadline-time.monotonic(),900)
        # A later smaller formal observation cannot shrink the saved allowance.
        smaller={**pending(),'T_source':'record_object_formula','object_count':1,'T':1500}
        with self.connection() as writer:self.set_limits(writer,child_id,smaller)
        state.ctx.deadline=time.monotonic()-1
        workflow._make_budget_check(state)()
        with self.connection() as probe:
            saved=json.loads(probe.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s',(self.parent,)).fetchone()['inputs_json'])['_batch_check']
        self.assertEqual((saved['child_wait_seconds'],saved['budget_seconds']),(1805,2405))

    def test_parent_refresh_commit_failure_does_not_extend_context_or_persist_marker(self):
        from contextlib import contextmanager
        from psycopg import OperationalError
        self.freeze(count=1)
        child_id=self.rows()[0]['child_run_id']
        with self.connection() as writer:
            self.set_limits(writer,child_id,pending())
            limits.freeze_packet_record_time_budget(writer,child_id,objects=8)
            writer.execute('UPDATE general_runs SET started_at=%s WHERE run_id=%s',
                ((datetime.now(timezone.utc)-timedelta(seconds=1506)).isoformat(),self.parent))
            writer.commit()
            before=writer.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s',(self.parent,)).fetchone()['inputs_json']
        class CommitFault:
            def __init__(self,conn):self.conn=conn
            def __getattr__(self,name):return getattr(self.conn,name)
            def commit(self):raise OperationalError('synthetic parent refresh commit failure')
        @contextmanager
        def connection():
            with self.connection() as conn:
                yield CommitFault(conn)
        deadline=time.monotonic()-1
        state=SimpleNamespace(ctx=SimpleNamespace(deadline=deadline,encounter_batch_active=True,
            conn_factory=connection),run_id=self.parent,batch_check_active=True)
        with self.assertRaises(OperationalError):workflow._make_budget_check(state)()
        self.assertEqual(state.ctx.deadline,deadline)
        with self.connection() as observer:
            after=observer.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s',(self.parent,)).fetchone()['inputs_json']
        self.assertEqual(after,before)

    def test_parent_hard_deadline_and_user_intent_survive_formal_growth(self):
        self.freeze(count=1)
        child_id=self.rows()[0]['child_run_id']
        with self.connection() as writer:
            self.set_limits(writer,child_id,pending())
            limits.freeze_packet_record_time_budget(writer,child_id,objects=8)
            row=writer.execute('SELECT skill_version_snapshot_json FROM general_runs WHERE run_id=%s',(self.parent,)).fetchone()
            snap=json.loads(row['skill_version_snapshot_json'] or '{}')
            snap['_runtime_limits']={'parent_deadline_at':'2000-01-01T00:00:00+00:00'}
            writer.execute('UPDATE general_runs SET skill_version_snapshot_json=%s WHERE run_id=%s',(json.dumps(snap),self.parent))
            writer.commit()
        state=SimpleNamespace(ctx=SimpleNamespace(deadline=time.monotonic()-1,encounter_batch_active=True,
            conn_factory=self.connection),run_id=self.parent,batch_check_active=True)
        with self.assertRaises(NodeFailure):workflow._make_budget_check(state)()
        with self.connection() as writer:
            from app.services.general_run_lifecycle_service import request_cancel_intent
            request_cancel_intent(writer,self.parent,source='user');writer.commit()
        with self.assertRaises(RunCancelled):workflow._make_budget_check(state)()


from tests.support.his_snapshot import SnapshotPGBase
from tests.unit import test_his_snapshot_runtime_pg as snapshot_fixture


class PacketBudgetEarlyFreezePG(SnapshotPGBase):
    read=snapshot_fixture.RuntimePG.read
    freeze=snapshot_fixture.RuntimePG.freeze
    confirm=snapshot_fixture.RuntimePG.confirm
    bound=snapshot_fixture.RuntimePG.bound
    host_run=snapshot_fixture.RuntimePG.host_run

    def test_formal_budget_is_visible_before_first_post_enumeration_deepcopy(self):
        from copy import deepcopy
        from uuid import uuid4
        from app.services import patient_record_snapshots as snapshots,patient_record_bound_snapshot as bound
        from app.services.tool_runtime import bound_document_input as document_input
        from app.services.tool_runtime.registry import RuntimeToolSet
        from app.services.knowledge_source_projection_service import HostReceiptRegistry
        from app.services.packet_v2_capacity import freeze_capacity
        from app.services.per_check_packet_contract import freeze_packet_version
        from tests.support.packet_v2 import version,ROUTE,CAPACITY
        raw=self.seed(empty=True)
        with self.connection() as conn:
            for number in range(8):
                conn.execute("""INSERT INTO mda_medcase_data(id,mcid,data_source,data_type,data_content,data_json)
                    VALUES(%s,%s,'LONGTERM_ORDER','MEDICATION',%s,%s::jsonb)""",
                    (uuid4().hex,raw,'合成原文😀'+str(number),json.dumps(dict(name='合成对象'+str(number),date='2026-01-01',kind='x'))))
        record_version=self.freeze(self.read(raw));eid=self.confirm(record_version['version_id'])
        run_id,context=self.bound(record_version,eid,source_only=True)
        skill=version(check_count=4)
        skill['skill_config']['packet_runtime']['concurrency']=4
        skill['output_schema']['result_contract']['source_rows']['selections'][0]['data_types']=['MEDICATION']
        skill['skill_config']['material_plan']['fact_preparation']['source_sets'][0]['data_types']=['MEDICATION']
        route=dict(ROUTE,capacity_contract=freeze_capacity(SimpleNamespace(model_capacity=deepcopy(CAPACITY)),
            skill['skill_config']['packet_runtime']))
        skill['_packet_snapshot']=freeze_packet_version(skill,run_id=run_id,content_hash='synthetic-content',route_identity=route)
        skill['_runtime_limits']=pending()
        with self.connection() as conn:
            row=conn.execute('SELECT skill_version_snapshot_json FROM general_runs WHERE run_id=%s',(run_id,)).fetchone()
            saved=json.loads(row['skill_version_snapshot_json'] or '{}');saved['_runtime_limits']=pending()
            conn.execute('UPDATE general_runs SET skill_version_snapshot_json=%s WHERE run_id=%s',(json.dumps(saved),run_id))
        enumerated=threading.Event();paused=threading.Event();release=threading.Event()
        original_enumerate=snapshots.bound_source_rows
        original_copy=document_input.deepcopy
        stopped=False
        def enumerate_rows(*args,**kwargs):
            value=original_enumerate(*args,**kwargs)
            self.assertEqual(len(value[0]['objects']),8)
            enumerated.set()
            return value
        def post_enum_copy(value):
            nonlocal stopped
            if enumerated.is_set() and not stopped:
                stopped=True;paused.set()
                self.assertTrue(release.wait(5),'main observer did not release post-enum pause')
            return original_copy(value)
        def construct():
            with self.connection() as conn,bound.reading_session(context):
                loop=ToolLoopBudget(SimpleNamespace());limits.apply_budget(loop,pending())
                adapter=document_input.BoundDocumentInput(conn=conn,run_id=run_id,context=context,version=skill,
                    tool_set=RuntimeToolSet(schemas=[],executors={}),
                    registry=HostReceiptRegistry(request_id=run_id,run_id=run_id),loop_budget=loop,
                    prompt='合成预算测试',user_input='合成输入')
                self.assertEqual(len(adapter.delivery.expected),8)
                self.assertEqual(loop.max_seconds,1800)
        with patch.object(snapshots,'bound_source_rows',side_effect=enumerate_rows), \
                patch.object(document_input,'deepcopy',side_effect=post_enum_copy), \
                patch('app.services.patient_record_qa_evidence.register',side_effect=AssertionError('source reads forbidden')), \
                ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(construct)
            try:
                self.assertTrue(paused.wait(5),'constructor did not reach first post-enumeration copy')
                with self.connection() as observer:
                    row=observer.execute('SELECT skill_version_snapshot_json FROM general_runs WHERE run_id=%s',(run_id,)).fetchone()
                formal=json.loads(row['skill_version_snapshot_json'])['_runtime_limits']
                self.assertEqual((formal.get('T_source'),formal['object_count'],formal['T']),('record_object_formula',8,2400))
            finally:release.set()
            future.result(timeout=5)

