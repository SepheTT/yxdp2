"""Real PostgreSQL regressions for Chat projection recovery ownership.

Selection, dispatch state writes, projection and identity constraints use the
isolated TEST_PG_DSN database. Node/provider calls are stubbed; separate cases
simulate a post-writeback failure and check Source QA dispatch ownership.
"""
from tests.support import test_env  # noqa: F401 -- isolation before app imports

from datetime import datetime, timezone
import json
import unittest
from unittest.mock import Mock, patch
import uuid

import psycopg

from app.core.database import get_conn
from app.services import agent_runtime_chat_adapter as adapter
from app.services.agent_runtime_reconciler import _reconcile_projection_failed_chat_turns
from app.services.source_qa_contract import freeze


class RuntimeReconcilerIdentityPGTests(unittest.TestCase):
    def setUp(self):
        self.session_id = "identity-chat-" + uuid.uuid4().hex
        self.runtime_session_id = "runtime-" + self.session_id
        self.run_id = "run-" + self.session_id
        self.grant_id = "grant-" + self.session_id
        self.created = datetime(2026, 9, 16, tzinfo=timezone.utc)
        self.addCleanup(self._cleanup)
        with get_conn() as conn:
            conn.execute("""INSERT INTO chat_sessions
                (session_id,user_id,runtime_kind,created_at,updated_at)
                VALUES (%s,'identity-user','pi_v1',%s,%s)""",
                (self.session_id, self.created.isoformat(), self.created.isoformat()))
            conn.execute("""INSERT INTO agent_session_bindings
                (session_id,request_id,subject_user_id,department_id,resource_kind,
                 resource_id,runtime_profile,state)
                VALUES (%s,%s,'identity-user','identity-dept','chat_session',%s,'default_agent_v1','active')""",
                (self.runtime_session_id, self.runtime_session_id, self.session_id))
            conn.execute("""INSERT INTO capability_grants
                (grant_id,token_nonce,scope_hash,grant_token_hash,derivation_key_fingerprint,
                 subject_user_id,department_id,allowed_tools,resource_scope,max_effect,issued_at,expires_at)
                VALUES (%s,%s,%s,%s,'offline','identity-user','identity-dept','[]','{}','read',now(),now())""",
                (self.grant_id, self.grant_id, 'a' * 64, self.grant_id))
            conn.execute("""INSERT INTO agent_run_bindings
                (run_id,session_id,request_id,prepare_request_hash,initial_grant_id,state)
                VALUES (%s,%s,%s,%s,%s,'active')""",
                (self.run_id, self.runtime_session_id, self.run_id, 'a' * 64, self.grant_id))
            conn.commit()

    def _cleanup(self):
        with get_conn() as conn:
            conn.execute('DELETE FROM chat_sessions WHERE session_id=%s', (self.session_id,))
            conn.execute('DELETE FROM agent_run_bindings WHERE run_id=%s', (self.run_id,))
            conn.execute('DELETE FROM capability_grants WHERE grant_id=%s', (self.grant_id,))
            conn.execute('DELETE FROM agent_session_bindings WHERE session_id=%s', (self.runtime_session_id,))
            conn.commit()

    def _turn(self, name, *, bound=False, context=None, state=None, version=0):
        turn_id = name + '-' + self.session_id
        with get_conn() as conn:
            seq = conn.execute('SELECT count(*) AS n FROM chat_messages WHERE session_id=%s',
                (self.session_id,)).fetchone()['n'] + 1
            conn.execute("""INSERT INTO chat_messages(message_id,session_id,seq,role,content,created_at)
                VALUES (%s,%s,%s,'user','offline recovery',%s)""",
                (turn_id, self.session_id, seq, self.created.isoformat()))
            conn.execute("""INSERT INTO chat_agent_turns
                (turn_id,chat_session_id,client_message_id,message_hash,dispatch_context_json,
                 runtime_session_id,runtime_run_id,user_message_id,state,state_version,error_code,created_at,updated_at)
                VALUES (%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (turn_id, self.session_id, name, 'a' * 64,
                 json.dumps(context if context is not None else {'runtime_run_id': self.run_id}),
                 self.runtime_session_id, self.run_id if bound else None, turn_id,
                 state or ('projection_failed' if bound else 'provisioning'), version,
                 'agent_chat_reconcile_failed' if bound else None, self.created, self.created))
            conn.commit()
        return turn_id

    def _snapshot(self, turn_id):
        with get_conn() as conn:
            return dict(conn.execute('SELECT * FROM chat_agent_turns WHERE turn_id=%s', (turn_id,)).fetchone())

    def test_background_retry_never_dispatches_or_changes_unbound_siblings(self):
        bound = self._turn('bound', bound=True)
        orphan = self._turn('orphan', version=150696)
        source = self._turn('source', state='accepted', context={'source_qa': freeze(
            question='offline', actor='identity-user', session_id=self.session_id,
            context={}, history=[], scope={})})
        before = {turn: self._snapshot(turn) for turn in (orphan, source)}
        node = Mock()
        node.lookup_run.side_effect = RuntimeError('offline Node unavailable')
        # The old implementation really committed provisioning, then violated
        # the PG check after this provision failure. No model route is called.
        with patch.object(adapter, 'dispatch_turn', wraps=adapter.dispatch_turn) as dispatch, \
             patch.object(adapter, 'ensure_route_binding', return_value=({'id': 'offline'}, object())), \
             patch.object(adapter, 'get_default_agent_tool_specs', return_value=[{'name': 'read', 'max_effect': 'read'}]), \
             patch.object(adapter, 'provision_run', side_effect=RuntimeError('offline prepare failure')), \
             patch('app.services.source_qa_service.dispatch') as source_dispatch, \
             self.assertLogs(adapter.logger, level='ERROR'):
            for _ in range(3):
                result = _reconcile_projection_failed_chat_turns(node)
                self.assertEqual(result, {'sessions': 1, 'projected': 0, 'running': 0, 'failed': 1})
            dispatch.assert_not_called()
            source_dispatch.assert_not_called()
        self.assertEqual(node.lookup_run.call_args_list, [unittest.mock.call(self.run_id)] * 3)
        self.assertEqual(self._snapshot(bound)['state'], 'projection_failed')
        for turn, snapshot in before.items():
            self.assertEqual(self._snapshot(turn), snapshot)

    def test_background_bound_terminal_projection_converges_and_stops(self):
        bound = self._turn('bound', bound=True, version=3)
        orphan = self._turn('orphan', version=150696)
        before = self._snapshot(orphan)
        node = Mock()
        node.lookup_run.return_value = {'engine_state': 'terminal', 'terminal_outcome': 'cancelled'}
        node.committed_messages.return_value = {'cursor_epoch': 1, 'items': [], 'has_more': False}
        with patch.object(adapter, 'dispatch_turn') as dispatch:
            result = _reconcile_projection_failed_chat_turns(node)
            self.assertEqual(result, {'sessions': 1, 'projected': 1, 'running': 0, 'failed': 0})
            after = self._snapshot(bound)
            self.assertEqual(after['state'], 'terminal')
            self.assertEqual(after['state_version'], 4)
            self.assertIsNotNone(after['terminal_at'])
            self.assertEqual(after['error_code'], 'agent_run_cancelled')
            self.assertEqual(_reconcile_projection_failed_chat_turns(node)['sessions'], 0)
            self.assertEqual(self._snapshot(bound), after)
            dispatch.assert_not_called()
        self.assertEqual(self._snapshot(orphan), before)
        with get_conn() as conn:
            messages = conn.execute("""SELECT content,tool_result_json FROM chat_messages
                WHERE session_id=%s AND role='assistant'""", (self.session_id,)).fetchall()
        self.assertEqual(len(messages), 1)
        self.assertEqual(json.loads(messages[0]['tool_result_json'])['status'], 'cancelled')

    def test_background_bound_waiting_recovery_is_preserved(self):
        bound = self._turn('bound', bound=True)
        orphan = self._turn('orphan', context={})
        before = self._snapshot(orphan)
        node = Mock()
        node.lookup_run.return_value = {'engine_state': 'waiting_authorization'}
        with patch.object(adapter, 'dispatch_turn') as dispatch:
            self.assertEqual(_reconcile_projection_failed_chat_turns(node)['running'], 1)
            dispatch.assert_not_called()
        self.assertEqual(self._snapshot(bound)['state'], 'waiting')
        self.assertEqual(self._snapshot(orphan), before)

    def test_unbound_dispatch_failure_does_not_write_illegal_projection_state(self):
        orphan = self._turn('orphan', context={})
        before = self._snapshot(orphan)
        with self.assertLogs(adapter.logger, level='ERROR'):
            result = adapter.reconcile_session(chat_session_id=self.session_id, node=Mock())
        self.assertEqual(result['failed'], 1)
        self.assertEqual(self._snapshot(orphan), before)

    def test_failure_after_identity_writeback_uses_current_persisted_identity(self):
        turn = self._turn('pending')
        def dispatch_then_fail(**kwargs):
            with get_conn() as conn:
                conn.execute("UPDATE chat_agent_turns SET runtime_run_id=%s,state='running' WHERE turn_id=%s",
                    (self.run_id, kwargs['turn_id']))
                conn.commit()
            raise RuntimeError('offline failure after writeback')
        with patch.object(adapter, 'dispatch_turn', side_effect=dispatch_then_fail), \
             self.assertLogs(adapter.logger, level='ERROR'):
            result = adapter.reconcile_session(chat_session_id=self.session_id, node=Mock())
        self.assertEqual(result['failed'], 1)
        after = self._snapshot(turn)
        self.assertEqual(after['runtime_run_id'], self.run_id)
        self.assertEqual(after['state'], 'projection_failed')
        self.assertEqual(after['error_code'], 'agent_chat_reconcile_failed')

    def test_source_qa_dispatch_remains_owned_by_ordinary_session_recovery(self):
        source = self._turn('source', state='accepted', context={'source_qa': freeze(
            question='offline', actor='identity-user', session_id=self.session_id,
            context={}, history=[], scope={})})
        with patch('app.services.source_qa_service.dispatch') as dispatch:
            adapter.reconcile_session(chat_session_id=self.session_id, node=Mock())
        dispatch.assert_called_once_with(source)

    def test_existing_constraints_have_no_unbound_ordinary_terminal_state(self):
        orphan = self._turn('orphan', context={})
        before = self._snapshot(orphan)
        for state in ('running', 'waiting', 'terminal', 'projection_failed', 'lifecycle_blocked', 'failed', 'abandoned'):
            with self.subTest(state=state), get_conn() as conn:
                with self.assertRaises(psycopg.errors.CheckViolation):
                    with conn.transaction():
                        conn.execute('UPDATE chat_agent_turns SET state=%s,terminal_at=now() WHERE turn_id=%s',
                            (state, orphan))
        self.assertEqual(self._snapshot(orphan), before)


if __name__ == '__main__':
    unittest.main()
