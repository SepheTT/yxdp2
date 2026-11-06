"""Selected capability dispatch is Host-owned; synthetic inputs, no model transport."""
from tests.support import test_env  # noqa: F401
import asyncio
import json
import unittest
from unittest.mock import patch
from app.api.v1 import chat
from app.schemas.auth import CurrentUser
from app.schemas.chat import SendMessageRequest
from app.services import agent_runtime_phase6_host_service as host
from app.services.agent_runtime_chat_adapter import _default_agent_chat_prepare_body
from app.services.agent_runtime_contracts import canonical_sha256
from tests.unit import test_chat_reference_retrieval as fixture_module


class SelectedSkillDispatchTests(unittest.TestCase):
    def host_row(self, target=None, source=None):
        frozen = {'tool_specs': [{'name': 'run_skill', 'timeout_ms': 1020000}], 'execution_request': '完整合成原文\n请摘录禁忌',
                  **({'structured_skill_target': target} if target else {}),
                  **({'selected_content_source': source} if source else {})}
        row = {'runtime_run_id': 'selected-run', 'attempt_id': 'attempt', 'state': 'active',
               'state_version': 1, 'current_round': 0, 'frozen_target_json': frozen,
               'capability_state_json': host.default_capability_state(frozen_target=frozen),
               'orchestration_state_json': host.default_orchestration_state(),
               'runtime_counters_json': host.default_runtime_counters()}
        for name in ('frozen_target', 'capability_state', 'orchestration_state', 'runtime_counters'):
            row[name + '_hash'] = canonical_sha256(row[name + '_json'])
        return row

    def target(self, source='requested'):
        return {'source': source, 'skill_id': 'ordinary', 'skill_version_id': 'published-v1'}

    def test_api_matrix_to_host_dispatch_before_model(self):
        for mode in ('source_qa', 'enhanced'):
            for count in (0, 2):
                for explicit in (True, False):
                    with self.subTest(mode=mode, messages=count, requested=explicit):
                        fixture = fixture_module.TestPiAndSpecializedIngress()
                        patchers, mocks = fixture._patch_common({'session_id': 's1', 'runtime_kind': 'pi_v1',
                            'runtime_lifecycle_state': 'open', 'session_type': 'chat', 'message_count': count,
                            **({} if explicit else {'default_skill_id': 'ordinary'})})
                        try:
                            mocks['settings'].return_value.source_qa_enabled = True
                            mocks['settings'].return_value.source_qa_allowed_user_ids = ('u1',)
                            mocks['fetch_all'].return_value = []
                            decision = {'can_run': True, 'version_id': 'published-v1', 'skill': {}, 'version': {}}
                            with patch('app.services.agent_runtime_chat_adapter.require_default_agent_runtime_ready', return_value='pi_v1'), patch('app.services.agent_runtime_chat_adapter.ensure_runtime_session_binding', return_value={'session_id': 'runtime-s1'}), patch('app.services.agent_runtime_chat_adapter.replay_accepted_turn', return_value=None), patch('app.services.agent_runtime_node_client.AgentRuntimeNodeClient'), patch('app.services.agent_runtime_chat_adapter.accept_turn', return_value={'turn_id': 'turn'}) as accept, patch('app.services.agent_controlled_excerpt_contract_service.load_controlled_publication_contract', return_value=None), patch('app.services.chat_content_work_context_service.build_content_work_context', return_value={}), patch('app.services.source_qa_service.accept_context') as qa, patch('app.services.skill_runtime_policy.resolve_runtime_policy', return_value=decision):
                                req = SendMessageRequest(content='完整合成原文\n请摘录禁忌', client_message_id='client-1', source_qa_mode=mode, **({'requested_skill_id': 'ordinary'} if explicit else {}))
                                asyncio.run(chat.api_send_message('s1', req, fixture_module._dummy_request(), CurrentUser('u1', 'member', 'test', 'test')))
                                dispatch = accept.call_args.kwargs['dispatch_context']
                                self.assertEqual(dispatch['answer_mode'], 'enhanced'); qa.assert_not_called()
                                row = self.host_row(dispatch['structured_skill_target'])
                                with patch.object(host, 'fetch_one', return_value=None):
                                    call = host.initial_selected_skill_call(object(), row)
                                self.assertEqual(call['name'], 'run_skill')
                                self.assertEqual(call['timeout_ms'], 1020000)
                                self.assertEqual(call['arguments']['input_text'], req.content)
                                self.assertEqual(call['arguments']['skill_id'], 'ordinary')
                                self.assertEqual(call['arguments']['content_source'], {'kind': 'request'})
                        finally:
                            fixture._stop(patchers)

    def test_dedicated_api_matrix_reuses_pinned_executor_with_frozen_original(self):
        for mode in ('source_qa', 'enhanced'):
            for count in (0, 2):
                for explicit in (True, False):
                    with self.subTest(mode=mode, messages=count, requested=explicit):
                        fixture = fixture_module.TestPiAndSpecializedIngress()
                        patchers, mocks = fixture._patch_common({'session_id': 's1', 'runtime_kind': 'pi_v1',
                            'runtime_lifecycle_state': 'open', 'session_type': 'chat', 'message_count': count,
                            **({} if explicit else {'default_skill_id': 'ordinary'})})
                        try:
                            mocks['fetch_all'].return_value = []
                            target = {**self.target('requested' if explicit else 'default'),
                                'capability_action': {'action': 'dedicated', 'target': {'kind': 'pinned_skill_chat'}}}
                            with patch('app.services.agent_runtime_chat_adapter.require_default_agent_runtime_ready', return_value='pi_v1'), patch('app.services.agent_runtime_chat_adapter.replay_accepted_turn', return_value=None), patch.object(chat, '_freeze_default_agent_target', return_value=target), patch.object(chat, '_accept_specialized_user_message', return_value={'seq': 1}), patch('app.services.agent_controlled_excerpt_contract_service.load_controlled_publication_contract', return_value=None), patch('app.services.agent_runtime_chat_adapter.ensure_runtime_session_binding') as node, patch('app.services.source_qa_service.accept_context') as qa, patch.object(chat, '_handle_pinned_skill_turn') as pinned:
                                req = SendMessageRequest(content='完整合成原文\n请摘录禁忌', client_message_id='client-1', source_qa_mode=mode, **({'requested_skill_id': 'ordinary'} if explicit else {}))
                                asyncio.run(chat.api_send_message('s1', req, fixture_module._dummy_request(), CurrentUser('u1', 'member', 'test', 'test')))
                                args = pinned.call_args.kwargs
                                self.assertEqual(args['requested_skill_id'], 'ordinary')
                                self.assertEqual(args['requested_skill_version_id'], 'published-v1')
                                self.assertEqual(args['execution_request'], req.content)
                                self.assertEqual(args['session']['pinned_skill_id'], 'ordinary')
                                node.assert_not_called(); qa.assert_not_called()
                        finally:
                            fixture._stop(patchers)

    def test_dedicated_executor_runs_selected_version_with_exact_request_and_request_source(self):
        from contextlib import nullcontext
        from unittest.mock import MagicMock
        version = {'skill_version_id': 'published-v1', 'runtime_mode': 'default', 'is_published': True, 'launch_contract_json': json.dumps({'mode':'chat','result_surface':'chat_session','requires_upload':False})}
        target = {'skill': {'skill_id': 'ordinary', 'skill_name': '普通能力'}, 'version': version, 'can_run': True}
        original = '【合成说明书】对本品成分过敏者禁用。'
        async def consume():
            return [event async for event in chat._handle_pinned_skill_turn(session_id='s', session={'pinned_skill_id': 'ordinary'},
                user_message=original, execution_request=original, pinned_inputs=None, user_id='u', is_admin=True,
                requested_skill_id='ordinary', requested_skill_version_id='published-v1')]
        with patch.object(chat, 'get_conn', side_effect=lambda: nullcontext(MagicMock())), patch.object(chat, 'fetch_all', return_value=[{'role': 'user', 'content': '此前无关文字'}]), patch.object(chat, 'fetch_one', return_value={'max_seq': 1}), patch.object(chat, 'append_message'), patch.object(chat, 'append_tool_result_if_absent'), patch.object(chat, 'update_session'), patch.object(chat, 'list_general_run_events', return_value=[]), patch('app.services.skill_run_service.resolve_public_run_target', return_value=target), patch('app.services.chat_content_work_context_service.build_content_work_context', return_value={'original_request': original}), patch('app.services.general_run_lifecycle_service.run_heartbeat_sync', side_effect=lambda _: nullcontext()), patch('app.services.chat_inline_artifact_service.bridge_run_artifacts_to_session', return_value=[]), patch('app.services.general_task_service.run_skill_sync', return_value={'run_id': 'synthetic-child', 'output': '合成结果', 'output_format': 'text'}) as run:
            events = asyncio.run(consume())
        run.assert_called_once()
        args = run.call_args.kwargs
        self.assertEqual(args['skill_id'], 'ordinary'); self.assertEqual(args['version'], version)
        self.assertEqual(args['input_text'], original)
        self.assertEqual(args['run_purpose'], 'pinned_skill_chat')
        self.assertEqual(args['options_override']['content_work_context']['input_source'], 'host_frozen_request')
        self.assertTrue(events)

    def test_missing_required_file_is_explicit_and_never_runs_skill_or_source_qa(self):
        from contextlib import nullcontext
        from unittest.mock import MagicMock
        target = {'skill': {'skill_id':'ordinary','skill_name':'文件能力'}, 'version': {'skill_version_id':'published-v1',
            'is_published':True,'runtime_mode':'default','launch_contract_json':json.dumps({'mode':'chat','result_surface':'chat_session','requires_upload':True})},'can_run':True}
        async def consume():
            return ''.join([event async for event in chat._handle_pinned_skill_turn(session_id='s', session={'pinned_skill_id':'ordinary'},
                user_message='合成原文', execution_request='合成原文', pinned_inputs=None,user_id='u',is_admin=True,
                requested_skill_id='ordinary',requested_skill_version_id='published-v1')])
        with patch.object(chat,'get_conn',side_effect=lambda:nullcontext(MagicMock())),patch.object(chat,'fetch_all',return_value=[]),patch.object(chat,'append_message'),patch('app.services.skill_run_service.resolve_public_run_target',return_value=target),patch('app.services.chat_content_work_context_service.build_content_work_context',return_value={'original_request':'合成原文'}),patch('app.services.general_task_service.run_skill_sync') as run,patch('app.services.source_qa_service.accept_context') as qa:
            output=asyncio.run(consume())
        self.assertIn('需要先上传文件',output.encode().decode('unicode_escape'))
        run.assert_not_called();qa.assert_not_called()

    def test_rejected_launch_closes_the_tool_call_with_a_readable_reason(self):
        from contextlib import nullcontext
        from unittest.mock import MagicMock
        from app.services.launch_input_validator import _validate_launch_contract_files, LaunchInputValidationError
        try:
            _validate_launch_contract_files({'accepts_file_types':['pdf','docx','txt','md']},
                [{'file_id':'f1','original_name':'处方点评工作表.xlsx'}])
        except LaunchInputValidationError as exc:
            rejection = exc
        target = {'skill': {'skill_id':'ordinary','skill_name':'文件能力'}, 'version': {'skill_version_id':'published-v1',
            'is_published':True,'runtime_mode':'deep_agent'},'can_run':True}
        async def consume():
            return ''.join([event async for event in chat._handle_pinned_skill_turn(session_id='session-1', session={'pinned_skill_id':'ordinary'},
                user_message='点评', pinned_inputs=None,user_id='u',is_admin=True,runtime_file_ids=['f1'])])
        with patch.object(chat,'get_conn',side_effect=lambda:nullcontext(MagicMock())),patch.object(chat,'fetch_all',return_value=[]),\
                patch.object(chat,'fetch_one',return_value={'max_seq':1}),patch.object(chat,'append_message'),\
                patch.object(chat,'append_tool_result_if_absent') as closed,\
                patch('app.services.skill_run_service.resolve_public_run_target',return_value=target),\
                patch('app.services.general_run_lifecycle_service.run_heartbeat_sync',side_effect=lambda *a,**k:nullcontext()),\
                patch('app.services.general_task_service.run_skill_sync',side_effect=rejection):
            output=asyncio.run(consume())
        self.assertIn('只接受 docx、md、pdf、txt 文件，「处方点评工作表.xlsx」是 xlsx 文件',output.encode().decode('unicode_escape'))
        closed.assert_called_once()
        self.assertEqual(closed.call_args.kwargs['tool_call_id'],'pinned-session--2')
        self.assertIn('处方点评工作表.xlsx',closed.call_args.kwargs['tool_result_json'])

    def test_selected_permission_or_version_refusal_preserves_422_before_node(self):
        from fastapi import HTTPException
        fixture=fixture_module.TestPiAndSpecializedIngress()
        patchers,mocks=fixture._patch_common({'session_id':'s1','runtime_kind':'pi_v1','runtime_lifecycle_state':'open',
            'session_type':'chat','message_count':2})
        try:
            mocks['fetch_all'].return_value=[]
            with patch('app.services.agent_runtime_chat_adapter.require_default_agent_runtime_ready',return_value='pi_v1'),patch('app.services.agent_runtime_chat_adapter.replay_accepted_turn',return_value=None),patch.object(chat,'_freeze_default_agent_target',side_effect=ValueError('structured_skill_target_not_runnable')),patch('app.services.agent_runtime_chat_adapter.ensure_runtime_session_binding') as node:
                req=SendMessageRequest(content='合成请求',client_message_id='not-runnable',requested_skill_id='ordinary')
                with self.assertRaises(HTTPException) as raised:
                    asyncio.run(chat.api_send_message('s1',req,fixture_module._dummy_request(),CurrentUser('u1','member','test','test')))
                self.assertEqual(raised.exception.status_code,422)
                node.assert_not_called()
        finally:
            fixture._stop(patchers)

    def test_inline_missing_required_file_fails_before_node_or_source_qa(self):
        from fastapi import HTTPException
        fixture=fixture_module.TestPiAndSpecializedIngress()
        patchers,mocks=fixture._patch_common({'session_id':'s1','runtime_kind':'pi_v1','runtime_lifecycle_state':'open',
            'session_type':'chat','message_count':2})
        try:
            mocks['fetch_all'].return_value=[]
            target={**self.target(),'capability_action':{'action':'inline'},'launch_contract':{'requires_upload':True}}
            with patch('app.services.agent_runtime_chat_adapter.require_default_agent_runtime_ready',return_value='pi_v1'),patch('app.services.agent_runtime_chat_adapter.replay_accepted_turn',return_value=None),patch.object(chat,'_freeze_default_agent_target',return_value=target),patch('app.services.agent_runtime_chat_adapter.ensure_runtime_session_binding') as node,patch('app.services.source_qa_service.accept_context') as qa:
                req=SendMessageRequest(content='合成请求',client_message_id='missing-file',requested_skill_id='ordinary',source_qa_mode='source_qa')
                with self.assertRaises(HTTPException) as raised:
                    asyncio.run(chat.api_send_message('s1',req,fixture_module._dummy_request(),CurrentUser('u1','member','test','test')))
                self.assertEqual(raised.exception.detail['error'],'files_required')
                node.assert_not_called();qa.assert_not_called()
        finally:
            fixture._stop(patchers)

    def test_dedicated_replay_preserves_first_selection_after_default_changes(self):
        identity={'file_ids':[],'referenced_file_ids':[],'selected_document_ids':[], 'selected_collection_ids':[],
            'requested_skill_id':'','requested_skill_version_id':'','source_qa_mode':'enhanced'}
        fixture=fixture_module.TestPiAndSpecializedIngress()
        patchers,mocks=fixture._patch_common({'session_id':'s1','runtime_kind':'pi_v1','runtime_lifecycle_state':'open',
            'session_type':'chat','message_count':2,'default_skill_id':'changed-default'})
        try:
            prior={'role':'user','content':'合成原文','seq':1,'tool_args_json':json.dumps({'selected_skill_target':self.target('default'),'request_identity':identity})}
            with patch('app.services.agent_runtime_chat_adapter.require_default_agent_runtime_ready',return_value='pi_v1'),patch('app.services.agent_runtime_chat_adapter.replay_accepted_turn',return_value=None),patch.object(chat,'fetch_one',return_value=prior),patch.object(chat,'_replay_accepted_dedicated_first_turn') as replay,patch.object(chat,'_handle_pinned_skill_turn') as run,patch.object(chat,'_freeze_default_agent_target') as freeze:
                req=SendMessageRequest(content='合成原文',client_message_id='same-id',source_qa_mode='enhanced')
                asyncio.run(chat.api_send_message('s1',req,fixture_module._dummy_request(),CurrentUser('u1','member','test','test')))
                replay.assert_called_once();run.assert_not_called();freeze.assert_not_called()
                req.requested_skill_id='different'
                from fastapi import HTTPException
                with self.assertRaises(HTTPException) as raised:
                    asyncio.run(chat.api_send_message('s1',req,fixture_module._dummy_request(),CurrentUser('u1','member','test','test')))
                self.assertEqual(raised.exception.status_code,409)
        finally:
            fixture._stop(patchers)

    def test_dedicated_replay_keeps_composer_controls_and_other_inputs_exact(self):
        from fastapi import HTTPException

        identity = {'file_ids': [], 'referenced_file_ids': [], 'selected_document_ids': [],
                    'selected_collection_ids': [], 'requested_skill_id': '',
                    'requested_skill_version_id': '', 'source_qa_mode': 'enhanced'}
        # Both pre-composer rows and rows accepted by A-D must replay unchanged.
        for controls in ({}, {'composer_skill_mode': None, 'composer_intent': None},
                         {'composer_skill_mode': None, 'composer_intent': 'material_task'}):
            with self.subTest(controls=controls):
                fixture = fixture_module.TestPiAndSpecializedIngress()
                patchers, _ = fixture._patch_common({'session_id': 's1', 'runtime_kind': 'pi_v1',
                    'runtime_lifecycle_state': 'open', 'session_type': 'chat', 'message_count': 2,
                    'default_skill_id': 'changed-default'})
                try:
                    prior = {'role': 'user', 'content': '合成原文', 'seq': 1,
                        'tool_args_json': json.dumps({'selected_skill_target': self.target('default'),
                                                     'request_identity': {**identity, **controls}})}
                    body = dict(content='合成原文', client_message_id='same-id', source_qa_mode='enhanced',
                                composer_intent=controls.get('composer_intent'))
                    with patch('app.services.agent_runtime_chat_adapter.require_default_agent_runtime_ready', return_value='pi_v1'), \
                         patch('app.services.agent_runtime_chat_adapter.replay_accepted_turn', return_value=None), \
                         patch.object(chat, 'fetch_one', return_value=prior), \
                         patch.object(chat, '_replay_accepted_dedicated_first_turn') as replay, \
                         patch.object(chat, '_handle_pinned_skill_turn') as run, \
                         patch.object(chat, '_freeze_default_agent_target') as freeze:
                        def send(changes):
                            return asyncio.run(chat.api_send_message('s1', SendMessageRequest(**{**body, **changes}),
                                fixture_module._dummy_request(), CurrentUser('u1', 'member', 'test', 'test')))

                        send({})
                        replay.assert_called_once()
                        replay.reset_mock()
                        changes = [dict(content='改动原文'), dict(file_ids=['new-file']),
                            dict(referenced_file_ids=['new-ref']), dict(selected_document_ids=['new-doc']),
                            dict(selected_collection_ids=['new-collection']), dict(requested_skill_id='other'),
                            dict(requested_skill_version_id='other-version'), dict(source_qa_mode='source_qa'),
                            dict(selection_source_turn_id='other-turn'), dict(retry_source_message_id='other-message'),
                            dict(composer_skill_mode='prepare'),
                            dict(composer_intent=None if controls.get('composer_intent') else 'material_task')]
                        for changed in changes:
                            with self.subTest(changed=changed), self.assertRaises(HTTPException) as raised:
                                send(changed)
                            self.assertEqual(raised.exception.status_code, 409)
                            self.assertEqual(raised.exception.detail, 'client_message_id_conflict')
                        replay.assert_not_called()
                        run.assert_not_called()
                        freeze.assert_not_called()
                finally:
                    fixture._stop(patchers)

    def test_dedicated_replay_after_acceptance_race_preserves_legacy_identity(self):
        from fastapi import HTTPException

        fixture = fixture_module.TestPiAndSpecializedIngress()
        patchers, mocks = fixture._patch_common({'session_id': 's1', 'runtime_kind': 'pi_v1',
            'runtime_lifecycle_state': 'open', 'session_type': 'chat', 'message_count': 2,
            'default_skill_id': 'ordinary'})
        try:
            mocks['fetch_all'].return_value = []
            identity = {'file_ids': [], 'referenced_file_ids': [], 'selected_document_ids': [],
                        'selected_collection_ids': [], 'requested_skill_id': '',
                        'requested_skill_version_id': '', 'source_qa_mode': 'enhanced'}
            prior = {'seq': 1, '_deduplicated': True, 'tool_args_json': json.dumps({'request_identity': identity})}
            target = {**self.target('default'), 'capability_action': {'action': 'dedicated', 'target': {'kind': 'pinned_skill_chat'}}}
            with patch('app.services.agent_runtime_chat_adapter.require_default_agent_runtime_ready', return_value='pi_v1'), \
                 patch('app.services.agent_runtime_chat_adapter.replay_accepted_turn', return_value=None), \
                 patch('app.services.agent_controlled_excerpt_contract_service.load_controlled_publication_contract', return_value=None), \
                 patch.object(chat, 'fetch_one', return_value=None), \
                 patch.object(chat, '_freeze_default_agent_target', return_value=target), \
                 patch.object(chat, '_accept_specialized_user_message', return_value=prior), \
                 patch.object(chat, '_replay_accepted_dedicated_first_turn') as replay, \
                 patch.object(chat, '_handle_pinned_skill_turn') as run:
                req = SendMessageRequest(content='合成原文', client_message_id='same-id', source_qa_mode='enhanced')
                asyncio.run(chat.api_send_message('s1', req, fixture_module._dummy_request(), CurrentUser('u1', 'member', 'test', 'test')))
                replay.assert_called_once()
                req.composer_intent = 'material_task'
                with self.assertRaises(HTTPException) as raised:
                    asyncio.run(chat.api_send_message('s1', req, fixture_module._dummy_request(), CurrentUser('u1', 'member', 'test', 'test')))
                self.assertEqual(raised.exception.status_code, 409)
                self.assertEqual(raised.exception.detail, 'client_message_id_conflict')
                replay.assert_called_once()
                run.assert_not_called()
        finally:
            fixture._stop(patchers)

    def test_no_selection_preserves_plain_chat_and_pasted_question(self):
        for original in ('你好', '【合成说明书】过敏者禁用。\n有哪些禁忌？'):
            with patch.object(host, 'fetch_one') as fetch:
                self.assertIsNone(host.initial_selected_skill_call(object(), self.host_row()))
                fetch.assert_not_called()
            body = _default_agent_chat_prepare_body(turn={'runtime_session_id': 'rs', 'chat_session_id': 's', 'client_message_id': 'c'}, user={'content': original}, context={'runtime_run_id': 'r', 'initial_message_timestamp_ms': 1})
            self.assertEqual(body['initial_messages'][0]['content'], original)

    def test_selection_continuation_preserves_original_request_and_confirmed_source(self):
        for source in ({'kind': 'request'}, {'kind': 'previous_answer'}):
            with patch.object(host, 'fetch_one', return_value=None):
                call = host.initial_selected_skill_call(object(), self.host_row(self.target(), source))
            self.assertEqual(call['arguments']['content_source'], source)
            self.assertEqual(call['arguments']['input_text'], '完整合成原文\n请摘录禁忌')

    def test_prior_invocation_prevents_redispatch_even_without_child_run(self):
        row = self.host_row(self.target())
        with patch.object(host, 'fetch_one', return_value={'invocation_id': 'existing'}):
            self.assertIsNone(host.initial_selected_skill_call(object(), row))
        for state in ('finalizing', 'terminal'):
            self.assertIsNone(host.initial_selected_skill_call(object(), {**row, 'state': state}))
        self.assertIsNone(host.initial_selected_skill_call(object(), {**row, 'current_round': 1}))

    def test_round_zero_admits_only_exact_host_selected_call(self):
        row = self.host_row(self.target())
        with patch.object(host, 'fetch_one', return_value=None):
            call = host.initial_selected_skill_call(object(), row)
        with patch.object(host, 'fetch_one', side_effect=[row, None]), patch.object(host, '_write_host_states', side_effect=lambda conn, **kw: kw) as write:
            result = host.reserve_host_tool(object(), runtime_run_id='selected-run', attempt_id='attempt', tool_name='run_skill', args=call['arguments'])
        self.assertEqual(result['orchestration'].child_runs_started, 1)
        self.assertEqual(result['capability'].current_round, 0)
        for name, args in [('document_source_quote', {}), ('run_skill', {**call['arguments'], 'skill_id': 'other'}), ('run_skill', {**call['arguments'], 'input_text': '替换原文'})]:
            with patch.object(host, 'fetch_one', side_effect=[row, None]), self.assertRaisesRegex(host.AgentHostPolicyError, 'agent_host_tool_state_invalid'):
                host.reserve_host_tool(object(), runtime_run_id='selected-run', attempt_id='attempt', tool_name=name, args=args)

    def test_invalid_selection_cannot_dispatch(self):
        for target in ({'source': 'model', 'skill_id': 'ordinary', 'skill_version_id': 'v'}, {'source': 'requested', 'skill_id': 'ordinary'}):
            with patch.object(host, 'fetch_one') as fetch:
                self.assertIsNone(host.initial_selected_skill_call(object(), self.host_row(target)))
                fetch.assert_not_called()
