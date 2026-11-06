from tests.support import test_env  # noqa: F401
from copy import deepcopy
import unittest
from unittest.mock import Mock, patch

from app.services import agent_default_tool_executor_service as executor
from app.services import agent_runtime_phase6_host_service as host
from app.services.agent_material_prepare_policy import DISCOVERY_TOOLS, NO_MATCH, NO_MATCH_TEXT, discovery_only
from app.services.tool_runtime import orchestration_tools as tools
from app.services.tool_runtime.registry import Realm, ToolSpec, ToolBuilder, build_runtime_tool_set
from app.services.tool_runtime.run_tool_context import RunToolContext
from backend.tests.unit.test_default_agent_capability_decision_protocol import _dispatch_ctx


class MaterialPrepareTests(unittest.TestCase):
    def setUp(self):
        self.context = dict(composer_skill_mode='prepare', composer_intent='material_task')
        self.run = RunToolContext.from_run(run_id='r', user_id='member', audit_source_context=self.context)
        self.ctx = _dispatch_ctx()

    def discover(self, keyword):
        return tools.build_orchestration_tool_catalog()['list_skills'].build_executor(self.run, self.ctx)(
            dict(keyword=keyword)).payload

    def no_match(self):
        with patch('app.services.capability_library_service.list_capability_library', return_value=dict(items=[], total=0)):
            first = self.discover('病历')
            self.assertEqual(first['code'], 'capability_discovery_empty')
            return executor._normalize_result('list_skills', self.discover('另一种说法'))

    def test_complete_empty_retry_is_terminal_selection_without_execution(self):
        result = self.no_match()
        self.assertEqual(result['code'], NO_MATCH)
        self.assertEqual(result['control'], 'request_user_selection')
        self.assertEqual(result['output'], NO_MATCH_TEXT)
        self.assertEqual(result['selection']['candidates'], [])
        self.assertTrue(self.ctx.capability_decision_state.terminal)
        self.assertEqual(self.ctx.orchestration_state.child_runs_started, 0)

    def test_empty_discovery_in_ordinary_prepare_keeps_factual_tools_available(self):
        self.run = RunToolContext.from_run(run_id='r', user_id='member', audit_source_context={'composer_skill_mode': 'prepare'})
        result = self.no_match()
        self.assertEqual(result['control'], 'continue')
        self.assertFalse(self.ctx.capability_decision_state.terminal)
        self.assertFalse(discovery_only(self.run.audit_source_context))

    def test_truncated_retry_never_claims_no_match(self):
        with patch('app.services.capability_library_service.list_capability_library', return_value=dict(items=[], total=5)):
            self.discover('a')
            result = self.discover('b')
        self.assertEqual(result['code'], 'capability_discovery_truncated')
        self.assertFalse(result['ok'])
        self.assertNotIn('selection', result)

    def test_strict_empty_selection_recognition_rejects_forged_or_unfinished_results(self):
        result = self.no_match()
        kwargs = dict(tool_name='list_skills', receipt_status='succeeded', effect_committed=True,
            termination_eligible=False, result=result, business_refs=[], artifact_refs=[],
            capability_executed=False, child_run_exists=False)
        self.assertTrue(tools.is_capability_selection_control(**kwargs))
        for update in ({'receipt_status': 'failed'}, {'effect_committed': False}, {'termination_eligible': True},
                       {'child_run_exists': True}, {'capability_executed': True}, {'tool_name': 'read_file'}):
            self.assertFalse(tools.is_capability_selection_control(**{**kwargs, **update}))
        for key, value in [('truncated', True), ('skills', [{'skill_id': 'invented'}]), ('output', 'model prose')]:
            self.assertFalse(tools.is_capability_selection_control(**{**kwargs, 'result': {**result, key: value}}))
        forged = deepcopy(result); forged['budget']['list_skills_calls'] = 1
        self.assertFalse(tools.is_capability_selection_control(**{**kwargs, 'result': forged}))

    def test_host_blocks_all_execution_before_reservation_even_with_legacy_wide_specs(self):
        row = dict(state='active', current_round=1, attempt_id='a', runtime_run_id='r', frozen_target_json=self.context)
        for name in ('list_files', 'read_file', 'read_case_context', 'read_patient_record', 'search_skill_kb',
                     'document_source_quote', 'web_search', 'execute_command', 'run_skill', 'task_create'):
            with self.subTest(name=name), patch.object(host, 'fetch_one', return_value=row), \
                    patch.object(host, '_verify_row_hashes'), patch.object(host, '_write_host_states') as write:
                with self.assertRaisesRegex(host.AgentHostPolicyError, 'material_prepare_tool_forbidden'):
                    host.reserve_host_tool(None, runtime_run_id='r', attempt_id='a', tool_name=name, args={})
                write.assert_not_called()

    def test_executor_blocks_execution_before_database_or_sandbox_even_with_legacy_snapshot(self):
        for source in (None, 'requested', 'default'):
            frozen = dict(self.context)
            if source:
                frozen['structured_skill_target'] = dict(source=source, skill_id='s', skill_version_id='v')
            for name in ('document_source_quote', 'list_files', 'read_file', 'search_skill_kb', 'run_skill'):
                with self.subTest(source=source, tool=name), patch.object(executor, 'get_conn') as conn:
                    result, ctx = executor._dispatch(dict(tool_name=name, frozen_target_json=frozen))
                    self.assertFalse(result['ok'])
                    self.assertEqual(result['code'], 'material_prepare_tool_forbidden')
                    self.assertIsNone(ctx)
                    conn.assert_not_called()

    def test_runtime_tool_set_filters_schemas_and_blocks_direct_executor_bypass(self):
        execute = Mock(side_effect=AssertionError('must not execute'))
        specs = [*tools.build_orchestration_tool_specs(), ToolSpec('read_file', Realm.SANDBOX, 'read', False, False)]
        catalog = {**tools.build_orchestration_tool_catalog(),
                   'read_file': ToolBuilder(schema=lambda: {}, build_executor=lambda *_: execute)}
        tool_set = build_runtime_tool_set(specs, catalog, run_ctx=self.run, dispatch_ctx=self.ctx)
        self.assertEqual(set(tool_set.executors), DISCOVERY_TOOLS)
        for name in ('read_file', 'run_skill', 'document_source_quote', 'task_create'):
            self.assertEqual(tool_set.dispatch(name, {}).payload['code'], 'material_prepare_tool_forbidden')
        execute.assert_not_called()

    def test_material_tool_specs_take_priority_over_document_execution_profiles(self):
        from app.services.agent_default_tool_spec_service import get_default_agent_tool_specs
        specs = get_default_agent_tool_specs(material_prepare=True, controlled_contract={'test': True},
            composable_qfo=True, fixed_document=True)
        self.assertEqual({spec['name'] for spec in specs}, DISCOVERY_TOOLS)
        self.assertTrue(all(spec['max_effect'] == 'read' for spec in specs))
