"""Small real-PG reproductions of packet writes versus budget/cancel persistence.

Only two ledger tables and one skill row live in a random private schema.
Events replace large materials and model calls; no provider is contacted.
"""
from tests.support import test_env  # noqa: F401

from contextlib import ExitStack, nullcontext
from datetime import datetime, timezone
import os
from threading import Event, Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from app.core.database import dumps_json, loads_json
from app.services import general_task_service as tasks, packet_storage
from app.services import per_check_packet_service as packets
from app.services import workflow_v2_iteration_store as store
from app.services.common_result_exit_service import seal_submission, verify_submission
from app.services.tool_loop_budget import ToolLoopBudget, ToolLoopBudgetExceeded


class PacketStopPersistencePG(unittest.TestCase):
    def setUp(self):
        self.schema = 'packet_stop_' + uuid4().hex[:12]
        self.dsn = os.environ['TEST_PG_DSN']
        with psycopg.connect(self.dsn, autocommit=True) as conn:
            conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(self.schema)))
        self.addCleanup(self.drop_schema)
        with self.connection() as conn:
            conn.execute('''CREATE TABLE general_runs (
                run_id text PRIMARY KEY, status text, cancel_requested_at text,
                packet_shared_json text, options_json text, inputs_json text,
                skill_version_id text, skill_id text, user_id text, parent_run_id text,
                run_purpose text, created_at text, started_at text, ended_at text, duration_ms bigint,
                error_text text, error_stage text, agent_trace_json text,
                trace_json text, trace_version text, output_object_json text,
                skill_version_snapshot_json text, completion_state text,
                limit_codes text[], completion_summary_json text)''')
            conn.execute('''CREATE TABLE general_run_cancel_intents (
                run_id text, attempt_key text, requested_at text, reason text,
                PRIMARY KEY (run_id, attempt_key))''')
            conn.execute('''CREATE TABLE workflow_v2_iteration_items (
                parent_run_id text, iteration_node_id text, item_index integer,
                profile text, item_key text, frozen_input_json text, status text,
                attempt integer, attempts_json text, result_json text, cost_json text,
                child_run_id text, error_code text, safe_reason text, updated_at text,
                PRIMARY KEY (parent_run_id, iteration_node_id, item_index))''')
            conn.execute('CREATE TABLE skills (skill_id text, status text, archived_at text)')
            conn.execute("INSERT INTO skills VALUES ('skill', 'active', NULL)")

    def connection(self):
        return psycopg.connect(self.dsn, row_factory=dict_row,
            options=f'-csearch_path={self.schema} -clock_timeout=600 -cstatement_timeout=5000')

    def drop_schema(self):
        with psycopg.connect(self.dsn, autocommit=True) as conn:
            conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.schema)))

    def seed(self, label='用药'):
        self.resource = dict(item_key='page', request=dict(text=label * 300),
            frozen=dict(test=label), preparation=dict(test=label), windows=dict(text='合成来源' * 150),
            target_pairs=[['object', 'check']], packet_hash='packet', parent_coverage_hash='coverage',
            identity=dict(version_id='version'))
        self.sealed = dict(submission=dict(output_object=dict(items=[dict(label=label)])), delivery=self.resource['windows'])
        seal_submission(self.sealed['submission'], run_id='run', version=dict(skill_version_id='version'),
            original_input=dict(packet_hash='packet', parent_coverage_hash='coverage', packet_id='page', attempt=1))
        history = [dict(attempt=1, status='running', logical_calls=1)]
        with self.connection() as conn:
            conn.execute('DELETE FROM workflow_v2_iteration_items')
            conn.execute('DELETE FROM general_runs')
            conn.execute('''INSERT INTO general_runs
                (run_id,status,options_json,inputs_json,packet_shared_json,skill_version_id,started_at)
                VALUES ('run','running','{}','{}',%s,'version',%s)''',
                (dumps_json({k:self.resource[k] for k in packet_storage.FIELDS}), datetime.now(timezone.utc).isoformat()))
            conn.execute('''INSERT INTO workflow_v2_iteration_items
                (parent_run_id,iteration_node_id,item_index,profile,item_key,frozen_input_json,
                 status,attempt,attempts_json,result_json,cost_json)
                VALUES ('run','check_packets',0,'per_check_packet/v2','page',%s,'running',1,%s,%s,'{}')''',
                (dumps_json(packet_storage.freeze_resource(self.resource)), dumps_json(history),
                 dumps_json(packet_storage.pack_result(self.sealed, self.resource, history))))
        with self.connection() as conn:
            return store.packet_items(conn, 'run')[0]

    def write(self, conn, item, operation):
        if operation == 'checkpoint':
            return store.save_packet_attempt(conn, item, dict(content='合成响应'), round_index=0,
                checkpoint=dict(submission=self.sealed['submission'], delivery=self.resource['windows']))
        if operation == 'progress':
            return store.save_packet_progress(conn, item, self.sealed)
        return store.finish_packet(conn, item, result=self.sealed)

    def paused_write(self, item, operation, function):
        entered, release = Event(), Event()
        outcome = []
        original = getattr(packet_storage, function)
        def pause(*args, **kwargs):
            if not entered.is_set():
                entered.set()
                if not release.wait(5):
                    raise AssertionError('test failed to release material work')
            return original(*args, **kwargs)
        def worker():
            try:
                with self.connection() as conn:
                    self.write(conn, item, operation)
                outcome.append('accepted')
            except Exception as exc:
                outcome.append(exc)
        patcher = patch.object(packet_storage, function, side_effect=pause)
        patcher.start()
        thread = Thread(target=worker)
        thread.start()
        self.assertTrue(entered.wait(3), 'writer never reached material work')
        def finish():
            release.set()
            thread.join(6)
            patcher.stop()
            self.assertFalse(thread.is_alive(), 'writer remained active')
        return finish, outcome

    def test_cancel_intent_and_budget_terminal_do_not_wait_for_material_work(self):
        for operation in ('checkpoint', 'progress', 'finish'):
            pack = 'pack_attempts' if operation == 'checkpoint' else 'pack_result'
            for function, stopping in (('hydrate_row', 'cancel'), (pack, 'terminal')):
                with self.subTest(operation=operation, function=function, stopping=stopping):
                    item = self.seed()
                    finish, outcome = self.paused_write(item, operation, function)
                    try:
                        with self.connection() as conn:
                            if stopping == 'cancel':
                                conn.execute("UPDATE general_runs SET cancel_requested_at='user' WHERE run_id='run'")
                            else:
                                conn.execute("UPDATE general_runs SET status='failed',error_text='time_cap' WHERE run_id='run'")
                    finally:
                        finish()
                    self.assertEqual(len(outcome), 1)
                    self.assertIsInstance(outcome[0], InterruptedError if stopping == 'cancel' else RuntimeError)
                    with self.connection() as conn:
                        live = store.packet_items(conn, 'run')[0]
                        self.assertEqual(loads_json(live['result_json'], {}), self.sealed)
                        conn.execute('DELETE FROM workflow_v2_iteration_items')
                        conn.execute('DELETE FROM general_runs')

    def test_parallel_diagnostic_is_kept_when_prepared_result_reloads(self):
        for label in ('用药', '医保收费', '检查检验'):
            with self.subTest(label=label):
                item = self.seed(label)
                finish, outcome = self.paused_write(item, 'progress', 'pack_result')
                try:
                    with self.connection() as conn:
                        store.save_packet_attempt(conn, item, dict(content='并发诊断'), round_index=0)
                finally:
                    finish()
                self.assertEqual(outcome, ['accepted'])
                with self.connection() as conn:
                    live = store.packet_items(conn, 'run')[0]
                    responses = loads_json(live['attempts_json'], [])[-1]['packet_responses']
                    self.assertEqual(responses[0]['response']['content'], '并发诊断')
                    result = loads_json(live['result_json'], {})
                    self.assertEqual(result, self.sealed)
                    self.assertTrue(verify_submission(result['submission'], run_id='run', version_id='version'))
                    conn.execute('DELETE FROM workflow_v2_iteration_items')
                    conn.execute('DELETE FROM general_runs')

    def test_old_attempt_is_rejected_before_material_work(self):
        item = self.seed()
        with self.connection() as conn:
            conn.execute("UPDATE workflow_v2_iteration_items SET attempt=2 WHERE parent_run_id='run'")
        with self.connection() as conn, patch.object(packet_storage, 'hydrate_row', side_effect=AssertionError('stale hydration')):
            with self.assertRaisesRegex(RuntimeError, 'attempt_conflict'):
                self.write(conn, item, 'checkpoint')

    def test_cancelled_parent_is_rejected_before_material_work(self):
        item = self.seed()
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET cancel_requested_at='user' WHERE run_id='run'")
        for operation in ('checkpoint', 'progress', 'finish'):
            with self.subTest(operation=operation), self.connection() as conn, \
                 patch.object(packet_storage, 'hydrate_row', side_effect=AssertionError('cancelled hydration')):
                with self.assertRaises(InterruptedError):
                    self.write(conn, item, operation)

    def test_attempt_changed_during_checkpoint_preparation_is_rejected(self):
        item = self.seed()
        finish, outcome = self.paused_write(item, 'checkpoint', 'pack_attempts')
        try:
            with self.connection() as conn:
                conn.execute("UPDATE workflow_v2_iteration_items SET attempt=2 WHERE parent_run_id='run'")
        finally:
            finish()
        self.assertIsInstance(outcome[0], RuntimeError)
        with self.connection() as conn:
            self.assertEqual(loads_json(conn.execute('SELECT attempts_json FROM workflow_v2_iteration_items').fetchone()['attempts_json'], [])[-1]['logical_calls'], 1)

    def test_changed_shared_input_is_not_accepted_from_a_stale_preparation(self):
        item = self.seed()
        finish, outcome = self.paused_write(item, 'checkpoint', 'pack_attempts')
        try:
            with self.connection() as conn:
                shared = {key:self.resource[key] for key in packet_storage.FIELDS}
                shared['preparation'] = dict(test='changed')
                conn.execute("UPDATE general_runs SET packet_shared_json=%s WHERE run_id='run'", (dumps_json(shared),))
        finally:
            finish()
        self.assertIsInstance(outcome[0], ValueError)
        self.assertIn('packet_shared_input_drift', str(outcome[0]))

    def test_conflict_releases_both_locks_and_checks_stop_before_recomputing(self):
        item = self.seed()
        original_pack = packet_storage.pack_result
        changed = False
        def pack(*args, **kwargs):
            nonlocal changed
            if not changed:
                changed = True
                with self.connection() as writer:
                    store.save_packet_attempt(writer, item, dict(content='并发诊断'), round_index=0)
            return original_pack(*args, **kwargs)
        with self.connection() as conn:
            owner = self
            class StopAfterRollback:
                def __getattr__(self, key):
                    return getattr(conn, key)
                def rollback(self):
                    conn.rollback()
                    if changed:
                        with owner.connection() as stopper:
                            stopper.execute("SELECT run_id FROM general_runs WHERE run_id='run' FOR UPDATE NOWAIT")
                            stopper.execute("SELECT item_index FROM workflow_v2_iteration_items FOR UPDATE NOWAIT")
                            stopper.execute("UPDATE general_runs SET cancel_requested_at='user' WHERE run_id='run'")
            with patch.object(packet_storage, 'pack_result', side_effect=pack) as material:
                with self.assertRaises(InterruptedError):
                    store.save_packet_progress(StopAfterRollback(), item, self.sealed)
                self.assertEqual(material.call_count, 1, 'cancelled parent must stop before recomputing material')

    def test_cancel_ledger_commits_during_material_work_without_expanding_signed_checkpoint(self):
        item = self.seed()
        response = dict(z_marker='intentional key order', content='合成响应', request=self.resource['request'])
        checkpoint = dict(delivery=self.resource['windows'], submission=dict(output='',
            output_object=dict(response=response, request=self.resource['request']), trace={}))
        seal_submission(checkpoint['submission'], run_id='run', version=dict(skill_version_id='version'), original_input={})
        with self.connection() as conn:
            store.save_packet_attempt(conn, item, response, round_index=0, checkpoint=checkpoint)
            before = conn.execute('SELECT attempts_json,result_json FROM workflow_v2_iteration_items').fetchone()
        finish, outcome = self.paused_write(item, 'progress', 'pack_result')
        try:
            # Cancellation must not touch any large-material codec, even while
            # another worker has not yet finished preparing that same page.
            with self.connection() as conn, \
                 patch.object(packet_storage, 'hydrate_row', side_effect=AssertionError('cancel hydrated material')), \
                 patch.object(packet_storage, 'pack_attempts', side_effect=AssertionError('cancel packed material')):
                store.cancel_packets(conn, 'run', reason='time_cap')
                conn.execute("UPDATE general_runs SET status='failed',error_text='time_cap' WHERE run_id='run'")
                conn.commit()
        finally:
            finish()
        self.assertIsInstance(outcome[0], RuntimeError)
        with self.connection() as conn:
            raw = conn.execute('SELECT * FROM workflow_v2_iteration_items').fetchone()
            self.assertEqual(raw['error_code'], 'time_cap')
            # Cancel only adds outer execution_state and last-attempt metadata.
            self.assertEqual(loads_json(raw['result_json'], {})['submission'], loads_json(before['result_json'], {})['submission'])
            old_responses = loads_json(before['attempts_json'], [])[-1]['packet_responses']
            self.assertEqual(loads_json(raw['attempts_json'], [])[-1]['packet_responses'], old_responses)
            self.assertEqual(dumps_json(loads_json(raw['attempts_json'], [])[-1]['packet_responses']), dumps_json(old_responses))
            live = packet_storage.hydrate_row(conn, raw)
            hydrated = loads_json(live['attempts_json'], [])[-1]['packet_responses'][0]['checkpoint']
            self.assertEqual(hydrated, checkpoint)
            self.assertTrue(verify_submission(hydrated['submission'], run_id='run', version_id='version'))
            result = loads_json(live['result_json'], {})
            self.assertTrue(verify_submission(result['submission'], run_id='run', version_id='version'))

    def test_cancel_does_not_replace_malformed_sealed_json(self):
        for field, value in (('attempts_json', '{"not":"an array"}'), ('result_json', '{"broken":'), ('result_json', '[]')):
            with self.subTest(field=field, value=value):
                self.seed()
                with self.connection() as conn:
                    conn.execute(sql.SQL('UPDATE workflow_v2_iteration_items SET {}=%s').format(sql.Identifier(field)), (value,))
                    conn.commit()
                    before = conn.execute('SELECT * FROM workflow_v2_iteration_items').fetchone()
                    with self.assertRaises(ValueError):
                        store.cancel_packets(conn, 'run', reason='time_cap')
                    conn.rollback()
                    self.assertEqual(conn.execute('SELECT * FROM workflow_v2_iteration_items').fetchone(), before)

    def test_sync_original_sql_error_persists_failed_after_aborted_transaction(self):
        self.seed()
        version = dict(skill_version_id='version', runtime_mode='workflow', compiled_dsl=dict(format='workflow_v1'))
        with self.connection() as conn:
            conn.execute("UPDATE general_runs SET status='queued', skill_id='skill',user_id='system',run_purpose='run' WHERE run_id='run'")
            conn.commit()
            frozen = conn.execute("SELECT * FROM general_runs WHERE run_id='run'").fetchone()
            frozen['inputs_json'] = dumps_json(dict(input_text='合成输入'))
            def sql_failure(*args, **kwargs):
                conn.execute('SELECT 1/0')
            with ExitStack() as stack:
                for target, value in (
                    ('app.services.encounter_skill_run_launch.load_frozen_child', (frozen, version)),
                    ('app.services.patient_record_run_context.load_user', SimpleNamespace(role='admin')),
                    ('app.services.general_task_service._ensure_skill_runs_create_accept', None),
                    ('app.services.general_task_service._assert_skill_active_published', None),
                    ('app.services.general_task_service._validate_launch_contract_runtime_files', None),
                    ('app.services.general_task_service.append_general_run_event', None),
                    ('app.services.general_task_service.resolve_runtime_policy', dict(can_run=True)),
                ):
                    stack.enter_context(patch(target, return_value=value))
                stack.enter_context(patch.object(tasks, '_enrich_version_with_skill_metadata', side_effect=lambda c, v, **kw:v))
                stack.enter_context(patch.object(tasks, 'run_heartbeat_sync', return_value=nullcontext()))
                stack.enter_context(patch.object(tasks, '_execute_workflow', side_effect=sql_failure))
                with self.assertRaises(psycopg.errors.DivisionByZero):
                    tasks.run_skill_sync(conn, skill_id='skill', version=version, input_text='合成输入',
                        lifecycle_enforcement='allow_non_active', run_purpose='run', frozen_encounter_run_id='run')
            conn.rollback()
            saved = conn.execute("SELECT status,error_text FROM general_runs WHERE run_id='run'").fetchone()
            self.assertEqual(saved['status'], 'failed')
            self.assertIn('division by zero', saved['error_text'])

    def test_parent_budget_reason_survives_dispatch_cancel_on_aborted_connection(self):
        self.exercise_parent_stop('time_cap')

    def test_parent_budget_without_sql_error_is_not_written_as_user_cancel(self):
        self.exercise_parent_stop('time_cap', abort=False)

    def test_existing_fatal_stop_has_priority_over_budget_cleanup(self):
        self.exercise_parent_stop('time_cap', latched='packet_auth_rejected')

    def test_user_stop_stays_cancelled(self):
        self.exercise_parent_stop('cancelled')

    def exercise_parent_stop(self, reason, *, abort=True, latched=None):
        from app.services.general_run_lifecycle_service import request_cancel_intent

        self.seed()
        frozen = dict(mode='per_check_packet/v2', checks=[], object_collection='synthetic',
            snapshot_hash='version-hash', packet_spec_hash='spec', skill_version_id='version',
            fact_preparation={}, runtime_config=dict(max_tokens=100, concurrency=1),
            capacity_contract=dict(input_budget=1000))
        snapshot = dict(checks=[], object_collection='synthetic', snapshot_hash='coverage', object_generation='generation')
        preparation = dict(host_pairs=[])
        cached = dict(coverage_hash='coverage', preparation=preparation, windows={})
        cached['hash'] = packets.digest(cached)
        options = {packets.INTERNAL_KEY:frozen}
        now = [0.0]
        item_reads = 0
        real_items = store.packet_items
        def items(conn, run_id):
            nonlocal item_reads
            item_reads += 1
            return [] if item_reads == 1 else real_items(conn, run_id)
        def dispatch(pending, **callbacks):
            self.assertEqual([row['item_key'] for row in pending], ['page'])
            if reason == 'cancelled':
                request_cancel_intent(conn, 'run', source='user')
                conn.commit()
            else:
                now[0] += 2
            try:
                callbacks['check']()
            except (ToolLoopBudgetExceeded, InterruptedError) as stop:
                if latched:
                    conn.execute("UPDATE general_runs SET options_json=(options_json::jsonb || jsonb_build_object('_packet_v2_stop_reason',%s::text))::text WHERE run_id='run'", (latched,))
                    conn.commit()
                if abort:
                    try:
                        conn.execute('SELECT 1/0')
                    except psycopg.errors.DivisionByZero:
                        pass
                callbacks['cancel'](None, False)  # actual dispatcher passes False for a parent budget
                raise stop
            self.fail('expected parent stop')
        def authority(live_conn, _host, _probe, *, allow_terminal=False):
            current = live_conn.execute("SELECT options_json,cancel_requested_at FROM general_runs WHERE run_id='run'").fetchone()
            if current['cancel_requested_at'] and not allow_terminal:
                raise InterruptedError('cancelled')
            return current
        budget = ToolLoopBudget(SimpleNamespace(skill_tool_loop_max_seconds=1), clock=lambda:now[0])
        with self.connection() as conn, ExitStack() as stack:
            conn.execute("UPDATE general_runs SET options_json=%s WHERE run_id='run'", (dumps_json(options),))
            conn.execute("UPDATE workflow_v2_iteration_items SET status='pending',frozen_input_json=%s,result_json=%s WHERE parent_run_id='run'",
                (dumps_json(self.resource), dumps_json(self.sealed)))
            conn.commit()
            host = SimpleNamespace(item_input=SimpleNamespace(conn=conn), run_id='run', item_snapshot=snapshot)
            for target, value in (
                ('app.services.per_check_packet_service.require_packet_executor', None),
                ('app.services.per_check_packet_service.validate_packet_snapshot', None),
                ('app.services.runtime_limits.freeze_packet_pool', None),
                ('app.services.packet_storage.load_preparation', cached),
                ('app.services.packet_storage.load_shared', None),
                ('app.services.packet_target_runtime.validate_cached', None),
                ('app.services.packet_target_selection.active_pairs', [('object', 'check')]),
                ('app.services.per_check_packet_service._v2_pages', dict(pages=[dict(target_pairs=[['object','check']],request={})], blocked_pairs=[])),
                ('app.services.workflow_v2_iteration_store.insert_table', None),
                ('app.services.per_check_packet_service._adopt_v2', ({}, {})),
                ('app.services.packet_v2_progress.mark_stage', None),
                ('app.services.common_result_exit_service.seal_submission', None),
                ('app.services.per_check_packet_service.render', '合成报告'),
            ):
                stack.enter_context(patch(target, return_value=value))
            stack.enter_context(patch.object(store, 'packet_items', side_effect=items))
            stack.enter_context(patch.object(packets, 'authority', side_effect=authority))
            dispatcher = stack.enter_context(patch.object(packets, 'dispatch_items', side_effect=dispatch))
            report = stack.enter_context(patch.object(packets, '_v2_report', return_value=({}, dict(needs_manual=[]))))
            packets._run_v2(host, dict(skill_version_id='version'), budget=budget,
                call_model=lambda *a, **kw:self.fail('model must not run'), kwargs={}, original_input={}, progress=lambda **kw:None)
            dispatcher.assert_called_once()
            expected = latched or reason
            self.assertEqual(report.call_args.kwargs['stopped'], expected)
            saved = conn.execute("SELECT status,error_code,result_json FROM workflow_v2_iteration_items").fetchone()
            self.assertEqual((saved['status'],saved['error_code']), ('failed',expected))
            self.assertEqual(loads_json(saved['result_json'], {})['submission'], self.sealed['submission'])


if __name__ == '__main__':
    unittest.main()
