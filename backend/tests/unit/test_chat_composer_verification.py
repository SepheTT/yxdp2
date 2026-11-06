"""Exercise the actual acceptance caller while leaving the Source QA contract strict."""
from contextlib import ExitStack
import asyncio
import json
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from app.api.v1 import chat
from app.schemas.auth import CurrentUser
from app.schemas.chat import SendMessageRequest
from backend.tests.unit import test_chat_reference_retrieval as ingress_fixture


class ComposerVerificationTests(unittest.TestCase):
    def accept(self, *, task=None, mode='source_qa', prepare=True, record=None, record_access_error=None, version_encounter='encounter'):
        session = dict(session_id='s1', runtime_kind='pi_v1', runtime_lifecycle_state='open',
                       session_type='chat', message_count=0,
                       source_qa_preferences={'default': 'source-qa/v2'})
        if task == 'default':
            session['default_skill_id'] = 'default-skill'
        fixture = ingress_fixture.TestPiAndSpecializedIngress()
        patchers, mocks = fixture._patch_common(session)
        self.addCleanup(fixture._stop, patchers)
        mocks['fetch_all'].return_value = []
        mocks['settings'].return_value.source_qa_enabled = True
        mocks['settings'].return_value.source_qa_allowed_user_ids = ('u1',)
        request_fields = {}
        if prepare:
            request_fields['composer_skill_mode'] = 'prepare'
        if task == 'material':
            request_fields['composer_intent'] = 'material_task'
        if record is not None:
            request_fields['composer_record'] = record
        if task == 'upload':
            request_fields['file_ids'] = ['upload-id']
        if task == 'retry':
            request_fields['retry_source_message_id'] = 'old-user-message'
        if task == 'selection':
            request_fields.update(selection_source_turn_id='selection-turn', capability_selection_decision='native')
        inherited = (['inherited-upload'], []) if task == 'inherited_upload' else ([], [])
        with ExitStack() as stack:
            def mock(name, **kwargs):
                return stack.enter_context(patch(name, **kwargs))
            mock('app.services.agent_runtime_chat_adapter.require_default_agent_runtime_ready')
            mock('app.services.agent_runtime_chat_adapter.ensure_runtime_session_binding', return_value={'session_id': 'runtime'})
            mock('app.services.agent_runtime_chat_adapter.replay_accepted_turn', return_value=None)
            mock('app.services.agent_runtime_node_client.AgentRuntimeNodeClient')
            mock('app.services.agent_controlled_excerpt_contract_service.load_controlled_publication_contract', return_value=None)
            mock('app.services.chat_content_work_context_service.build_content_work_context', return_value={})
            mock('app.api.v1.chat._recent_session_runtime_file_ids', return_value=inherited)
            mock('app.api.v1.chat._soft_validate_inherited_runtime_file_ids', return_value=inherited)
            mock('app.services.patient_record_access.encounter', side_effect=record_access_error, return_value={'encounter_id': 'encounter'})
            mock('app.services.patient_record_access.version', return_value={'encounter_id': version_encounter})
            mock('app.services.patient_record_versions.resolve', side_effect=lambda conn, eid: 'encounter' if eid == 'merged-member' else eid)
            qa = mock('app.services.source_qa_service.accept_context', return_value={'frozen': True})
            accepted = mock('app.services.agent_runtime_chat_adapter.accept_turn', return_value={'turn_id': 'new'})
            execute = mock('app.api.v1.chat.execute')
            req = SendMessageRequest(content='请处理材料', client_message_id='client-1', source_qa_mode=mode, **request_fields)
            response = asyncio.run(chat.api_send_message('s1', req, ingress_fixture._dummy_request(),
                                                         CurrentUser('u1', 'member', 'User', 'test')))
            self.assertEqual(response.status_code, 200)
            context = accepted.call_args.kwargs['dispatch_context']
            self.assertEqual(context['answer_mode'], 'enhanced' if task else mode)
            self.assertEqual(qa.call_count, int(not task and mode == 'source_qa'))
            preference_writes = [call for call in execute.call_args_list if 'SET source_qa_preferences=' in str(call)]
            self.assertEqual(len(preference_writes), int(not task and mode is not None))
            self.assertEqual(session['source_qa_preferences'], {'default': 'source-qa/v2'})
            if task == 'inherited_upload':
                self.assertEqual(context['runtime_file_ids'], ['inherited-upload'])
            self.assertEqual(context['composer_skill_mode'], 'prepare' if prepare else None)
            return accepted.call_args.kwargs

    def test_record_recommendation_persists_minimal_identity_in_message_meta_and_replay_identity(self):
        record = dict(encounter_id='encounter', version_id='fixed-version', label='合成病历')
        accepted = self.accept(task='material', record=record)
        self.assertEqual(json.loads(accepted['message_meta']['tool_args_json']), {'composer_record': record})
        self.assertEqual(accepted['request_identity']['composer_record'], record)
        self.assertNotIn('composer_record', accepted['dispatch_context'])

    def test_record_identity_rejects_denied_access_and_mismatched_version(self):
        record = dict(encounter_id='encounter', version_id='fixed-version', label='合成病历')
        with self.assertRaises(HTTPException) as denied:
            self.accept(task='material', record=record, record_access_error=HTTPException(404, 'PATIENT_RECORD_ENCOUNTER_NOT_FOUND'))
        self.assertEqual(denied.exception.status_code, 404)
        with self.assertRaises(HTTPException) as mismatch:
            self.accept(task='material', record=record, version_encounter='different')
        self.assertEqual(mismatch.exception.detail, 'composer_record_version_mismatch')

    def test_record_identity_accepts_an_existing_merged_encounter_member(self):
        self.accept(task='material', record=dict(encounter_id='encounter', version_id='fixed-version', label='合成病历'), version_encounter='merged-member')

    def test_record_metadata_cannot_be_sent_outside_material_preparation(self):
        with self.assertRaises(HTTPException) as caught:
            self.accept(record=dict(encounter_id='encounter', version_id='fixed-version', label='合成病历'))
        self.assertEqual(caught.exception.detail, 'composer_record_requires_material_preparation')

    def test_material_recommendation_ignores_both_modes_and_omission_without_preference_write(self):
        for mode in ('source_qa', 'enhanced', None):
            with self.subTest(mode=mode):
                accepted = self.accept(task='material', mode=mode)
                self.assertEqual(accepted['dispatch_context']['composer_intent'], 'material_task')

    def test_uploaded_files_do_not_conflict_with_source_qa(self):
        self.accept(task='upload')

    def test_inherited_upload_followup_does_not_conflict_with_source_qa(self):
        self.accept(task='inherited_upload')

    def test_default_material_preparation_ignores_source_qa(self):
        self.accept(task='default')

    def test_accepted_message_retry_ignores_source_qa(self):
        self.accept(task='retry')

    def test_existing_selection_confirmation_ignores_source_qa(self):
        self.accept(task='selection')

    def test_prepare_alone_preserves_both_factual_question_modes(self):
        for mode in ('source_qa', 'enhanced'):
            with self.subTest(mode=mode):
                self.accept(mode=mode)

    def test_non_composer_task_keeps_existing_strict_contract(self):
        with self.assertRaises(HTTPException) as caught:
            self.accept(task='material', prepare=False)
        self.assertEqual(caught.exception.status_code, 422)
        self.assertEqual(caught.exception.detail, 'source_qa_requires_text_only_request')
