"""Synthetic PG regressions: strict instance ownership and missing-run convergence."""
from tests.support import test_env  # noqa: F401 -- isolate before app imports

from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import uuid

from psycopg import sql

from app.core.database import get_conn
from app.services import agent_runtime_chat_adapter as adapter
from app.services import agent_runtime_job_ownership_service as ownership
from app.services.agent_runtime_node_client import AgentRuntimeNodeError
from app.services.agent_runtime_reconciler import _reconcile_projection_failed_chat_turns
from tests.unit import test_runtime_reconciler_identity_pg as fixtures


class ReconcileLostRuntimeRunsPGTests(unittest.TestCase):
    # Reuse the existing real-table identity fixture, without inheriting its tests.
    _cleanup = fixtures.RuntimeReconcilerIdentityPGTests._cleanup
    _turn = fixtures.RuntimeReconcilerIdentityPGTests._turn
    _snapshot = fixtures.RuntimeReconcilerIdentityPGTests._snapshot

    def setUp(self):
        fixtures.RuntimeReconcilerIdentityPGTests.setUp(self)
        self.now = datetime.now(timezone.utc)
        self.created = self.now - timedelta(minutes=11)
        self.local_schema = 'lost_local_' + uuid.uuid4().hex[:12]
        self.foreign_schema = 'lost_foreign_' + uuid.uuid4().hex[:12]
        with get_conn() as conn:
            for schema in (self.local_schema, self.foreign_schema):
                conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
                conn.execute(sql.SQL('CREATE TABLE {}.agent_operation_index (run_id text,session_id text)').format(sql.Identifier(schema)))
            conn.execute("""UPDATE agent_run_bindings SET created_at=%s,activated_at=%s,
                started_at=%s,attempt_id='lost-attempt',operation_id='lost-operation' WHERE run_id=%s""",
                (self.created, self.created, self.created, self.run_id))
            conn.commit()
        self.addCleanup(self._drop_schemas)
        self.addCleanup(self._drop_host)
        settings = SimpleNamespace(agent_runtime_pg_schema=self.local_schema)
        self.instance = patch.object(ownership, 'get_settings', return_value=settings)
        self.instance.start()
        self.addCleanup(self.instance.stop)
        self.clock = patch.object(adapter, '_utc', return_value=self.now)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.turn_id = self._turn('lost', bound=True, version=4)
        self.node = Mock()
        self.node.lookup_run.side_effect = AgentRuntimeNodeError(
            'agent_runtime_node_not_found', status_code=404, reachable=True)

    def _drop_schemas(self):
        with get_conn() as conn:
            for schema in (self.local_schema, self.foreign_schema):
                conn.execute(sql.SQL('DROP SCHEMA IF EXISTS {} CASCADE').format(sql.Identifier(schema)))
            conn.commit()

    def _drop_host(self):
        with get_conn() as conn:
            conn.execute('DELETE FROM agent_host_runs WHERE runtime_run_id=%s', (self.run_id,))
            conn.commit()

    def _own(self, schema=None, session_id=None):
        with get_conn() as conn:
            conn.execute(sql.SQL('INSERT INTO {}.agent_operation_index VALUES (%s,%s)').format(
                sql.Identifier(schema or self.local_schema)), (self.run_id, session_id or self.runtime_session_id))
            conn.commit()

    def _host(self, *, heartbeat=None, attempt='lost-attempt'):
        with get_conn() as conn:
            conn.execute("""INSERT INTO agent_host_runs
                (runtime_run_id,runtime_session_id,attempt_id,state,capability_state_json,
                 capability_state_hash,orchestration_state_json,orchestration_state_hash,
                 runtime_counters_json,runtime_counters_hash,frozen_target_json,frozen_target_hash,
                 created_at,updated_at,last_heartbeat_at)
                VALUES (%s,%s,%s,'active','{"current_round":0}',%s,'{}',%s,'{}',%s,'{}',%s,%s,%s,%s)""",
                (self.run_id, self.runtime_session_id, attempt, *(['a' * 64] * 4),
                 self.created, self.created, heartbeat or self.created))
            conn.commit()

    def _binding(self):
        with get_conn() as conn:
            return dict(conn.execute('SELECT * FROM agent_run_bindings WHERE run_id=%s', (self.run_id,)).fetchone())

    def _messages(self):
        with get_conn() as conn:
            return conn.execute("SELECT * FROM chat_messages WHERE session_id=%s AND role='assistant'",
                                (self.session_id,)).fetchall()

    def _reconcile(self):
        return _reconcile_projection_failed_chat_turns(self.node)

    def _assert_deferred(self):
        before, binding = self._snapshot(self.turn_id), self._binding()
        with self.assertLogs(adapter.logger, level='WARNING') as logs:
            for _ in range(3):
                self.assertEqual(self._reconcile()['projected'], 0)
        self.assertEqual(len(logs.records), 1)
        for record in logs.records:
            self.assertEqual(record.levelname, 'WARNING')
            self.assertIsNone(record.exc_info)
            self.assertIn(self.turn_id, record.getMessage())
            self.assertIn(self.run_id, record.getMessage())
            self.assertIn('agent_runtime_node_not_found', record.getMessage())
        self.assertEqual(before, self._snapshot(self.turn_id))
        self.assertEqual(binding, self._binding())
        self.assertEqual(self._messages(), [])
        self.node.committed_messages.assert_not_called()

    def test_owned_old_not_found_closes_turn_host_binding_and_stops_selection(self):
        self._own()
        self._host()
        self.assertEqual(self._reconcile(), {'sessions': 1, 'projected': 1, 'running': 0, 'failed': 0})
        after = self._snapshot(self.turn_id)
        self.assertEqual(after['state'], 'terminal')
        self.assertEqual(after['state_version'], 5)
        self.assertEqual(after['error_code'], 'agent_runtime_run_lost')
        self.assertEqual(after['terminal_at'], self.now)
        self.assertEqual(self._binding()['state'], 'failed')
        self.assertEqual(self._binding()['failed_at'], self.now)
        with get_conn() as conn:
            host = conn.execute('SELECT * FROM agent_host_runs WHERE runtime_run_id=%s', (self.run_id,)).fetchone()
            self.assertEqual(host['state'], 'terminal')
            self.assertEqual(host['state_version'], 1)
            self.assertEqual(host['terminal_at'], self.now)
        messages = self._messages()
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]['message_type'], 'tool_result')
        result = json.loads(messages[0]['tool_result_json'])
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['error_code'], 'agent_runtime_run_lost')
        self.assertNotIn('answer', result)
        self.assertNotIn('output', result)
        self.node.committed_messages.assert_not_called()
        self.assertEqual(self._reconcile()['sessions'], 0)
        self.assertEqual(adapter.reconcile_session(chat_session_id=self.session_id, node=self.node)['projected'], 0)
        self.assertEqual(self._snapshot(self.turn_id), after)
        self.assertEqual(self.node.lookup_run.call_count, 1)

    def test_recent_updated_at_defers_then_converges_without_failed_poll_refresh(self):
        self._own()
        with get_conn() as conn:
            conn.execute('UPDATE chat_agent_turns SET updated_at=%s WHERE turn_id=%s',
                         (self.now - timedelta(minutes=9), self.turn_id))
            conn.commit()
        self._assert_deferred()
        with patch.object(adapter, '_utc', return_value=self.now + timedelta(minutes=2)):
            self.assertEqual(self._reconcile()['projected'], 1)

    def test_recent_turn_heartbeat_defers(self):
        self._own()
        with get_conn() as conn:
            conn.execute('UPDATE chat_agent_turns SET last_heartbeat_at=%s WHERE turn_id=%s',
                         (self.now - timedelta(minutes=1), self.turn_id))
            conn.commit()
        self._assert_deferred()

    def test_new_owned_missing_turn_joins_background_retry_until_grace_expires(self):
        self._own()
        updated = self.now - timedelta(minutes=9)
        with get_conn() as conn:
            conn.execute("UPDATE chat_agent_turns SET state='running',error_code=NULL,updated_at=%s WHERE turn_id=%s",
                         (updated, self.turn_id))
            conn.commit()
        self.assertEqual(self._reconcile()['sessions'], 0)
        with self.assertLogs(adapter.logger, level='WARNING'):
            self.assertEqual(adapter.reconcile_session(chat_session_id=self.session_id, node=self.node)['projected'], 0)
            self.assertEqual(self._reconcile()['sessions'], 1)
        after = self._snapshot(self.turn_id)
        self.assertEqual(after['state'], 'projection_failed')
        self.assertEqual(after['updated_at'], updated)
        with patch.object(adapter, '_utc', return_value=self.now + timedelta(minutes=2)):
            self.assertEqual(self._reconcile()['projected'], 1)

    def test_recent_host_heartbeat_defers(self):
        self._own()
        self._host(heartbeat=self.now)
        self._assert_deferred()

    def test_recent_binding_start_defers(self):
        self._own()
        with get_conn() as conn:
            conn.execute('UPDATE agent_run_bindings SET started_at=%s WHERE run_id=%s', (self.now, self.run_id))
            conn.commit()
        self._assert_deferred()

    def test_exact_ten_minute_boundary_is_eligible(self):
        self._own()
        with get_conn() as conn:
            conn.execute('UPDATE chat_agent_turns SET updated_at=%s WHERE turn_id=%s',
                         (self.now - timedelta(minutes=10), self.turn_id))
            conn.commit()
        self.assertEqual(self._reconcile()['projected'], 1)

    def test_foreign_instance_is_untouched(self):
        self._own(self.foreign_schema)
        self._assert_deferred()

    def test_missing_operation_index_row_does_not_infer_from_public_attempt(self):
        self._assert_deferred()

    def test_wrong_session_membership_is_untouched(self):
        self._own(session_id='another-runtime-session')
        self._assert_deferred()

    def test_missing_local_schema_is_unknown_ownership(self):
        with get_conn() as conn:
            conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(self.local_schema)))
            conn.commit()
        self._assert_deferred()

    def test_host_attempt_mismatch_is_untouched(self):
        self._own()
        self._host(attempt='new-attempt')
        self._assert_deferred()

    def test_active_start_lease_defers(self):
        self._own()
        with get_conn() as conn:
            conn.execute('UPDATE agent_run_bindings SET start_lease_expires_at=%s WHERE run_id=%s',
                         (self.now + timedelta(seconds=30), self.run_id))
            conn.commit()
        self._assert_deferred()

    def test_previously_failed_binding_stays_failed_and_turn_converges(self):
        self._own()
        with get_conn() as conn:
            conn.execute("UPDATE agent_run_bindings SET state='failed',failed_at=%s WHERE run_id=%s",
                         (self.created, self.run_id))
            conn.commit()
        self.assertEqual(self._reconcile()['projected'], 1)
        self.assertEqual(self._binding()['failed_at'], self.created)

    def test_unreachable_and_5xx_retry_without_tracebacks_or_activity_refresh(self):
        self._own()
        before, binding = self._snapshot(self.turn_id), self._binding()
        for code, status, reachable in [('agent_runtime_node_unreachable', None, False),
                                        ('agent_runtime_node_server_error', 503, True)]:
            self.node.lookup_run.side_effect = AgentRuntimeNodeError(code, status_code=status, reachable=reachable)
            with self.subTest(code=code), self.assertLogs(adapter.logger, level='WARNING') as logs:
                for _ in range(3):
                    self.assertEqual(self._reconcile()['failed'], 1)
            self.assertEqual(len(logs.records), 1)
            self.assertTrue(all(r.exc_info is None and r.levelname == 'WARNING' and code in r.getMessage() for r in logs.records))
            self.assertEqual(self._snapshot(self.turn_id), before)
            self.assertEqual(self._binding(), binding)
        self.assertEqual(self._messages(), [])

    def test_normal_running_run_is_unchanged(self):
        self._own()
        self.node.lookup_run.side_effect = None
        self.node.lookup_run.return_value = {'engine_state': 'running'}
        binding = self._binding()
        self.assertEqual(self._reconcile()['running'], 1)
        self.assertEqual(self._snapshot(self.turn_id)['state'], 'running')
        self.assertEqual(self._binding(), binding)
        self.assertEqual(self._messages(), [])

    def test_real_terminal_projection_still_uses_committed_messages(self):
        self.node.lookup_run.side_effect = None
        self.node.lookup_run.return_value = {'engine_state': 'terminal', 'terminal_outcome': 'cancelled'}
        self.node.committed_messages.return_value = {'cursor_epoch': 1, 'items': [], 'has_more': False}
        self.assertEqual(self._reconcile()['projected'], 1)
        self.assertEqual(self._snapshot(self.turn_id)['error_code'], 'agent_run_cancelled')
        self.node.committed_messages.assert_called_once()

    def test_not_found_during_message_projection_does_not_mean_run_lost(self):
        self._own()
        self.node.lookup_run.side_effect = None
        self.node.lookup_run.return_value = {'engine_state': 'terminal', 'terminal_outcome': 'succeeded'}
        self.node.committed_messages.side_effect = AgentRuntimeNodeError(
            'agent_runtime_node_not_found', status_code=404, reachable=True)
        with self.assertLogs(adapter.logger, level='WARNING') as logs:
            self.assertEqual(self._reconcile()['failed'], 1)
        self.assertIsNone(logs.records[0].exc_info)
        self.assertEqual(self._snapshot(self.turn_id)['state'], 'projection_failed')
        self.assertEqual(self._binding()['state'], 'active')
        self.assertEqual(self._messages(), [])

    def test_unknown_exception_and_rejection_keep_full_traceback(self):
        for error in [RuntimeError('synthetic unknown failure'), AgentRuntimeNodeError('agent_runtime_node_request_rejected', status_code=403, reachable=True)]:
            self.node.lookup_run.side_effect = error
            with self.subTest(error=error), self.assertLogs(adapter.logger, level='ERROR') as logs:
                self.assertEqual(self._reconcile()['failed'], 1)
            self.assertIsNotNone(logs.records[0].exc_info)
            self.assertEqual(self._snapshot(self.turn_id)['state'], 'projection_failed')
        self.assertEqual(self._messages(), [])

    def test_heartbeat_changed_after_selection_is_rechecked_under_lock(self):
        self._own()
        def missing_after_heartbeat(_):
            with get_conn() as conn:
                conn.execute('UPDATE chat_agent_turns SET last_heartbeat_at=%s WHERE turn_id=%s',
                             (self.now, self.turn_id))
                conn.commit()
            raise AgentRuntimeNodeError('agent_runtime_node_not_found', status_code=404, reachable=True)
        self.node.lookup_run.side_effect = missing_after_heartbeat
        with self.assertLogs(adapter.logger, level='WARNING'):
            self.assertEqual(self._reconcile()['projected'], 0)
        self.assertEqual(self._snapshot(self.turn_id)['state'], 'projection_failed')
        self.assertEqual(self._binding()['state'], 'active')

    def test_terminal_message_failure_rolls_back_binding_host_and_turn(self):
        self._own()
        self._host()
        before, binding = self._snapshot(self.turn_id), self._binding()
        with patch.object(adapter, '_insert_message', side_effect=RuntimeError('synthetic projection failure')), \
             self.assertLogs(adapter.logger, level='ERROR'):
            self.assertEqual(self._reconcile()['failed'], 1)
        self.assertEqual(self._snapshot(self.turn_id)['state'], before['state'])
        self.assertEqual(self._binding(), binding)
        with get_conn() as conn:
            self.assertEqual(conn.execute('SELECT state FROM agent_host_runs WHERE runtime_run_id=%s',
                             (self.run_id,)).fetchone()['state'], 'active')
        self.assertEqual(self._messages(), [])


if __name__ == '__main__':
    unittest.main()
