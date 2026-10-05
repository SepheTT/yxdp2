"""Offline actual ingress/Host/Find/reader paths; storage and measurement boundaries are substitutes."""
import copy
import json
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import patch, MagicMock

from app.services import agent_controlled_excerpt_tool_service as tool
from app.services import agent_runtime_chat_adapter as adapter
from app.services import agent_runtime_phase6_host_service as host
from app.services import document_source_reading_service as reading
from app.services import chat_source_continuation_policy as policy
from app.services.agent_runtime_contracts import canonical_sha256
from backend.tests.unit.test_composable_delivery_boundary import DeliveryStateTransitions


def accept(enabled):
    saved = {}
    def fetch(conn, sql, params):
        if "SELECT frozen_target_json FROM agent_host_runs" in sql: return None
        if 'INSERT INTO chat_agent_turns' in sql:
            saved.update(json.loads(params[4]))
            return {'turn_id':params[0], 'dispatch_context_json':copy.deepcopy(saved)}
        return {'runtime_kind':'pi_v1','runtime_lifecycle_state':'open'}
    with patch.object(adapter,'fetch_one',side_effect=fetch), \
         patch.object(adapter,'execute'), \
         patch.object(adapter,'replay_accepted_turn',return_value=None), \
         patch.object(adapter,'_insert_message',return_value={'seq':1,'created_at':datetime.now(timezone.utc)}), \
         patch('app.core.config.get_settings',return_value=SimpleNamespace(chat_source_continuation_enabled=enabled)):
        adapter.accept_turn(object(),chat_session_id='chat-1',runtime_session_id='rt',client_message_id='batch-1',
            content='请说明两个步骤。',dispatch_context={policy.KEY:policy.freeze(not enabled)})
    return saved


def host_freeze(dispatch, contract):
    row={'run_id':'r','attempt_id':'a','chat_session_id':'chat-1','subject_user_id':'user-1',
         'department_id':'d','dispatch_context_json':dispatch,'current_user_message':'请说明两个步骤。'}
    binding={'state':'active','session_state':'active','runtime_profile':'default_agent_v1',
             'resource_kind':'chat_session','attempt_id':'a','session_id':'rt'}
    def fetch(conn, sql, params):
        if "SELECT frozen_target_json FROM agent_host_runs" in sql: return None
        if 'dispatch_context_json' in sql:return row
        if 'INSERT INTO agent_host_runs' in sql:
            return {'frozen_target_json':json.loads(params[10]),'frozen_target_hash':params[11]}
        return binding
    with patch.object(host,'fetch_one',side_effect=fetch), \
         patch('app.services.agent_controlled_excerpt_contract_service.load_controlled_publication_contract',return_value=None), \
         patch('app.services.agent_controlled_excerpt_contract_service.composable_qfo_runtime_available',return_value=True), \
         patch('app.services.document_composable_chat_service.validate_dispatch_binding',return_value=None), \
         patch('app.services.agent_controlled_excerpt_contract_service.build_composable_qfo_contract',return_value=contract):
        return host.create_default_host_run_from_binding(object(),runtime_run_id='r',attempt_id='a',allow_default_agent=True)

class ContinuationFreezeTests(unittest.TestCase):
    def test_server_accept_host_hash_and_tool_consume(self):
        for active in (False, True):
            f=DeliveryStateTransitions().fixture()
            frozen=host_freeze(accept(active),f.contract)
            self.assertEqual(canonical_sha256(frozen['frozen_target_json']),frozen['frozen_target_hash'])
            f.invocation['frozen_target_json'].update(frozen['frozen_target_json'])
            context=tool._contract(f.invocation)[1]
            self.assertEqual(active, 'source_continuation_policy' in context)
            self.assertEqual(active, frozen['frozen_target_json'][policy.KEY]['enabled'])

    def test_old_replay_does_not_read_settings(self):
        old={'dispatch_context_json':{}}
        with patch.object(adapter,'fetch_one',return_value={'runtime_kind':'pi_v1','runtime_lifecycle_state':'open'}), patch.object(adapter,'replay_accepted_turn',return_value=old), patch('app.core.config.get_settings',side_effect=AssertionError('config reread')):
            self.assertIs(old,adapter.accept_turn(object(),chat_session_id='chat-1',runtime_session_id='rt',client_message_id='batch-1',content='q',dispatch_context={}))
        f=DeliveryStateTransitions().fixture()
        self.assertNotIn('source_continuation_policy',tool._contract(f.invocation)[1])

    def test_unknown_selection_rejected(self):
        for value in ({'schema_version':'future','enabled':True}, {'schema_version':policy.VERSION,'enabled':1},None):
            with self.assertRaises(ValueError):host_freeze({policy.KEY:value},DeliveryStateTransitions().fixture().contract)

    def test_full_vs_partial_actual_delivery_completion(self):
        from backend.tests.unit.test_document_source_continuations import ContinuationReaderTests
        from app.services.document_source_continuation_service import VERSION
        t=ContinuationReaderTests();t.setUp()
        try:
            units=t.query()['citeable_units']
            for i,u in enumerate(units):u['candidate_id']=f'unit-{i}'
            f=DeliveryStateTransitions().fixture()
            f.invocation['frozen_target_json']['execution_request']='第1页至第2页连续原文'
            from backend.tests.unit.test_document_source_reading_service import _medical_context
            context={**f.contract['document_context'], **t.context, **_medical_context(),'source_continuation_policy':VERSION}
            for delivered,expected in ((units,True),(units[1:],False),([],False)):
                state=copy.deepcopy(f.prior[-1]['_host_state']);state.update(read_units=delivered,read_window_pages=[])
                result=tool._budgeted_result(object(),invocation=f.invocation,context=context,prior=f.prior,budget=reading.ReadingBudget(),policy=f.policy,phase='query',status='ok',allowed_actions=[],host_state=state)
                self.assertEqual(expected,result['requested_page_reading']['continuous_window_read'])
                self.assertNotIn('publication_result',result)
        finally:t.doCleanups()


def load_tests(loader, tests, pattern):
    return loader.loadTestsFromTestCase(ContinuationFreezeTests)
