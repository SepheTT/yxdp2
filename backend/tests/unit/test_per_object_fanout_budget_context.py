"""Offline budget authority across shared item dispatch and material reads."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from contextvars import ContextVar
from types import SimpleNamespace
import threading
import unittest
from unittest.mock import patch
from psycopg.errors import LockNotAvailable

from app.services.workflow_item_dispatch import dispatch_items, ItemTask
from app.services.material_blocks.run_budget import ACTIVE, RunBudget, budget_scope
from app.services.material_blocks.transaction import retry_locked, material_connection_scope
from app.services.tool_loop_budget import ToolLoopBudget, ACTIVE_TOOL_LOOP_BUDGET
from app.services.tool_runtime.bound_document_input import BoundDocumentInput
from app.services.runtime_limits import freeze_version, apply_budget, derive_budget
from app.services import record_per_object_fanout as fanout
from tests.unit.test_record_per_object_fanout import item_version


class MaterialBudgetContextTests(unittest.TestCase):
    def dispatch(self, worker, count=3):
        results = []
        def start(i, pool):
            return ItemTask(i, i, pool.submit(worker, i))
        def observe(task, stopping):
            if not task.future.done():
                return False
            results.append(task.future.result())
            return True
        dispatch_items(range(count), concurrency=3, start=start, observe=observe,
            cancel=lambda *a:None, check=lambda:None, poll_seconds=.001)
        return results

    def test_worker_gets_parent_material_budget_and_retries_transient_lock(self):
        parent = RunBudget(clock=lambda:10, started=5)
        barrier = threading.Barrier(3)
        def worker(i):
            barrier.wait(timeout=2)
            self.assertIs(ACTIVE.get(), parent)
            attempts = []
            def read():
                attempts.append(1)
                if len(attempts) == 1:
                    raise LockNotAvailable()
                return i
            self.assertEqual(retry_locked(None, read), i)
            return len(attempts)
        with budget_scope(parent):
            self.assertEqual(self.dispatch(worker), [2]*3)
        self.assertIsNone(ACTIVE.get())
        self.assertEqual(parent.started, 5)

    def test_each_submission_has_separate_context_and_restores_parent(self):
        marker = ContextVar('test_item_marker', default=None)
        def worker(i):
            self.assertEqual(marker.get(), 'parent')
            marker.set(i)
            return i
        token = marker.set('parent')
        try:
            self.assertEqual(sorted(self.dispatch(worker)), [0,1,2])
            self.assertEqual(marker.get(), 'parent')
        finally:
            marker.reset(token)

    def test_missing_budget_still_fails_after_one_lock_attempt(self):
        def worker(i):
            with budget_scope(None):
                attempts = []
                def read():
                    attempts.append(1)
                    raise LockNotAvailable()
                with self.assertRaisesRegex(RuntimeError, 'no_run_budget.*1'):
                    retry_locked(None, read)
                return len(attempts)
        self.assertEqual(self.dispatch(worker), [1]*3)

    def test_bound_reader_uses_own_loop_deadline_without_material_envelope(self):
        # BoundDocumentInput deliberately never constructs a RunBudget. A
        # transient lock during prefetch/tool read must use its owning loop.
        loop = ToolLoopBudget(SimpleNamespace(), clock=lambda:10, started=5)
        reader = BoundDocumentInput.__new__(BoundDocumentInput)
        reader.conn = None
        reader.cancelled = lambda:False
        reader.loop_budget = loop
        reader.context = dict(general_run_id='child', encounter_id='e', version_id='v', parse_run_id='p')
        seen = []
        def dispatch(name, args):
            self.assertIs(ACTIVE_TOOL_LOOP_BUDGET.get(), loop)
            self.assertIsNone(ACTIVE.get())
            def read():
                seen.append(1)
                if len(seen) == 1:raise LockNotAvailable()
                return SimpleNamespace(payload=dict(ok=True, **reader.context))
            return retry_locked(None, read)
        reader.tool_set = SimpleNamespace(dispatch=dispatch)
        with budget_scope(None):
            self.assertTrue(reader._dispatch('patient_record_read_original', {}).payload['ok'])
        self.assertEqual(len(seen), 2)
        self.assertIsNone(ACTIVE_TOOL_LOOP_BUDGET.get())
        self.assertEqual(loop.started, 5)

    def test_active_loop_in_worker_supplies_lock_time_without_new_budget(self):
        loop = ToolLoopBudget(SimpleNamespace(), clock=lambda:1000, started=0)
        loop.max_seconds = 999
        def worker(i):
            self.assertIs(ACTIVE_TOOL_LOOP_BUDGET.get(), loop)
            with budget_scope(None):
                with self.assertRaisesRegex(RuntimeError, 'time_cap.*1'):
                    retry_locked(None, lambda:(_ for _ in ()).throw(LockNotAvailable()))
            return i
        with loop.activate():
            self.assertEqual(sorted(self.dispatch(worker)), [0,1,2])


class FanoutConcurrencyTests(unittest.TestCase):
    def frozen(self, per_object=True):
        version = item_version(4)
        # Use the production marker rather than duplicating its spelling.
        if per_object:
            from app.services.check_items_contract import PER_OBJECT_MARKER
            version['skill_config']['record_reading_contract'] = PER_OBJECT_MARKER
        target = SimpleNamespace(model_name='fixture', resolved=SimpleNamespace(model_capacity=None))
        with patch('app.services.patient_record_models.resolve_skill_run_model', return_value=target):
            return freeze_version(None, version, record=True)

    def test_new_freeze_q_matches_dispatch_policy_and_s1_time(self):
        frozen = self.frozen()
        self.assertEqual(frozen['concurrency'], 3)
        self.assertEqual(frozen['concurrency'], fanout.CONCURRENCY)
        self.assertEqual(fanout.dispatch_concurrency(frozen), frozen['concurrency'])
        loop = ToolLoopBudget(SimpleNamespace())
        apply_budget(loop, frozen, objects=21)
        self.assertEqual(loop.frozen_limits['T'], 6900)
        self.assertEqual(loop.frozen_limits['concurrency'], 3)

    def test_non_fanout_record_keeps_serial_q(self):
        self.assertEqual(self.frozen(False)['concurrency'], 1)

    def test_old_frozen_values_unchanged_even_if_current_policy_changes(self):
        frozen = derive_budget(dict(S=60000,O=None,capacity_source='fixture'),
            route='record', checks=[dict(check_id=str(i), label=str(i)) for i in range(4)], objects=21)
        original = deepcopy(frozen)
        with patch.object(fanout, 'CONCURRENCY', 7):
            self.assertEqual(fanout.dispatch_concurrency(frozen), 1)
            loop = ToolLoopBudget(SimpleNamespace())
            apply_budget(loop, frozen, objects=21)
        self.assertEqual(frozen, original)
        self.assertEqual(loop.frozen_limits['T'], 19500)
        self.assertEqual(loop.frozen_limits['concurrency'], 1)

    def test_legacy_without_runtime_freeze_keeps_existing_dispatch(self):
        self.assertEqual(fanout.dispatch_concurrency(None), 3)


class FanoutBudgetPathPG(unittest.TestCase):
    # Reuse setup/helpers, without inheriting the fixture's test methods.
    from tests.unit.test_record_per_object_fanout import FanoutEntriesPG as _fixture
    setUpClass = classmethod(_fixture.setUpClass.__func__)
    tearDownClass = classmethod(_fixture.tearDownClass.__func__)
    connection = _fixture.connection
    client = _fixture.client
    upload = _fixture.upload
    encounter = _fixture.encounter
    readable = _fixture.readable
    install_original = _fixture.install_original
    preview = _fixture.preview
    setUp = _fixture.setUp
    exercise = _fixture.exercise
    dispatch = MaterialBudgetContextTests.dispatch

    def test_prefetch_lock_retry_and_real_dispatch_use_frozen_budget(self):
        from app.services.material_blocks import label_catalog
        original_freeze = label_catalog.freeze
        original_dispatch = fanout.dispatch_items
        deadlines, admissions = {}, []
        def freeze(conn, run_id, actor, rows):
            loop = ACTIVE_TOOL_LOOP_BUDGET.get()
            self.assertIsNotNone(loop)
            deadlines[run_id] = (loop.started, loop.max_seconds)
            calls = []
            def operation():
                calls.append(1)
                if len(calls) == 1:raise LockNotAvailable()
                self.assertEqual((loop.started, loop.max_seconds), deadlines[run_id])
                return original_freeze(conn, run_id, actor, rows)
            return retry_locked(conn, operation)
        def dispatch(rows, **kwargs):
            admissions.append(kwargs['concurrency'])
            return original_dispatch(rows, **kwargs)
        with patch.object(label_catalog, 'freeze', side_effect=freeze), \
             patch.object(fanout, 'dispatch_items', side_effect=dispatch):
            run_id, report = self.exercise(entry='sync')
        import json
        with self.connection() as conn:
            row = conn.execute('SELECT skill_version_snapshot_json FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            frozen = json.loads(row['skill_version_snapshot_json'])['_runtime_limits']
        self.assertEqual(admissions, [frozen['concurrency']])
        self.assertEqual(admissions, [3])
        self.assertEqual(len(deadlines), 4)  # parent and all three child prefetches
        self.assertEqual(report['completion']['resolved_pairs'], 12)

    def test_shared_worker_retries_real_postgres_lock_with_parent_loop(self):
        from app.services.material_blocks import transaction
        loop = ToolLoopBudget(SimpleNamespace())
        first_timeout = threading.Event()
        attempts = []
        with self.connection() as holder:
            holder.execute('SELECT pg_advisory_xact_lock(841010)')
            def release():
                if first_timeout.wait(3):holder.rollback()
            releaser = threading.Thread(target=release)
            releaser.start()
            def worker(i):
                self.assertIs(ACTIVE_TOOL_LOOP_BUDGET.get(), loop)
                with self.connection() as conn, material_connection_scope(conn):
                    def read():
                        attempts.append(1)
                        try:
                            conn.execute('SELECT pg_advisory_xact_lock(841010)')
                        except LockNotAvailable:
                            first_timeout.set()
                            raise
                        return 'read-completed'
                    return retry_locked(conn, read)
            try:
                with budget_scope(None), loop.activate(), patch.object(transaction, 'LOCK_WAIT_MS', 50):
                    self.assertEqual(self.dispatch(worker, count=1), ['read-completed'])
            finally:
                first_timeout.set()
                releaser.join(timeout=4)
        self.assertFalse(releaser.is_alive())
        self.assertGreaterEqual(len(attempts), 2)
