"""Message acceptance owns its connection and transaction off the event loop."""
import asyncio
from contextlib import contextmanager
import threading
import unittest
from unittest.mock import MagicMock, patch

from fastapi import HTTPException
from app.api.v1 import chat
from app.schemas.auth import CurrentUser
from app.schemas.chat import SendMessageRequest
from app.services.agent_runtime_chat_adapter import AgentChatAdapterError
from backend.tests.unit import test_chat_reference_retrieval as ingress_fixture


class ChatAcceptThreadpoolTests(unittest.TestCase):
    def run_accept(self, mode, *, error=None, replay=False):
        fixture = ingress_fixture.TestPiAndSpecializedIngress()
        patchers, mocks = fixture._patch_common({'session_id': 's1', 'runtime_kind': 'pi_v1',
            'runtime_lifecycle_state': 'open', 'session_type': 'chat', 'message_count': 0})
        self.addCleanup(fixture._stop, patchers)
        mocks['fetch_all'].return_value = []
        mocks['settings'].return_value.source_qa_enabled = not replay
        mocks['settings'].return_value.source_qa_allowed_user_ids = () if replay else ('*',)
        events = []
        connections = []
        loop_thread = threading.get_ident()
        entered = threading.Event()
        release = threading.Event()

        @contextmanager
        def connection():
            conn = MagicMock()
            owner = threading.get_ident()
            connections.append(conn)
            conn.commit.side_effect = lambda: self.assertEqual(owner, threading.get_ident())
            def execute(*_args):
                self.assertEqual(owner, threading.get_ident())
                return MagicMock()
            conn.execute.side_effect = execute
            try:
                yield conn
            except Exception as exc:
                events.append(('rollback', owner, type(exc)))
                raise
            finally:
                self.assertEqual(owner, threading.get_ident())
                events.append(('release', owner, conn))

        mocks['get_conn'].side_effect = connection
        def check(conn, stage):
            self.assertNotEqual(loop_thread, threading.get_ident())
            self.assertIs(connections[-1], conn)
            events.append((stage, threading.get_ident(), conn))

        def lookup(conn, **kw):
            if kw.get('lock_session'):
                check(conn, 'lock')
                if replay:
                    return {'turn_id': 'existing', 'deduplicated': True}
            return None

        def freeze(conn, **_kw):
            check(conn, 'freeze')
            entered.set()
            if not release.wait(2):
                raise AssertionError('event loop could not respond during acceptance')
            if error:
                raise error
            return {'frozen': True}

        def accept(conn, **kw):
            check(conn, 'accept')
            if mode == 'enhanced':
                # Both modes enter the same synchronous transaction worker.
                freeze(conn)
            else:
                self.assertEqual({'frozen': True}, kw['dispatch_context']['source_qa'])
            return {'turn_id': 'new'}

        async def heartbeat():
            while not entered.is_set():
                await asyncio.sleep(0.001)
            release.set()

        async def run():
            heartbeat_task = asyncio.create_task(heartbeat()) if not replay else None
            try:
                return await chat.api_send_message('s1', SendMessageRequest(
                    content='比较资料', client_message_id='client-1', source_qa_mode=mode),
                    ingress_fixture._dummy_request(), CurrentUser('u1', 'member', 'User', 'test'))
            finally:
                if heartbeat_task:
                    heartbeat_task.cancel()
                    await asyncio.gather(heartbeat_task, return_exceptions=True)
                release.set()

        with patch('app.services.agent_runtime_chat_adapter.require_default_agent_runtime_ready'), \
                patch('app.services.agent_runtime_chat_adapter.ensure_runtime_session_binding', return_value={'session_id': 'runtime'}), \
                patch('app.services.agent_runtime_chat_adapter.replay_accepted_turn', side_effect=lookup), \
                patch('app.services.agent_runtime_node_client.AgentRuntimeNodeClient'), \
                patch('app.services.agent_controlled_excerpt_contract_service.load_controlled_publication_contract', return_value=None), \
                patch('app.services.chat_content_work_context_service.build_content_work_context', return_value={}), \
                patch('app.services.source_qa_service.accept_context', side_effect=freeze) as qa, \
                patch('app.services.agent_runtime_chat_adapter.accept_turn', side_effect=accept) as accept_mock:
            if error:
                with self.assertRaises(HTTPException) as caught:
                    asyncio.run(run())
                self.assertEqual(error.status_code if isinstance(error, AgentChatAdapterError) else 422,
                                 caught.exception.status_code)
                self.assertEqual(error.code if isinstance(error, AgentChatAdapterError) else str(error),
                                 caught.exception.detail)
            else:
                self.assertEqual(200, asyncio.run(run()).status_code)
            if replay:
                qa.assert_not_called()
                accept_mock.assert_not_called()
            elif mode == 'source_qa':
                qa.assert_called_once()
            else:
                qa.assert_not_called()
        acceptance = next(event[2] for event in events if event[0] == 'lock')
        if error:
            acceptance.commit.assert_not_called()
            self.assertTrue(any(event[0] == 'rollback' for event in events))
        else:
            acceptance.commit.assert_called_once()
        self.assertTrue(any(event[0] == 'release' and event[2] is acceptance for event in events))
        self.assertEqual(1, len({event[1] for event in events if event[0] in ('lock', 'freeze', 'accept')}))

    def test_both_modes_accept_in_worker_while_event_loop_remains_responsive(self):
        for mode in ('source_qa', 'enhanced'):
            with self.subTest(mode=mode):
                self.run_accept(mode)

    def test_acceptance_errors_preserve_http_mapping_and_rollback(self):
        for error in (ValueError('not_ready'), AgentChatAdapterError('conflict', status_code=409)):
            with self.subTest(error=str(error)):
                self.run_accept('source_qa', error=error)

    def test_locked_replay_skips_freezing_and_acceptance_even_when_access_is_now_closed(self):
        self.run_accept('source_qa', replay=True)
