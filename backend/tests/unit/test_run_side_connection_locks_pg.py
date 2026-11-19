"""Bounded multi-connection regressions; synthetic data and no model transport."""
from tests.support import test_env  # noqa: F401

from contextlib import contextmanager
import os
import threading
import time
import unittest
import uuid
from unittest.mock import patch

import psycopg
from psycopg.rows import dict_row
from app.core.database import bounded_run_connection
from app.services.material_blocks import drafts
from app.services.general_run_event_service import append_general_run_event
from app.services import general_run_lifecycle_service as lifecycle


class RunSideConnectionLocksPG(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn = os.environ['TEST_PG_DSN']
        cls.schema = 'run_side_' + uuid.uuid4().hex
        with psycopg.connect(cls.dsn) as conn:
            conn.execute(f'CREATE SCHEMA {cls.schema}')
            conn.execute(f'SET search_path={cls.schema}')
            conn.execute('CREATE TABLE general_runs(run_id text PRIMARY KEY, status text, last_heartbeat_at timestamptz, error_text text, ended_at text, output text, output_object_json text, trace_json text, agent_trace_json text, skill_version_snapshot_json text, options_json text, inputs_json text, created_at text, started_at text, parent_run_id text, cancel_requested_at text, completion_state text, limit_codes text[], completion_summary_json text)')
            conn.execute('''CREATE TABLE patient_record_report_drafts(
                run_id text REFERENCES general_runs(run_id), round_no int, model_content text NOT NULL,
                created_at text, review_status text, review_json text, PRIMARY KEY(run_id,round_no))''')
            conn.execute('''CREATE TABLE general_run_cancel_intents(
                run_id text, attempt_key text, requested_at text, reason text, PRIMARY KEY(run_id,attempt_key))''')
            conn.execute('''CREATE TABLE general_run_events(event_id text PRIMARY KEY,
                run_id text REFERENCES general_runs(run_id), seq int, event_type text, status text,
                label text, detail text, payload_json text, created_at text, UNIQUE(run_id,seq))''')

    @classmethod
    def tearDownClass(cls):
        with psycopg.connect(cls.dsn) as conn:
            conn.execute(f'DROP SCHEMA {cls.schema} CASCADE')

    @contextmanager
    def connection(self):
        # The statement ceiling and bounded joins keep even a regressed test finite.
        with psycopg.connect(self.dsn, row_factory=dict_row,
                options=f'-csearch_path={self.schema} -cstatement_timeout=5000', connect_timeout=2) as conn:
            yield conn

    def setUp(self):
        self.run_id = uuid.uuid4().hex
        with self.connection() as conn:
            conn.execute("INSERT INTO general_runs(run_id,status) VALUES(%s,'running')", (self.run_id,))

    def lock_run(self, conn, mode='UPDATE'):
        conn.execute(f'SELECT run_id FROM general_runs WHERE run_id=%s FOR {mode}', (self.run_id,))
        conn.execute('SELECT status FROM general_runs WHERE run_id=%s', (self.run_id,))

    def wait_blocked(self, monitor, pid, blocker):
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            row = monitor.execute('SELECT wait_event,pg_blocking_pids(pid) AS blockers FROM pg_stat_activity WHERE pid=%s', (pid,)).fetchone()
            monitor.commit()
            if row and row['wait_event'] == 'transactionid' and blocker in row['blockers']:
                return
            time.sleep(.01)
        self.fail('expected FK transactionid wait was not observed')

    def test_legacy_fk_wait_and_terminating_one_writer_does_not_release_host(self):
        with self.connection() as host, self.connection() as monitor:
            self.lock_run(host)
            pids, errors = [], []
            entered, second = threading.Event(), threading.Event()
            def legacy_rounds():
                # Match old persist's catch-and-continue, followed by a repair round.
                for round_no in (1, 2):
                    try:
                        with self.connection() as other:
                            pids.append(other.info.backend_pid)
                            (entered if round_no == 1 else second).set()
                            if round_no == 2:
                                other.execute("SET LOCAL lock_timeout='700ms'")
                            drafts.save(other, self.run_id, round_no, 'SYNTHETIC')
                    except Exception as exc:
                        errors.append(type(exc))
            thread = threading.Thread(target=legacy_rounds, daemon=True)
            thread.start()
            try:
                self.assertTrue(entered.wait(2))
                self.wait_blocked(monitor, pids[0], host.info.backend_pid)
                monitor.execute('SELECT pg_terminate_backend(%s)', (pids[0],)); monitor.commit()
                self.assertTrue(second.wait(2))
                self.wait_blocked(monitor, pids[1], host.info.backend_pid)
            finally:
                thread.join(6)
                host.rollback()
            self.assertFalse(thread.is_alive())
            self.assertEqual(len(errors), 2)
            self.assertTrue(issubclass(errors[0], psycopg.OperationalError))
            self.assertIs(errors[1], psycopg.errors.LockNotAvailable)

    def test_host_save_review_and_failed_round_keep_report_transaction_owned_by_caller(self):
        with self.connection() as host, self.connection() as other, patch.object(drafts, 'get_conn', side_effect=AssertionError('side connection')):
            self.lock_run(host)
            self.assertTrue(drafts.persist(self.run_id, 1, 'SYNTHETIC', conn=host))
            self.assertTrue(drafts.persist(self.run_id, 1, status='success', conn=host))
            with self.assertLogs(drafts.logger, 'ERROR') as logged:
                self.assertFalse(drafts.persist(self.run_id, 1, 'PRIVATE SYNTHETIC', conn=host))
            self.assertNotIn('PRIVATE SYNTHETIC', str(logged.output))
            self.assertEqual(host.execute('SELECT review_status FROM patient_record_report_drafts WHERE run_id=%s', (self.run_id,)).fetchone()['review_status'], 'success')
            self.assertEqual(other.execute('SELECT count(*) AS n FROM patient_record_report_drafts WHERE run_id=%s', (self.run_id,)).fetchone()['n'], 0)
            other.execute("SET LOCAL lock_timeout='100ms'")
            with self.assertRaises(psycopg.errors.LockNotAvailable):
                self.lock_run(other)
            host.rollback()
        with self.connection() as check:
            self.assertEqual(check.execute('SELECT count(*) AS n FROM patient_record_report_drafts WHERE run_id=%s', (self.run_id,)).fetchone()['n'], 0)

    def test_idle_host_draft_save_does_not_commit(self):
        with self.connection() as host, self.connection() as other:
            self.assertTrue(drafts.persist(self.run_id, 1, 'SYNTHETIC', conn=host))
            self.assertEqual(other.execute('SELECT count(*) AS n FROM patient_record_report_drafts WHERE run_id=%s', (self.run_id,)).fetchone()['n'], 0)
            host.rollback()

    def test_uncommitted_parent_also_requires_host_connection(self):
        with self.connection() as host, patch.object(drafts, 'get_conn', self.connection):
            identity = uuid.uuid4().hex
            host.execute("INSERT INTO general_runs(run_id,status) VALUES(%s,'running')", (identity,))
            with self.assertLogs(drafts.logger, 'ERROR'):
                self.assertFalse(drafts.persist(identity, 1, 'SYNTHETIC'))
            self.assertTrue(drafts.persist(identity, 1, 'SYNTHETIC', conn=host))
            host.rollback()

    def test_draft_external_row_lock_times_out_once_then_report_can_continue(self):
        with self.connection() as blocker, self.connection() as host:
            drafts.save(blocker, self.run_id, 1, 'SYNTHETIC'); blocker.commit()
            blocker.execute('SELECT * FROM patient_record_report_drafts WHERE run_id=%s FOR UPDATE', (self.run_id,))
            host.execute("SET LOCAL lock_timeout='3s'")
            before = time.monotonic()
            with self.assertLogs(drafts.logger, 'ERROR'):
                self.assertFalse(drafts.persist(self.run_id, 1, status='success', conn=host))
            self.assertLess(time.monotonic()-before, 2)
            self.assertEqual(host.execute('SHOW lock_timeout').fetchone()['lock_timeout'], '3s')
            host.execute("UPDATE general_runs SET status='success' WHERE run_id=%s", (self.run_id,)); host.commit()

    def test_standalone_draft_fk_failure_returns_without_retry(self):
        with self.connection() as host, patch.object(drafts, 'get_conn', self.connection):
            self.lock_run(host)
            before = time.monotonic()
            with self.assertLogs(drafts.logger, 'ERROR'):
                self.assertFalse(drafts.persist(self.run_id, 1, 'SYNTHETIC'))
            self.assertLess(time.monotonic()-before, 2)

    def test_no_key_update_still_serializes_freeze_but_allows_fk_insert(self):
        with self.connection() as host, self.connection() as other:
            self.lock_run(host, 'NO KEY UPDATE')
            other.execute("SET LOCAL lock_timeout='100ms'")
            drafts.save(other, self.run_id, 1, 'SYNTHETIC'); other.commit()
            other.execute("SET LOCAL lock_timeout='100ms'")
            with self.assertRaises(psycopg.errors.LockNotAvailable):
                self.lock_run(other, 'NO KEY UPDATE')

    def test_independent_timeout_survives_commits_and_restores_session(self):
        with self.connection() as host, self.connection() as side:
            self.lock_run(host)
            side.execute("SET lock_timeout='4s'"); side.commit()
            @contextmanager
            def factory():
                yield side
            with self.assertRaises(psycopg.errors.LockNotAvailable):
                with bounded_run_connection(factory) as conn:
                    conn.commit()
                    self.assertEqual(conn.execute('SHOW lock_timeout').fetchone()['lock_timeout'], '1s')
                    append_general_run_event(conn, self.run_id, event_type='progress', status='running')
            self.assertEqual(side.execute('SHOW lock_timeout').fetchone()['lock_timeout'], '4s')
            self.assertEqual(side.execute('SELECT 1 AS n').fetchone()['n'], 1)

    def test_cached_target_scope_releases_row_for_periodic_heartbeat_during_planning(self):
        from types import SimpleNamespace
        from app.core.database import dumps_json
        from app.services import packet_target_runtime as target, packet_target_selection as ledger
        from app.services.check_items_contract import digest
        from tests.unit.test_packet_target_selection import fixture
        snapshot, declaration, result = fixture()
        scope = dict(state='frozen', candidate_snapshot_hash=snapshot['snapshot_hash'],
            receipt=ledger.build_receipt(snapshot, declaration, result))
        scope['hash'] = digest(scope)
        with self.connection() as setup:
            setup.execute('UPDATE general_runs SET options_json=%s WHERE run_id=%s',
                (dumps_json({target.RUN_SCOPE_KEY:scope}), self.run_id))
        with self.connection() as host, self.connection() as monitor:
            self.assertEqual(target.freeze_scope(host, SimpleNamespace(run_id=self.run_id), {}, snapshot), scope)
            seen = set()
            with lifecycle.run_heartbeat_sync(self.run_id, interval_s=.03, conn_factory=self.connection):
                deadline = time.monotonic() + 1.0
                while len(seen) < 2 and time.monotonic() < deadline:
                    row = monitor.execute('SELECT last_heartbeat_at FROM general_runs WHERE run_id=%s',
                        (self.run_id,)).fetchone()
                    if row['last_heartbeat_at'] is not None:
                        seen.add(row['last_heartbeat_at'])
                    time.sleep(.01)
            self.assertGreaterEqual(len(seen), 2, 'parent row must allow repeated heartbeats during planning')

    def test_existing_packet_pool_releases_row_before_preparation(self):
        from app.services.runtime_limits import freeze_packet_pool
        with self.connection() as host:
            freeze_packet_pool(host, self.run_id, {})
            freeze_packet_pool(host, self.run_id, {})
            with patch.object(lifecycle, 'get_conn', self.connection):
                lifecycle._update_heartbeat_sync(self.run_id)
            row = host.execute('SELECT last_heartbeat_at FROM general_runs WHERE run_id=%s', (self.run_id,)).fetchone()
            self.assertIsNotNone(row['last_heartbeat_at'])

    def test_packet_poll_sees_stop_intent_while_run_row_is_locked(self):
        from app.services.general_run_cancel_service import request_intent
        from app.services.packet_v2_transport import check_stop
        with self.connection() as fixture:
            fixture.execute("UPDATE general_runs SET created_at='fixture' WHERE run_id=%s", (self.run_id,))
        with self.connection() as host, self.connection() as side:
            self.lock_run(host)
            self.assertIsNotNone(request_intent(side, self.run_id, reason='user_stop'))
            side.commit()
            with self.assertRaisesRegex(InterruptedError, 'cancelled'):
                check_stop(host, self.run_id)
            self.assertIsNone(host.execute('SELECT cancel_requested_at FROM general_runs WHERE run_id=%s',
                (self.run_id,)).fetchone()['cancel_requested_at'])

    def test_heartbeat_skips_lock_and_terminal_side_write_fails_bounded(self):
        with self.connection() as host, patch.object(lifecycle, 'get_conn', self.connection):
            self.lock_run(host)
            # #738 made locked heartbeats a no-op; terminal writes still need
            # the row lock and must retain their bounded failure semantics.
            before = time.monotonic()
            lifecycle._update_heartbeat_sync(self.run_id)
            self.assertLess(time.monotonic()-before, 2)
            self.assertIsNone(host.execute('SELECT last_heartbeat_at FROM general_runs WHERE run_id=%s',
                                          (self.run_id,)).fetchone()['last_heartbeat_at'])
            before = time.monotonic()
            with self.assertRaises(psycopg.errors.LockNotAvailable):
                lifecycle.mark_run_terminal(self.run_id, 'failed', 'SYNTHETIC')
            self.assertLess(time.monotonic()-before, 2)


from tests.unit import test_skill_run_encounter_contract as stream_fixture
from app.services import skill_run_service as streams


class StreamingRunSideLocksPG(unittest.TestCase):
    setUpClass = classmethod(stream_fixture.EncounterInputPGContracts.setUpClass.__func__)
    tearDownClass = classmethod(stream_fixture.EncounterInputPGContracts.tearDownClass.__func__)
    connection = stream_fixture.EncounterInputPGContracts.connection
    client = stream_fixture.EncounterInputPGContracts.client
    upload = stream_fixture.EncounterInputPGContracts.upload
    encounter = stream_fixture.EncounterInputPGContracts.encounter
    readable = stream_fixture.EncounterInputPGContracts.readable
    raw = stream_fixture.EncounterInputPGContracts.raw
    launch = stream_fixture.EncounterInputPGContracts.launch

    def setUp(self):
        stream_fixture.EncounterInputPGContracts.setUp(self)
        with self.connection() as conn:
            self.run_id = self.launch(conn, False)
            conn.execute("UPDATE general_runs SET status='running' WHERE run_id=%s", (self.run_id,))

    @contextmanager
    def bounded_connection(self):
        with psycopg.connect(self.dsn, row_factory=dict_row, connect_timeout=2,
                options=f'-csearch_path={self.schema} -cstatement_timeout=5000') as conn:
            yield conn

    def test_legacy_stream_finish_reblocks_after_execution_returns(self):
        with self.bounded_connection() as host, self.bounded_connection() as monitor:
            host.execute('SELECT run_id FROM general_runs WHERE run_id=%s FOR UPDATE', (self.run_id,))
            pids, errors = [], []
            entered = threading.Event()
            @contextmanager
            def side():
                with self.bounded_connection() as conn:
                    pids.append(conn.info.backend_pid)
                    entered.set()
                    yield conn
            def finish():
                try:
                    # Old ownership: finalize while host's context is still open.
                    with patch.object(streams, 'get_conn', side):
                        streams._finish_streamed_execution(self.run_id, {}, 'deep_agent',
                            lambda: dict(status='success', output='SYNTHETIC'))
                except Exception as exc:
                    errors.append(type(exc))
            thread = threading.Thread(target=finish, daemon=True)
            thread.start()
            try:
                self.assertTrue(entered.wait(2))
                RunSideConnectionLocksPG.wait_blocked(self, monitor, pids[0], host.info.backend_pid)
                thread.join(6)
            finally:
                host.rollback()
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [psycopg.errors.LockNotAvailable])
            self.assertEqual(len(pids), 2, 'success and fallback failure writers both conflict with host')

    def test_preview_stop_under_host_lock_wins_over_late_success(self):
        from app.api.v1.skill_test import _cancel_saved_version_preview_run
        with self.bounded_connection() as host:
            host.execute("UPDATE general_runs SET run_purpose='studio_eval' WHERE run_id=%s", (self.run_id,))
            host.commit()
            host.execute('SELECT run_id FROM general_runs WHERE run_id=%s FOR UPDATE', (self.run_id,))
            with self.bounded_connection() as cancel:
                response = _cancel_saved_version_preview_run(cancel,self.run_id,user_id=self.owner,is_admin=False)
                self.assertTrue(response['cancel_requested'])
            result = streams._finish_streamed_execution(self.run_id, {}, 'deep_agent',
                lambda: dict(status='success',output='late synthetic answer'), conn=host)
            self.assertEqual(result['status'],'cancelled')
        with self.connection() as observer:
            row=observer.execute('SELECT status,ended_at FROM general_runs WHERE run_id=%s',(self.run_id,)).fetchone()
            self.assertEqual(row['status'],'cancelled')
            self.assertIsNotNone(row['ended_at'])

    def test_host_finish_commits_drafts_and_terminal_together(self):
        with self.bounded_connection() as host, patch.object(streams, 'get_conn', side_effect=AssertionError('side writer')):
            host.execute('SELECT run_id FROM general_runs WHERE run_id=%s FOR UPDATE', (self.run_id,))
            self.assertTrue(drafts.persist(self.run_id, 1, 'SYNTHETIC', conn=host))
            result = streams._finish_streamed_execution(self.run_id, {}, 'deep_agent',
                lambda: dict(status='success', output='SYNTHETIC'), conn=host)
            self.assertEqual(result['status'], 'success')
        with self.connection() as check:
            self.assertEqual(check.execute('SELECT status FROM general_runs WHERE run_id=%s', (self.run_id,)).fetchone()['status'], 'success')
            self.assertEqual(check.execute('SELECT count(*) AS n FROM patient_record_report_drafts WHERE run_id=%s', (self.run_id,)).fetchone()['n'], 1)

    def test_host_exception_releases_locks_before_durable_failure_writer(self):
        with self.bounded_connection() as host, patch.object(streams, 'get_conn', self.bounded_connection):
            host.execute('SELECT run_id FROM general_runs WHERE run_id=%s FOR UPDATE', (self.run_id,))
            drafts.persist(self.run_id, 1, 'SYNTHETIC', conn=host)
            def fail():
                raise ValueError('SYNTHETIC EXECUTION FAILED')
            before = time.monotonic()
            with self.assertRaisesRegex(ValueError, 'SYNTHETIC EXECUTION FAILED'):
                streams._finish_streamed_execution(self.run_id, {}, 'deep_agent', fail, conn=host)
            self.assertLess(time.monotonic()-before, 2)
            host.rollback()
        with self.connection() as check:
            row = check.execute('SELECT status,ended_at FROM general_runs WHERE run_id=%s', (self.run_id,)).fetchone()
            self.assertEqual(row['status'], 'failed'); self.assertIsNotNone(row['ended_at'])
            self.assertEqual(check.execute('SELECT count(*) AS n FROM patient_record_report_drafts WHERE run_id=%s', (self.run_id,)).fetchone()['n'], 0)

    def test_terminal_event_sql_failure_rolls_back_host_before_failed_terminal(self):
        import app.services.general_run_event_service as events
        original = events.append_general_run_event
        attempts = []
        def fail_once(conn, *args, **kwargs):
            attempts.append(conn.info.backend_pid)
            if len(attempts) == 1:
                conn.execute('SELECT 1 / 0')
            return original(conn, *args, **kwargs)
        with self.bounded_connection() as host, patch.object(streams, 'get_conn', self.bounded_connection), \
                patch.object(events, 'append_general_run_event', side_effect=fail_once):
            host.execute('SELECT run_id FROM general_runs WHERE run_id=%s FOR UPDATE', (self.run_id,))
            drafts.persist(self.run_id, 1, 'SYNTHETIC', conn=host)
            with self.assertRaises(psycopg.errors.DivisionByZero):
                streams._finish_streamed_execution(self.run_id, {}, 'deep_agent',
                    lambda: dict(status='success', output='SYNTHETIC'), conn=host)
        self.assertEqual(len(attempts), 2)
        self.assertNotEqual(attempts[0], attempts[1])
        with self.connection() as check:
            self.assertEqual(check.execute('SELECT status FROM general_runs WHERE run_id=%s', (self.run_id,)).fetchone()['status'], 'failed')
            self.assertEqual(check.execute('SELECT count(*) AS n FROM patient_record_report_drafts WHERE run_id=%s', (self.run_id,)).fetchone()['n'], 0)

    def test_actual_stream_with_run_lock_and_draft_failures_reaches_terminal(self):
        import asyncio
        from app.services import general_task_service as tasks
        def execute(run_id, *args, conn, **kwargs):
            conn.execute('SELECT run_id FROM general_runs WHERE run_id=%s FOR UPDATE', (run_id,))
            self.assertTrue(drafts.persist(run_id, 1, 'SYNTHETIC', conn=conn))
            # A real SQL error in optional draft storage must not poison finalization.
            with self.assertLogs(drafts.logger, 'ERROR'):
                self.assertFalse(drafts.persist(run_id, 1, 'SYNTHETIC DUPLICATE', conn=conn))
            return dict(status='success', output='SYNTHETIC', trace={'steps': []})
        async def scenario(conn):
            run_id, stream = await streams.stream_skill_run(conn, self.skill, self.version,
                user_id=self.owner, is_admin=False, inputs=self.raw())
            await asyncio.wait_for(self.consume(stream), timeout=8)
            return run_id
        with self.bounded_connection() as conn, patch.object(streams, 'get_conn', self.bounded_connection), \
                patch.object(tasks, '_execute_deep_agent', side_effect=execute):
            run_id = asyncio.run(scenario(conn))
        with self.connection() as check:
            row = check.execute('SELECT status,ended_at FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            self.assertEqual(row['status'], 'success'); self.assertIsNotNone(row['ended_at'])

    async def consume(self, stream):
        async for _ in stream:
            pass
