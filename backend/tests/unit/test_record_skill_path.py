"""Offline regressions for the record authoring/publish path; synthetic evidence only."""
from tests.support import test_env  # noqa: F401
import unittest
from unittest.mock import MagicMock, patch
from app.services import general_workflow_v2_service as workflow
from tests.unit.test_workflow_v2_publish_proof import _simple_definition, _proof, _run_row, _assert_publish


class FixedBatchProofTests(unittest.TestCase):
    def test_member_owned_fixed_batch_accepts_admin_full_trial(self):
        graph = _simple_definition()
        with patch('app.services.batch_check_service.fixed_batch_child', return_value={'skill_id': 'child'}), \
             patch.object(workflow, 'fetch_one', return_value={'role': 'admin', 'is_active': True, 'access_profile': 'standard'}):
            _assert_publish(graph, [_run_row(_proof(graph), user_id='admin')], owner='member')

    def test_ordinary_workflow_still_rejects_another_admins_trial(self):
        graph = _simple_definition()
        with patch('app.services.batch_check_service.fixed_batch_child', return_value=None):
            with self.assertRaises(ValueError):
                _assert_publish(graph, [_run_row(_proof(graph), user_id='admin')], owner='member')


class FixedBatchSemanticTests(unittest.TestCase):
    def graph(self):
        from app.services.encounter_batch_workflow import fixed_batch_definition
        child = dict(skill_id='child', skill_version_id='child-v1',
            input_schema={'fields': [{'key': 'encounter', 'type': 'encounter', 'required': True}]})
        graph = fixed_batch_definition(child)
        graph['frozen_dependencies'] = {'skills': {'check_record': dict(skill_id='child',
            skill_version_id='child-v1', content_hash='synthetic', published_at_freeze=True)}}
        return child, graph

    def test_real_fixed_graph_accepts_active_admin_but_rejects_member_or_stale_proof(self):
        child, graph = self.graph()
        for role, active, profile, allowed in [('admin', True, 'standard', True), ('member', True, 'standard', False),
                ('admin', False, 'standard', False), ('admin', True, 'chat_first', False)]:
            with self.subTest(role=role, active=active, profile=profile):
                def row(conn, sql, params):
                    return dict(role=role, is_active=active, access_profile=profile) if 'FROM users' in sql else child
                with patch.object(workflow, 'fetch_one', side_effect=row), \
                     patch('app.services.batch_check_service.fetch_one', return_value=child):
                    if allowed:
                        _assert_publish(graph, [_run_row(_proof(graph), user_id='admin')], owner='member')
                    else:
                        with self.assertRaises(ValueError):
                            _assert_publish(graph, [_run_row(_proof(graph), user_id='admin')], owner='member')
        with patch.object(workflow, 'fetch_one', return_value={'role':'admin','is_active':True}), \
             patch('app.services.batch_check_service.fetch_one', return_value=child):
            stale = _proof(graph, execution_definition_hash='old')
            with self.assertRaises(ValueError):
                _assert_publish(graph, [_run_row(stale, user_id='admin')], owner='member')

    def test_modified_fixed_graph_does_not_gain_admin_proof_exception(self):
        child, graph = self.graph()
        graph['nodes'][1]['config']['max_concurrency'] = 2
        with patch('app.services.batch_check_service.fetch_one', return_value=child):
            with self.assertRaises(ValueError):
                _assert_publish(graph, [_run_row(_proof(graph), user_id='admin')], owner='member')


class RecordBatchMaterializationTests(unittest.TestCase):
    def test_published_single_creates_fixed_draft_once_for_owner_and_returns_editor_link(self):
        import json
        from app.services import authoring_record_batch_service as batch
        from app.services.encounter_batch_workflow import fixed_batch_definition
        row = dict(skill_id='child', skill_version_id='v1', skill_name='合成能力', owner_user_id='member', is_published=1,
            runtime_mode='deep_agent', runtime_status='draft',
            input_schema={'fields':[dict(key='encounter', type='encounter', required=True)]}, authoring_meta_json='{}')
        writes = []
        def fetch(conn, sql, params):
            return row if 'JOIN skills' in sql else {'role':'member'}
        def persist(conn, sql, params):
            writes.append(sql)
            if 'UPDATE skill_versions' in sql:
                row['authoring_meta_json'] = params[0]
        with patch.object(batch, '_follow_publish') as follow, patch.object(batch, 'fetch_one', side_effect=fetch), patch.object(batch, 'fetch_all', return_value=[]), patch.object(batch, 'execute', side_effect=persist), \
             patch('app.services.patient_record_publish_service.version_fingerprint', return_value='hash'), \
             patch('app.services.general_workflow_v2_service.child_external_binding_snapshot', return_value=[]), \
             patch('app.services.general_authoring_service._find_existing_apply', side_effect=[None, {'skill_id':'batch','version_id':'batch-v1'}]), \
             patch('app.services.general_authoring_service.apply_general_workflow_v2_draft', return_value={'skill_id':'batch','version_id':'batch-v1'}) as apply:
            entry = batch.materialize_record_batch_after_publish(None, skill_id='child', version_id='v1')
            again = batch.materialize_record_batch_after_publish(None, skill_id='child', version_id='v1')
        self.assertEqual(entry, again)
        apply.assert_called_once()
        self.assertEqual(apply.call_args.kwargs['user_id'], 'member')
        self.assertFalse(apply.call_args.kwargs['is_admin'])
        self.assertEqual(apply.call_args.kwargs['draft']['workflow_spec']['workflow_definition'], fixed_batch_definition(row))
        self.assertEqual(apply.call_args.kwargs['draft']['display_name'], '合成能力·病历批量')
        self.assertTrue(entry['editor_url'])
        self.assertEqual(sum('UPDATE skill_versions' in w for w in writes), 2)
        self.assertEqual(sum('visibility_scope' in w for w in writes), 2)  # draft and retry match the single
        self.assertEqual(follow.call_count, 2)  # retries also retry publication, not only generation

    def test_structural_eligibility_does_not_run_runtime_policy(self):
        from app.services import authoring_record_batch_service as batch
        base = dict(skill_id='child', skill_version_id='v1', skill_name='合成能力', owner_user_id='member', is_published=1,
            runtime_mode='deep_agent', runtime_status='draft',
            input_schema={'fields':[dict(key='encounter', type='encounter', required=True)]}, authoring_meta_json='{}')
        cases = [(dict(base), [{'effect': 'write'}], False),          # writes externally: no draft
                 (dict(base, runtime_mode='checker'), [], False),        # not a deep-agent record skill: no draft
                 (dict(base), [], True)]                                # generation delegates freezing to the compiler
        for row, bindings, expect_draft in cases:
            with self.subTest(runtime_mode=row['runtime_mode'], bindings=bindings), \
                 patch.object(batch, 'fetch_one', side_effect=lambda c, s, p, row=row: row if 'JOIN skills' in s else {'role':'member'}), \
                 patch.object(batch, 'fetch_all', return_value=[]), \
                 patch.object(batch, 'execute') as write, patch.object(batch, '_follow_publish'), \
                 patch('app.services.general_workflow_v2_service.child_external_binding_snapshot', return_value=bindings), \
                 patch('app.services.encounter_skill_run_launch.eligible_child', side_effect=AssertionError('runtime policy must not run at publish')), \
                 patch('app.services.general_authoring_service._find_existing_apply', return_value=None), \
                 patch('app.services.general_authoring_service.apply_general_workflow_v2_draft', return_value={'skill_id':'b','version_id':'bv'}):
                entry = batch.materialize_record_batch_after_publish(None, skill_id='child', version_id='v1')
                self.assertEqual(entry is not None, expect_draft)
                self.assertEqual(write.called, expect_draft)

    def test_nonrecord_and_unpublished_versions_do_not_create_drafts(self):
        from app.services import authoring_record_batch_service as batch
        for row in [None, {'is_published':1}, {'input_schema':{'fields':[{'type':'encounter'}]}, 'is_published':0}]:
            with patch.object(batch, 'fetch_one', return_value=row), patch.object(batch, 'execute') as write:
                self.assertIsNone(batch.materialize_record_batch_after_publish(None, skill_id='s', version_id='v'))
                write.assert_not_called()


class RecordBatchPublishApiTests(unittest.TestCase):
    def test_batch_generation_trial_reasons_are_readable_and_do_not_leak_diagnostics(self):
        from app.api.v1 import skills as api
        from app.services import authoring_record_batch_service as batch
        row = dict(input_schema_json='{"fields":[{"key":"record","type":"encounter"}]}', is_published=1)
        trial_message = '病历批量输入尚在验收中，验收通过后可生成批量草稿'
        cases = [
            ('workflow_input_unavailable:list<encounter>', trial_message),
            ('workflow_node_unavailable:start_input; workflow_input_unavailable:list<encounter>; workflow_node_unavailable:output', trial_message),
            ('trial_admin_dev_required', trial_message),
            ('material_blocks_trial_admin_required', trial_message),
            ('material_template_trial_admin_required', trial_message),
            ('workflow_dependency_unresolved', '暂时无法解析已发布的单份能力依赖'),
            ('record_batch_owner_required', '单份能力尚未设置所有者'),
            ('workflow_node_unavailable:start_input', '生成服务暂时不可用'),
            ('workflow_input_unavailable:encounter', '生成服务暂时不可用'),
            ('private diagnostic workflow_input_unavailable:list<encounter>', '生成服务暂时不可用'),
        ]
        for code, expected in cases:
            with self.subTest(code=code), patch.object(api, 'fetch_one', return_value=row), \
                 patch.object(api.logger, 'exception') as logged, \
                 patch.object(batch, 'materialize_record_batch_after_publish', side_effect=ValueError(code)):
                conn = MagicMock()
                result = api._try_record_batch_draft(conn, skill_id='s', version_id='v')
                self.assertIsNone(result['record_batch_entry'])
                self.assertIn(expected, result['record_batch_message'])
                self.assertIn('生成批量草稿', result['record_batch_message'])
                self.assertNotIn(code, result['record_batch_message'])
                self.assertIs(conn.transaction.return_value.__exit__.call_args.args[0], ValueError)
                logged.assert_called_once()

    def test_both_publish_entries_commit_before_independent_generation_and_isolate_errors(self):
        from app.api.v1 import skills as api
        from app.services import authoring_record_batch_service as batch
        from app.schemas.auth import CurrentUser
        actor = CurrentUser(user_id='owner', role='member', display_name='合成成员', auth_method='debug', access_profile='standard')
        row = dict(input_schema_json='{"fields":[{"key":"record","type":"encounter"}]}', is_published=1)
        for save in (False, True):
            for failure in (False, True):
                with self.subTest(save=save, failure=failure):
                    conn = MagicMock()
                    events = []
                    conn.commit.side_effect = lambda: events.append('commit')
                    conn.transaction.return_value.__enter__.side_effect = lambda: events.append('begin')
                    def generate(*args, **kwargs):
                        events.append('generate')
                        if failure:
                            raise RuntimeError('synthetic private diagnostic must not reach response')
                        return {'skill_id': 'batch', 'version_id': 'batch-v1', 'editor_url': '/skill-studio/flow/batch'}
                    with patch.object(api, '_require_skill_authoring_access'), \
                         patch.object(api, 'create_skill_version', return_value='v'), \
                         patch.object(api, 'publish_version', return_value=[]), \
                         patch.object(api, 'fetch_one', return_value=row), \
                         patch.object(batch, 'materialize_record_batch_after_publish', side_effect=generate):
                        if save:
                            result = api.save_and_publish_version('s', MagicMock(), conn, actor)
                        else:
                            result = api.publish_skill_version('s', api.PublishSkillRequest(version_id='v'), conn, actor)
                    self.assertEqual(events, ['commit', 'begin', 'generate'])
                    data = result['data']
                    if failure:
                        self.assertIsNone(data['record_batch_entry'])
                        self.assertIn('生成批量草稿', data['record_batch_message'])
                        self.assertNotIn('synthetic', data['record_batch_message'])
                        self.assertIs(conn.transaction.return_value.__exit__.call_args.args[0], RuntimeError)
                    else:
                        self.assertEqual(data['record_batch_entry']['version_id'], 'batch-v1')

    def test_failed_publication_commit_never_starts_generation(self):
        from app.api.v1 import skills as api
        from app.services import authoring_record_batch_service as batch
        conn = MagicMock()
        conn.commit.side_effect = RuntimeError('commit failed')
        with patch.object(api, '_require_skill_authoring_access'), patch.object(api, 'publish_version', return_value=[]), \
             patch.object(batch, 'materialize_record_batch_after_publish') as generate:
            with self.assertRaises(RuntimeError):
                api.publish_skill_version('s', api.PublishSkillRequest(version_id='v'), conn, MagicMock())
            generate.assert_not_called()


class ReadinessProjectionTests(unittest.TestCase):
    def test_forbidden_trial_model_reaches_chinese_readiness_mapping(self):
        from app.services import patient_record_publish_service as gate
        from app.services.skill_normalizer.publish_gate_errors import readiness_for_publish_gate_error
        run = dict(run_id='r', run_purpose='studio_eval', skill_id='s', skill_version_id='v', status='completed',
            skill_version_snapshot_json={'skill_id':'s', 'skill_version_id':'v', 'encounter_trial_content_hash':'fp'},
            options_json={})
        with patch.object(gate, 'has_encounter_input', return_value=True), \
             patch.object(gate, 'version_fingerprint', return_value='fp'), \
             patch('app.services.record_per_object_fanout.enabled', return_value=False), \
             patch.object(gate, 'fetch_one', side_effect=[{'skill_id':'s'}, run, {'model_name':'MiniMax-M2.7'}]):
            with self.assertRaisesRegex(ValueError, '^encounter_trial_real_model$') as error:
                gate.trial_proof(None, 's', 'v', 'r')
        readiness = readiness_for_publish_gate_error(error.exception)
        self.assertIn('禁用', readiness['message_zh'])
        self.assertNotIn('encounter_', readiness['message_zh'])

    def test_pending_queue_never_proves_the_list_and_returns_only_candidates(self):
        from app.services import patient_record_publish_service as gate

        base = dict(skill_id='s', skill_version_id='v', run_id='r', skill_name='合成能力',
            version_label='合成版本', input_schema_json={'fields': [{'type': 'encounter'}]}, model_name='synthetic',
            trial_created_at='2026-11-25T01:22:00Z')
        with patch.object(gate, 'fetch_all', return_value=[base, {**base, 'input_schema_json': {'fields': []}}]), \
             patch.object(gate, 'encounter_trial_readiness', return_value={'trial_valid': False, 'approved': False}) as readiness, \
             patch.object(gate, 'trial_proof') as proof, \
             patch('app.services.skill_run_router_service._run_list_subjects', return_value={'r': '病案号 1234***'}) as objects:
            result = gate.pending_encounter_trials(None)
        objects.assert_called_once_with(None, ['r'], mask_record_numbers=True)
        readiness.assert_not_called()
        proof.assert_not_called()
        self.assertEqual(result, [dict(skill_id='s', version_id='v', run_id='r',
            skill_name='合成能力', version_label='合成版本', readiness_state='needs_check',
            trial_created_at=base['trial_created_at'], object_display_name='病案号 1234***')])

    def test_readiness_reuses_exact_same_readonly_trial_proof(self):
        from app.services import patient_record_publish_service as gate
        approval = dict(run_id='r', scope=gate.APPROVAL_SCOPE, approver_role='admin',
                        approved_at='2026-01-01T00:00:00+00:00', audit_event_id='event')
        version = dict(last_dryrun_run_id='r', dryrun_approved_at=approval['approved_at'],
                       authoring_meta_json=gate.dumps_json({gate.APPROVAL_KEY: approval}))
        with patch.object(gate, 'trial_proof', return_value=(version, {'run_id': 'r'})) as proof, \
             patch.object(gate, 'fetch_one', return_value={'payload_json': gate.dumps_json(approval)}):
            result = gate.encounter_trial_readiness(None, skill_id='s', version_id='v',
                version=version, role='admin', run_id='r')
        self.assertEqual(result, dict(run_id='r', trial_valid=True, reason=None, message_zh=None,
            publish_reason=None, publish_message_zh=None, can_approve=True, approved=True, approval=approval))
        proof.assert_called_once_with(None, 's', 'v', 'r', lock=False)

    def test_readiness_distinguishes_trial_proof_and_publish_approval_in_chinese(self):
        from app.services import patient_record_publish_service as gate
        with patch.object(gate, 'trial_proof'), patch.object(gate, 'encounter_publish_readiness', return_value='encounter_trial_run_required'):
            value = gate.encounter_trial_readiness(None, skill_id='s', version_id='v', version={}, role='member', run_id='r')
        self.assertTrue(value['trial_valid'])
        self.assertFalse(value['can_approve'])
        self.assertFalse(value['approved'])
        self.assertIn('管理员', value['publish_message_zh'])
        with patch.object(gate, 'trial_proof', side_effect=ValueError('encounter_trial_version_changed')), \
             patch.object(gate, 'encounter_publish_readiness', return_value='encounter_trial_version_changed'):
            value = gate.encounter_trial_readiness(None, skill_id='s', version_id='v', version={}, role='admin', run_id='r')
        self.assertFalse(value['trial_valid'])
        self.assertFalse(value['can_approve'])
        self.assertIn('重新试跑', value['message_zh'])

    def test_the_readiness_projection_reads_the_record_without_locking_it(self):
        # Shown while a trial starts; a row lock here can stall the start's record binding.
        from app.services import patient_record_publish_service as gate
        with patch.object(gate, 'trial_proof', return_value=({}, {})) as proof, \
             patch.object(gate, 'fetch_one', return_value=None):
            gate.encounter_trial_readiness(None, skill_id='s', version_id='v', version={'last_dryrun_run_id': 'r'},
                                           role='admin', run_id='r')
        self.assertEqual([c.kwargs.get('lock') for c in proof.call_args_list], [False])

    def test_running_trial_reads_as_in_progress_not_rerun(self):
        import json
        from app.services import patient_record_publish_service as gate
        from app.services.skill_normalizer.publish_gate_errors import readiness_for_publish_gate_error
        snapshot = json.dumps(dict(skill_id='s', skill_version_id='v', encounter_trial_content_hash='fp'))
        for status in ('queued', 'running'):
            run = dict(run_id='r', run_purpose='studio_eval', skill_id='s', skill_version_id='v', status=status,
                skill_version_snapshot_json=snapshot)
            with patch.object(gate, 'has_encounter_input', return_value=True), \
                 patch.object(gate, 'version_fingerprint', return_value='fp'), \
                 patch.object(gate, 'fetch_one', side_effect=[{'skill_id': 's'}, run]):
                with self.assertRaisesRegex(ValueError, 'encounter_trial_run_in_progress'):
                    gate.trial_proof(None, 's', 'v', 'r')
        message = readiness_for_publish_gate_error(ValueError('encounter_trial_run_in_progress'))['message_zh']
        self.assertIn('试跑进行中', message)
        self.assertNotIn('重新试跑', message)

    def test_every_encounter_reason_has_backend_chinese_mapping(self):
        import ast
        from pathlib import Path
        from app.services import patient_record_publish_service as gate
        from app.services.skill_normalizer.publish_gate_errors import readiness_for_publish_gate_error
        tree = ast.parse(Path(gate.__file__).read_text())
        reasons = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant)
            and isinstance(n.value, str) and n.value.startswith('encounter_trial_') and n.value not in (gate.APPROVAL_KEY, gate.APPROVAL_EVENT, 'encounter_trial_content_hash')}
        for reason in reasons:
            value = readiness_for_publish_gate_error(ValueError(reason))
            self.assertFalse('encounter_' in value['message_zh'], reason)

    def test_record_input_never_gets_chat_entry_shell(self):
        from app.services.skill_service import resolve_preferred_entry_shell
        for source in ('input_schema', 'input_schema_json'):
            import json
            schema = {'fields':[{'type':'encounter'}]}
            value = schema if source == 'input_schema' else json.dumps(schema)
            self.assertIsNone(resolve_preferred_entry_shell({'execution_profile':'general_flexible'}, {source:value}, launch_contract={'mode':'chat'}))


class ApprovalApiTests(unittest.TestCase):
    def setUp(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.deps import get_db, get_current_user
        from app.api.v1.skills import router
        from app.schemas.auth import CurrentUser
        self.actor = CurrentUser(user_id='member', role='member', display_name='合成成员', auth_method='debug', access_profile='standard')
        self.app = FastAPI()
        self.app.include_router(router, prefix='/api/v1')
        self.app.dependency_overrides[get_db] = lambda: MagicMock()
        self.app.dependency_overrides[get_current_user] = lambda: self.actor
        self.client = TestClient(self.app)

    def test_member_cannot_list_or_approve_and_admin_gets_candidate_contract(self):
        from app.schemas.auth import CurrentUser
        from app.services import patient_record_publish_service as gate
        self.assertEqual(self.client.get('/api/v1/skills/encounter-trials/pending').status_code, 403)
        self.assertEqual(self.client.post('/api/v1/skills/s/versions/v/encounter-trial-approval', json={'run_id':'r'}).status_code,403)
        self.actor = CurrentUser(user_id='admin', role='admin', display_name='合成管理员', auth_method='debug', access_profile='standard')
        item = dict(skill_id='s', version_id='v', run_id='r', skill_name='合成能力',
                    version_label=None, readiness_state='needs_check',
                    trial_created_at='2026-11-25T01:22:00Z', object_display_name='病案号 1234***')
        with patch.object(gate, 'pending_encounter_trials', return_value=[item]):
            response = self.client.get('/api/v1/skills/encounter-trials/pending')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'success': True, 'data': {'items': [item]}, 'error': None})

    def test_opening_trial_returns_chinese_reason_when_saved_record_is_unreadable(self):
        from fastapi import HTTPException
        from app.schemas.auth import CurrentUser
        from app.services import patient_record_publish_service as gate

        self.actor = CurrentUser(user_id='admin', role='admin', display_name='合成管理员',
                                 auth_method='debug', access_profile='standard')
        with patch('app.api.v1.skills.fetch_one', side_effect=[
            {'skill_id': 's'}, {'input_schema': {'fields': [{'type': 'encounter'}]}},
        ]), patch.object(gate, 'encounter_trial_readiness',
                         side_effect=HTTPException(409, 'PATIENT_RECORD_NOT_READABLE')) as check:
            response = self.client.get('/api/v1/skills/s/versions/v/encounter-trial-readiness?run_id=r')
        self.assertEqual(check.call_args.kwargs['run_id'], 'r')
        self.assertEqual(response.status_code, 409)
        reason = response.json()['detail']['publish_gate_readiness']
        self.assertIn('病历版本已不可用', reason['message_zh'])

    def test_approval_rejections_return_the_backend_chinese_error_envelope(self):
        from app.schemas.auth import CurrentUser
        from app.services import patient_record_publish_service as gate
        self.actor = CurrentUser(user_id='admin', role='admin', display_name='合成管理员', auth_method='debug', access_profile='standard')
        for exc in [ValueError('encounter_trial_version_changed'), PermissionError('encounter_trial_admin_approval_required')]:
            with patch.object(gate, 'approve_encounter_trial', side_effect=exc):
                response = self.client.post('/api/v1/skills/s/versions/v/encounter-trial-approval', json={'run_id':'r'})
            self.assertIn(response.status_code, [422,403])
            detail = response.json()['detail']['publish_gate_readiness']
            self.assertFalse('encounter_' in detail['message_zh'])


class AcceptanceSnapshotTests(unittest.TestCase):
    def test_snapshot_exports_only_metadata_and_never_generates_a_passed_record(self):
        import importlib.util
        from pathlib import Path
        from app.services import runtime_capability_catalog_service as catalog
        path = Path(__file__).resolve().parents[3] / 'scripts/acceptance/snapshot_record_acceptance.py'
        spec = importlib.util.spec_from_file_location('record_snapshot', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        data = module.snapshot(catalog.build_runtime_capability_catalog(role='admin', include_resources=False))
        self.assertEqual(len(data['entries']), 4)
        self.assertTrue(data['dependencies'])
        self.assertNotIn('records', data)
        self.assertTrue(all('status' not in binding for entry in data['entries'] for binding in entry['bindings']))


class MemberAvailabilityTests(unittest.TestCase):
    def test_template_trial_and_disabled_runtime_have_different_explanations(self):
        from app.services.skill_brief import options_from_catalog
        for reason, phrase in [(None, '尚在验收'), ('general_engine_disabled', '功能配置'),
                               ('tool_runtime_disabled', '功能配置'), ('runtime_run_permission_required', '运行权限')]:
            catalog = dict(catalog_revision='fixture', entries=[dict(id='input.encounter',
                selectable=reason is None, availability=dict(reasons=[reason] if reason else []))], templates=[])
            value = next(o for o in options_from_catalog(catalog)['objects'] if o['id']=='single')
            self.assertFalse(value['available'])
            self.assertIn(phrase, value['note'])
