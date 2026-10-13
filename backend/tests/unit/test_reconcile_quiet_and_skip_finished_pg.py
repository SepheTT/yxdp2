"""PG regressions for bounded batch diagnostics and confirmed-terminal polling."""
from tests.support import test_env  # noqa: F401 -- isolate before app imports

from datetime import timedelta
import logging
import unittest
from unittest.mock import patch

import httpx

from app.core.database import get_conn
from app.services import agent_runtime_chat_adapter as adapter
from app.services import agent_runtime_reconciler as reconciler
from app.services import agent_session_binding_service as bindings
from app.services.agent_runtime_node_client import (
    AgentRuntimeNodeError, reconcile_lookup_logging,
)
from tests.unit import test_reconcile_lost_runtime_runs_pg as fixtures
from tests.unit import test_polling_log_noise as polling


class ReconcileQuietAndSkipFinishedPGTests(unittest.TestCase):
    _cleanup = fixtures.ReconcileLostRuntimeRunsPGTests._cleanup
    _turn = fixtures.ReconcileLostRuntimeRunsPGTests._turn
    _snapshot = fixtures.ReconcileLostRuntimeRunsPGTests._snapshot
    _drop_schemas = fixtures.ReconcileLostRuntimeRunsPGTests._drop_schemas
    _drop_host = fixtures.ReconcileLostRuntimeRunsPGTests._drop_host
    _binding = fixtures.ReconcileLostRuntimeRunsPGTests._binding
    _messages = fixtures.ReconcileLostRuntimeRunsPGTests._messages

    def setUp(self):
        fixtures.ReconcileLostRuntimeRunsPGTests.setUp(self)
        bindings._summary_logs.clear()
        self.addCleanup(bindings._summary_logs.clear)
        self.extra_runs = []
        self.addCleanup(self._drop_extra_runs)

    def _drop_extra_runs(self):
        with get_conn() as conn:
            for run_id in self.extra_runs:
                conn.execute('DELETE FROM agent_run_bindings WHERE run_id=%s', (run_id,))
            conn.commit()

    def _many_bindings(self, count):
        with get_conn() as conn:
            for index in range(count - 1):
                run_id = f'{self.run_id}-batch-{index}'
                self.extra_runs.append(run_id)
                conn.execute("""INSERT INTO agent_run_bindings
                    (run_id,session_id,request_id,prepare_request_hash,initial_grant_id,
                     operation_id,attempt_id,state,created_at,activated_at,started_at)
                    SELECT %s,session_id,%s,prepare_request_hash,initial_grant_id,
                           operation_id,attempt_id,state,created_at,activated_at,started_at
                    FROM agent_run_bindings WHERE run_id=%s""", (run_id, run_id, self.run_id))
            conn.commit()

    def _without_turn(self):
        with get_conn() as conn:
            conn.execute('DELETE FROM chat_agent_turns WHERE turn_id=%s', (self.turn_id,))
            conn.commit()

    def _terminal(self, **overrides):
        self.node.lookup_run.side_effect = None
        self.node.lookup_run.return_value = dict(
            run_id=self.run_id, session_id=self.runtime_session_id, attempt_id='lost-attempt',
            engine_state='terminal', terminal_outcome='cancelled', **overrides)
        self.node.committed_messages.return_value = {'cursor_epoch': 1, 'items': [], 'has_more': False}

    def _bindings(self):
        return bindings.reconcile_once(node=self.node, now=self.now)

    def test_n_unreachable_runs_emit_one_summary_and_no_client_or_http_receipts(self):
        self._many_bindings(25)
        # Exercise actual Python client + httpx transport, without a Node server.
        def unavailable(request):
            raise httpx.ConnectError('synthetic offline transport', request=request)
        client = polling.PollingLogNoiseTests.client(self, unavailable)
        self.addCleanup(client.close)
        with self.assertLogs(level='INFO') as logs:
            counts = bindings.reconcile_once(node=client, now=self.now)
        self.assertEqual(counts['deferred'], 25)
        self.assertEqual(len(logs.records), 1)
        self.assertIn('agent_runtime_reconcile_deferred unreachable=25', logs.output[0])
        self.assertIsNone(logs.records[0].exc_info)
        self.assertNotIn(self.run_id, logs.output[0])
        self.assertEqual(self._binding()['state'], 'active')
        self.assertIsNone(self._binding()['terminal_confirmed_at'])

    def test_timeout_and_5xx_batch_failures_are_summarized(self):
        self._many_bindings(6)
        for status in (None, 500, 503):
            bindings._summary_logs.clear()
            def fail(request):
                if status is None:
                    raise httpx.ReadTimeout('synthetic timeout', request=request)
                return httpx.Response(status, json={})
            client = polling.PollingLogNoiseTests.client(self, fail)
            try:
                with self.assertLogs(level='INFO') as logs:
                    self.assertEqual(bindings.reconcile_once(node=client, now=self.now)['deferred'], 6)
                self.assertEqual(len(logs.records), 1)
                self.assertIn('unreachable=6' if status is None else 'server_error=6', logs.output[0])
                self.assertIsNone(logs.records[0].exc_info)
            finally:
                client.close()

    def test_same_signature_throttles_for_ten_minutes_changes_and_recovery_reset(self):
        self._many_bindings(3)
        self.node.lookup_run.side_effect = AgentRuntimeNodeError('agent_runtime_node_unreachable')
        with patch.object(bindings.time, 'monotonic', return_value=100):
            with self.assertLogs(bindings.logger, level='WARNING') as logs:
                self._bindings()
            self.assertEqual(len(logs.records), 1)
        for clock in (101, 699):
            with patch.object(bindings.time, 'monotonic', return_value=clock), self.assertNoLogs(bindings.logger, level='WARNING'):
                self._bindings()
        with patch.object(bindings.time, 'monotonic', return_value=700), self.assertLogs(bindings.logger, level='WARNING') as logs:
            self._bindings()
        self.assertEqual(len(logs.records), 1)
        self.node.lookup_run.side_effect = AgentRuntimeNodeError('agent_runtime_node_server_error', status_code=503, reachable=True)
        with self.assertLogs(bindings.logger, level='WARNING'):
            self._bindings()
        self.node.lookup_run.side_effect = None
        self.node.lookup_run.return_value = {'engine_state': 'running', 'controller_active': True}
        self._bindings()
        self.node.lookup_run.side_effect = AgentRuntimeNodeError('agent_runtime_node_server_error', status_code=503, reachable=True)
        with self.assertLogs(bindings.logger, level='WARNING'):
            self._bindings()

    def test_binding_and_projection_share_one_summary_and_deduplicate_run(self):
        self.node.lookup_run.side_effect = AgentRuntimeNodeError('agent_runtime_node_unreachable')
        @bindings.runtime_reconcile_log_batch(bindings.logger)
        def whole_pass():
            self._bindings()
            reconciler._reconcile_projection_failed_chat_turns(self.node)
        with self.assertLogs(level='WARNING') as logs:
            whole_pass()
        self.assertEqual(len(logs.records), 1)
        self.assertIn('unreachable=1', logs.output[0])
        self.assertEqual(self.node.lookup_run.call_count, 2)

    def test_mixed_transient_and_waiting_404_counts_without_request_warning(self):
        self._many_bindings(4)
        def mixed(request):
            return httpx.Response(404 if request.url.path.endswith(self.run_id) else 503, json={})
        client = polling.PollingLogNoiseTests.client(self, mixed)
        self.addCleanup(client.close)
        with self.assertLogs(level='INFO') as logs:
            bindings.reconcile_once(node=client, now=self.now)
        self.assertEqual(len(logs.records), 2)  # one permitted run 404 + one aggregate
        aggregate = [r for r in logs.records if 'agent_runtime_reconcile_deferred' in r.getMessage()]
        self.assertEqual(len(aggregate), 1)
        self.assertIn('server_error=3 not_found_waiting=1', aggregate[0].getMessage())
        self.assertFalse(any('agent_runtime_request_failed' in r.getMessage() or 'HTTP Request:' in r.getMessage() for r in logs.records))

    def test_message_projection_404_is_not_counted_as_a_missing_run(self):
        self._terminal()
        result = self.node.lookup_run.return_value
        self.node.lookup_run.side_effect = [AgentRuntimeNodeError('agent_runtime_node_unreachable'), result]
        self.node.committed_messages.side_effect = AgentRuntimeNodeError(
            'agent_runtime_node_not_found', status_code=404, reachable=True)
        @bindings.runtime_reconcile_log_batch(bindings.logger)
        def whole_pass():
            self._bindings()
            reconciler._reconcile_projection_failed_chat_turns(self.node)
        with self.assertLogs(level='WARNING') as logs:
            whole_pass()
        summary = [r for r in logs.records if 'agent_runtime_reconcile_deferred' in r.getMessage()]
        self.assertEqual(len(summary), 1)
        self.assertIn('unreachable=1 server_error=0 not_found_waiting=0', summary[0].getMessage())
        self.assertEqual(self._binding()['state'], 'active')
        self.assertEqual(self._snapshot(self.turn_id)['state'], 'projection_failed')

    def test_finished_binding_only_confirmed_once_then_never_looked_up(self):
        self._without_turn()
        self._terminal()
        before = self._binding()
        self._bindings()
        after = self._binding()
        self.assertEqual(after['terminal_confirmed_at'], self.now)
        self.assertEqual(after['state'], 'active')
        self.assertEqual(after['failed_at'], before['failed_at'])
        self._bindings()
        self.node.lookup_run.assert_called_once_with(self.run_id)
        self.node.start_run.assert_not_called()

    def test_confirmed_terminal_chat_turn_exits_binding_poll(self):
        self._terminal()
        with get_conn() as conn:
            conn.execute("UPDATE chat_agent_turns SET state='terminal',terminal_at=%s WHERE turn_id=%s", (self.now, self.turn_id))
            conn.commit()
        self._bindings()
        self._bindings()
        self.node.lookup_run.assert_called_once_with(self.run_id)

    def test_pending_projection_still_selected_and_retries_then_exits(self):
        self._terminal()
        self._bindings()
        self.assertEqual(self._binding()['terminal_confirmed_at'], self.now)
        # Failed projection must continue to be selected in both paths.
        self.node.committed_messages.side_effect = AgentRuntimeNodeError('agent_runtime_node_server_error', status_code=503, reachable=True)
        reconciler._reconcile_projection_failed_chat_turns(self.node)
        self._bindings()
        self.assertEqual(self.node.lookup_run.call_count, 3)
        self.assertEqual(self._snapshot(self.turn_id)['state'], 'projection_failed')
        self.node.committed_messages.side_effect = None
        self.assertEqual(reconciler._reconcile_projection_failed_chat_turns(self.node)['projected'], 1)
        self._bindings()
        self.assertEqual(self.node.lookup_run.call_count, 4)
        self.assertEqual(self._snapshot(self.turn_id)['state'], 'terminal')
        self.assertEqual(len(self._messages()), 1)

    def test_running_and_other_nonterminal_states_remain_selected_each_round(self):
        for state in ('running', 'prepared', 'waiting_tool', 'suspended_manual'):
            self.node.lookup_run.reset_mock()
            self.node.lookup_run.side_effect = None
            self.node.lookup_run.return_value = {'engine_state': state, 'controller_active': True}
            self._bindings()
            self._bindings()
            self.assertEqual(self.node.lookup_run.call_count, 2)
            self.assertIsNone(self._binding()['terminal_confirmed_at'])

    def test_terminal_identity_missing_or_mismatched_cannot_stop_polling(self):
        self._without_turn()
        for key in ('run_id', 'session_id', 'attempt_id'):
            for missing in (False, True):
                self._terminal()
                if missing:
                    self.node.lookup_run.return_value.pop(key)
                else:
                    self.node.lookup_run.return_value[key] = 'different-identity'
                self._bindings()
                self.assertIsNone(self._binding()['terminal_confirmed_at'])
        self.assertEqual(self.node.lookup_run.call_count, 6)

    def test_terminal_without_started_at_is_confirmed_and_never_started_again(self):
        self._without_turn()
        with get_conn() as conn:
            conn.execute('UPDATE agent_run_bindings SET started_at=NULL WHERE run_id=%s', (self.run_id,))
            conn.commit()
        self._terminal()
        self._bindings()
        self.assertEqual(self._binding()['started_at'], self.now)
        self._bindings()
        self.node.lookup_run.assert_called_once_with(self.run_id)
        self.node.start_run.assert_not_called()

    def test_concurrent_new_start_lease_blocks_terminal_marker_write(self):
        self._without_turn()
        self._terminal()
        result = self.node.lookup_run.return_value
        def lookup(_):
            with get_conn() as conn:
                conn.execute('UPDATE agent_run_bindings SET start_lease_expires_at=%s WHERE run_id=%s',
                             (self.now + timedelta(minutes=1), self.run_id))
                conn.commit()
            return result
        self.node.lookup_run.side_effect = lookup
        self._bindings()
        self.assertIsNone(self._binding()['terminal_confirmed_at'])

    def test_unknown_lookup_exception_propagates_and_projection_keeps_stack(self):
        self.node.lookup_run.side_effect = RuntimeError('synthetic unknown failure')
        with self.assertRaises(RuntimeError):
            self._bindings()
        with self.assertLogs(adapter.logger, level='ERROR') as logs:
            reconciler._reconcile_projection_failed_chat_turns(self.node)
        self.assertIsNotNone(logs.records[0].exc_info)

    def test_suppression_is_lookup_scoped_and_other_callers_still_log_failures(self):
        client = polling.PollingLogNoiseTests.client(self, lambda _: httpx.Response(503, json={}))
        self.addCleanup(client.close)
        with reconcile_lookup_logging(), self.assertNoLogs(level='INFO'):
            with self.assertRaises(AgentRuntimeNodeError):
                client.lookup_run(self.run_id)
        with self.assertLogs(level='INFO') as logs:
            with self.assertRaises(AgentRuntimeNodeError):
                client.lookup_run(self.run_id)
        self.assertTrue(any('agent_runtime_request_failed' in r.getMessage() for r in logs.records))
        # An events 404/5xx is not a run lookup; preserve its existing diagnostic.
        with reconcile_lookup_logging(), self.assertLogs(level='INFO') as logs:
            with self.assertRaises(AgentRuntimeNodeError):
                client.events(self.run_id)
        self.assertTrue(any('agent_runtime_request_failed' in r.getMessage() for r in logs.records))
