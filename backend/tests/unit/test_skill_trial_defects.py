"""Generic platform regressions; synthetic data only, no external model calls."""
from tests.support import test_env  # noqa: F401
import asyncio
from contextlib import nullcontext
import json
import os
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from fastapi import HTTPException
from app.api.v1 import skill_test, skills, chat
from app.schemas.auth import CurrentUser
from app.schemas.chat import SendMessageRequest
from app.schemas.authoring_form import AuthoringFormInput
from app.services import skill_lifecycle_service as lifecycle
from app.services import authoring_form_compile_service as compile
from app.services.source_qa_contract import resolve_mode
from tests.unit import test_chat_reference_retrieval as chat_fixture


class TrialLifecycleAndContentTests(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(os.environ['PG_DSN'], row_factory=dict_row)
        self.addCleanup(self.conn.close)
        self.schema = 'trial_defects_' + uuid4().hex
        self.conn.execute(f'CREATE SCHEMA {self.schema}')
        self.conn.execute(f'SET search_path TO {self.schema}')
        self.conn.execute('''CREATE TABLE skills(skill_id text PRIMARY KEY, skill_name text,
            owner_user_id text, updated_by text, execution_profile text, capability_type text,
            status text, updated_at text)''')
        self.conn.execute('''CREATE TABLE skill_versions(skill_version_id text PRIMARY KEY,
            skill_id text REFERENCES skills(skill_id), authoring_meta_json text)''')
        self.conn.execute('''CREATE TABLE publish_attempt_audit(attempt_id text PRIMARY KEY,
            skill_id text REFERENCES skills(skill_id), skill_version_id text REFERENCES skill_versions(skill_version_id))''')
        self.conn.execute('CREATE TABLE content_managed_assets(asset_type text,target_refs_json text)')
        self.conn.execute('CREATE TABLE scheduled_tasks(skill_id text)')
        self.conn.execute("INSERT INTO skills VALUES('ordinary','原名','owner','owner','general_flexible','learn','draft',NULL)")
        self.conn.execute("INSERT INTO skill_versions VALUES('v1','ordinary',NULL)")
        self.conn.commit()
        self.addCleanup(self.drop_schema)
        self.user = CurrentUser('owner', 'admin', 'test actor', 'test')

    def drop_schema(self):
        self.conn.rollback()
        self.conn.execute(f'DROP SCHEMA {self.schema} CASCADE')
        self.conn.commit()

    def test_published_delete_returns_409_and_preserves_audit_and_versions_before_any_cleanup(self):
        for version in ('v1', None):
            for force in (False, True):
                with self.subTest(version=version, force=force):
                    self.conn.execute('DELETE FROM publish_attempt_audit')
                    self.conn.execute('INSERT INTO publish_attempt_audit VALUES(%s,%s,%s)', ('audit', 'ordinary', version))
                    self.conn.commit()
                    with patch.object(lifecycle, 'execute') as mutate, patch.object(lifecycle, 'compute_lifecycle_impact') as impact:
                        with self.assertRaises(HTTPException) as raised:
                            skills.delete_skill_item('ordinary', force, self.conn, self.user)
                    self.assertEqual(raised.exception.status_code, 409)
                    self.assertIn('发布审计需保留', raised.exception.detail['message'])
                    self.assertIn('归档', raised.exception.detail['message'])
                    mutate.assert_not_called(); impact.assert_not_called()
                    self.assertEqual(self.conn.execute('SELECT COUNT(*) AS n FROM publish_attempt_audit').fetchone()['n'], 1)
                    self.assertEqual(self.conn.execute('SELECT COUNT(*) AS n FROM skill_versions').fetchone()['n'], 1)
                    self.conn.rollback()

    def test_unpublished_delete_still_calls_existing_delete(self):
        for force in (False, True):
            with self.subTest(force=force), patch.object(lifecycle, 'compute_lifecycle_impact', return_value={}), patch.object(lifecycle, '_can_delete', return_value=(True, [])), patch.object(lifecycle, 'execute'), patch('app.services.skill_service.delete_skill') as delete:
                self.assertTrue(lifecycle.guarded_delete_skill(self.conn, 'ordinary', force=force)['deleted'])
                delete.assert_called_once_with(self.conn, 'ordinary')

    def edit(self, **fields):
        with patch.object(skill_test, 'get_conn', return_value=nullcontext(self.conn)):
            return skill_test.api_update_skill('ordinary', skill_test.UpdateSkillRequest(**fields), 'owner', self.user)

    def test_content_install_metadata_rejects_content_fields(self):
        self.conn.execute('UPDATE skill_versions SET authoring_meta_json=%s', (json.dumps({'content_release': {'schema_version': 'content_release_general_install/v1'}}),))
        self.conn.commit()
        for field, value in [('skill_name', '新名'), ('skill_category', '新分类'), ('skill_scope', 'general'), ('capability_type', 'learn'), ('skill_kind', 'prompt'), ('domain_engine', 'general'), ('capability_family', 'learn'), ('domain_profile', {}), ('default_launch_contract', {})]:
            with self.subTest(field=field), self.assertRaises(HTTPException) as raised:
                self.edit(**{field: value})
            self.assertEqual(raised.exception.status_code, 409)
            self.assertEqual(raised.exception.detail, '该能力由内容发布管理，请在来源环境修改后重新发布')
        self.assertEqual(self.conn.execute('SELECT skill_name FROM skills').fetchone()['skill_name'], '原名')

    def test_managed_asset_alone_rejects_rename_for_skill_and_workflow(self):
        for kind in ('skill', 'workflow'):
            self.conn.execute('DELETE FROM content_managed_assets')
            self.conn.execute('INSERT INTO content_managed_assets VALUES(%s,%s)', (kind, json.dumps({'skill_id': 'ordinary'})))
            self.conn.commit()
            with self.assertRaises(HTTPException) as raised: self.edit(skill_name='新名')
            self.assertEqual(raised.exception.status_code, 409)
            self.assertEqual(self.conn.execute('SELECT skill_name FROM skills').fetchone()['skill_name'], '原名')

    def test_ordinary_rename_and_unrelated_managed_asset_are_unchanged(self):
        self.conn.execute("INSERT INTO content_managed_assets VALUES('skill',%s)", (json.dumps({'skill_id': 'other'}),))
        self.assertTrue(self.edit(skill_name=' 新名 ')['updated'])
        self.assertEqual(self.conn.execute('SELECT skill_name FROM skills').fetchone()['skill_name'], '新名')

    def test_ownership_still_precedes_content_management_check(self):
        self.user = CurrentUser('another', 'member', 'test actor', 'test')
        with self.assertRaises(HTTPException) as raised: self.edit(skill_name='新名')
        self.assertEqual(raised.exception.status_code, 403)


class TrialSourceQaTests(unittest.TestCase):
    def test_selected_skill_outranks_mode_without_relaxing_text_only_or_disabled_gates(self):
        for enabled in (True, False):
            self.assertEqual(resolve_mode({}, 'source_qa', enabled=enabled, has_task=True, has_skill=True), 'enhanced')
        with self.assertRaises(ValueError): resolve_mode({}, 'source_qa', enabled=True, has_task=True)
        with self.assertRaises(ValueError): resolve_mode({}, 'source_qa', enabled=False)
        self.assertEqual(resolve_mode({}, 'source_qa', enabled=True), 'source_qa')

    def test_api_freezes_requested_and_default_skill_in_source_qa(self):
        for explicit in (True, False):
            with self.subTest(explicit=explicit):
                fixture = chat_fixture.TestPiAndSpecializedIngress()
                patchers, mocks = fixture._patch_common({'session_id': 's1', 'runtime_kind': 'pi_v1',
                    'runtime_lifecycle_state': 'open', 'session_type': 'chat', 'message_count': 0,
                    **({} if explicit else {'default_skill_id': 'ordinary'})})
                self.addCleanup(fixture._stop, patchers)
                mocks['settings'].return_value.source_qa_enabled = True
                mocks['settings'].return_value.source_qa_allowed_user_ids = ('u1',)
                mocks['fetch_all'].return_value = []
                decision = {'can_run': True, 'version_id': 'published-v1', 'skill': {'skill_name': '普通能力'}, 'version': {}}
                with patch('app.services.agent_runtime_chat_adapter.require_default_agent_runtime_ready', return_value='pi_v1'), patch('app.services.agent_runtime_chat_adapter.ensure_runtime_session_binding', return_value={'session_id': 'runtime-s1'}), patch('app.services.agent_runtime_chat_adapter.replay_accepted_turn', return_value=None), patch('app.services.agent_runtime_node_client.AgentRuntimeNodeClient'), patch('app.services.agent_runtime_chat_adapter.accept_turn', return_value={'turn_id': 'turn-1'}) as accept, patch('app.services.agent_controlled_excerpt_contract_service.load_controlled_publication_contract', return_value=None), patch('app.services.chat_content_work_context_service.build_content_work_context', return_value={}), patch('app.services.source_qa_service.accept_context') as source, patch('app.services.skill_runtime_policy.resolve_runtime_policy', return_value=decision) as policy:
                    req = SendMessageRequest(content='使用普通能力整理这段合成文字', client_message_id='client-1', source_qa_mode='source_qa', **({'requested_skill_id': 'ordinary'} if explicit else {}))
                    asyncio.run(chat.api_send_message('s1', req, chat_fixture._dummy_request(), CurrentUser('u1', 'member', 'test', 'test')))
                    dispatch = accept.call_args.kwargs['dispatch_context']
                    self.assertEqual(dispatch['answer_mode'], 'enhanced')
                    self.assertEqual(dispatch['structured_skill_target']['skill_version_id'], 'published-v1')
                    self.assertEqual(dispatch['structured_skill_target']['source'], 'requested' if explicit else 'default')
                    self.assertNotIn('source_qa', dispatch); source.assert_not_called()
                    self.assertTrue(policy.call_args.kwargs['require_published_version'])
                fixture._stop(patchers)


class TrialBasisNoticeTests(unittest.TestCase):
    def check(self, **fields):
        form = AuthoringFormInput(name='普通能力', purpose='整理', input='文字', output='文字', **fields)
        with patch.object(compile, 'make_brief', return_value={'platform_gaps': []}):
            return compile.deterministic_form_checks(form, {}, [], bundle=[], asset_errors=[])

    def test_absent_basis_rules_and_assets_produce_nonblocking_notice(self):
        errors, notices, _, _ = self.check(basis='  ')
        self.assertFalse(errors)
        self.assertIn(compile.NO_BASIS_NOTICE, notices)

    def test_basis_rules_or_assets_suppress_no_basis_notice(self):
        for fields in ({'basis': '指南'}, {'basis_file_ids': ['guide']}, {'checks': '按提供的规则核对'}, {'assets': [{'file_id': 'asset', 'role': 'reference'}]}):
            self.assertNotIn(compile.NO_BASIS_NOTICE, self.check(**fields)[1])

    def test_generation_projection_and_retry_result_retain_notices(self):
        generation = {'prepared_hash': 'test', 'notices': [compile.NO_BASIS_NOTICE]}
        self.assertEqual(compile.project_generation(generation)['notices'], generation['notices'])
        with patch.object(compile, '_existing', return_value={'skill_id': 's', 'version_id': 'v'}), patch.object(compile.apply_owner, '_editor_contract', return_value={}):
            self.assertEqual(compile._result(object(), generation, user_id='u', is_admin=True)['notices'], generation['notices'])


class TrialSelectedPolicyIdentityTests(unittest.TestCase):
    def test_selected_child_timeout_is_in_final_policy_hash_and_tampering_still_fails(self):
        from app.services import agent_runtime_phase6_host_service as host
        from app.services.agent_default_policy import validate_synthetic_default_agent_version_metadata, AgentDefaultPolicyError
        row = {'attempt_id': 'a', 'chat_session_id': 's', 'subject_user_id': 'u', 'department_id': 'd',
               'dispatch_context_json': {'structured_skill_target': {'skill_id': 'ordinary', 'skill_version_id': 'v'}},
               'current_user_message': '使用所选能力'}
        child = {'skill_id': 'ordinary', 'skill_version_id': 'v', 'compiled_dsl_json': '{}'}
        def fetch(conn, sql, params):
            if 'SELECT frozen_target_json' in sql: return None
            if 'dispatch_context_json' in sql: return row
            if 'FROM skill_versions' in sql: return child
            raise AssertionError(sql)
        with patch.object(host, 'fetch_one', side_effect=fetch), \
             patch.object(host, 'create_host_run', side_effect=lambda conn, **kwargs: kwargs), \
             patch('app.services.document_composable_chat_service.validate_dispatch_binding', return_value=None), \
             patch('app.services.agent_controlled_excerpt_contract_service.load_controlled_publication_contract', return_value=None), \
             patch('app.services.agent_controlled_excerpt_contract_service.composable_qfo_runtime_available', return_value=False), \
             patch('app.services.runtime_limits.freeze_version', return_value={'item_seconds': 7200}):
            result = host.create_default_host_run_from_binding(object(), runtime_run_id='r', attempt_id='a')
        frozen = result['frozen_target']
        spec = next(s for s in frozen['tool_specs'] if s['name'] == 'run_skill')
        self.assertEqual(spec['timeout_ms'], 7320000)
        validate_synthetic_default_agent_version_metadata(frozen['default_agent_version_metadata'], tool_specs=frozen['tool_specs'])
        spec['timeout_ms'] += 1
        with self.assertRaises(AgentDefaultPolicyError):
            validate_synthetic_default_agent_version_metadata(frozen['default_agent_version_metadata'], tool_specs=frozen['tool_specs'])

class TrialModelVisibleSelectionTests(unittest.TestCase):
    def test_node_input_contains_frozen_identity_without_rewriting_the_original_request(self):
        from app.services.agent_runtime_chat_adapter import _default_agent_chat_prepare_body
        turn = {'runtime_session_id': 'runtime-s', 'chat_session_id': 's', 'client_message_id': 'c'}
        original = '用户的合成文字请求'
        context = {'runtime_run_id': 'run', 'initial_message_timestamp_ms': 1, 'execution_request': original,
                   'structured_skill_target': {'skill_id': 'ordinary', 'skill_version_id': 'published-v1', 'source': 'requested'}}
        content = _default_agent_chat_prepare_body(turn=turn, user={'content': original}, context=context)['initial_messages'][0]['content']
        self.assertIn('"skill_id": "ordinary"', content)
        self.assertIn('"skill_version_id": "published-v1"', content)
        self.assertIn('直接调用 run_skill', content)
        self.assertTrue(content.endswith(original))
        self.assertEqual(context['execution_request'], original)
        context.pop('structured_skill_target')
        self.assertEqual(_default_agent_chat_prepare_body(turn=turn, user={'content': original}, context=context)['initial_messages'][0]['content'], original)
