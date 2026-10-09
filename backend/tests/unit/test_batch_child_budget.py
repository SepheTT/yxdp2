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
        release = threading.Event()
        exited = threading.Event()
        calls = []
        # Fast scheduler policy, frozen through the same production seam.
        with patch.object(batch, 'child_wait_budget', return_value=.15):
            self.freeze()
        before = self.rows()
        slow_id = before[0]['child_run_id']
        def model(run_id, *args, **kwargs):
            calls.append(run_id)
            if run_id == slow_id:
                try:
                    release.wait(10)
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
            with patch.object(tasks, '_execute_deep_agent', side_effect=model), \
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
