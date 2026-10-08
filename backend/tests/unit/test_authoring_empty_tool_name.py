"""Workflow context size and pre-execution protocol correction regressions."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
from unittest.mock import MagicMock
import unittest

from app.services.general_authoring_agent_service import AuthoringToolLoop, AuthoringTurnError, NO_TOOL_CALL_CORRECTION
from app.services.general_authoring_session_service import _workflow_v2_context_message


def response(*names):
    return {'content': '', 'tool_calls': [{'id': str(i), 'name': name, 'arguments': '{}'} for i, name in enumerate(names)],
            'raw_tool_calls': [{'id': str(i), 'type': 'function', 'function': {'name': name, 'arguments': '{}'}} for i, name in enumerate(names)]}


class EmptyToolProtocolTests(unittest.TestCase):
    def run_loop(self, replies, *, executor=None, **options):
        self.executed = []
        self.seen = []
        model = MagicMock()
        def chat(**kwargs):
            self.seen.append(deepcopy(kwargs['messages']))
            return replies[len(self.seen) - 1]
        model.chat_tools_exact.side_effect = chat
        def execute(name, args):
            self.executed.append(name)
            if executor:
                return executor(name, args)
            return {'ok': True, 'summary': 'done'}
        loop_options = {k: options.pop(k) for k in list(options) if k in {'max_tool_calls', 'max_model_rounds', 'clock', 'budget_seconds'}}
        loop = AuthoringToolLoop(llm_client=model, resolved=MagicMock(), source_context={}, **loop_options)
        return loop.run(system_prompt='s', user_message='u', tool_names=['edit', 'finalize'],
                        schemas={name: {'type': 'object', 'properties': {}, 'additionalProperties': False} for name in ('edit', 'finalize')},
                        executor=execute, finalize_tool='finalize', strict_tool_failures=True,
                        **{'protocol_correction': True, **options})

    def test_empty_missing_and_unknown_names_get_one_safe_correction(self):
        for name in ('', None, 'invented_tool'):
            with self.subTest(name=name):
                result = self.run_loop([response(name), response('edit'), response('finalize')])
                self.assertEqual(self.executed, ['edit', 'finalize'])
                self.assertEqual(result['summary'], 'done')
                # The invalid function envelope must never be sent to a provider.
                self.assertFalse(any(m.get('tool_calls') for m in self.seen[1]))
                feedback = json.loads(self.seen[1][-1]['content'])
                self.assertEqual(feedback['error'], 'invalid_tool_name')
                self.assertEqual(feedback['allowed_tools'], ['edit', 'finalize'])

    def test_unknown_batch_is_rejected_before_any_edit_or_finalize(self):
        self.run_loop([response('edit', '', 'finalize'), response('edit'), response('finalize')])
        self.assertEqual(self.executed, ['edit', 'finalize'])

    def test_a_second_unknown_name_fails_without_executor(self):
        with self.assertRaises(AuthoringTurnError) as caught:
            self.run_loop([response(''), response('invented')])
        self.assertEqual(caught.exception.reason_code, 'candidate_invalid')
        self.assertEqual(caught.exception.tool_failure['tool'], 'unknown_tool')
        self.assertEqual(self.executed, [])

    def test_prose_and_unknown_share_the_same_one_correction(self):
        prose = {'content': '', 'tool_calls': [], 'raw_tool_calls': []}
        for replies in ([prose, response('')], [response(''), prose]):
            with self.subTest(replies=replies), self.assertRaises(AuthoringTurnError):
                self.run_loop(replies)
            self.assertEqual(len(self.seen), 2)
            self.assertEqual(self.executed, [])

    def test_protocol_correction_disabled_stays_strict(self):
        with self.assertRaises(AuthoringTurnError):
            self.run_loop([response('')], protocol_correction=False)
        self.assertEqual(len(self.seen), 1)

    def test_executor_failure_after_an_edit_remains_strict(self):
        def execute(name, args):
            if self.executed.count('edit') == 2:
                raise ValueError('failed edit')
            return {'ok': True}
        with self.assertRaises(AuthoringTurnError):
            self.run_loop([response('edit', 'edit', 'finalize')], executor=execute)
        self.assertEqual(self.executed, ['edit', 'edit'])
        self.assertEqual(len(self.seen), 1)

    def test_invalid_names_consume_tool_and_round_budgets(self):
        for options in ({'max_tool_calls': 1}, {'max_model_rounds': 1}):
            with self.subTest(options=options), self.assertRaises(AuthoringTurnError) as caught:
                self.run_loop([response(''), response('finalize')], **options)
            self.assertEqual(caught.exception.reason_code, 'authoring_turn_budget_exceeded')
            self.assertEqual(self.executed, [])
        with self.assertRaises(AuthoringTurnError):
            self.run_loop([response('', '')], max_tool_calls=1)
        self.assertEqual(self.executed, [])

    def test_cancellation_after_invalid_response_prevents_correction(self):
        checks = []
        def cancel():
            checks.append(1)
            if len(checks) == 2:
                raise AuthoringTurnError('request_cancelled')
        with self.assertRaises(AuthoringTurnError) as caught:
            self.run_loop([response('')], should_continue=cancel)
        self.assertEqual(caught.exception.reason_code, 'request_cancelled')
        self.assertEqual(len(self.seen), 1)
        self.assertEqual(self.executed, [])

    def test_correction_remains_inside_wall_clock_budget(self):
        moments = iter([0, 0, 0, 0, 2])
        with self.assertRaises(AuthoringTurnError) as caught:
            self.run_loop([response('')], clock=lambda: next(moments), budget_seconds=1)
        self.assertEqual(caught.exception.reason_code, 'authoring_turn_budget_exceeded')
        self.assertEqual(self.executed, [])


class WorkflowContextTests(unittest.TestCase):
    def test_workflow_context_keeps_all_authoring_contracts_once(self):
        # Inventory size and audit metadata cannot duplicate the model context.
        skills = [{'skill_id': str(i), 'version_id': 'v', 'callable': i % 2 == 0, 'selectable': True,
                   'available': True, 'input_fields': [{'key': 'text', 'type': 'text'}]} for i in range(53)]
        node_catalog = {'nodes': [{'type': 'skill', 'config_schema': {'fields': ['skill_id']}}], 'value_ref_contract': {'scope': ['node']}}
        runtime = {'schema_version': 'runtime_capability_catalog_v2', 'catalog_revision': 'r', 'availability_scope': 'discovery only',
                   'selection_policy': {'template_required_for': []}, 'entries': [{'audit': 'x' * 300000}], 'nodes': node_catalog['nodes'],
                   'resources': {'capabilities': skills}, 'tools': [{'id': 'unrelated_skill_tool'}]}
        before = deepcopy(runtime)
        context = json.loads(_workflow_v2_context_message({'operation': 'create'}, 'build', node_catalog=node_catalog,
            skill_catalog=skills, operation_catalog={'connections': []}, runtime_catalog=runtime))
        self.assertEqual(context['available_skills'], skills)
        self.assertEqual(context['node_catalog'], node_catalog)
        self.assertEqual(context['runtime_capability_catalog'], {k: runtime[k] for k in ('schema_version', 'catalog_revision', 'availability_scope', 'selection_policy')})
        self.assertEqual(runtime, before, 'the host must retain the full validator catalog')
        self.assertLess(len(json.dumps(context)), 20000)
