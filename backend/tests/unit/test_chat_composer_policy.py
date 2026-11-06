"""Offline policy/ingress tests. No env files, DB, service or model calls."""
import asyncio
import copy
import json
from contextlib import ExitStack
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

# Imports of older owners can resolve settings. Explicitly bypass file loading
# throughout this module: these tests use only constructed objects and mocks.
_env_guard = patch('app.core.config._load_env_file', lambda _path: None)
_env_guard.start()
unittest.addModuleCleanup(_env_guard.stop)
from app.services import chat_composer_policy_service as service


class ComposerPolicyTests(unittest.TestCase):
    def setUp(self):
        self.conn = MagicMock()
        self.admin = SimpleNamespace(user_id='u1', role='admin')
        self.member = SimpleNamespace(user_id='u1', role='member')
        self.context = {'context_type': 'distilled_document_validation', 'document_id': 'doc1',
                        'version_id': 'v1', 'kb_doc_id': 'kb1'}
        self.session = {'session_id': 's1', 'session_type': 'chat', 'runtime_kind': 'legacy',
                        'document_context_json': json.dumps(self.context)}
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.upgrade = self.stack.enter_context(patch.object(service.lifecycle, 'upgrade_legacy_pinned_context', side_effect=lambda c, ctx: copy.deepcopy(ctx)))
        self.upgrade_set = self.stack.enter_context(patch.object(service.lifecycle, 'upgrade_legacy_document_set_context', side_effect=lambda c, ctx: copy.deepcopy(ctx)))
        self.validate = self.stack.enter_context(patch.object(service.lifecycle, 'validate_pinned_context', return_value={}))
        self.validate_set = self.stack.enter_context(patch.object(service.lifecycle, 'validate_document_set_context', return_value=[]))
        self.validate_source = self.stack.enter_context(patch.object(service.lifecycle, 'validate_pinned_source_context', return_value={}))
        self.latest = self.stack.enter_context(patch.object(service.lifecycle, 'resolve_document_set_chat_context', return_value={}))
        self.access = self.stack.enter_context(patch.object(service, 'resolve_readable_doc_ids', return_value=['kb1']))

    def policy(self, user=None):
        return service.get_composer_policy(self.conn, self.session, current_user=user or self.admin)

    def test_current_version_is_sendable_and_projection_does_not_write(self):
        original = copy.deepcopy(self.session)
        self.assertEqual({'can_send': True}, self.policy(self.member))
        self.validate.assert_called_once()
        self.latest.assert_not_called()
        self.assertEqual(self.session, original)
        self.conn.execute.assert_not_called()
        self.conn.commit.assert_not_called()

    def test_superseded_single_has_verified_current_target(self):
        self.validate.side_effect = ValueError('document_version_superseded')
        result = self.policy()
        self.assertFalse(result['can_send'])
        self.assertEqual('document_version_superseded', result['reason_code'])
        self.assertEqual({'kind': 'distilled_document', 'document_id': 'doc1'}, result['latest_target'])
        self.latest.assert_called_once_with(self.conn, ['doc1'], user_id='u1', is_admin=True)

    def test_inaccessible_current_version_is_distinct_and_has_no_latest_button(self):
        self.access.return_value = []
        result = self.policy(self.member)
        self.assertEqual('document_not_accessible', result['reason_code'])
        self.assertNotIn('latest_target', result)
        self.latest.assert_not_called()

    def test_failed_status_read_is_not_presented_as_a_new_version(self):
        self.validate.side_effect = RuntimeError('constructed DB unavailable')
        result = self.policy()
        self.assertEqual('composer_policy_read_failed', result['reason_code'])
        self.assertNotIn('latest_target', result)
        self.assertNotIn('constructed', result['reason'])
        self.latest.assert_not_called()
        self.assertIs(self.conn.transaction.return_value.__exit__.call_args.args[0], RuntimeError)

    def test_no_usable_latest_version_means_no_target(self):
        self.validate.side_effect = ValueError('document_version_superseded')
        self.latest.side_effect = ValueError('document_source_index_unavailable')
        self.assertNotIn('latest_target', self.policy())

    def test_superseded_set_reopens_all_current_documents_and_preserves_pins(self):
        self.session['document_context_json'] = {'context_type': 'distilled_document_set_qa',
                                                 'documents': [self.context, {**self.context, 'document_id': 'doc2'}]}
        original = copy.deepcopy(self.session)
        self.validate_set.side_effect = ValueError('document_version_superseded')
        result = self.policy(self.member)
        self.assertEqual({'kind': 'document_set', 'document_ids': ['doc1', 'doc2']}, result['latest_target'])
        self.assertEqual(self.session, original)
        self.latest.assert_called_once_with(self.conn, ['doc1', 'doc2'], user_id='u1', is_admin=False)

    def test_revoked_latest_access_does_not_leak_a_target(self):
        self.validate.side_effect = ValueError('document_version_superseded')
        self.latest.side_effect = ValueError('document_set_not_readable')
        self.assertEqual('document_not_accessible', self.policy(self.member)['reason_code'])

    def test_bad_context_fails_closed_without_claiming_a_new_version(self):
        for raw in ['{', '[]', {'context_type': 'unknown'}]:
            with self.subTest(raw=raw):
                self.session['document_context_json'] = raw
                result = self.policy()
                self.assertFalse(result['can_send'])
                self.assertNotIn('latest_target', result)

    def test_patient_fixed_history_and_ordinary_chat_are_unchanged(self):
        self.validate.side_effect = AssertionError('must not validate patient records')
        self.session['session_type'] = 'patient_record'
        self.assertTrue(self.policy()['can_send'])
        self.session = {'session_type': 'chat', 'runtime_kind': 'pi_v1'}
        self.assertTrue(self.policy()['can_send'])
        self.validate.assert_not_called()

    def test_lifecycle_takes_priority(self):
        self.session['runtime_lifecycle_state'] = 'resetting'
        self.assertEqual('session_lifecycle_unavailable', self.policy()['reason_code'])
        self.validate.assert_not_called()

    def test_source_only_validation_uses_its_own_validator(self):
        self.session['document_context_json'] = {**self.context, 'context_type': 'document_source_qa'}
        self.assertTrue(self.policy()['can_send'])
        self.validate_source.assert_called_once()
        self.validate.assert_not_called()

    def test_controlled_set_reads_frozen_contract_without_writes(self):
        self.session.pop('document_context_json')
        self.session['controlled_publication_contract_json'] = {'document_context': {
            'context_type': 'controlled_document_scope_qa', 'documents': [self.context]}}
        self.assertTrue(self.policy()['can_send'])
        self.validate_set.assert_called_once()
        self.conn.commit.assert_not_called()

    def test_message_ingress_rechecks_after_page_open_before_acceptance(self):
        # A successful page projection is not an authorization lease.
        self.assertTrue(self.policy()['can_send'])
        self.validate.side_effect = ValueError('document_version_superseded')
        from app.api.v1 import chat
        from app.schemas.chat import SendMessageRequest
        from fastapi import HTTPException
        with patch.object(chat, 'get_conn') as get_conn, \
             patch.object(chat, '_require_session_owner', return_value=self.session), \
             patch.object(chat, 'append_message') as append, \
             patch('app.services.auth_service.get_user_by_id', return_value={'role': 'admin'}):
            get_conn.return_value.__enter__.return_value = self.conn
            with self.assertRaises(HTTPException) as caught:
                asyncio.run(chat.api_send_message('s1', SendMessageRequest(content='constructed question', client_message_id='m1'), None, self.admin))
            self.assertEqual(409, caught.exception.status_code)
            self.assertFalse(caught.exception.detail['composer_policy']['can_send'])
            append.assert_not_called()

    def test_session_get_returns_policy_with_readable_history(self):
        from app.api.v1 import chat
        self.validate.side_effect = ValueError('document_version_superseded')
        settings = SimpleNamespace(feature_chat_artifacts=False, chat_orchestration_v2=False)
        with patch.object(chat, 'get_conn') as get_conn, \
             patch.object(chat, 'get_settings', return_value=settings), \
             patch.object(chat, '_require_session_access', return_value=self.session), \
             patch.object(chat, '_recover_pinned_skill_pending_tool_results'), \
             patch.object(chat, 'build_session_ui_messages', return_value=[{'id': 'old', 'content': 'constructed history'}]), \
             patch.object(chat, '_build_session_run_progress_by_tool_call', return_value={}), \
             patch.object(chat, 'source_qa_enabled_for_user', return_value=False), \
             patch('app.services.label_qa_source_service.availability', return_value={'available': False}):
            get_conn.return_value.__enter__.return_value = self.conn
            result = chat.api_get_session('s1', self.admin)
            self.assertFalse(result['composer_policy']['can_send'])
            self.assertEqual('constructed history', result['messages'][0]['content'])
