"""Real PG closure regressions for missing-index runs after 24h inactivity."""
from tests.support import test_env  # noqa: F401

from datetime import timedelta
import unittest
from unittest.mock import patch

from app.core.database import get_conn
from app.services import agent_runtime_chat_adapter as adapter
from app.services import agent_session_binding_service as bindings
from app.services.agent_runtime_node_client import AgentRuntimeNodeError
from tests.unit import test_reconcile_lost_runtime_runs_pg as fixtures


class ReconcileStaleRuntimeRunsPGTests(unittest.TestCase):
    setUp = fixtures.ReconcileLostRuntimeRunsPGTests.setUp
    _cleanup = fixtures.ReconcileLostRuntimeRunsPGTests._cleanup
    _turn = fixtures.ReconcileLostRuntimeRunsPGTests._turn
    _snapshot = fixtures.ReconcileLostRuntimeRunsPGTests._snapshot
    _drop_schemas = fixtures.ReconcileLostRuntimeRunsPGTests._drop_schemas
    _drop_host = fixtures.ReconcileLostRuntimeRunsPGTests._drop_host
    _own = fixtures.ReconcileLostRuntimeRunsPGTests._own
    _host = fixtures.ReconcileLostRuntimeRunsPGTests._host
    _binding = fixtures.ReconcileLostRuntimeRunsPGTests._binding
    _messages = fixtures.ReconcileLostRuntimeRunsPGTests._messages
    _reconcile = fixtures.ReconcileLostRuntimeRunsPGTests._reconcile

    def _age(self, age=timedelta(hours=25)):
        self.created = self.now - age
        with get_conn() as conn:
            conn.execute("""UPDATE chat_agent_turns SET created_at=%s,updated_at=%s,last_heartbeat_at=%s
                WHERE turn_id=%s""", (self.created, self.created, self.created, self.turn_id))
            conn.execute("""UPDATE agent_run_bindings SET created_at=%s,activated_at=%s,started_at=%s,
                last_prepare_attempt_at=%s,absence_observed_at=%s WHERE run_id=%s""",
                (*([self.created] * 5), self.run_id))
            conn.commit()

    def _without_turn(self):
        with get_conn() as conn:
            conn.execute('DELETE FROM chat_agent_turns WHERE turn_id=%s', (self.turn_id,))
            conn.commit()

    def _bindings(self):
        return bindings.reconcile_once(node=self.node, now=self.now)

    def test_missing_index_old_turn_closes_receipt_host_binding_and_stops_query(self):
        self._age()
        self._host()
        with self.assertLogs(adapter.logger, level='INFO') as logs:
            self.assertEqual(self._reconcile()['projected'], 1)
        self.assertEqual(len(logs.records), 1)
        self.assertIn('run_lost_stale', logs.output[0])
        self.assertIn(self.turn_id, logs.output[0])
        self.assertIn(self.run_id, logs.output[0])
        turn = self._snapshot(self.turn_id)
        self.assertEqual((turn['state'], turn['error_code'], turn['state_version']),
                         ('terminal', 'agent_runtime_run_lost', 5))
        self.assertIsNotNone(turn['terminal_at'])
        self.assertEqual(self._binding()['state'], 'failed')
        self.assertEqual(len(self._messages()), 1)
        with get_conn() as conn:
            self.assertEqual(conn.execute('SELECT state FROM agent_host_runs WHERE runtime_run_id=%s',
                             (self.run_id,)).fetchone()['state'], 'terminal')
        self.assertEqual(self._reconcile()['sessions'], 0)
        self.assertEqual(self._bindings()['failed'], 0)
        self.node.lookup_run.assert_called_once_with(self.run_id)
        self.node.committed_messages.assert_not_called()

    def test_binding_only_missing_index_old_fails_and_next_round_never_queries(self):
        self._age()
        self._without_turn()
        with self.assertLogs(bindings.logger, level='INFO') as logs:
            self.assertEqual(self._bindings()['failed'], 1)
        self.assertEqual(len(logs.records), 1)
        self.assertIn('run_lost_stale', logs.output[0])
        self.assertIn('turn_id=None', logs.output[0])
        self.assertEqual(self._binding()['state'], 'failed')
        self.assertEqual(self._binding()['failed_at'], self.now)
        self.assertEqual(self._bindings()['failed'], 0)
        self.node.lookup_run.assert_called_once_with(self.run_id)

    def test_recent_and_exact_24h_turn_stay_then_naturally_converge(self):
        for age in (timedelta(hours=23), timedelta(hours=24)):
            self._age(age)
            before = self._snapshot(self.turn_id)
            self.assertEqual(self._reconcile()['projected'], 0)
            self.assertEqual(self._snapshot(self.turn_id), before)
            self.assertEqual(self._binding()['state'], 'active')
        with patch.object(adapter, '_utc', return_value=self.now + timedelta(seconds=1)):
            self.assertEqual(self._reconcile()['projected'], 1)

    def test_recent_binding_only_stays_without_mutating_absence_then_converges(self):
        self._age(timedelta(hours=23))
        self._without_turn()
        before = self._binding()
        with self.assertLogs(bindings.logger, level='WARNING') as logs:
            for _ in range(3):
                self.assertEqual(self._bindings()['failed'], 0)
        self.assertEqual(len(logs.records), 1)
        self.assertEqual(self._binding(), before)
        with patch.object(bindings, '_now', return_value=self.now + timedelta(hours=2)):
            self.assertEqual(self._bindings()['failed'], 1)

    def test_all_recent_turn_binding_host_activity_blocks_stale_closure(self):
        self._age()
        self._host()
        for table, identity, fields in (
            ('chat_agent_turns', 'turn_id', ('created_at', 'updated_at', 'last_heartbeat_at')),
            ('agent_run_bindings', 'run_id', ('created_at', 'activated_at', 'started_at', 'last_prepare_attempt_at', 'absence_observed_at')),
            ('agent_host_runs', 'runtime_run_id', ('created_at', 'updated_at', 'last_heartbeat_at')),
        ):
            for field in fields:
                with self.subTest(table=table, field=field), get_conn() as conn:
                    value = self.turn_id if identity == 'turn_id' else self.run_id
                    conn.execute(f'UPDATE {table} SET {field}=%s WHERE {identity}=%s', (self.now, value))
                    conn.commit()
                    self.assertEqual(self._reconcile()['projected'], 0)
                    self.assertEqual(self._binding()['state'], 'active')
                    conn.execute(f'UPDATE {table} SET {field}=%s WHERE {identity}=%s', (self.created, value))
                    conn.commit()

    def test_binding_only_recent_host_heartbeat_blocks(self):
        self._age()
        self._without_turn()
        self._host(heartbeat=self.now)
        self.assertEqual(self._bindings()['failed'], 0)
        self.assertEqual(self._binding()['state'], 'active')

    def test_transient_errors_never_close_old_turn_or_binding(self):
        self._age()
        for code, status, reachable in (
            ('agent_runtime_node_unreachable', None, False),
            ('agent_runtime_node_server_error', 503, True),
            ('agent_runtime_node_not_found', 404, False),
            ('agent_runtime_node_request_rejected', 404, True),
        ):
            with self.subTest(code=code, reachable=reachable):
                self.node.lookup_run.side_effect = AgentRuntimeNodeError(code, status_code=status, reachable=reachable)
                self.assertEqual(self._reconcile()['projected'], 0)
                self.assertEqual(self._binding()['state'], 'active')
        self._without_turn()
        for code, status, reachable in (
            ('agent_runtime_node_unreachable', None, False),
            ('agent_runtime_node_server_error', 503, True),
            ('agent_runtime_node_not_found', 404, False),
            ('agent_runtime_node_request_rejected', 404, True),
        ):
            self.node.lookup_run.side_effect = AgentRuntimeNodeError(code, status_code=status, reachable=reachable)
            self.assertEqual(self._bindings()['failed'], 0)
            self.assertEqual(self._binding()['state'], 'active')

    def test_concurrent_turn_heartbeat_after_lookup_prevents_closure(self):
        self._age()
        def missing(_):
            with get_conn() as conn:
                conn.execute('UPDATE chat_agent_turns SET last_heartbeat_at=%s WHERE turn_id=%s', (self.now, self.turn_id))
                conn.commit()
            raise AgentRuntimeNodeError('agent_runtime_node_not_found', status_code=404, reachable=True)
        self.node.lookup_run.side_effect = missing
        self.assertEqual(self._reconcile()['projected'], 0)
        self.assertEqual(self._binding()['state'], 'active')

    def test_concurrent_binding_activity_after_lookup_prevents_closure(self):
        self._age()
        self._without_turn()
        def missing(_):
            with get_conn() as conn:
                conn.execute('UPDATE agent_run_bindings SET started_at=%s WHERE run_id=%s', (self.now, self.run_id))
                conn.commit()
            raise AgentRuntimeNodeError('agent_runtime_node_not_found', status_code=404, reachable=True)
        self.node.lookup_run.side_effect = missing
        self.assertEqual(self._bindings()['failed'], 0)
        self.assertEqual(self._binding()['state'], 'active')

    def test_binding_reconcile_defers_to_atomic_turn_projection(self):
        self._age()
        self.assertEqual(self._bindings()['failed'], 0)
        self.assertEqual(self._binding()['state'], 'active')
        self.assertEqual(self._reconcile()['projected'], 1)

    def test_unowned_running_turn_enters_existing_retry_and_closes_after_24h(self):
        self._age(timedelta(hours=23))
        with get_conn() as conn:
            conn.execute("UPDATE chat_agent_turns SET state='running',error_code=NULL WHERE turn_id=%s", (self.turn_id,))
            conn.commit()
        self.assertEqual(self._reconcile()['sessions'], 0)
        adapter.reconcile_session(chat_session_id=self.session_id, node=self.node)
        self.assertEqual(self._snapshot(self.turn_id)['state'], 'projection_failed')
        with patch.object(adapter, '_utc', return_value=self.now + timedelta(hours=2)):
            self.assertEqual(self._reconcile()['projected'], 1)

    def test_binding_owned_ten_minute_fast_path_preserved(self):
        self._own()
        self._without_turn()
        self.assertEqual(self._bindings()['failed'], 1)

    def test_stale_receipt_failure_rolls_back_turn_host_binding(self):
        self._age()
        self._host()
        with patch.object(adapter, '_insert_message', side_effect=RuntimeError('synthetic receipt failure')):
            self.assertEqual(self._reconcile()['projected'], 0)
        self.assertEqual(self._binding()['state'], 'active')
        self.assertEqual(self._snapshot(self.turn_id)['state'], 'projection_failed')
        self.assertEqual(self._messages(), [])

    def test_warning_logs_throttle_and_error_changes_log_immediately(self):
        self._age(timedelta(hours=23))
        with self.assertLogs(adapter.logger, level='WARNING') as logs:
            for _ in range(3):
                self._reconcile()
            self.node.lookup_run.side_effect = AgentRuntimeNodeError('agent_runtime_node_server_error', status_code=503, reachable=True)
            for _ in range(3):
                self._reconcile()
        self.assertEqual(len(logs.records), 2)
        self.assertTrue(all(record.exc_info is None for record in logs.records))

    def test_both_reconcilers_share_warning_throttle_for_same_missing_run(self):
        self._age(timedelta(hours=23))
        with self.assertLogs(level='WARNING') as logs:
            for _ in range(3):
                self._reconcile()
                self._bindings()
        warnings = [record for record in logs.records if 'agent_runtime_run_deferred' in record.getMessage()]
        self.assertEqual(len(warnings), 1)

    def test_recovered_run_then_missing_logs_new_state_immediately(self):
        self._age(timedelta(hours=23))
        with self.assertLogs(adapter.logger, level='WARNING') as logs:
            self._reconcile()
            self.node.lookup_run.side_effect = None
            self.node.lookup_run.return_value = {'engine_state': 'running'}
            adapter.reconcile_session(chat_session_id=self.session_id, node=self.node)
            self.node.lookup_run.side_effect = AgentRuntimeNodeError('agent_runtime_node_not_found', status_code=404, reachable=True)
            adapter.reconcile_session(chat_session_id=self.session_id, node=self.node)
        self.assertEqual(len(logs.records), 2)
