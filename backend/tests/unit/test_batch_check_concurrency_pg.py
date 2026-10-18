"""Concurrent child execution with real isolated PG ledgers and fake L7 calls."""
from tests.support import test_env  # noqa: F401
import threading
import time
import unittest
from unittest.mock import patch

from app.services import batch_check_service as batch, general_task_service as tasks, workflow_v2_iteration_store as store
from app.services.general_workflow_v2_executors import RunCancelled, NodeFailure
from app.llm.provider_quota import ProviderQuotaExhausted, CODE
from tests.unit import test_batch_check_s3s4_pg as fixture


runtime_concurrency = batch.batch_concurrency


class ConcurrentBatchPG(unittest.TestCase):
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
    saved_report = fixture.BatchLedgerPG.saved_report

    def setUp(self):
        fixture.BatchLedgerPG.setUp(self)
        concurrent = patch.object(batch, 'batch_concurrency', return_value=4)
        concurrent.start(); self.addCleanup(concurrent.stop)

    def test_default_and_configuration_are_per_batch_soft_configuration(self):
        with patch.dict('os.environ', {}, clear=True):
            import os
            self.assertEqual(runtime_concurrency(), 6)
            os.environ['BATCH_CONCURRENCY'] = '2'
            self.assertEqual(runtime_concurrency(), 2)
            os.environ['BATCH_CONCURRENCY'] = 'invalid'
            with self.assertRaises(ValueError):
                runtime_concurrency()

    def test_three_l7_calls_really_overlap_and_export_order_stays_input_order(self):
        self.freeze(count=3)
        before = self.rows()
        gate = threading.Barrier(3)
        lock = threading.Lock(); active = 0; peak = 0; calls = []
        def child(run_id, *args, **kwargs):
            nonlocal active, peak
            with lock:
                active += 1; peak = max(peak, active); calls.append(run_id)
            gate.wait(timeout=3)
            time.sleep((3 - [r['child_run_id'] for r in before].index(run_id)) * .02)
            with lock: active -= 1
            return self.saved_report(run_id, *args, **kwargs)
        with patch.object(tasks, '_execute_deep_agent', side_effect=child):
            projection = batch.execute_iteration(self.ctx)
        self.assertEqual(peak, 3)
        self.assertEqual(len(set(calls)), 3)
        self.assertEqual([r['child_run_id'] for r in projection], [r['child_run_id'] for r in before])
        self.assertTrue(all(r['status'] == 'success' for r in self.rows()))

    def test_partial_failure_isolated_and_continue_skips_success(self):
        self.freeze(count=3); before = self.rows(); fail_id = before[1]['child_run_id']
        gate = threading.Barrier(3)
        def child(run_id, *args, **kwargs):
            gate.wait(timeout=3)
            if run_id == fail_id: raise RuntimeError('synthetic domain failure')
            return self.saved_report(run_id, *args, **kwargs)
        with patch.object(tasks, '_execute_deep_agent', side_effect=child):
            batch.execute_iteration(self.ctx)
        self.assertEqual([r['status'] for r in self.rows()], ['success', 'failed', 'success'])
        with patch.object(tasks, '_execute_deep_agent', side_effect=self.saved_report) as recovered:
            batch.execute_iteration(self.ctx)
        self.assertEqual(recovered.call_count, 1)
        after = self.rows()
        self.assertEqual(after[0]['child_run_id'], before[0]['child_run_id'])
        self.assertEqual(after[2]['child_run_id'], before[2]['child_run_id'])
        self.assertNotEqual(after[1]['child_run_id'], fail_id)
        self.assertTrue(all(r['status'] == 'success' for r in after))

    def test_cancel_signals_all_inflight_and_never_dispatches_the_remaining_list(self):
        self.freeze(count=6); before = self.rows()
        entered = set(); lock = threading.Lock(); all_entered = threading.Event(); calls = []
        def child(run_id, *args, **kwargs):
            with lock:
                entered.add(run_id); calls.append(run_id)
                if len(entered) == 4: all_entered.set()
            if not all_entered.wait(3): raise RuntimeError('workers did not overlap')
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                with self.connection() as conn:
                    row = conn.execute('SELECT cancel_requested_at FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
                if row['cancel_requested_at']:
                    return self.saved_report(run_id, *args, **kwargs)
                time.sleep(.02)
            raise RuntimeError('cancel not delivered')
        self.ctx.cancel_probe = all_entered.is_set
        with patch.object(tasks, '_execute_deep_agent', side_effect=child):
            with self.assertRaises(RunCancelled): batch.execute_iteration(self.ctx)
        self.assertEqual(len(calls), 4)
        rows = self.rows()
        self.assertEqual([r['status'] for r in rows[4:]], ['pending', 'pending'])
        with self.connection() as conn:
            for r in before[:4]:
                row = conn.execute('SELECT status,cancel_requested_at FROM general_runs WHERE run_id=%s', (r['child_run_id'],)).fetchone()
                self.assertIsNotNone(row['cancel_requested_at'])
                self.assertIn(row['status'], ('cancelled', 'success'))
        self.ctx.cancel_probe = lambda: False
        with patch.object(tasks, '_execute_deep_agent', side_effect=self.saved_report): batch.execute_iteration(self.ctx)
        self.assertTrue(all(r['status'] == 'success' for r in self.rows()))

    def test_quota_stops_refill_preserves_success_and_recovers(self):
        self.freeze(count=6); before = self.rows(); gate = threading.Barrier(4)
        calls = []
        def child(run_id, *args, **kwargs):
            calls.append(run_id); gate.wait(timeout=3)
            if run_id == before[1]['child_run_id']: raise ProviderQuotaExhausted('Arrearage', 400)
            if run_id != before[0]['child_run_id']: time.sleep(.15)
            return self.saved_report(run_id, *args, **kwargs)
        with patch.object(tasks, '_execute_deep_agent', side_effect=child):
            with self.assertRaises(ProviderQuotaExhausted): batch.execute_iteration(self.ctx)
        self.assertEqual(len(calls), 4)
        paused = self.rows()
        self.assertEqual(paused[1]['status'], 'pending'); self.assertEqual(paused[1]['error_code'], CODE)
        self.assertEqual([r['status'] for r in paused[4:]], ['pending', 'pending'])
        successes = {r['item_index']: r['child_run_id'] for r in paused if r['status'] == 'success'}
        with patch.object(tasks, '_execute_deep_agent', side_effect=self.saved_report) as recovered:
            batch.execute_iteration(self.ctx)
        self.assertEqual(recovered.call_count, 6 - len(successes))
        self.assertTrue(all(r['status'] == 'success' for r in self.rows()))
        self.assertTrue(all(self.rows()[i]['child_run_id'] == rid for i, rid in successes.items()))

    def test_independent_connections_and_success_ledger_crash_repair(self):
        self.freeze(count=3); gate = threading.Barrier(3); connections = set(); lock = threading.Lock()
        from app.services import encounter_skill_run_launch as launch
        actual = launch.execute_child
        def execute(conn, rid):
            with lock: connections.add(id(conn))
            gate.wait(timeout=3)
            return actual(conn, rid)
        with patch.object(launch, 'execute_child', side_effect=execute), patch.object(tasks, '_execute_deep_agent', side_effect=self.saved_report):
            batch.execute_iteration(self.ctx)
        self.assertEqual(len(connections), 3)
        with self.connection() as conn:
            conn.execute("UPDATE workflow_v2_iteration_items SET status='running' WHERE parent_run_id=%s", (self.parent,))
        with patch.object(tasks, '_execute_deep_agent') as model:
            batch.execute_iteration(self.ctx)
        model.assert_not_called()
        self.assertTrue(all(r['status'] == 'success' for r in self.rows()))

    def test_terminal_read_race_does_not_turn_saved_success_into_control_failure(self):
        self.freeze(count=1)
        from app.services import encounter_skill_run_launch as launch
        original_execute = launch.execute_child
        original_row = batch.child_row
        finished = threading.Event(); stale = []
        def execute(conn, rid):
            result = original_execute(conn, rid)
            finished.set()
            return result
        def read(conn, rid):
            row = original_row(conn, rid)
            # Model the DB SELECT immediately preceding a successful terminal
            # commit while Future.done() already observes thread completion.
            if finished.is_set() and not stale:
                stale.append(True)
                return dict(row, status='running')
            return row
        with patch.object(launch, 'execute_child', side_effect=execute), \
             patch.object(batch, 'child_row', side_effect=read), \
             patch.object(tasks, '_execute_deep_agent', side_effect=self.saved_report):
            result = batch.execute_iteration(self.ctx)
        self.assertEqual(result[0]['status'], 'success')
        self.assertTrue(stale)
