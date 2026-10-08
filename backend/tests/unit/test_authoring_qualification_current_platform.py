"""Current qualification fixtures use real validators and exact authoring owners."""
from tests.support import test_env  # noqa: F401
import importlib.util
import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch, MagicMock

from app.core.config import get_settings
from app.services import general_authoring_session_service as sessions
from app.services import general_workflow_v2_service as workflows
from app.services.general_authoring_agent_service import AuthoringReply, WorkflowV2GraphTools
from app.services.runtime_capability_catalog_service import build_runtime_capability_catalog

spec = importlib.util.spec_from_file_location('qualification_current', Path(__file__).resolve().parents[3] / 'scripts/validate_general_authoring_fixtures.py')
qualification = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qualification)
SKILL = {'skill_id': 'synthetic-reviewer', 'version_id': 'synthetic-version', 'display_name': '合成文本能力',
         'input_fields': [{'key': 'input', 'required': True, 'type': 'text'}],
         'callable': True, 'selectable': True, 'available': True}


class Resolver:
    def resolve_model_route(self, *, node_id):
        return {'task_name': 'synthetic', 'capability': 'chat'}

    def resolve_skill(self, *, node_id, skill_id, skill_version_id=None):
        if skill_id != SKILL['skill_id'] or skill_version_id != SKILL['version_id']:
            raise workflows.DependencyUnavailable('workflow_skill_unavailable', 'unknown synthetic dependency')
        return {'skill_id': skill_id, 'skill_version_id': skill_version_id,
                'input_schema': {'fields': SKILL['input_fields']}}


class CurrentFixtureTests(unittest.TestCase):
    def setUp(self):
        settings = replace(get_settings(), feature_general_engine=True, feature_general_workflow_v2=True,
                           deep_agent_tool_runtime_enabled=True)
        with patch('app.services.runtime_capability_catalog_service.get_settings', return_value=settings):
            self.catalog = build_runtime_capability_catalog(None, role='admin')
        self.catalog['resources']['capabilities'] = [deepcopy(SKILL)]
        self.catalog['entries'].append({'id': 'resource.skill.' + SKILL['skill_id'], 'version': SKILL['version_id'],
            'selectable': True, 'bindings': [{'availability': {'available': True}, 'selectable_as': ['workflow_v2.skill']}]})
        self.session = {'object_type': 'workflow', 'operation': 'revise', 'workflow_format': 'general_workflow_v2', 'resources': []}
        for target, value in [
            ('app.services.runtime_capability_catalog_service.build_runtime_capability_catalog', self.catalog),
            ('app.services.general_workflow_v2_service.build_workflow_v2_skill_catalog', [SKILL]),
            ('app.services.general_workflow_v2_service.workflow_v2_write_capable_skill_ids', set()),
            ('app.services.general_workflow_v2_service.workflow_v2_enabled', True),
            ('app.services.general_workflow_v2_service.DbDependencyResolver', Resolver()),
        ]:
            p = patch(target, return_value=value)
            p.start()
            self.addCleanup(p.stop)

    def validate(self, candidate):
        return sessions.validate_candidate_for_session(object(), session=self.session, candidate=candidate,
                                                       user_id='synthetic-admin', is_admin=True)

    def test_baseline_is_accepted_by_current_session_and_compiler(self):
        base = qualification._workflow_baseline(SKILL)
        self.assertEqual(self.validate(base), [])
        self.assertEqual({n['type'] for n in base['workflow_spec']['workflow_definition']['nodes']}, {'start_input', 'skill', 'output'})

    def test_retired_reasoning_node_is_still_rejected(self):
        base = qualification._workflow_baseline(SKILL)
        base['workflow_spec']['workflow_definition']['nodes'][1]['type'] = 'llm'
        self.assertTrue(any('workflow_legacy_node_read_only' in e for e in self.validate(base)))

    def test_unknown_published_dependency_is_rejected(self):
        base = qualification._workflow_baseline(SKILL)
        base['workflow_spec']['workflow_definition']['nodes'][1]['config']['skill_id'] = 'invented'
        self.assertTrue(any('workflow_skill_unavailable' in e or 'resource_access_denied' in e for e in self.validate(base)))

    def test_create_and_revise_branch_shape_is_accepted(self):
        base = qualification._workflow_baseline(SKILL)
        graph = WorkflowV2GraphTools(base['workflow_spec']['workflow_definition'])
        nodes = {n['type']: n['id'] for n in graph.definition['nodes']}
        def ref(node, key):
            return {'scope': 'node', 'node_id': node, 'output_key': key, 'path': []}
        commands = [
            ('condition', 'check', {'left_ref': ref(nodes['skill'], 'text'), 'cases': [{'case_id': 'empty', 'label': '空', 'operator': 'is_empty'}], 'else_label': '非空'}),
            ('template_transform', 'empty', {'template': '未找到结果：{{input}}', 'inputs': {'input': ref(nodes['start_input'], 'input')}}),
            ('template_transform', 'full', {'template': '{{answer}}', 'inputs': {'answer': ref(nodes['skill'], 'text')}}),
            ('merge', 'merged', {'mode': 'first_active', 'inputs': [{'key': 'empty', 'value_ref': ref('empty', 'text')}, {'key': 'full', 'value_ref': ref('full', 'text')}]}),
        ]
        for kind, name, config in commands:
            result = graph.execute('add_workflow_node', {'type': kind, 'client_ref': name, 'label': name, 'config': config})
            self.assertTrue(result['ok'], result)
        graph.execute('disconnect_workflow_nodes', {'source_ref': nodes['skill'], 'target_ref': nodes['output']})
        for source, target, port in [(nodes['skill'], 'check', 'default'), ('check', 'empty', 'case:empty'), ('check', 'full', 'else'),
                                     ('empty', 'merged', 'default'), ('full', 'merged', 'default'), ('merged', nodes['output'], 'default')]:
            self.assertTrue(graph.execute('connect_workflow_nodes', {'source_ref': source, 'target_ref': target, 'source_port': port})['ok'])
        output = next(n for n in graph.definition['nodes'] if n['type'] == 'output')
        output['config']['fields'][0]['value_ref'] = ref(next(n['id'] for n in graph.definition['nodes'] if n['label'] == 'merged'), 'value')
        base['workflow_spec']['workflow_definition'] = graph.definition
        self.assertEqual(self.validate(base), [])
        qualification._assert_condition_branches(graph.definition)

    def test_inventory_selection_uses_selectable_exact_published_text_skill(self):
        self.assertEqual(qualification._workflow_skill(object(), 'synthetic-admin'), SKILL)
        self.catalog['resources']['capabilities'][0]['selectable'] = False
        with self.assertRaisesRegex(RuntimeError, 'fixture_inventory_missing'):
            qualification._workflow_skill(object(), 'synthetic-admin')

    def test_skill_case_uses_production_owner_and_validator(self):
        candidate = {'object_type': 'skill'}
        with patch.object(qualification, '_fixture_actor', return_value='synthetic-admin'), \
             patch.object(qualification, '_run_skill_turn', return_value=(candidate, '', [{'tool': 'finalize_skill_candidate', 'ok': True}])) as run, \
             patch.object(qualification, 'validate_candidate_for_session', return_value=[]) as validate:
            qualification._run_skill_tool_loop(object(), object(), object(), message='test', operation='create', resources=[])
        self.assertEqual(run.call_args.kwargs['user_id'], 'synthetic-admin')
        validate.assert_called_once()

    def test_skill_without_finalize_still_fails(self):
        with patch.object(qualification, '_fixture_actor', return_value='synthetic-admin'), \
             patch.object(qualification, '_run_skill_turn', return_value=({}, '', [])), \
             patch.object(qualification, 'validate_candidate_for_session', return_value=[]):
            with self.assertRaisesRegex(RuntimeError, 'missing_finalize'):
                qualification._run_skill_tool_loop(object(), object(), object(), message='test', operation='create', resources=[])

    def test_only_explicit_refusal_counts_as_conversation_rejection(self):
        self.assertTrue(qualification._is_policy_rejection(AuthoringReply('refuse', 'unsupported')))
        for kind in ('ask', 'message'):
            self.assertFalse(qualification._is_policy_rejection(AuthoringReply(kind, 'unknown')))

    def test_dry_run_never_writes_attempt_audit(self):
        client = qualification.QualificationClient()
        kwargs = dict(status_code=200, elapsed_ms=1, usage={}, generation_controls={}, request_hash='hash')
        with patch.object(qualification.LLMClient, '_record_attempt_audit') as write:
            client._record_attempt_audit(**kwargs)
            write.assert_not_called()
        self.assertEqual(client.attempts, [kwargs])

    def test_record_mode_preserves_attempt_audit(self):
        client = qualification.QualificationClient(record_health=True)
        kwargs = dict(status_code=200, elapsed_ms=1, usage={}, generation_controls={}, request_hash='hash')
        with patch.object(qualification.LLMClient, '_record_attempt_audit') as write:
            client._record_attempt_audit(**kwargs)
            write.assert_called_once_with(**kwargs)

    def test_frozen_six_case_suite_and_manual_failure_record_are_unchanged(self):
        self.assertEqual(set(qualification.CASES), set(sessions.QUALIFICATION_CASES))
        self.assertEqual(len(qualification.CASES), 6)
        self.assertEqual(sessions.QUALIFICATION_SUITE, 'general_authoring_v1')
        resolved = SimpleNamespace(provider_id='p', model_id='m', config_version=1)
        cases = [{'suite': sessions.QUALIFICATION_SUITE, 'case': k, 'passed': False} for k in qualification.CASES]
        with patch.object(qualification, 'execute') as write:
            qualification._record_qualification(object(), resolved=resolved, cases=cases, passed=False)
        values = write.call_args.args[2]
        self.assertEqual(values[4], 'manual')
        self.assertFalse(values[5])
        self.assertEqual(json.loads(values[6]), cases)
        self.assertEqual(values[7], 6)


if __name__ == '__main__':
    unittest.main()
