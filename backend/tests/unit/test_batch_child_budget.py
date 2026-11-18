"""Frozen budgets and per-record timeout isolation; synthetic reports only."""
from tests.support import test_env  # noqa: F401
import json
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services import batch_check_service as batch, general_task_service as tasks
from app.services import general_workflow_v2_runtime as runtime, general_workflow_v2_service as v2
from tests.unit import test_batch_check_s3s4_pg as fixture
from tests.unit.test_patient_record_material_blocks import INPUT, plan


class ChildBudgetTests(unittest.TestCase):
    def version(self, config):
        return dict(runtime_mode='deep_agent', execution_protocol='tool_runtime_v1',
                    input_schema_json=json.dumps(INPUT), skill_config_json=json.dumps(config))

    def test_material_default_explicit_and_template_limits(self):
        self.assertEqual(batch.child_wait_budget(self.version({'material_plan': plan()})), 905)
        self.assertEqual(batch.child_wait_budget(self.version({'material_plan': plan(
            limits={'max_run_seconds': 450, 'stop_supplement_seconds': 300})})), 455)
        self.assertEqual(batch.child_wait_budget(self.version({'template': {
            'id': 'check_one_record', 'variant': 'medication_review', 'version': 1}})), 905)

    def test_non_material_default_and_invalid_plan_does_not_silently_fallback(self):
        self.assertEqual(batch.child_wait_budget(self.version({})), 305)
        with self.assertRaises(ValueError):
            batch.child_wait_budget(self.version({'material_plan': plan(limits={'max_run_seconds': 432601})}))

    def test_expanded_schema_does_not_enlarge_legacy_child_wait(self):
        self.assertEqual(batch.child_wait_budget(self.version({'material_plan': plan(
            limits={'max_run_seconds':432600})})),905)

    def test_parent_uses_whole_scheduling_waves_and_frozen_child_wait(self):
        self.assertEqual(batch.batch_budget(3, child_seconds=905, concurrency=4), 1505)
        self.assertEqual(batch.batch_budget(5, child_seconds=905, concurrency=4), 2410)
        self.assertEqual(batch.batch_budget(3, child_seconds=905, concurrency=1), 3315)

    def test_waiter_accepts_material_child_finishing_after_300_seconds(self):
        clock = [0.0]
        snapshot = self.version({'material_plan': plan()})
        def row(*args):
            return {'status': 'success' if clock[0] >= 450 else 'running',
                    'skill_version_snapshot_json': json.dumps(snapshot)}
        def advance(*args):
            clock[0] += 150
        with patch.object(batch, 'child_row', side_effect=row), \
                patch.object(batch.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch.object(batch.time, 'sleep', side_effect=advance), \
                patch.object(batch, 'heartbeat'), patch.object(batch, 'request_child_cancel') as cancel:
            result = batch.wait_child(MagicMock(), SimpleNamespace(
                parent_run_id='parent', cancel_probe=lambda: False, deadline=1505), 'child')
        self.assertEqual(result['status'], 'success')
        self.assertEqual(clock[0], 450)
        cancel.assert_not_called()

    def test_waiter_unconfirmed_cancel_keeps_existing_grace_and_terminal_semantics(self):
        from app.services.general_workflow_v2_executors import NodeFailure, RunCancelled
        for cancelled in (False, True):
            with self.subTest(cancelled=cancelled):
                clock = [0.0]
                row = {'status':'running', 'skill_version_snapshot_json':'{}'}
                def advance(*args):
                    clock[0] += 1
                with patch.object(batch, 'child_row', return_value=row), \
                        patch.object(batch, 'child_wait_budget', return_value=5), \
                        patch.object(batch.time, 'monotonic', side_effect=lambda:clock[0]), \
                        patch.object(batch.time, 'sleep', side_effect=advance), \
                        patch.object(batch, 'heartbeat'), \
                        patch.object(batch, 'request_child_cancel', return_value=False) as cancel:
                    with self.assertRaises(RunCancelled if cancelled else NodeFailure) as raised:
                        batch.wait_child(MagicMock(), SimpleNamespace(parent_run_id='parent',
                            cancel_probe=lambda:cancelled, deadline=100), 'child')
                if not cancelled:
                    self.assertEqual(raised.exception.code, batch.CHILD_TIMEOUT_CODE)
                self.assertEqual(clock[0], 5)
                self.assertEqual(row['status'], 'running')
                cancel.assert_called_once()

    def test_janitor_uses_new_frozen_formula(self):
        now = datetime.now(timezone.utc)
        marker = dict(kind='encounter_batch_v1', inputs={'encounters': [{}] * 3},
                      child_wait_seconds=905, concurrency=3, budget_seconds=1505)
        row = dict(status='running', started_at=(now - timedelta(seconds=1200)).isoformat(),
                   last_heartbeat_at=now, inputs_json=json.dumps({'_batch_check': marker}))
        self.assertTrue(batch.active_long_batch(row, now))
        marker['budget_seconds'] = 999999
        self.assertFalse(batch.active_long_batch(dict(row, inputs_json=json.dumps({'_batch_check': marker})), now))


class ChildTimeoutPG(unittest.TestCase):
    setUpClass = classmethod(fixture.BatchLedgerPG.setUpClass.__func__)
    tearDownClass = classmethod(fixture.BatchLedgerPG.tearDownClass.__func__)
    connection = fixture.BatchLedgerPG.connection
    client = fixture.BatchLedgerPG.client
    upload = fixture.BatchLedgerPG.upload
    encounter = fixture.BatchLedgerPG.encounter
    readable = fixture.BatchLedgerPG.readable
    raw = fixture.BatchLedgerPG.raw
    freeze = fixture.BatchLedgerPG.freeze
    rows = fixture.BatchLedgerPG.rows

    def setUp(self):
        fixture.BatchLedgerPG.setUp(self)

    def completed(self, run_id, *args, **kwargs):
        item = next(row for row in self.rows() if row['child_run_id'] == run_id)
        return {'status': 'success', 'output': 'synthetic', 'artifacts': [],
                'patient_record_report_active': True, 'output_object': {
                    'encounter_ref': {k: item[k] for k in ('encounter_id', 'version_id')},
                    'analysis_completion': 'completed', 'issues': [], 'ledger_status': 'complete',
                    'ledger': [], 'material_coverage': {'expected_complete': True}}}

    def test_freeze_persists_budget_and_concurrency_reconfiguration_cannot_shorten_it(self):
        self.freeze()
        with self.connection() as conn:
            marker = json.loads(batch.child_row(conn, self.parent)['inputs_json'])['_batch_check']
            self.assertEqual(marker['child_wait_seconds'], 905)
            self.assertEqual(marker['concurrency'], 1)
            self.assertEqual(marker['budget_seconds'], 3315)
            with patch.object(batch, 'batch_concurrency', return_value=4):
                same = batch.freeze_batch_if_eligible(conn, self.parent, self.definition,
                    marker['inputs'], user_id=self.owner)
            self.assertEqual(same, marker)

    def test_legacy_parent_can_upgrade_budget_without_recreating_frozen_children(self):
        self.freeze()
        before = self.rows()
        with self.connection() as conn:
            inputs = json.loads(batch.child_row(conn, self.parent)['inputs_json'])
            legacy = inputs['_batch_check']
            legacy.pop('child_wait_seconds')
            legacy.pop('concurrency')
            legacy['budget_seconds'] = 1500
            conn.execute('UPDATE general_runs SET inputs_json=%s WHERE run_id=%s', (json.dumps(inputs), self.parent))
            upgraded = batch.freeze_batch_if_eligible(conn, self.parent, self.definition,
                legacy['inputs'], user_id=self.owner)
            self.assertEqual(upgraded['child_wait_seconds'], 905)
            self.assertEqual(upgraded['budget_seconds'], 3315)
        self.assertEqual(self.rows(), before)

    def test_terminal_child_with_live_lock_is_unfinished_without_aborting_other_items(self):
        from app.services import workflow_v2_iteration_store as store
        self.freeze(count=2)
        old = self.rows()[0]['child_run_id']
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET status='failed' WHERE run_id=%s", (old,))
        with self.connection() as live, store.executor_lock(live, old):
            live.commit()
            with patch.object(tasks, '_execute_deep_agent', side_effect=self.completed) as model:
                result = batch.execute_iteration(self.ctx)
            self.assertEqual(model.call_count, 1)
        self.assertEqual([r['status'] for r in result], ['pending', 'success'])
        self.assertEqual(result[0]['error_code'], batch.CHILD_TIMEOUT_CODE)
        self.assertEqual(self.rows()[0]['attempt'], 1)

    def test_timeout_cancel_row_lock_keeps_item_unfinished_and_sibling_success(self):
        from app.services.material_blocks import transaction
        with patch.object(batch, 'child_wait_budget', return_value=.25):
            self.freeze(count=2)
        before = self.rows()
        slow_id, sibling_id = [row['child_run_id'] for row in before]
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET status='running' WHERE run_id=%s", (slow_id,))
        with self.connection() as holder, self.connection() as control:
            holder.execute('SELECT run_id FROM general_runs WHERE run_id=%s FOR UPDATE', (slow_id,))
            with patch.object(transaction, 'LOCK_WAIT_MS', 30), \
                    patch.object(batch, 'child_wait_budget', return_value=.25), \
                    patch.object(batch, 'CANCEL_GRACE_SECONDS', .02), \
                    patch.object(tasks, '_execute_deep_agent', side_effect=self.completed) as model:
                result = batch.execute_iteration(self.ctx, control_conn=control)
            self.assertEqual([row['status'] for row in result], ['pending', 'success'])
            self.assertEqual(result[0]['error_code'], batch.CHILD_TIMEOUT_CODE)
            self.assertEqual(model.call_count, 1)
            # The failed UPDATE was rolled back; the controller can still use
            # its connection and never forges a terminal or delivered signal.
            child = batch.child_row(control, slow_id)
            self.assertEqual(child['status'], 'running')
            self.assertIsNone(child['cancel_requested_at'])
            self.assertIsNone(child['ended_at'])
            self.assertEqual(batch.child_row(control, self.parent)['status'], 'running')
        with self.connection() as conn:
            batch.request_child_cancel(conn, slow_id)
            self.assertIsNotNone(batch.child_row(conn, slow_id)['cancel_requested_at'])
            # Only the child's real executor may seal it. Simulate that receipt
            # after releasing its lock, then use the existing continuation path.
            conn.execute("UPDATE general_runs SET status='cancelled' WHERE run_id=%s", (slow_id,))
            conn.execute("UPDATE general_runs SET status='success' WHERE run_id=%s", (self.parent,))
        with self.connection() as conn:
            summary = batch.summary(conn, self.parent, user_id=self.owner)
            self.assertTrue(summary['can_continue'])
            self.assertEqual([item['status'] for item in summary['items']], ['not_completed', 'success'])
        with patch.object(tasks, '_execute_deep_agent', side_effect=self.completed) as model:
            batch.execute_iteration(self.ctx)
        after = self.rows()
        self.assertEqual([row['status'] for row in after], ['success', 'success'])
        self.assertEqual(model.call_count, 1, 'continuation runs only the unfinished child')
        self.assertNotEqual(after[0]['child_run_id'], slow_id)
        self.assertEqual(after[1]['child_run_id'], sibling_id)
        self.assertEqual(after[1]['attempt'], before[1]['attempt'])

    def test_cancel_lock_timeout_is_unconfirmed_even_with_existing_intent(self):
        from app.services.material_blocks import transaction
        self.freeze(count=1)
        child_id = self.rows()[0]['child_run_id']
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET status='running' WHERE run_id=%s", (child_id,))
            self.assertTrue(batch.request_child_cancel(conn, child_id))
            original = batch.child_row(conn, child_id)['cancel_requested_at']
        with self.connection() as holder, self.connection() as control:
            holder.execute('SELECT run_id FROM general_runs WHERE run_id=%s FOR UPDATE', (child_id,))
            with patch.object(transaction, 'LOCK_WAIT_MS', 30):
                self.assertFalse(batch.request_child_cancel(control, child_id))
            child = batch.child_row(control, child_id)
            self.assertEqual(child['cancel_requested_at'], original)
            self.assertEqual(child['status'], 'running')
        with self.connection() as conn:
            self.assertTrue(batch.request_child_cancel(conn, child_id))

    def test_cancel_commit_failure_is_not_an_unconfirmed_lock_attempt(self):
        from psycopg.errors import LockNotAvailable
        self.freeze(count=1)
        child_id = self.rows()[0]['child_run_id']
        class CommitFault:
            def __init__(self, conn): self.conn = conn
            def __getattr__(self, name): return getattr(self.conn, name)
            def commit(self): raise LockNotAvailable('synthetic commit failure')
        with self.connection() as conn:
            with self.assertRaises(LockNotAvailable):
                batch.request_child_cancel(CommitFault(conn), child_id)
            conn.rollback()

    def test_stop_cancel_row_lock_preserves_original_error_and_signals_other_child(self):
        from app.services.material_blocks import transaction
        from app.services.general_workflow_v2_executors import RunCancelled
        self.freeze(count=2)
        children = [row['child_run_id'] for row in self.rows()]
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET status='running' WHERE run_id=ANY(%s)", (children,))
            inputs = json.loads(batch.child_row(conn, self.parent)['inputs_json'])
            inputs['_batch_check']['concurrency'] = 2
            conn.execute('UPDATE general_runs SET inputs_json=%s WHERE run_id=%s', (json.dumps(inputs), self.parent))
        def stop_after_admission():
            if all(row['status'] == 'running' for row in self.rows()):
                raise original
        self.ctx.check_budget = stop_after_admission
        for original in (RuntimeError('synthetic parent budget exhausted'), RunCancelled()):
            with self.subTest(error=type(original).__name__):
                with self.connection() as conn:
                    conn.execute('UPDATE general_runs SET cancel_requested_at=NULL WHERE run_id=ANY(%s)', (children,))
                    for item in self.rows():
                        store = batch.store
                        store.update(conn, item, status='pending')
                with self.connection() as holder, self.connection() as control:
                    holder.execute('SELECT run_id FROM general_runs WHERE run_id=%s FOR UPDATE', (children[0],))
                    with patch.object(transaction, 'LOCK_WAIT_MS', 30), \
                            patch.object(batch, 'CANCEL_GRACE_SECONDS', .02), \
                            patch.object(tasks, '_execute_deep_agent') as model:
                        with self.assertRaises(type(original)) as raised:
                            batch.execute_iteration(self.ctx, control_conn=control)
                    self.assertIs(raised.exception, original)
                    model.assert_not_called()
                    locked = batch.child_row(control, children[0])
                    other = batch.child_row(control, children[1])
                    self.assertIsNone(locked['cancel_requested_at'])
                    self.assertIsNotNone(other['cancel_requested_at'])
                    self.assertEqual([locked['status'], other['status']], ['running', 'running'])

    def test_cancel_other_database_errors_still_interrupt_iteration(self):
        from psycopg import OperationalError
        with patch.object(batch, 'child_wait_budget', return_value=.02):
            self.freeze(count=1)
        child_id = self.rows()[0]['child_run_id']
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET status='running' WHERE run_id=%s", (child_id,))
        with patch.object(batch, 'CANCEL_GRACE_SECONDS', .02), \
                patch.object(batch, 'child_wait_budget', return_value=.02), \
                patch('app.services.general_run_lifecycle_service.request_cancel_intent', side_effect=OperationalError('synthetic connection failure')):
            with self.assertRaises(OperationalError):
                batch.execute_iteration(self.ctx)
        self.assertEqual(self.rows()[0]['status'], 'running')

    def test_timeout_confirmed_cancel_is_still_not_completed_and_other_report_survives(self):
        with patch.object(batch, 'child_wait_budget', return_value=.15):
            self.freeze(count=2)
        slow_id = self.rows()[0]['child_run_id']
        def model(run_id, *args, **kwargs):
            if run_id == slow_id:
                until = time.monotonic() + 3
                while time.monotonic() < until:
                    with self.connection() as conn:
                        if batch.child_row(conn, run_id)['cancel_requested_at']:
                            break
                    time.sleep(.01)
                else:
                    raise AssertionError('timeout cancellation was not delivered')
            return self.completed(run_id)
        with patch.object(tasks, '_execute_deep_agent', side_effect=model), \
                patch.object(batch, 'child_wait_budget', return_value=.15), \
                patch.object(batch, 'CANCEL_GRACE_SECONDS', .05):
            batch.execute_iteration(self.ctx)
        with self.connection() as conn:
            self.assertEqual(batch.child_row(conn, slow_id)['status'], 'cancelled')
            summary = batch.summary(conn, self.parent, user_id=self.owner)
        self.assertEqual([i['status'] for i in summary['items']], ['not_completed', 'success'])
        self.assertEqual(summary['counts']['counts_unknown'], 1)
        self.assertIsNone(summary['items'][0]['issue_count'])

    def test_late_saved_success_is_reconciled_without_rerun_or_unknown_reason(self):
        from app.services import encounter_skill_run_launch as launch, workflow_v2_iteration_store as store
        self.freeze(count=1)
        item = self.rows()[0]
        with self.connection() as conn, patch.object(tasks, '_execute_deep_agent', side_effect=self.completed):
            launch.execute_child(conn, item['child_run_id'])
            store.update(conn, item, status='pending', error_code=batch.CHILD_TIMEOUT_CODE)
            projected = batch.summary(conn, self.parent, user_id=self.owner)['items'][0]
            self.assertEqual(projected['status'], 'success')
            self.assertIsNone(projected['safe_reason'])
        with patch.object(tasks, '_execute_deep_agent') as model:
            batch.execute_iteration(self.ctx)
        model.assert_not_called()
        self.assertEqual(self.rows()[0]['attempt'], 1)
        self.assertEqual(self.rows()[0]['status'], 'success')

    def test_timeout_partial_parent_summary_and_continue_only_unfinished(self):
        from app.services import workflow_item_dispatch as dispatch
        real_task = dispatch.ItemTask
        entered = threading.Event()
        release = threading.Event()
        exited = threading.Event()
        calls = []
        # Freeze the same policy; control which task expires without racing PG.
        with patch.object(batch, 'child_wait_budget', return_value=.15):
            self.freeze()
        before = self.rows()
        slow_id = before[0]['child_run_id']
        def controlled_task(key, data, future=None):
            if key == slow_id:
                self.assertTrue(entered.wait(10), 'slow child did not enter before watchdog')
            elif future is not None:
                # Real child execution, terminal commit and thread exit must finish.
                # This fixture has concurrency=1; the dispatcher still observes the
                # actual Future and saved row, rather than a fabricated success.
                future.result(timeout=10)
            task = real_task(key, data, future)
            if key == slow_id:
                task.started_at -= 1  # past the frozen .15s deadline; clock unchanged
            return task
        def model(run_id, *args, **kwargs):
            calls.append(run_id)
            if run_id == slow_id:
                entered.set()
                try:
                    self.assertTrue(release.wait(30), 'slow child release watchdog expired')
                    return self.completed(run_id)
                finally:
                    exited.set()
            return self.completed(run_id)
        def resume():
            with self.connection() as conn:
                result = batch.continue_batch(conn, self.parent, user_id=self.owner)
            self.assertEqual(result['status'], 'queued')
            fn, identity, payload, version = self.submit.submit.call_args.args
            with patch.object(tasks, 'get_conn', self.connection), patch.object(runtime, 'get_conn', self.connection), \
                    patch.object(v2, 'require_workflow_v2_enabled'):
                fn(identity, payload, version)
        try:
            with patch.object(dispatch, 'ItemTask', side_effect=controlled_task), \
                    patch.object(tasks, '_execute_deep_agent', side_effect=model), \
                    patch.object(batch, 'CANCEL_GRACE_SECONDS', .02), \
                    patch.object(batch, 'child_wait_budget', return_value=.15):
                with self.connection() as conn:
                    conn.execute("UPDATE general_runs SET status='failed' WHERE run_id=%s", (self.parent,))
                resume()
                with self.connection() as conn:
                    parent = batch.child_row(conn, self.parent)
                    child = batch.child_row(conn, slow_id)
                    summary = batch.summary(conn, self.parent, user_id=self.owner)
                self.assertEqual(parent['status'], 'success')
                self.assertEqual(json.loads(parent['output_object_json'])['batch_status'], 'partially_completed')
                self.assertEqual(child['status'], 'running')
                self.assertIsNotNone(child['cancel_requested_at'])
                self.assertEqual(summary['counts']['success'], 2)
                self.assertEqual(summary['counts']['not_completed'], 1)
                self.assertEqual(summary['counts']['not_run'], 0)
                self.assertEqual(summary['counts']['failed'], 0)
                self.assertTrue(summary['unfinished'])
                self.assertEqual(summary['items'][0]['safe_reason'], '子检查超时/仍在运行，可稍后继续核对')
                # Continue while still live observes it, never duplicates it.
                resume()
                self.assertEqual(calls.count(slow_id), 1)
                self.assertEqual(len(calls), 3)
                self.assertEqual(self.rows()[0]['attempt'], 1)
                release.set()
                self.assertTrue(exited.wait(3))
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    with self.connection() as conn:
                        if batch.child_row(conn, slow_id)['status'] != 'running':
                            break
                    time.sleep(.01)
                resume()
                after = self.rows()
                self.assertEqual(len(calls), 4)
                self.assertEqual(after[0]['attempt'], 2)
                self.assertNotEqual(after[0]['child_run_id'], slow_id)
                self.assertEqual([r['child_run_id'] for r in after[1:]],
                                 [r['child_run_id'] for r in before[1:]])
                with self.connection() as conn:
                    final = batch.summary(conn, self.parent, user_id=self.owner)
                self.assertEqual(final['counts']['success'], 3)
                self.assertFalse(final['unfinished'])
        finally:
            release.set()
            exited.wait(3)
