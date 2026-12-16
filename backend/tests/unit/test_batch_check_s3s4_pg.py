"""S3/S4: private *_test schema, synthetic encounters and fake child models."""
from tests.support import test_env  # noqa: F401
import concurrent.futures
import json
import threading
import time
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from psycopg import OperationalError
from app.services import batch_check_service as batch, workflow_v2_iteration_store as store
from app.services import encounter_skill_run_launch as launch, general_task_service as tasks
from app.services import general_workflow_v2_service as v2
from app.services.general_workflow_v2_executors import NodeFailure, RunCancelled
from app.services.encounter_batch_workflow import fixed_batch_definition
from tests.unit import test_batch_check_pg as fixture


class BatchLedgerPG(unittest.TestCase):
    setUpClass = classmethod(fixture.BatchLaunchPG.setUpClass.__func__)
    tearDownClass = classmethod(fixture.BatchLaunchPG.tearDownClass.__func__)
    client = fixture.BatchLaunchPG.client
    connection = fixture.BatchLaunchPG.connection
    upload = fixture.BatchLaunchPG.upload
    encounter = fixture.BatchLaunchPG.encounter
    readable = fixture.BatchLaunchPG.readable
    raw = fixture.BatchLaunchPG.raw

    def setUp(self):
        serial = patch.object(batch, 'batch_concurrency', return_value=1)
        serial.start()
        self.addCleanup(serial.stop)
        fixture.BatchLaunchPG.setUp(self)
        with self.connection() as conn, patch.object(v2, 'require_workflow_v2_enabled'):
            _, _, self.definition = v2.compile_workflow_v2_for_version(conn,
                parent_skill=self.skill,
                workflow_definition=fixed_batch_definition(self.version),
                user_id=self.owner, is_admin=False, freeze_dependencies=True)
            self.wrapper_id = str(uuid.uuid4())
            conn.execute('''INSERT INTO skill_versions(skill_version_id,skill_id,version_label,runtime_mode,
                execution_protocol,runtime_status,is_published,compiled_dsl_json,input_schema_json,created_at)
                VALUES(%s,%s,'batch','workflow','tool_runtime_v1','ready',1,%s,%s,'fixture')''',
                (self.wrapper_id, self.sid, json.dumps(self.definition), json.dumps({'fields': [
                    {'key': 'encounters', 'type': 'list<encounter>', 'required': True}, {'key': 'focus', 'type': 'text'}]})))
            conn.execute('UPDATE general_runs SET skill_version_id=%s WHERE run_id=%s', (self.wrapper_id, self.parent))
            self.wrapper = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (self.wrapper_id,)).fetchone()
        self.ctx = SimpleNamespace(parent_run_id=self.parent, conn_factory=self.connection,
            check_budget=lambda: None, cancel_probe=lambda: False, deadline=time.monotonic() + 16000)

    def freeze(self, count=3, resources=None):
        resources = resources or [self.raw()['record']] + [dict(zip(('encounter_id', 'version_id'), self.readable())) for _ in range(count - 1)]
        with self.connection() as conn:
            batch.freeze_batch_if_eligible(conn, self.parent, self.definition,
                {'encounters': resources, 'focus': '固定范围'}, user_id=self.owner)
        return resources

    def saved_report(self, run_id, version, text, *args, **kwargs):
        return {'status': 'success', 'output': 'synthetic saved report',
            'output_object': {'analysis_completion': 'partial', 'issues': []},
            'patient_record_report_active': True, 'artifacts': []}

    def rows(self):
        with self.connection() as conn:
            return store.items(conn, self.parent)

    def test_quota_child_pauses_entire_batch_without_failing_items_and_can_resume(self):
        from app.llm.provider_quota import ProviderQuotaExhausted, CODE, ARREARS_MESSAGE
        self.freeze();calls=[]
        def child(run_id,*args,**kwargs):
            calls.append(run_id)
            if len(calls)==2:raise ProviderQuotaExhausted('Arrearage',400)
            return self.saved_report(run_id,*args,**kwargs)
        with patch.object(tasks,'_execute_deep_agent',side_effect=child):
            with self.assertRaises(ProviderQuotaExhausted):batch.execute_iteration(self.ctx)
        self.assertEqual(len(calls),2)
        paused=self.rows()
        self.assertEqual([r['status'] for r in paused],['success','pending','pending'])
        with self.connection() as conn:
            row=conn.execute('SELECT error_stage,error_text FROM general_runs WHERE run_id=%s',(calls[1],)).fetchone()
        self.assertEqual(row['error_stage'],CODE);self.assertEqual(row['error_text'],ARREARS_MESSAGE)  # explicit arrears code keeps the account text
        with patch.object(tasks,'_execute_deep_agent',side_effect=self.saved_report) as recovered:
            batch.execute_iteration(self.ctx)
        self.assertEqual(recovered.call_count,2)
        self.assertTrue(all(r['status']=='success' for r in self.rows()))
        self.assertEqual(self.rows()[0]['child_run_id'],paused[0]['child_run_id'])

    def test_failure_continues_and_reports_are_visible_before_next_child(self):
        self.freeze()
        before = self.rows()
        calls = []
        def child(run_id, *args, **kwargs):
            calls.append(run_id)
            if len(calls) == 2:
                with self.connection() as observer:
                    row = observer.execute('SELECT status,output_object_json FROM general_runs WHERE run_id=%s', (calls[0],)).fetchone()
                    self.assertEqual(row['status'], 'success')
                    self.assertEqual(json.loads(row['output_object_json'])['analysis_completion'], 'partial')
                    self.assertEqual(store.items(observer, self.parent)[0]['status'], 'success')
                raise RuntimeError('synthetic child failure')
            return self.saved_report(run_id, *args, **kwargs)
        with patch.object(tasks, '_execute_deep_agent', side_effect=child):
            result = batch.execute_iteration(self.ctx)
        self.assertEqual([r['status'] for r in result], ['success', 'failed', 'success'])
        self.assertEqual(calls, [r['child_run_id'] for r in before])
        self.assertEqual(result[1]['error_code'], 'workflow_batch_child_failed')
        self.assertNotIn('synthetic child failure', json.dumps(result))

    def test_published_stream_launch_freezes_once_and_runs_each_child_once(self):
        """Public streaming launch: frozen before commit, marker survives the handoff, no second freeze."""
        import asyncio
        from app.services import skill_run_service as streams, general_workflow_v2_runtime as runtime
        resources = [self.raw()['record'], dict(zip(('encounter_id', 'version_id'), self.readable()))]
        calls = []
        def child(run_id, *args, **kwargs):
            calls.append(run_id)
            return self.saved_report(run_id, *args, **kwargs)
        async def consume(stream):
            return [chunk async for chunk in stream]
        with patch.object(v2, 'require_workflow_v2_enabled'), \
             patch.object(tasks, '_execute_deep_agent', side_effect=child), \
             patch.object(tasks, 'get_conn', self.connection), \
             patch.object(streams, 'get_conn', self.connection), \
             patch.object(runtime, 'get_conn', self.connection), \
             patch('app.services.material_blocks.templates.assert_template_selection'):
            with self.connection() as conn:
                run_id, stream = asyncio.run(streams.stream_skill_run(conn, self.skill, self.wrapper,
                    user_id=self.owner, is_admin=False, inputs={'encounters': resources, 'focus': '固定范围'},
                    run_purpose='production_review'))
                with self.connection() as observer:
                    frozen = store.items(observer, run_id)
                    self.assertEqual(len(frozen), 2)
                asyncio.run(consume(stream))
        with self.connection() as conn:
            items = store.items(conn, run_id)
            children = conn.execute('SELECT run_id FROM general_runs WHERE parent_run_id=%s', (run_id,)).fetchall()
            parent = conn.execute('SELECT status,inputs_json FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
        self.assertEqual([i['child_run_id'] for i in items], [i['child_run_id'] for i in frozen])
        self.assertEqual(sorted(c['run_id'] for c in children), sorted(i['child_run_id'] for i in frozen))
        self.assertEqual(sorted(calls), sorted(i['child_run_id'] for i in frozen))
        self.assertIn('_batch_check', json.loads(parent['inputs_json']))
        self.assertEqual([i['status'] for i in items], ['success', 'success'])

    def test_fifty_rows_are_frozen_atomically_and_unique(self):
        self.freeze(count=50)
        rows = self.rows()
        self.assertEqual(len(rows), 50)
        self.assertEqual([r['item_index'] for r in rows], list(range(50)))
        self.assertEqual({r['status'] for r in rows}, {'pending'})
        with self.connection() as conn:
            n = conn.execute('SELECT count(*) AS n FROM encounter_run_bindings b JOIN general_runs r ON r.run_id=b.run_id WHERE r.parent_run_id=%s', (self.parent,)).fetchone()['n']
            self.assertEqual(n, 50)
        with patch.object(tasks, '_execute_deep_agent', side_effect=self.saved_report):
            result = batch.execute_iteration(self.ctx)
        self.assertEqual(len(result), 50)
        self.assertEqual({r['status'] for r in result}, {'success'})

    def test_binding_and_ledger_faults_roll_back_entire_freeze(self):
        original = store.insert
        def fail(conn, parent, index, *args, **kwargs):
            if index == 1:
                raise OperationalError('synthetic store failure')
            return original(conn, parent, index, *args, **kwargs)
        with patch.object(store, 'insert', side_effect=fail), self.assertRaises(OperationalError):
            self.freeze()
        self.assertEqual(self.rows(), [])
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs WHERE parent_run_id=%s', (self.parent,)).fetchone()['n'], 0)
        self.freeze()
        self.assertEqual(len(self.rows()), 3)

    def test_child_success_ledger_crash_reconciles_without_rerunning_partial(self):
        self.freeze(count=2)
        original = store.update
        def fail(conn, item, **kwargs):
            if item['item_index'] == 0 and kwargs['status'] == 'success':
                raise OperationalError('ledger commit failed')
            return original(conn, item, **kwargs)
        with patch.object(tasks, '_execute_deep_agent', side_effect=self.saved_report) as runtime:
            with patch.object(store, 'update', side_effect=fail), self.assertRaises(OperationalError):
                batch.execute_iteration(self.ctx)
            self.assertEqual(runtime.call_count, 1)
            first = self.rows()[0]['child_run_id']
            result = batch.execute_iteration(self.ctx)
            self.assertEqual(runtime.call_count, 2, 'the saved partial first report is not rerun')
            self.assertEqual(result[0]['child_run_id'], first)
            self.assertEqual([r['status'] for r in result], ['success', 'success'])

    def test_real_item_update_then_commit_failure_rolls_back_and_stops_dispatch(self):
        self.freeze(count=2)
        original = store.update
        class CommitFault:
            def __init__(self, conn): self.conn = conn
            def __getattr__(self, name): return getattr(self.conn, name)
            def commit(self): raise OperationalError('injected commit failure')
        def fail(conn, item, **kwargs):
            if item['item_index'] == 0 and kwargs['status'] == 'success':
                return original(CommitFault(conn), item, **kwargs)
            return original(conn, item, **kwargs)
        with patch.object(tasks, '_execute_deep_agent', side_effect=self.saved_report) as model:
            with patch.object(store, 'update', side_effect=fail), self.assertRaises(OperationalError): batch.execute_iteration(self.ctx)
            self.assertEqual(model.call_count, 1)
            self.assertEqual([r['status'] for r in self.rows()], ['running', 'pending'])
            batch.execute_iteration(self.ctx)
            self.assertEqual(model.call_count, 2)

    def test_resume_failed_attempt_clones_binding_and_keeps_old_report_and_inputs(self):
        self.freeze(count=2)
        rows = self.rows()
        old = rows[0]['child_run_id']
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET status='failed',output='old failure' WHERE run_id=%s", (old,))
            store.update(conn, rows[0], status='failed', error_code='synthetic')
        with patch.object(tasks, '_execute_deep_agent', side_effect=self.saved_report):
            batch.execute_iteration(self.ctx)
        new = self.rows()[0]
        self.assertEqual(new['attempt'], 2)
        self.assertNotEqual(new['child_run_id'], old)
        with self.connection() as conn:
            a = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (old,)).fetchone()
            b = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (new['child_run_id'],)).fetchone()
            self.assertEqual(a['status'], 'failed'); self.assertEqual(a['output'], 'old failure')
            self.assertEqual(a['inputs_json'], b['inputs_json'])
            self.assertEqual(a['skill_version_snapshot_json'], b['skill_version_snapshot_json'])
            ca = conn.execute('SELECT context_json FROM encounter_run_bindings WHERE run_id=%s', (old,)).fetchone()
            cb = conn.execute('SELECT context_json FROM encounter_run_bindings WHERE run_id=%s', (new['child_run_id'],)).fetchone()
            aa, bb = json.loads(ca['context_json']), json.loads(cb['context_json'])
            aa.pop('general_run_id'); bb.pop('general_run_id')
            self.assertEqual(aa, bb)
            with self.assertRaises(RuntimeError): store.update(conn, rows[0], status='failed')

    def test_manual_continue_clones_stopped_success_keeps_old_result_and_completed_sibling(self):
        self.freeze(count=2)
        rows = self.rows()
        old, sibling = [r['child_run_id'] for r in rows]
        reports = []
        with self.connection() as conn:
            for n,row in enumerate(rows):
                report = dict(encounter_ref={k:row[k] for k in ('encounter_id','version_id')},
                    facts=[],issues=[],gaps=[],ledger=[],ledger_status='not_applicable',
                    analysis_completion='not_completed' if n == 0 else 'completed',
                    material_coverage=dict(ledger_mode='not_applicable',question_scoped=True,
                        stop_reason='findings_required' if n == 0 else 'findings_complete'))
                reports.append(report)
                conn.execute("UPDATE general_runs SET status='success',output='synthetic preserved report',output_object_json=%s WHERE run_id=%s",
                    (json.dumps(report),row['child_run_id']))
                store.update(conn,row,status='success')
            conn.execute("UPDATE general_runs SET status='success' WHERE run_id=%s",(self.parent,))
        # Background reconciliation must keep the saved success, even when incomplete.
        with self.connection() as conn:
            self.assertEqual(batch.continue_batch(conn,self.parent,user_id=self.owner,janitor_claimed=True)['status'],'success')
        self.assertEqual(self.rows()[0]['child_run_id'],old)
        self.assertEqual(self.submit.submit.call_count,0)
        with self.connection() as conn:
            child = conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(old,)).fetchone()
            self.assertTrue(batch.project_item(self.rows()[0],child,reports[0])['retry_available'])
            self.assertEqual(batch.continue_batch(conn,self.parent,user_id=self.owner)['status'],'queued')
        current = self.rows()
        self.assertNotEqual(current[0]['child_run_id'],old)
        self.assertEqual(current[0]['attempt'],2)
        self.assertEqual(current[1]['child_run_id'],sibling)
        self.assertEqual(current[1]['status'],'success')
        with self.connection() as conn:
            previous = conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(old,)).fetchone()
            new = conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(current[0]['child_run_id'],)).fetchone()
            self.assertEqual(previous['output'],'synthetic preserved report')
            self.assertEqual(json.loads(previous['output_object_json']),reports[0])
            self.assertEqual(previous['status'],'success')
            self.assertEqual(new['status'],'queued')
            self.assertEqual(new['inputs_json'],previous['inputs_json'])
            self.assertEqual(new['skill_version_snapshot_json'],previous['skill_version_snapshot_json'])
            self.assertEqual(len(json.loads(current[0]['attempts_json'])),2)
        self.assertEqual(self.submit.submit.call_count,1)

    def test_two_continue_requests_submit_once_and_do_not_touch_running_child(self):
        self.freeze(count=1)
        child = self.rows()[0]['child_run_id']
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET status='failed' WHERE run_id=%s", (self.parent,))
            conn.execute("UPDATE general_runs SET status='running',last_heartbeat_at=now() WHERE run_id=%s", (child,))
        gate = threading.Barrier(2)
        def resume():
            gate.wait()
            with self.connection() as conn:
                return batch.continue_batch(conn, self.parent, user_id=self.owner)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: resume(), range(2)))
        self.assertEqual(self.submit.submit.call_count, 1)
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT status FROM general_runs WHERE run_id=%s', (child,)).fetchone()['status'], 'running')
        self.assertEqual({r['status'] for r in results}, {'queued'})

    def test_live_running_child_is_waited_for_and_never_reset(self):
        self.freeze(count=1)
        child = self.rows()[0]['child_run_id']
        ready, release = threading.Event(), threading.Event()
        def hold_child():
            with self.connection() as conn, store.executor_lock(conn, child) as acquired:
                self.assertTrue(acquired)
                conn.execute("UPDATE general_runs SET status='running' WHERE run_id=%s", (child,)); conn.commit()
                ready.set(); release.wait(5)
                conn.execute("UPDATE general_runs SET status='success',output_object_json=%s WHERE run_id=%s", (json.dumps({'analysis_completion': 'not_completed'}), child)); conn.commit()
        thread = threading.Thread(target=hold_child)
        thread.start(); self.addCleanup(thread.join, 5); self.addCleanup(release.set)
        self.assertTrue(ready.wait(5))
        with self.connection() as conn:
            row = batch.child_row(conn, child)
            self.assertEqual(row['status'], 'running')
        with patch.object(launch, 'execute_child') as executor:
            release.set()
            result = batch.execute_iteration(self.ctx)
            executor.assert_not_called()
        self.assertEqual(result, [{'child_run_id': child, 'status': 'success'}])

    def test_cancel_running_child_and_late_success_do_not_start_next_item(self):
        self.freeze(count=2)
        entered, release = threading.Event(), threading.Event()
        def slow(*args, **kwargs):
            entered.set(); release.wait(5)
            return self.saved_report(*args, **kwargs)
        self.ctx.cancel_probe = entered.is_set
        with patch.object(tasks, '_execute_deep_agent', side_effect=slow) as runtime, patch.object(batch, 'CANCEL_GRACE_SECONDS', 0.05):
            with self.assertRaises(RunCancelled): batch.execute_iteration(self.ctx)
            self.assertTrue(entered.wait(2))
            rows = self.rows()
            self.assertEqual([r['status'] for r in rows], ['running', 'pending'])
            with self.connection() as conn:
                row = batch.child_row(conn, rows[0]['child_run_id'])
                self.assertEqual(row['status'], 'running')
                self.assertIsNotNone(row['cancel_requested_at'])
            release.set()
            # A cancelled child can finish late; its own lifecycle persists
            # cancelled, while the pending next child stays untouched.
            limit = time.monotonic() + 5
            while time.monotonic() < limit:
                with self.connection() as conn:
                    if batch.child_row(conn, rows[0]['child_run_id'])['status'] != 'running': break
                time.sleep(0.01)
            self.assertEqual(runtime.call_count, 1)
        self.assertEqual(self.rows()[1]['status'], 'pending')

    def test_cancelled_child_ending_after_grace_settles_original_ledger(self):
        self.freeze(count=2)
        entered, release = threading.Event(), threading.Event()

        def slow(*args, **kwargs):
            entered.set()
            release.wait(5)
            return self.saved_report(*args, **kwargs)

        self.ctx.cancel_probe = entered.is_set
        try:
            with patch.object(tasks, '_execute_deep_agent', side_effect=slow) as runtime, \
                    patch.object(batch, 'CANCEL_GRACE_SECONDS', .05):
                with self.assertRaises(RunCancelled):
                    batch.execute_iteration(self.ctx)
                before = self.rows()
                self.assertEqual([r['status'] for r in before], ['running', 'pending'])
                release.set()
                limit = time.monotonic() + 3
                while time.monotonic() < limit and self.rows()[0]['status'] == 'running':
                    time.sleep(.01)
                with self.connection() as conn:
                    child = batch.child_row(conn, before[0]['child_run_id'])
                self.assertEqual(child['status'], 'cancelled')
                after = self.rows()
                self.assertEqual([r['status'] for r in after], ['failed', 'pending'])
                self.assertEqual(after[0]['child_run_id'], before[0]['child_run_id'])
                self.assertEqual(after[0]['attempt'], before[0]['attempt'])
                self.assertEqual(runtime.call_count, 1, 'settlement must never start another model run')
        finally:
            release.set()

    def test_repeated_cancel_settles_historical_terminal_child_without_restarting(self):
        self.freeze(count=2)
        before = self.rows()
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET status='cancelled' WHERE run_id=ANY(%s)",
                         ([self.parent, before[0]['child_run_id']],))
            conn.execute("UPDATE workflow_v2_iteration_items SET status='running' "
                         "WHERE parent_run_id=%s AND item_index=0", (self.parent,))
        with patch.object(tasks, '_execute_deep_agent') as model, \
                patch('app.services.batch_report_service.ensure_batch_report') as report:
            for _ in range(2):
                with self.connection() as conn:
                    result = batch.cancel_batch(conn, self.parent, user_id=self.owner)
                self.assertEqual(result['status'], 'cancelled')
            model.assert_not_called()
            report.assert_not_called()
        after = self.rows()
        self.assertEqual([r['status'] for r in after], ['failed', 'pending'])
        self.assertEqual([(r['child_run_id'], r['attempt']) for r in after],
                         [(r['child_run_id'], r['attempt']) for r in before])

    def test_child_timeout_requests_cancel_without_false_terminal_and_dispatches_next(self):
        with patch.object(batch, 'child_wait_budget', return_value=.15):
            self.freeze(count=2)
        release = threading.Event()
        slow_id = self.rows()[0]['child_run_id']
        def slow(*args, **kwargs):
            if args[0] == slow_id:
                release.wait(5)
            return self.saved_report(*args, **kwargs)
        try:
            with patch.object(tasks, '_execute_deep_agent', side_effect=slow), \
                    patch.object(batch, 'child_wait_budget', return_value=.15), \
                    patch.object(batch, 'CANCEL_GRACE_SECONDS', 0.02):
                batch.execute_iteration(self.ctx)
                self.assertEqual([r['status'] for r in self.rows()], ['pending', 'success'])
                with self.connection() as conn:
                    child = batch.child_row(conn, slow_id)
                    self.assertEqual(child['status'], 'running')
                    self.assertIsNotNone(child['cancel_requested_at'])
        finally:
            release.set()
        # Wait for this fake executor to leave its private schema before teardown.
        limit = time.monotonic() + 5
        while time.monotonic() < limit:
            with self.connection() as conn:
                if batch.child_row(conn, self.rows()[0]['child_run_id'])['status'] != 'running': break
            time.sleep(0.01)

    def test_resume_rejects_actor_acl_wrapper_and_snapshot_drift(self):
        self.freeze(count=1)
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET status='failed' WHERE run_id=%s", (self.parent,))
        with self.connection() as conn, self.assertRaises(HTTPException):
            batch.continue_batch(conn, self.parent, user_id=self.other)
        with self.connection() as conn:
            conn.execute("UPDATE skill_versions SET skill_config_json='{}' WHERE skill_version_id=%s", (self.wrapper_id,))
        with self.connection() as conn, self.assertRaises(HTTPException):
            batch.continue_batch(conn, self.parent, user_id=self.owner)
        self.submit.submit.assert_not_called()

    def test_void_one_item_after_freeze_fails_only_that_item(self):
        self.freeze(count=3)
        rows = self.rows()
        with self.connection() as conn:
            conn.execute("UPDATE encounter_versions SET status='voided' WHERE version_id=%s", (rows[1]['version_id'],))
        with patch.object(tasks, '_execute_deep_agent', side_effect=self.saved_report) as model:
            result = batch.execute_iteration(self.ctx)
        self.assertEqual([r['status'] for r in result], ['success', 'failed', 'success'])
        self.assertEqual(model.call_count, 2)

    def test_janitor_preserves_active_bounded_batch_only(self):
        self.freeze(count=50)
        now = datetime.now(timezone.utc)
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET started_at=%s,last_heartbeat_at=%s WHERE run_id=%s", ((now - timedelta(hours=2, minutes=10)).isoformat(), now, self.parent))
            tasks.janitor_cleanup_stale_general_runs(conn)
            self.assertEqual(conn.execute('SELECT status FROM general_runs WHERE run_id=%s', (self.parent,)).fetchone()['status'], 'running')
            conn.execute('UPDATE general_runs SET last_heartbeat_at=%s WHERE run_id=%s', (now - timedelta(minutes=2), self.parent))
            tasks.janitor_cleanup_stale_general_runs(conn)
            # A silent parent whose executor lock is free is resumed, not failed.
            row = conn.execute('SELECT status,options_json FROM general_runs WHERE run_id=%s', (self.parent,)).fetchone()
            self.assertEqual(row['status'], 'queued')
            self.assertEqual(json.loads(row['options_json'])['_resume_attempts'], 1)
            self.assertEqual(self.submit.submit.call_count, 1)

    def test_continue_cancel_api_are_private_and_use_original_ledger(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.v1 import skill_runs
        from app.api.deps import get_db, get_current_user
        from app.services.patient_record_run_context import load_user
        self.freeze(count=1)
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET status='failed' WHERE run_id=%s", (self.parent,))
            actor = load_user(conn, self.owner)
        app = FastAPI(); app.include_router(skill_runs.router)
        def db():
            with self.connection() as conn: yield conn
        app.dependency_overrides[get_db] = db
        # Override identity at the shared dependency; keep the real role gates.
        # New FastAPI includes routers lazily, so app.routes is not the flattened
        # endpoint list and inspecting direct dependant children misses auth.
        app.dependency_overrides[get_current_user] = lambda: actor
        with TestClient(app) as client:
            self.assertEqual(client.post(f'/skill-runs/{self.parent}/continue').status_code, 200)
            response = client.post(f'/skill-runs/{self.parent}/cancel')
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['data']['status'], 'cancelled')
        self.assertEqual(self.submit.submit.call_count, 1)

    def test_public_create_freezes_every_child_before_submitting_parent_and_is_atomic(self):
        resources = [self.raw()['record'], dict(zip(('encounter_id', 'version_id'), self.readable()))]
        def policy(conn, skill_id, **kwargs):
            selected = self.wrapper if kwargs.get('explicit_version_id') == self.wrapper_id else self.version
            return {'can_run': True, 'skill': self.skill, 'version': selected}
        def submitted(fn, run_id, *args):
            with self.connection() as observer:
                rows = store.items(observer, run_id)
                self.assertEqual(len(rows), 2)
                self.assertEqual({r['status'] for r in rows}, {'pending'})
                self.assertTrue(all(observer.execute('SELECT run_id FROM encounter_run_bindings WHERE run_id=%s', (r['child_run_id'],)).fetchone() for r in rows))
        with self.connection() as conn, patch.object(tasks, 'resolve_runtime_policy', side_effect=policy), \
                patch.object(self.submit, 'submit', side_effect=submitted), patch.object(tasks, '_execute_deep_agent') as models:
            created = tasks.create_general_task(conn, {'skill_id': self.sid, 'general_input': {'encounters': resources, 'focus': '固定'}},
                                               user_id=self.owner, skill_version_id=self.wrapper_id)
            self.assertEqual(created['status'], 'queued')
            models.assert_not_called()
        with self.connection() as conn, patch.object(tasks, 'resolve_runtime_policy', side_effect=policy):
            before = conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n']
            with patch.object(store, 'insert', side_effect=OperationalError('freeze write failed')):
                with self.assertRaises(OperationalError):
                    tasks.create_general_task(conn, {'skill_id': self.sid, 'general_input': {'encounters': resources}},
                                              user_id=self.owner, skill_version_id=self.wrapper_id)
            conn.commit()  # Even a caller catching the exception cannot leave half a batch.
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n'], before)

    def test_completed_ledger_parent_summary_crash_can_rebuild_without_any_child_call(self):
        from app.services import general_workflow_v2_runtime as rt
        self.freeze(count=2)
        with patch.object(tasks, '_execute_deep_agent', side_effect=self.saved_report): batch.execute_iteration(self.ctx)
        identities = [r['child_run_id'] for r in self.rows()]
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET status='failed' WHERE run_id=%s", (self.parent,))
            batch.continue_batch(conn, self.parent, user_id=self.owner)
        fn, run_id, payload, version = self.submit.submit.call_args.args
        with patch.object(tasks, 'get_conn', self.connection), patch.object(rt, 'get_conn', self.connection), \
                patch.object(v2, 'require_workflow_v2_enabled'), patch.object(tasks, '_execute_deep_agent') as model:
            fn(run_id, payload, version)
            model.assert_not_called()
        with self.connection() as conn:
            parent = conn.execute('SELECT status,output_object_json FROM general_runs WHERE run_id=%s', (self.parent,)).fetchone()
        self.assertEqual(parent['status'], 'success')
        self.assertEqual(json.loads(parent['output_object_json'])['batch_status'], 'all_succeeded')
        self.assertEqual([r['child_run_id'] for r in self.rows()], identities)

    def test_cancel_arriving_after_runtime_result_wins_parent_terminal_save(self):
        from app.services import general_workflow_v2_runtime as rt
        self.freeze(count=1)
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET status='failed' WHERE run_id=%s", (self.parent,))
            batch.continue_batch(conn, self.parent, user_id=self.owner)
        fn, run_id, payload, version = self.submit.submit.call_args.args
        def runtime(conn, **kwargs):
            batch.cancel_batch(conn, run_id, user_id=self.owner)
            return {'status': 'success', 'output': '', 'output_object': {'reports': []},
                    'batch_check_active': True, 'artifacts': []}
        with patch.object(tasks, 'get_conn', self.connection), patch.object(rt, 'execute_general_workflow_v2', side_effect=runtime), \
                patch.object(v2, 'require_workflow_v2_enabled'):
            fn(run_id, payload, version)
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT status FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()['status'], 'cancelled')

    def test_new_publish_does_not_retarget_old_wrapper_or_child_during_resume(self):
        from app.services import general_workflow_v2_runtime as rt
        self.freeze(count=2)
        first = self.rows()[0]['child_run_id']
        with self.connection() as conn, patch.object(tasks, '_execute_deep_agent', side_effect=self.saved_report):
            launch.execute_child(conn, first)
            conn.execute('UPDATE skill_versions SET is_published=0 WHERE skill_version_id IN (%s,%s)', (self.wrapper_id, self.svid))
            conn.execute("UPDATE general_runs SET status='failed' WHERE run_id=%s", (self.parent,))
            conn.commit()
            batch.continue_batch(conn, self.parent, user_id=self.owner)
        fn, run_id, payload, version = self.submit.submit.call_args.args
        self.assertEqual(version['is_published'], 0)
        with patch.object(tasks, 'get_conn', self.connection), patch.object(rt, 'get_conn', self.connection), \
                patch.object(v2, 'require_workflow_v2_enabled'), patch.object(tasks, '_execute_deep_agent', side_effect=self.saved_report) as model:
            fn(run_id, payload, version)
            self.assertEqual(model.call_count, 1)
            self.assertEqual(model.call_args.args[1]['skill_version_id'], self.svid)
        with self.connection() as conn:
            row = conn.execute('SELECT status,skill_version_id FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
        self.assertEqual(row['status'], 'success')
        self.assertEqual(row['skill_version_id'], self.wrapper_id)
        self.assertEqual(self.rows()[0]['child_run_id'], first)

    def test_terminal_row_with_still_live_executor_cannot_create_retry(self):
        self.freeze(count=1)
        old = self.rows()[0]['child_run_id']
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET status='failed' WHERE run_id=%s", (old,))
        with self.connection() as live, store.executor_lock(live, old):
            live.commit()
            with self.connection() as conn, self.assertRaises(NodeFailure): launch.retry_child(conn, old)
        self.assertEqual(self.rows()[0]['attempt'], 1)

    def test_stale_running_child_without_executor_is_not_assumed_terminal(self):
        with patch.object(batch, 'child_wait_budget', return_value=.15):
            self.freeze(count=2)
        rows = self.rows()
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET status='running',last_heartbeat_at=%s WHERE run_id=%s",
                         (datetime.now(timezone.utc) - timedelta(hours=3), rows[0]['child_run_id']))
        with patch.object(batch, 'CANCEL_GRACE_SECONDS', 0.02), \
                patch.object(batch, 'child_wait_budget', return_value=.15), \
                patch.object(tasks, '_execute_deep_agent', side_effect=self.saved_report) as executor:
            batch.execute_iteration(self.ctx)
            self.assertEqual(executor.call_count, 1)
            self.assertNotEqual(executor.call_args.args[0], rows[0]['child_run_id'])
        with self.connection() as conn:
            current = batch.child_row(conn, rows[0]['child_run_id'])
            self.assertEqual(current['status'], 'running')
            self.assertIsNotNone(current['cancel_requested_at'])
        self.assertEqual([r['attempt'] for r in self.rows()], [1, 1])

    def test_child_permission_revocation_is_isolated_and_actor_disable_rejects_continue(self):
        self.freeze(count=3)
        rows = self.rows()
        with self.connection() as conn:
            conn.execute('UPDATE encounters SET uploaded_by=%s WHERE encounter_id=%s', (self.other, rows[1]['encounter_id']))
        with patch.object(tasks, '_execute_deep_agent', side_effect=self.saved_report) as model:
            result = batch.execute_iteration(self.ctx)
        self.assertEqual([r['status'] for r in result], ['success', 'failed', 'success'])
        self.assertEqual(model.call_count, 2)
        with self.connection() as conn:
            conn.execute('UPDATE users SET is_active=false WHERE user_id=%s', (self.owner,))
        with self.connection() as conn, self.assertRaises(HTTPException):
            batch.continue_batch(conn, self.parent, user_id=self.owner)

    def test_binding_transaction_interruption_leaves_no_child_or_item(self):
        from app.services import patient_record_run_context as contexts
        original = contexts.bind_run
        def fault(conn, *args, **kwargs):
            original(conn, *args, **kwargs)
            raise OperationalError('binding transaction interrupted')
        with patch.object(contexts, 'bind_run', side_effect=fault), self.assertRaises(OperationalError): self.freeze(count=2)
        self.assertEqual(self.rows(), [])
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs WHERE parent_run_id=%s', (self.parent,)).fetchone()['n'], 0)

    def test_failed_admission_is_rechecked_but_cannot_bind_newer_content_on_resume(self):
        resources = [self.raw()['record'], dict(zip(('encounter_id', 'version_id'), self.readable()))]
        original = launch.create_child
        def revoke_after_preflight(conn, *args, **kwargs):
            if kwargs['inputs']['record']['version_id'] == resources[1]['version_id']:
                # Submission was readable; revocation races the real child
                # launch, which must retain its independent live ACL check.
                with self.connection() as revoked:
                    revoked.execute('UPDATE encounters SET uploaded_by=%s WHERE encounter_id=%s',
                        (self.other, resources[1]['encounter_id']))
            return original(conn, *args, **kwargs)
        with patch.object(launch, 'create_child', side_effect=revoke_after_preflight):
            self.freeze(resources=resources)
        self.assertIsNone(self.rows()[1]['child_run_id'])
        with patch.object(tasks, '_execute_deep_agent', side_effect=self.saved_report) as model:
            batch.execute_iteration(self.ctx)
            self.assertEqual(model.call_count, 1)
            first = self.rows()[0]['child_run_id']
            with self.connection() as conn:
                conn.execute('UPDATE encounters SET uploaded_by=%s WHERE encounter_id=%s', (self.owner, resources[1]['encounter_id']))
            result = batch.execute_iteration(self.ctx)
            self.assertEqual(model.call_count, 1)
        self.assertEqual(self.rows()[1]['attempt'], 2)
        self.assertEqual(result[0]['child_run_id'], first)
        self.assertEqual(result[1]['error_code'], 'workflow_batch_freeze_missing')
