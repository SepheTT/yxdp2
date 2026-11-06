from tests.support import test_env  # noqa: F401
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import skill_material_requirements_service as materials
from app.services import agent_runtime_phase6_host_service as host
from app.services.tool_runtime import orchestration_tools as tools
from app.services.tool_runtime.run_tool_context import RunToolContext
from backend.tests.unit.test_default_agent_capability_decision_protocol import _dispatch_ctx, _projection


class MaterialRequirementsTests(unittest.TestCase):
    def config(self, **overrides):
        return dict(skill_id='s', selected_version_id='v1', selected_version_published=True,
            can_run=True, skill_scope='general', preferred_entry_shell='chat',
            description='公开用途', skill_category='data_analysis',
            input_schema={'fields': [dict(key='INTERNAL', label='输入病历', type='list<encounter>',
                required=True, description='RULE BODY', default='/private/path', options=['PRIVATE'])]},
            launch_contract=dict(accepts_file_types=['pdf'], max_files_per_run=3,
                max_file_size_mb=10, inline_input_key='PRIVATE'), skill_config_json={'secret': 'PRIVATE'}, **overrides)

    def test_exact_version_projection_allowlist_without_config_keys_paths_or_rules(self):
        with patch.object(materials, 'get_run_config_v2', return_value=self.config()) as owner:
            result = materials.material_requirements(None, skill_id='s', version_id='v1',
                current_user=SimpleNamespace(user_id='member', role='member'))
        owner.assert_called_once_with(None, 's', version_id='v1', user_id='member', is_admin=False)
        self.assertEqual(result['fields'], [dict(label='输入病历', type='list<encounter>', required=True, multiple=True),
            dict(label='输入文件', type='list<file>', required=False, multiple=True)])
        self.assertEqual(result['description'], '公开用途')
        self.assertEqual(result['category'], 'data_analysis')
        self.assertEqual(result['file_constraints'], dict(accepts_file_types=['pdf'], max_files_per_run=3, max_file_size_mb=10))
        self.assertTrue(result['chat_prepare_supported'])
        for forbidden in ('INTERNAL', 'PRIVATE', 'RULE BODY', '/private/path', 'skill_config_json'):
            self.assertNotIn(forbidden, str(result))

    def test_stale_unpublished_unrunnable_and_viewer_fail_closed(self):
        for change, role in [({'selected_version_id': 'v2'}, 'member'), ({'selected_version_published': False}, 'member'),
                             ({'can_run': False}, 'member'), ({}, 'viewer')]:
            config = self.config(); config.update(change)
            with self.subTest(change=change, role=role), patch.object(materials, 'get_run_config_v2', return_value=config):
                with self.assertRaisesRegex(ValueError, 'unavailable'):
                    materials.material_requirements(None, skill_id='s', version_id='v1',
                        current_user=SimpleNamespace(user_id='u', role=role))

    def test_file_only_and_dedicated_projection(self):
        config = self.config(); config.update(input_schema=None, skill_scope='case', preferred_entry_shell='case_workspace')
        config['launch_contract']['requires_upload'] = True
        with patch.object(materials, 'get_run_config_v2', return_value=config):
            result = materials.material_requirements(None, skill_id='s', version_id='v1',
                current_user=SimpleNamespace(user_id='u', role='admin'))
        self.assertEqual(result['fields'], [dict(label='输入文件', type='list<file>', required=True, multiple=True)])
        self.assertFalse(result['chat_prepare_supported'])

    def test_registered_table_entry_uses_its_exact_frozen_material_projection(self):
        parent = self.config(); parent['table_batch_entry'] = dict(skill_id='wrapper', skill_version_id='wrapper-v1')
        wrapper = self.config(); wrapper.update(skill_id='wrapper', selected_version_id='wrapper-v1',
            input_schema=dict(fields=[dict(key='table', label='表格文件', type='file', required=True)]))
        with patch.object(materials, 'get_run_config_v2', side_effect=[parent, wrapper]) as owner:
            result = materials.material_requirements(None, skill_id='s', version_id='v1',
                current_user=SimpleNamespace(user_id='u', role='member'))
        self.assertEqual(owner.call_args_list[1].kwargs['version_id'], 'wrapper-v1')
        self.assertEqual(result['fields'], [dict(label='表格文件', type='file', required=True, multiple=False)])
        self.assertEqual(result['description'], parent['description'])

    def test_manual_menu_uses_same_projection_and_returns_only_public_fields(self):
        from app.api.v1.skills import get_skills
        actor = SimpleNamespace(user_id='u', role='member', is_department_head=False, department=None)
        with patch('app.api.v1.skills.list_skills', return_value=[dict(skill_id='s', skill_name='公开技能', status='published', package_source_path='PRIVATE')]), patch(
                'app.services.skill_run_service.resolve_public_run_target', return_value=dict(version={'skill_version_id': 'v1'})), patch.object(
                materials, 'get_run_config_v2', return_value=self.config()) as owner:
            response = get_skills(conn=None, current_user=actor, include_material_requirements=True,
                lifecycle_state=None, exclude_batch_wrappers=False, encounter_input=False)
        item = response['data'][0]
        self.assertEqual(item['runnable_version_id'], 'v1')
        self.assertEqual(item['material_requirements']['fields'][0]['label'], '输入病历')
        self.assertNotIn('PRIVATE', str(item))
        owner.assert_called_once_with(None, 's', version_id='v1', user_id='u', is_admin=False)


class PrepareRecommendationsTests(unittest.TestCase):
    def setUp(self):
        self.run = RunToolContext.from_run(run_id='parent', user_id='member', role='member',
            audit_source_context=dict(composer_skill_mode='prepare', composer_intent='material_task',
                chat_session_id='chat', execution_request='请处理材料'))
        self.ctx = _dispatch_ctx()
        self.rows = [_projection(f's{i}', auto=True) for i in range(7)]
        self.seen_versions = []
        def project(_conn, *, skill_id, version_id, current_user):
            self.seen_versions.append((skill_id, version_id))
            return dict(description=f'用途 {version_id}', category='data_analysis',
                fields=[dict(label=f'材料 {version_id}', type='file', required=True, multiple=False)],
                file_constraints={'accepts_file_types': ['pdf']}, chat_prepare_supported=True)
        self.patches = [patch.object(materials, 'material_requirements', side_effect=project),
            patch('app.services.capability_library_service.list_capability_library', side_effect=lambda *a, **k: dict(items=self.rows, total=len(self.rows)))]
        for p in self.patches: p.start(); self.addCleanup(p.stop)

    def discover(self):
        self.ctx.capability_decision_state.set_current_round(1)
        payload = tools.build_orchestration_tool_catalog()['list_skills'].build_executor(self.run, self.ctx)({'keyword': '材料', 'limit': 20}).payload
        self.ctx.capability_decision_state.deliver_pending_for_round(2)
        return payload

    def select(self, ids):
        return tools.build_orchestration_tool_catalog()['request_skill_selection'].build_executor(self.run, self.ctx)(
            dict(skill_ids=ids, reason='confirmation_required', content_source={'kind': 'request'})).payload

    def test_zero_one_three_and_more_candidates_server_limit_and_same_version_materials(self):
        for count in (0, 1, 3, 7):
            with self.subTest(count=count):
                self.ctx = _dispatch_ctx(); self.rows = [_projection(f's{i}', auto=True) for i in range(count)]
                found = self.discover()
                self.assertEqual(len(found['skills']), count)  # Discovery is never cut to three.
                for candidate in found['skills']:
                    self.assertNotIn('launch_contract', candidate)
                    self.assertNotIn('completion_contract', candidate)
                if not count:
                    self.assertFalse(found['ok']); self.assertNotIn('selection', found)
                    self.assertFalse(self.select([])['ok']); continue
                selected = self.select([row['skill_id'] for row in self.rows])
                self.assertTrue(selected['ok'])  # auto enabled still asks for confirmation.
                candidates = selected['selection']['candidates']
                self.assertEqual(len(candidates), min(3, count))
                self.assertEqual(selected['selection']['more_available'], count > 3)
                for candidate in candidates:
                    version = candidate['skill_version_id']
                    self.assertEqual(candidate['material_requirements']['fields'][0]['label'], f'材料 {version}')
                    self.assertIn((candidate['skill_id'], version), self.seen_versions)
                self.assertEqual(self.ctx.orchestration_state.child_runs_started, 0)

    def test_run_skill_auto_default_requested_and_native_optout_never_execute(self):
        for target in (None, 'default', 'requested', 'native'):
            with self.subTest(target=target):
                self.ctx = _dispatch_ctx(); self.discover()
                if target in ('default', 'requested'):
                    self.ctx.capability_decision_state.frozen_target = dict(source=target, skill_id='s0', skill_version_id='version-s0')
                self.ctx.capability_decision_state.native_path_user_selected = target == 'native'
                with patch.object(tools, '_resolve_skill_by_id_result') as resolve:
                    result = tools.build_orchestration_tool_catalog()['run_skill'].build_executor(self.run, self.ctx)({'skill_id': 's0'}).payload
                resolve.assert_not_called()
                self.assertEqual(result['code'], 'host_capability_selection_required')
                self.assertLessEqual(len(result['selection']['candidates']), 3)
                self.assertEqual(self.ctx.orchestration_state.child_runs_started, 0)

    def test_host_fallback_preserves_discovery_order_and_more_notice(self):
        self.discover()
        payload = tools.build_host_recovery_selection(self.run, self.ctx)
        self.assertEqual([c['skill_id'] for c in payload['selection']['candidates']], ['s0', 's1', 's2'])
        self.assertTrue(payload['selection']['more_available'])
        self.assertFalse(payload['model_action'])

    def test_version_change_or_permission_revocation_removes_candidates(self):
        for revoke in (False, True):
            with self.subTest(revoke=revoke):
                self.ctx = _dispatch_ctx(); self.rows = [_projection('s0')]; self.discover()
                if revoke: self.rows[0]['availability']['can_launch'] = False
                else: self.rows[0]['resolved_version_id'] = 'new-version'
                self.assertEqual(self.select(['s0'])['code'], 'skill_selection_stale')
                self.assertEqual(self.ctx.orchestration_state.child_runs_started, 0)

    def test_manual_prepare_does_not_require_child_delegation_contract(self):
        self.rows = [_projection('s0', can_delegate=False)]
        self.assertTrue(self.discover()['ok'])
        self.assertTrue(self.select(['s0'])['ok'])

    def test_filtered_unpublished_row_does_not_make_complete_discovery_truncated(self):
        self.rows = [_projection('s0'), _projection('unpublished')]
        original = materials.material_requirements
        def project(conn, **kwargs):
            if kwargs['skill_id'] == 'unpublished':
                raise ValueError('skill_material_requirements_unavailable')
            return original(conn, **kwargs)
        with patch.object(materials, 'material_requirements', side_effect=project):
            result = self.discover()
            self.assertTrue(result['ok'], result)
            self.assertFalse(result['truncated'])
            self.assertEqual([row['skill_id'] for row in result['skills']], ['s0'])
            self.assertTrue(self.select(['s0'])['ok'])
        self.assertNotIn('unpublished', self.ctx.capability_decision_state.delivered_candidates)
        self.assertEqual(self.ctx.orchestration_state.child_runs_started, 0)

    def test_real_catalog_pagination_still_fails_closed_after_prepare_filtering(self):
        self.rows = [_projection('s0')]
        with patch('app.services.capability_library_service.list_capability_library',
                   return_value=dict(items=self.rows, total=2)):
            result = self.discover()
        self.assertFalse(result['ok'])
        self.assertEqual(result['code'], 'capability_discovery_truncated')
        self.assertTrue(result['truncated'])
        self.assertFalse(self.ctx.capability_decision_state.delivered_candidates)

    def test_complete_catalog_with_all_materials_filtered_is_empty_then_no_match(self):
        with patch.object(materials, 'material_requirements', side_effect=ValueError('unavailable')):
            first = self.discover()
            self.assertEqual(first['code'], 'capability_discovery_empty')
            self.assertFalse(first['truncated'])
            second = tools.build_orchestration_tool_catalog()['list_skills'].build_executor(self.run, self.ctx)(
                {'keyword': '另一种材料'}).payload
        self.assertTrue(second['ok'], second)
        self.assertEqual(second['code'], 'capability_discovery_no_match')
        self.assertEqual(second['skills'], [])
        self.assertIsNone(tools.build_host_recovery_selection(self.run, self.ctx))

    def test_projection_unavailable_and_no_run_permission_never_produce_a_card(self):
        self.rows = [_projection('s0')]; self.rows[0]['availability']['can_launch'] = False
        self.assertFalse(self.discover()['ok'])
        self.assertIsNone(tools.build_host_recovery_selection(self.run, self.ctx))
        self.ctx = _dispatch_ctx()
        with patch.object(materials, 'material_requirements', side_effect=ValueError('unavailable')):
            self.assertFalse(self.discover()['ok'])

    def test_host_fallback_prefers_preparable_candidates_and_keeps_dedicated_entry(self):
        with patch.object(materials, 'material_requirements', side_effect=lambda _conn, **k: dict(
                description='用途', category='other', fields=[], file_constraints={},
                chat_prepare_supported=k['skill_id'] != 's0')):
            self.discover()
            payload = tools.build_host_recovery_selection(self.run, self.ctx)
        self.assertEqual([c['skill_id'] for c in payload['selection']['candidates']], ['s1', 's2', 's3'])
        self.ctx = _dispatch_ctx(); self.rows = [_projection('s0')]
        with patch.object(materials, 'material_requirements', return_value=dict(description='用途', category='other',
                fields=[], file_constraints={}, chat_prepare_supported=False)):
            self.discover(); selected = self.select(['s0'])['selection']['candidates'][0]
        self.assertEqual(selected['action'], 'dedicated')
        self.assertEqual(selected['validated_target']['kind'], 'run_page')
        self.assertFalse(selected['material_requirements']['chat_prepare_supported'])

    def test_host_guards_before_child_budget_and_initial_execution(self):
        frozen = dict(composer_skill_mode='prepare', structured_skill_target=dict(source='default', skill_id='s0', skill_version_id='v'))
        row = dict(state='active', current_round=1, attempt_id='a', runtime_run_id='r', frozen_target_json=frozen,
            capability_state_json=host.default_capability_state(frozen_target=frozen),
            orchestration_state_json=host.default_orchestration_state(), runtime_counters_json=host.default_runtime_counters())
        for round_number in (0, 1):
            row['current_round'] = round_number
            with patch.object(host, 'fetch_one', return_value=row), patch.object(host, '_verify_row_hashes'), patch.object(host, '_write_host_states') as write:
                with self.assertRaisesRegex(host.AgentHostPolicyError, 'skill_materials_required'):
                    host.reserve_host_tool(None, runtime_run_id='r', attempt_id='a', tool_name='run_skill', args={})
                write.assert_not_called()
        self.assertIsNone(host.initial_selected_skill_call(None, {**row, 'current_round': 0}))

    def test_ordinary_auto_enabled_confirmation_policy_stays_unchanged(self):
        self.run = RunToolContext.from_run(run_id='p', user_id='u', audit_source_context={})
        self.rows = [_projection('s0', auto=True)]; self.discover()
        self.assertEqual(self.select(['s0'])['code'], 'skill_selection_invalid')


class PrepareIngressTests(unittest.IsolatedAsyncioTestCase):
    async def test_legacy_requested_skill_is_refused_with_exact_safe_config_entry(self):
        from fastapi import HTTPException
        from app.api.v1 import chat
        from app.schemas.chat import SendMessageRequest
        with patch.object(chat, 'get_conn', side_effect=RuntimeError('no application DB in this test')):
            with self.assertRaises(HTTPException) as caught:
                await chat.api_send_message('session', SendMessageRequest(content='不要直接执行',
                    composer_skill_mode='prepare', requested_skill_id='s/one', requested_skill_version_id='v 1'),
                    request=None, current_user=SimpleNamespace(user_id='u', role='member'))
        self.assertEqual(caught.exception.status_code, 422)
        self.assertEqual(caught.exception.detail['code'], 'skill_materials_required')
        self.assertEqual(caught.exception.detail['run_config_url'], '/api/v1/skills/s%2Fone/run-config-v2?version_id=v+1')


class RecommendationAcceptanceRegressionTests(unittest.TestCase):
    def test_expected_empty_discovery_is_neutral_without_rewriting_failed_receipt(self):
        from copy import deepcopy
        from app.services.agent_runtime_chat_activity_service import _tool_action
        row = dict(invocation_id='first', tool_name='list_skills', receipt_status='failed',
            job_state='terminal', result_json=dict(ok=False, code='capability_discovery_empty', control='continue'))
        original = deepcopy(row)
        action = _tool_action(row)
        self.assertEqual(action['status'], 'no_match')
        self.assertEqual(action['summary'], '未找到匹配技能，换个关键词继续查找')
        self.assertEqual(row, original)

    def test_discovery_execution_errors_and_terminal_failures_stay_failed(self):
        from app.services.agent_runtime_chat_activity_service import _tool_action
        for result in (dict(ok=False, code='database_unavailable', control='continue'),
                       dict(ok=False, code='capability_discovery_empty', control='terminate')):
            with self.subTest(result=result):
                self.assertEqual(_tool_action(dict(invocation_id='i', tool_name='list_skills',
                    receipt_status='failed', result_json=result))['status'], 'failed')

    def test_prepare_origin_is_restored_even_for_legacy_shared_host_receipts(self):
        from copy import deepcopy
        from app.api.v1.chat import _attach_capability_selection_events
        from backend.tests.unit.test_agent_capability_selection_control import _strict_kwargs
        strict = _strict_kwargs(tool_name='request_skill_selection')
        original = deepcopy(strict['result'])
        row = dict(tool_name='request_skill_selection', status='succeeded', effect_committed=True,
            termination_eligible=False, result_json=strict['result'], business_refs=[], artifact_refs=[],
            child_run_exists=False, capability_state_json={},
            dispatch_context_json=dict(composer_skill_mode='prepare', composer_intent='material_task'))
        progress = {'call': dict(runId='r', status='success', events=[])}
        with patch('app.api.v1.chat.fetch_all', return_value=[row]):
            _attach_capability_selection_events(None, progress)
            _attach_capability_selection_events(None, progress)
        self.assertEqual(len(progress['call']['events']), 1)
        selection = progress['call']['events'][0]['payload']['selection']
        self.assertEqual(selection['composer_skill_mode'], 'prepare')
        self.assertNotIn('material_requirements', selection['candidates'][0])
        self.assertEqual(strict['result'], original)
