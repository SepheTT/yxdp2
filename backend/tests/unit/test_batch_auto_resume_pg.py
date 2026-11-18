"""S5: stranded table/record batches resume, 100-record limit, private *_test schemas.

Synthetic encounters, tables and fake child models only.
"""
from tests.support import test_env  # noqa: F401
import json
import threading
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from psycopg import errors as pg_errors
from pydantic import ValidationError
from sqlalchemy import text

from app.core import database_pg as db
from app.schemas.skill_runs import BATCH_OBJECT_MAX, BatchCheckCreateRequest
from app.services import batch_check_service as batch, general_task_service as tasks
from app.services import user_table_review as table, workflow_v2_iteration_store as store
from app.services.general_workflow_v2_executors import NodeFailure, RuntimeValue, ValueResolver, exec_iteration
from app.services.general_workflow_v2_registry import MAX_ITERATION_ITEMS
from app.services.patient_record_skill_input import parse_input
from app.services.skill_run_router_service import map_general_task_error
from app.services.workflow_v2_encounter_input import EncounterListTooLong, encounter_list, resource_start_inputs
from tests.unit import test_batch_check_s3s4_pg as ledger
from tests.unit import test_user_table_call_skill as table_fixture


def _ago(minutes):
    return datetime.now(timezone.utc) - timedelta(minutes=minutes)


def _strand(conn, run_id, *, minutes=11, status='running'):
    """What a killed process leaves: a live status with a silent heartbeat."""
    conn.execute("UPDATE general_runs SET status=%s,started_at=%s,last_heartbeat_at=%s WHERE run_id=%s",
                 (status, _ago(minutes + 5).isoformat(), _ago(minutes), run_id))


def _options(conn, run_id):
    return json.loads(conn.execute('SELECT options_json FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()['options_json'] or '{}')


class EncounterBatchLimitContracts(unittest.TestCase):
    def test_single_constant_admits_the_limit_and_rejects_more(self):
        self.assertEqual(BATCH_OBJECT_MAX, 300)
        hundred = [{'encounter_id': f'e{n}', 'version_id': f'v{n}'} for n in range(BATCH_OBJECT_MAX)]
        args = dict(skill_id='s', skill_version_id='v', encounters=hundred)
        self.assertEqual(len(BatchCheckCreateRequest(**args).encounters), BATCH_OBJECT_MAX)
        with self.assertRaises(ValidationError):
            BatchCheckCreateRequest(**{**args, 'encounters': hundred + [{'encounter_id': 'over', 'version_id': 'over'}]})
        self.assertEqual(encounter_list(hundred), hundred)
        with self.assertRaises(ValueError):
            encounter_list(hundred + [{'encounter_id': 'over', 'version_id': 'over'}])
        self.assertGreater(batch.batch_budget(BATCH_OBJECT_MAX, concurrency=4), batch.batch_budget(50, concurrency=4))
        with self.assertRaises(ValueError):
            batch.batch_budget(BATCH_OBJECT_MAX + 1)
        self.assertIn(f"item_index<{BATCH_OBJECT_MAX}", db._WORKFLOW_ITERATION_PROFILE_CHECK)

    def test_ordinary_workflow_rejects_51_encounters_at_input_with_a_plain_reason(self):
        definition = {'format': 'general_workflow_v2', 'nodes': [{'id': 'start', 'type': 'start_input', 'config': {
            'fields': [{'key': 'encounters', 'type': 'list<encounter>', 'required': True}]}}]}
        version = {'runtime_mode': 'workflow', 'compiled_dsl': definition}
        resources = [{'encounter_id': f'e{n}', 'version_id': f'v{n}'} for n in range(51)]
        # Rejected before any lookup, run creation or item execution.
        with self.assertRaises(EncounterListTooLong) as caught:
            parse_input(object(), version, {'encounters': resources}, user_id='u', refresh_source=False)
        error = map_general_task_error(caught.exception)
        self.assertEqual(error.status_code, 422)
        self.assertEqual(error.detail['error'], 'workflow_encounter_batch_size_invalid')
        self.assertIn('普通工作流一次最多处理 50 次就诊', error.detail['message'])
        self.assertEqual(len(resource_start_inputs(definition, {'encounters': resources[:50]})['encounters']), 50)
        hundred = [{'encounter_id': f'e{n}', 'version_id': f'v{n}'} for n in range(BATCH_OBJECT_MAX)]
        self.assertEqual(len(resource_start_inputs(definition, {'encounters': hundred}, fixed_batch=True)['encounters']), BATCH_OBJECT_MAX)
        with self.assertRaises(EncounterListTooLong):
            resource_start_inputs(definition, {'encounters': hundred + [{'encounter_id': 'x', 'version_id': 'y'}]}, fixed_batch=True)

    def test_only_the_frozen_batch_loop_follows_the_batch_limit(self):
        self.assertEqual(MAX_ITERATION_ITEMS, 50)  # generic iterations keep their own cap
        node = {'id': 'check_records', 'config': {'items_ref': {'scope': 'node', 'node_id': 'start', 'output_key': 'encounters', 'path': []}}}

        def run(count, active, node_id='check_records'):
            resolver = ValueResolver({'start': {'encounters': RuntimeValue(list(range(count)))}})
            ctx = SimpleNamespace(user_table_definition=None, encounter_batch_active=active,
                                  run_iteration_body=lambda **kw: len(kw['items']))
            return exec_iteration(ctx, {**node, 'id': node_id}, resolver)

        self.assertEqual(run(BATCH_OBJECT_MAX, True), BATCH_OBJECT_MAX)
        for count, active, node_id in ((BATCH_OBJECT_MAX + 1, True, 'check_records'), (51, False, 'check_records'), (51, True, 'other')):
            with self.subTest(count=count, active=active, node_id=node_id), self.assertRaises(NodeFailure):
                run(count, active, node_id)


class RecordBatchResumePG(unittest.TestCase):
    setUpClass = classmethod(ledger.BatchLedgerPG.setUpClass.__func__)
    tearDownClass = classmethod(ledger.BatchLedgerPG.tearDownClass.__func__)
    connection = ledger.BatchLedgerPG.connection
    upload = ledger.BatchLedgerPG.upload
    encounter = ledger.BatchLedgerPG.encounter
    readable = ledger.BatchLedgerPG.readable
    raw = ledger.BatchLedgerPG.raw
    client = ledger.BatchLedgerPG.client
    setUp = ledger.BatchLedgerPG.setUp
    freeze = ledger.BatchLedgerPG.freeze
    saved_report = ledger.BatchLedgerPG.saved_report
    rows = ledger.BatchLedgerPG.rows

    def janitor(self):
        with self.connection() as conn:
            return tasks.janitor_cleanup_stale_general_runs(conn)

    def parent_row(self):
        with self.connection() as conn:
            return conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (self.parent,)).fetchone()

    def test_restart_resumes_parent_without_redoing_success_or_missing_items(self):
        from app.llm.provider_quota import ProviderQuotaExhausted
        self.freeze()
        calls = []

        def first(run_id, *args, **kwargs):
            calls.append(run_id)
            if len(calls) == 2:
                raise ProviderQuotaExhausted('Arrearage', 400)
            return self.saved_report(run_id, *args, **kwargs)
        with patch.object(tasks, '_execute_deep_agent', side_effect=first), self.assertRaises(ProviderQuotaExhausted):
            batch.execute_iteration(self.ctx)
        done, crashed, waiting = self.rows()
        # Process death mid-item: item 1 and its child stay running, item 2 never started.
        with self.connection() as conn:
            conn.execute("UPDATE workflow_v2_iteration_items SET status='running',error_code=NULL WHERE parent_run_id=%s AND item_index=1", (self.parent,))
            _strand(conn, crashed['child_run_id'])
            _strand(conn, self.parent)
        self.assertEqual(self.janitor(), 2)
        with self.connection() as conn:
            self.assertEqual(conn.execute('SELECT status FROM general_runs WHERE run_id=%s', (crashed['child_run_id'],)).fetchone()['status'], 'failed')
            self.assertEqual(_options(conn, self.parent)['_resume_attempts'], 1)
            labels = [r['label'] for r in conn.execute('SELECT label FROM general_run_events WHERE run_id=%s', (self.parent,))]
        self.assertEqual(self.parent_row()['status'], 'queued')
        self.assertIn('已自动续跑', labels)
        self.assertEqual(self.submit.submit.call_count, 1)
        self.assertEqual(self.submit.submit.call_args.args[:2], (tasks._run_task, self.parent))
        with patch.object(tasks, '_execute_deep_agent', side_effect=self.saved_report) as resumed:
            batch.execute_iteration(self.ctx)
        rows = self.rows()
        self.assertEqual(resumed.call_count, 2)  # the crashed item and the waiting one, never the saved one
        self.assertTrue(all(r['status'] == 'success' for r in rows))
        self.assertEqual(rows[0]['child_run_id'], done['child_run_id'])
        self.assertEqual(rows[0]['attempt'], 1)
        self.assertEqual(rows[1]['attempt'], 2)
        self.assertEqual(rows[2]['child_run_id'], waiting['child_run_id'])

    def test_three_automatic_resumes_then_failed_and_manual_continue_keeps_the_count(self):
        self.freeze(count=1)
        for attempt in (1, 2, 3):
            with self.connection() as conn:
                _strand(conn, self.parent)
            self.janitor()
            with self.connection() as conn:
                self.assertEqual(_options(conn, self.parent)['_resume_attempts'], attempt)
            self.assertEqual(self.parent_row()['status'], 'queued')
        with self.connection() as conn:
            _strand(conn, self.parent)
        self.assertEqual(self.janitor(), 1)
        row = self.parent_row()
        self.assertEqual(row['status'], 'failed')
        self.assertIn('已自动续跑 3 次', row['error_text'])
        self.assertEqual(self.submit.submit.call_count, 3)
        with self.connection() as conn:
            self.assertEqual(batch.continue_batch(conn, self.parent, user_id=self.owner)['status'], 'queued')
            self.assertEqual(_options(conn, self.parent)['_resume_attempts'], 3)

    def test_claim_without_continue_heals_on_a_later_pass_and_fails_after_three(self):
        """A process that dies between the claim and continue leaves a live status
        and a heartbeat that goes stale again; the next pass claims it again."""
        class Crash(BaseException):
            pass
        self.freeze(count=1)
        with patch.object(batch, 'continue_batch', side_effect=Crash) as resume:
            for attempt in (1, 2, 3):
                with self.connection() as conn:
                    _strand(conn, self.parent)
                with self.assertRaises(Crash):
                    self.janitor()
                row = self.parent_row()
                self.assertEqual(row['status'], 'running')  # never an interim failure
                self.assertGreater(row['last_heartbeat_at'], _ago(1))
                with self.connection() as conn:
                    self.assertEqual(_options(conn, self.parent)['_resume_attempts'], attempt)
                # A fresh claim heartbeat keeps every other pass away from the row.
                self.janitor()
                self.assertEqual(resume.call_count, attempt)
            with self.connection() as conn:
                _strand(conn, self.parent)
            self.assertEqual(self.janitor(), 1)
        self.assertEqual(resume.call_count, 3)
        row = self.parent_row()
        self.assertEqual(row['status'], 'failed')
        self.assertIn('已自动续跑 3 次', row['error_text'])
        self.submit.submit.assert_not_called()

    def test_concurrent_janitors_resume_a_stranded_parent_once(self):
        self.freeze(count=1)
        with self.connection() as conn:
            _strand(conn, self.parent)
        gate = threading.Barrier(3)
        errors = []

        def sweep():
            try:
                gate.wait(5)
                self.janitor()
            except Exception as exc:  # pragma: no cover - surfaced below
                errors.append(type(exc).__name__)
        workers = [threading.Thread(target=sweep) for _ in range(3)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(30)
        self.assertEqual(errors, [])
        self.assertEqual(self.submit.submit.call_count, 1)
        with self.connection() as conn:
            self.assertEqual(_options(conn, self.parent)['_resume_attempts'], 1)
        self.assertEqual(self.parent_row()['status'], 'queued')

    def test_live_lock_or_settling_child_is_neither_failed_nor_resumed(self):
        self.freeze(count=2)
        child = self.rows()[0]['child_run_id']
        with self.connection() as conn:
            _strand(conn, self.parent)
            conn.execute("UPDATE general_runs SET status='running',started_at=%s,last_heartbeat_at=%s WHERE run_id=%s",
                         (_ago(1).isoformat(), datetime.now(timezone.utc), child))
        self.janitor()
        self.assertEqual(self.parent_row()['status'], 'running')
        with self.connection() as holder, store.executor_lock(holder, self.parent) as held:
            self.assertTrue(held)
            with self.connection() as conn:
                conn.execute("UPDATE general_runs SET status='success' WHERE run_id=%s", (child,))
            self.janitor()
            self.assertEqual(self.parent_row()['status'], 'running')
        self.submit.submit.assert_not_called()
        with self.connection() as conn:
            self.assertNotIn('_resume_attempts', _options(conn, self.parent))

    def test_queued_children_wait_for_a_live_parent_but_orphans_age_out(self):
        self.freeze(count=2)
        children = [r['child_run_id'] for r in self.rows()]
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET created_at=%s WHERE run_id = ANY(%s)", (_ago(180).isoformat(), children))
            conn.execute("UPDATE general_runs SET started_at=%s,last_heartbeat_at=%s WHERE run_id=%s",
                         (_ago(1).isoformat(), datetime.now(timezone.utc), self.parent))
        self.janitor()
        with self.connection() as conn:
            statuses = [r['status'] for r in conn.execute('SELECT status FROM general_runs WHERE run_id = ANY(%s)', (children,))]
            self.assertEqual(statuses, ['queued', 'queued'])
            conn.execute("UPDATE general_runs SET status='failed' WHERE run_id=%s", (self.parent,))
        self.janitor()
        with self.connection() as conn:
            statuses = [r['status'] for r in conn.execute('SELECT status FROM general_runs WHERE run_id = ANY(%s)', (children,))]
        self.assertEqual(statuses, ['failed', 'failed'])

    def test_fixed_batch_entry_accepts_one_hundred_records_at_input(self):
        resources = [self.raw()['record']] + [dict(zip(('encounter_id', 'version_id'), self.readable())) for _ in range(99)]
        with self.connection() as conn:
            values, resource = parse_input(conn, dict(self.wrapper), {'encounters': resources, 'focus': ''},
                                           user_id=self.owner, refresh_source=False)
        self.assertIsNone(resource)
        self.assertEqual(len(values['encounters']), 100)

    def test_one_hundred_records_freeze_after_legacy_constraint_upgrade(self):
        legacy = db._WORKFLOW_ITERATION_PROFILE_CHECK.replace(f"item_index<{BATCH_OBJECT_MAX}", 'item_index<50')
        self.assertNotEqual(legacy, db._WORKFLOW_ITERATION_PROFILE_CHECK)
        with self.engine.begin() as conn:
            conn.execute(text('ALTER TABLE workflow_v2_iteration_items DROP CONSTRAINT workflow_iteration_profile_check'))
            conn.execute(text(f'ALTER TABLE workflow_v2_iteration_items ADD CONSTRAINT workflow_iteration_profile_check CHECK ({legacy}) NOT VALID'))
        with self.engine.begin() as conn:
            db._ensure_workflow_iteration_table_profile(conn)
        with self.engine.begin() as conn:
            definition = conn.execute(text("""SELECT pg_get_constraintdef(oid) FROM pg_constraint
                WHERE conrelid='workflow_v2_iteration_items'::regclass AND conname='workflow_iteration_profile_check'""")).scalar_one()
        self.assertIn(f'(item_index < {BATCH_OBJECT_MAX})', definition)
        self.assertIn('(item_index < 10000)', definition)
        self.freeze(count=100)
        rows = self.rows()
        self.assertEqual([r['item_index'] for r in rows], list(range(100)))
        self.assertEqual({r['status'] for r in rows}, {'pending'})
        with self.connection() as conn, self.assertRaises(pg_errors.CheckViolation):
            store.insert(conn, self.parent, BATCH_OBJECT_MAX, {'encounter_id': 'e', 'version_id': 'v'})


class TableResumePG(unittest.TestCase):
    setUpClass = classmethod(table_fixture.CallSkillPG.setUpClass.__func__)
    tearDownClass = classmethod(table_fixture.CallSkillPG.tearDownClass.__func__)
    connection = table_fixture.CallSkillPG.connection
    graph = table_fixture.CallSkillPG.graph

    def setUp(self):
        table_fixture.CallSkillPG.setUp(self)
        self.path.write_text('组,值\nx,1\ny,2\nz,3\n')
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET created_at=%s,started_at=%s,last_heartbeat_at=%s WHERE run_id=%s",
                         (_ago(30).isoformat(), _ago(1).isoformat(), datetime.now(timezone.utc), self.run_id))
        self.ctx.user_table_definition = self.graph()
        self.enterContext(patch('app.services.table_review_service.execution_access', return_value=(True, None)))
        self.submit = self.enterContext(patch.object(tasks, '_EXECUTOR'))

    def items(self):
        with self.connection() as conn:
            return store.items(conn, self.run_id)

    def crash_after_first_object(self):
        """Object 0 saved, object 1 in flight (no result), object 2 never started."""
        table.prepare(self.ctx, self.inputs)
        first, second, _ = self.items()
        with self.connection() as conn:
            running = store.update_table(conn, first, status='running', retry=True)
            store.update_table(conn, running, status='success',
                               result={'result': {'item_key': first['item_key'], 'verdict': '合理', 'findings': []}})
            store.update_table(conn, second, status='running', retry=True)
            _strand(conn, self.run_id)

    def test_restart_resumes_table_with_fresh_budget_for_unfinished_objects_only(self):
        self.crash_after_first_object()
        with self.connection() as conn:
            self.assertEqual(tasks.janitor_cleanup_stale_general_runs(conn), 1)
            self.assertEqual(_options(conn, self.run_id)['_resume_attempts'], 1)
            self.assertEqual(conn.execute('SELECT status FROM general_runs WHERE run_id=%s', (self.run_id,)).fetchone()['status'], 'queued')
        self.assertEqual(self.submit.submit.call_count, 1)
        options = self.submit.submit.call_args.args[2]['options']
        self.assertTrue(options['_user_table_resume'])
        self.ctx.runtime_options = options
        before = datetime.now(timezone.utc)
        table.prepare(self.ctx, self.inputs)
        with self.connection() as conn:
            marker = json.loads(conn.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s', (self.run_id,)).fetchone()['inputs_json'])['_table_review']
        self.assertEqual(marker['budget_items'], 2)
        self.assertEqual(marker['budget_seconds'], 2 * 480 + 600)
        self.assertGreaterEqual(datetime.fromisoformat(marker['started_at']), before)
        called = []

        def callback(index, ctx):
            called.append(index)
            return index, dict(item_key=ctx.user_table_item['item_key'], verdict='合理', findings=[]), frozenset(), {}
        values = table.execute_items(self.ctx, callback)
        self.assertEqual(sorted(called), [1, 2])
        self.assertEqual([v['status'] for v in values], ['success'] * 3)
        rows = self.items()
        self.assertEqual([r['attempt'] for r in rows], [1, 2, 1])
        self.assertTrue(json.loads(rows[1]['attempts_json'])[0]['outcome_unknown'])

    def test_exhausted_object_is_saved_as_failed_not_left_queued(self):
        table.prepare(self.ctx, self.inputs)
        with self.connection() as conn:
            conn.execute("UPDATE workflow_v2_iteration_items SET attempt=3 WHERE parent_run_id=%s AND item_index=0", (self.run_id,))
        called = []

        def callback(index, ctx):
            called.append(index)
            return index, dict(item_key=ctx.user_table_item['item_key'], verdict='合理', findings=[]), frozenset(), {}
        values = table.execute_items(self.ctx, callback)
        self.assertNotIn(0, called)
        self.assertEqual(values[0]['status'], 'failed')
        first = self.items()[0]
        self.assertEqual((first['status'], first['error_code']), ('failed', 'workflow_table_attempts_exhausted'))
        self.assertTrue(first['safe_reason'])

    def _freeze_workflow_clock(self, hours_ago):
        from app.services.workflow_item_dispatch import remaining_budget
        limits = {'T': 8160, 'skills': {}, 'started_at': _ago(hours_ago * 60).isoformat()}
        self.assertEqual(remaining_budget(limits['T'], limits['started_at']), 0)
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET options_json=%s WHERE run_id=%s",
                         (json.dumps({'_workflow_runtime_limits': limits}), self.run_id))

    def _workflow_clock(self):
        with self.connection() as conn:
            row = conn.execute('SELECT options_json FROM general_runs WHERE run_id=%s', (self.run_id,)).fetchone()
        return json.loads(row['options_json'])['_workflow_runtime_limits']

    def test_user_rerun_after_a_long_pause_gets_a_fresh_workflow_clock(self):
        from app.services.workflow_item_dispatch import remaining_budget
        self.crash_after_first_object()
        self._freeze_workflow_clock(hours_ago=6)
        before = datetime.now(timezone.utc)
        with self.connection() as conn:
            self.assertEqual(table.continue_table(conn, self.run_id, user_id=self.user)['status'], 'queued')
        clock = self._workflow_clock()
        self.assertGreaterEqual(datetime.fromisoformat(clock['started_at']), before)
        self.assertGreater(remaining_budget(clock['T'], clock['started_at']), 8000)
        self.assertEqual(clock['T'], 8160)

    def test_janitor_resume_keeps_the_original_workflow_clock(self):
        self.crash_after_first_object()
        self._freeze_workflow_clock(hours_ago=6)
        frozen = self._workflow_clock()['started_at']
        with self.connection() as conn:
            table.continue_table(conn, self.run_id, user_id=self.user, janitor_claimed=True)
        self.assertEqual(self._workflow_clock()['started_at'], frozen)

    def test_continue_takes_over_a_silent_run_only_when_the_executor_lock_is_free(self):
        self.crash_after_first_object()
        with self.connection() as holder, store.executor_lock(holder, self.run_id) as held:
            self.assertTrue(held)
            with self.connection() as conn:
                self.assertTrue(table.continue_table(conn, self.run_id, user_id=self.user)['executor_active'])
        with self.connection() as conn:
            self.assertEqual(table.continue_table(conn, self.run_id, user_id=self.user)['status'], 'queued')
        self.assertEqual(self.submit.submit.call_count, 1)

    def end_with_failures(self, status='success'):
        """Object 0 succeeded; object 1 exhausted its attempts; object 2 failed once."""
        table.prepare(self.ctx, self.inputs)
        first, second, third = self.items()
        with self.connection() as conn:
            running = store.update_table(conn, first, status='running', retry=True)
            store.update_table(conn, running, status='success',
                               result={'result': {'item_key': first['item_key'], 'verdict': '合理', 'findings': []}})
            for row, attempts in ((second, 3), (third, 1)):
                for _ in range(attempts):
                    row = store.update_table(conn, row, status='running', retry=True)
                    row = store.update_table(conn, row, status='failed', error_code='workflow_node_timeout',
                                             safe_reason='对象审核超过允许的执行时间',
                                             result={'result': {'item_key': row['item_key'], 'verdict': '待核对', 'findings': []}})
            conn.execute("UPDATE general_runs SET status=%s,ended_at=%s WHERE run_id=%s",
                         (status, datetime.now(timezone.utc).isoformat(), self.run_id))

    def test_rerun_failed_requeues_only_failed_objects_and_keeps_successes(self):
        self.end_with_failures()
        success_before = self.items()[0]
        with self.connection() as conn:
            self.assertEqual(table.rerun_failed(conn, self.run_id, user_id=self.user)['status'], 'queued')
            self.assertEqual(conn.execute('SELECT status FROM general_runs WHERE run_id=%s', (self.run_id,)).fetchone()['status'], 'queued')
        self.assertEqual(self.submit.submit.call_count, 1)
        self.assertTrue(self.submit.submit.call_args.args[2]['options']['_user_table_resume'])
        first, second, third = self.items()
        self.assertEqual(first, success_before)
        for row, previous in ((second, 3), (third, 1)):
            self.assertEqual((row['status'], row['attempt'], row['error_code'], row['result_json']), ('pending', 0, None, None))
            history = json.loads(row['attempts_json'])
            # The exhausted attempts and their reason stay in the item's history.
            self.assertEqual(len([h for h in history if h.get('status') == 'failed']), previous)
            marker = history[-1]
            self.assertEqual((marker['kind'], marker['previous_attempt'], marker['previous_status'], marker['error_code'], marker['by_user_id']),
                             ('manual_rerun_failed', previous, 'failed', 'workflow_node_timeout', self.user))
            self.assertEqual(marker['safe_reason'], '对象审核超过允许的执行时间')
        # The resumed run executes only the reset objects and reports all three.
        self.ctx.runtime_options = self.submit.submit.call_args.args[2]['options']
        table.prepare(self.ctx, self.inputs)
        called = []

        def callback(index, ctx):
            called.append(index)
            return index, dict(item_key=ctx.user_table_item['item_key'], verdict='合理', findings=[]), frozenset(), {}
        values = table.execute_items(self.ctx, callback)
        self.assertEqual(sorted(called), [1, 2])
        self.assertEqual([v['status'] for v in values], ['success'] * 3)
        rows = self.items()
        self.assertEqual(rows[0], success_before)
        self.assertEqual([r['attempt'] for r in rows[1:]], [1, 1])
        self.assertEqual(json.loads(rows[1]['attempts_json'])[-1]['status'], 'success')
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET status='success' WHERE run_id=%s", (self.run_id,))
            counts = table.summary(conn, self.run_id, user_id=self.user)['counts']
        self.assertEqual((counts['total'], counts.get('合理'), counts.get('technical_failures')), (3, 3, None))

    def test_manual_retry_includes_successful_unfinished_check_and_preserves_previous_result(self):
        from tests.unit.test_check_result_completion import check_report
        self.end_with_failures()
        row = self.items()[0]
        saved = dict(result=dict(item_key=row['item_key'],verdict='需人工',findings=[],
            check_items_report=check_report(['no_concern','not_checked'])))
        saved['result']['check_items_report']['completion']['stop_reason'] = 'findings_required'
        with self.connection() as conn:
            conn.execute('UPDATE workflow_v2_iteration_items SET result_json=%s WHERE parent_run_id=%s AND item_index=0',
                (json.dumps(saved),self.run_id))
        self.assertTrue(table.unfinished_saved_item(self.items()[0]))
        with self.connection() as conn:
            self.assertEqual(table.rerun_failed(conn,self.run_id,user_id=self.user)['status'],'queued')
        row = self.items()[0]
        self.assertEqual((row['status'],row['attempt'],row['result_json']),('pending',0,None))
        marker = json.loads(row['attempts_json'])[-1]
        self.assertEqual(marker['previous_status'],'success')
        self.assertEqual(marker['previous_result'],saved)
        complete = check_report(['manual_required'])
        complete['completion'].update(status='complete',stop_reason='time_cap')
        complete['table_ref'] = dict(sheet='合成表',row_indices=[2])
        saved_complete = dict(status='success',result_json=json.dumps(dict(result=dict(check_items_report=complete))))
        self.assertFalse(table.unfinished_saved_item(saved_complete), 'full table ledger keeps its closeout exception')

    def test_rerun_failed_refuses_live_runs_runs_without_failures_and_changed_tables(self):
        self.end_with_failures(status='running')
        with self.connection() as conn, self.assertRaises(HTTPException) as live:
            table.rerun_failed(conn, self.run_id, user_id=self.user)
        self.assertEqual((live.exception.status_code, live.exception.detail), (409, 'TABLE_REVIEW_STILL_RUNNING'))
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET status='failed' WHERE run_id=%s", (self.run_id,))
        with patch('app.services.table_review_service.execution_access', return_value=(True, 'TABLE_REVIEW_ACCESS_DENIED')), \
                self.connection() as conn, self.assertRaises(HTTPException) as changed:
            table.rerun_failed(conn, self.run_id, user_id=self.user)
        self.assertEqual(changed.exception.status_code, 403)
        self.assertEqual([r['status'] for r in self.items()], ['success', 'failed', 'failed'])
        with self.connection() as conn:
            conn.execute("UPDATE workflow_v2_iteration_items SET status='success' WHERE parent_run_id=%s", (self.run_id,))
        with self.connection() as conn, self.assertRaises(HTTPException) as none:
            table.rerun_failed(conn, self.run_id, user_id=self.user)
        self.assertEqual((none.exception.status_code, none.exception.detail), (409, 'TABLE_REVIEW_NO_FAILED_ITEMS'))
        self.assertEqual(self.submit.submit.call_count, 0)

    def test_rerun_failed_also_continues_objects_an_interrupted_run_shows_as_failed(self):
        self.crash_after_first_object()
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET status='failed' WHERE run_id=%s", (self.run_id,))
        before = self.items()
        with self.connection() as conn:
            self.assertEqual(table.rerun_failed(conn, self.run_id, user_id=self.user)['status'], 'queued')
        # Nothing was failed in the ledger, so no attempt budget is reset.
        self.assertEqual(self.items(), before)
        self.assertEqual(self.submit.submit.call_count, 1)

    def test_rerun_failed_gets_a_fresh_workflow_clock(self):
        from app.services.workflow_item_dispatch import remaining_budget
        self.end_with_failures()
        self._freeze_workflow_clock(hours_ago=6)
        before = datetime.now(timezone.utc)
        with self.connection() as conn:
            table.rerun_failed(conn, self.run_id, user_id=self.user)
        clock = self._workflow_clock()
        self.assertGreaterEqual(datetime.fromisoformat(clock['started_at']), before)
        self.assertGreater(remaining_budget(clock['T'], clock['started_at']), 8000)

    def test_table_run_holds_the_session_lock_and_refuses_a_second_executor(self):
        from app.services import general_workflow_v2_runtime as runtime
        seen = []

        def body(conn, **kwargs):
            with self.connection() as observer:
                seen.append(observer.execute('SELECT pg_try_advisory_lock(%s) AS got',
                                             (store.lock_key(self.run_id),)).fetchone()['got'])
            return 'ran'
        guarded = runtime._exclusive_batch_execution(body)
        kwargs = dict(workflow_definition=self.graph(), parent_run_id=self.run_id, run_purpose='production_review')
        with self.connection() as conn:
            self.assertEqual(guarded(conn, **kwargs), 'ran')
        self.assertEqual(seen, [False])
        with self.connection() as holder, store.executor_lock(holder, self.run_id) as held:
            self.assertTrue(held)
            with self.connection() as conn, self.assertRaises(runtime.WorkflowV2RunError):
                guarded(conn, **kwargs)
        self.assertEqual(len(seen), 1)

if __name__ == '__main__':
    unittest.main()
