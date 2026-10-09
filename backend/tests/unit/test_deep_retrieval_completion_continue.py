"""Frozen Q10/Q11 model arguments; offline Host dispatch and signed receipts."""
import copy
import json
from pathlib import Path
import unittest

from app.services import agent_composable_parent_boundary_service as parent
from app.services import agent_controlled_excerpt_tool_service as tool
from app.services.agent_runtime_contracts import canonical_sha256
from backend.tests.unit import test_composable_parent_boundary as boundary_tests


class CompletionContinueTests(unittest.TestCase):
    def fixture(self, case):
        f = boundary_tests.DispatchedParentBoundaryTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        f.inv['frozen_target_json']['execution_request'] = case['user_request']
        local = copy.deepcopy(f.local)
        local.pop('parent_boundary')
        local['_host_state'].pop('parent_boundary')
        local['_host_state']['request_scope'] = case['request_scope']
        local['publication_result']['publication']['status'] = case['publication_status']
        local['_host_state_hash'] = canonical_sha256(local['_host_state'])
        f.rows = []
        f.local = parent.attach(object(), {**f.inv, 'host_current_round': 1,
                                         'invocation_id': 'first'}, local)
        f.rows = [f.row(f.local, 'first')]
        b = f.local['parent_boundary']
        projection = f.inv['host_context']
        projection['dispatched_parent_boundary_hash'] = canonical_sha256(b)
        projection['dispatched_parent_completion_token'] = b['completion_token']
        projection['context_hash'] = canonical_sha256({k: v for k, v in projection.items()
                                                       if k != 'context_hash'})
        return f

    def cases(self):
        return json.loads((Path(__file__).parents[1] / 'fixtures' /
                           'deep_retrieval_completion_continue.json').read_text())

    def test_frozen_q10_nonempty_dependencies_and_q11_empty_dependencies(self):
        for case in self.cases():
            with self.subTest(case=case['id']):
                f = self.fixture(case)
                inv = {**f.inv, 'args_json': case['args']}
                result = tool.execute_controlled_excerpt_tool(object(), inv)
                self.assertTrue(result['ok'])
                self.assertEqual('parent_uncertain', result['status'])
                self.assertTrue(result['terminal'])
                self.assertEqual('terminate', result['control'])
                self.assertEqual([], result['allowed_actions'])
                self.assertEqual('continue', result['parent_decision']['reported_decision'])
                self.assertEqual('closed_goal_replay', result['parent_decision']['host_limit_reason'])
                self.assertIn('未完成', result['parent_unfinished_status'])
                self.assertNotIn('execution_failure', result)
                self.assertNotIn('publication_result', result)
                self.assertEqual('published', f.rows[0]['result_json']['publication_result']['publication']['status'])
                self.assertEqual(result['_host_state_hash'], canonical_sha256(result['_host_state']))
                f.rows.append(f.row(result, 'decision'))
                # Restart sees a committed terminal decision; no reopened budget.
                self.assertEqual('uncertain', parent.authority(object(), inv)['value']['decision'])
                with self.assertRaisesRegex(ValueError, 'already_terminal'):
                    parent.enforce(object(), {**inv, 'args_json': {'action': 'query'}})
                # The authorization validator still rejects reopening the scope.
                with self.assertRaisesRegex(ValueError, 'closed_goal_replay'):
                    parent._evidence_request_span(f.local['parent_boundary'],
                                                 case['args']['continuation']['request_quote'])

    def test_malformed_request_binding_remains_an_execution_error(self):
        case = self.cases()[0]
        f = self.fixture(case)
        args = copy.deepcopy(case['args'])
        args['continuation']['request_quote'] = '改写后的新问题'
        with self.assertRaisesRegex(ValueError, 'request_binding_invalid'):
            tool.execute_controlled_excerpt_tool(object(), {**f.inv, 'args_json': args})

    def test_independent_evidence_still_enters_next_task_for_both_dependency_shapes(self):
        for refs in [[], ['evidence_result_1']]:
            case = {'user_request': '先查第一份资料。再查第二份资料。', 'request_scope': [0, 8],
                    'publication_status': 'published'}
            with self.subTest(refs=refs):
                f = self.fixture(case)
                args = f.args('continue', 'evidence', '再查第二份资料。', refs)
                result = tool.execute_controlled_excerpt_tool(object(), {**f.inv, 'args_json': args})
                self.assertTrue(result['ok'])
                self.assertFalse(result['terminal'])
                self.assertEqual(['query'], result['allowed_actions'])
                f.rows.append(f.row(result, 'decision'))
                inv = {**f.inv, 'invocation_id': 'next-query', 'host_current_round': 3,
                       'args_json': {'action': 'query', 'query_text': '再查第二份资料。'}}
                parent.enforce(object(), inv)
                self.assertEqual('再查第二份资料。', inv['_host_boundary_new_request'])
                self.assertEqual((8, 16), parent.approved_evidence_scope(object(), inv))


if __name__ == '__main__':
    unittest.main()
