"""Current-task wording is redundant; source and independent-task checks remain real."""
import copy
import unittest
from unittest.mock import patch

from app.services import agent_controlled_excerpt_tool_service as tool
from app.services.agent_runtime_contracts import canonical_sha256
from backend.tests.unit import test_composable_delivery_boundary as fixtures


class ComposableRequestPartTests(unittest.TestCase):
    CASES = (
        ('用药', '请查药品说明书，再说明适应症并列出来源。', '说明适应症并列出来源'),
        ('医保收费', '请查收费政策，再说明报销条件并列出来源。', '说明报销条件并列出来源'),
        ('检查检验', '请查检验规范，再说明采样要求并列出来源。', '说明采样要求并列出来源'),
    )

    def fixture(self, request, scope=None):
        f = fixtures.DeliveryStateTransitions().fixture()
        f.invocation['frozen_target_json']['execution_request'] = request
        state = f.prior[-1]['_host_state']
        state['request_scope'] = list(scope or (0, len(request)))
        f.prior[-1]['_host_state_hash'] = canonical_sha256(state)
        return f

    def step(self, f, action, part=None, refs=None, **extra):
        args = {'action': action, **extra}
        if part is not None:
            args['request_part'] = part
        if action == 'explain':
            args['explanation_segments'] = [{'text': f.first['text'], 'evidence_refs': refs or ['unit:first']}]
            return f.step(args)
        unit = f.second
        with patch('app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates',
                   return_value=([unit], {'retrieval_status': 'complete'})):
            return f.step({**args, 'query_text': '当前任务查证'}, extra_patches={
                'revalidate_query_candidates_before_model': [unit],
                'prepare_small_document_query_read': None,
                'prepare_query_read': {'status': 'ok', 'citeable_units': [unit]},
                'issue_browse_start': {'cursor_ref': 'cursor-start', 'evidence_role': 'navigation_only',
                                       'complete_unit': False, '_host_identity': {'cursor': 'start'}},
                'read_bound_projection_availability': {'doc_id': unit['doc_id'], 'projected_unit_count': 9,
                                                       'excluded_unit_count': 2, 'whole_source_coverage_proven': False},
            })

    def test_current_task_fragment_matches_omission_for_explain_and_query(self):
        for domain, request, part in self.CASES:
            for action in ('explain', 'query'):
                with self.subTest(domain=domain, action=action):
                    f = self.fixture(request)
                    before = copy.deepcopy(f.prior[-1]['_host_state'])
                    actual = self.step(f, action, '  ' + part + '  ')
                    expected = self.step(self.fixture(request), action)
                    self.assertNotIn('protocol_error', actual)
                    self.assertEqual(action, actual['phase'])
                    self.assertEqual([0, len(request)], actual['_host_state']['request_scope'])
                    self.assertEqual(expected['_host_state']['local_task_start_index'], actual['_host_state']['local_task_start_index'])
                    self.assertEqual(before['local_start_parent_round'], actual['_host_state']['local_start_parent_round'])
                    self.assertEqual(expected['_host_state']['reading_budget'], actual['_host_state']['reading_budget'])
                    if action == 'explain':
                        self.assertEqual(expected['candidate'], actual['candidate'])
                        self.assertEqual(request, actual['reviewer_context']['question'])
                        self.assertNotIn('publication_result', actual)

    def test_outside_current_scope_is_rejected_with_actionable_details(self):
        for domain, request, part in self.CASES:
            for action in ('explain', 'query'):
                with self.subTest(domain=domain, action=action):
                    scope = [0, request.index('，')]
                    f = self.fixture(request, scope)
                    result = self.step(f, action, part)
                    self.assertEqual('protocol_error_recoverable', result['status'])
                    self.assertEqual('request_part', result['protocol_error']['details']['path'])
                    self.assertEqual('request_part_outside_current_task', result['protocol_error']['details']['reason'])
                    self.assertIn('不要填 request_part', result['protocol_error']['instruction'])
                    self.assertEqual(scope, result['_host_state']['request_scope'])
                    self.assertNotIn('publication_result', result)

    def test_fragment_not_in_request_has_a_reason(self):
        result = self.step(self.fixture(self.CASES[0][1]), 'explain', '问题中不存在的另一项工作')
        self.assertEqual('request_part_not_in_request', result['protocol_error']['details']['reason'])

    def test_in_scope_fragment_does_not_bypass_source_reference_check(self):
        _, request, part = self.CASES[0]
        result = self.step(self.fixture(request), 'explain', part, refs=['unit:not-issued'])
        self.assertEqual('agent_controlled_candidate_ref_not_issued', result['protocol_error']['code'])
        self.assertNotIn('publication_result', result)

    def test_overlapping_completed_part_cannot_grant_a_new_task(self):
        first, second = '请查第一项规则。', '再解释第二项规则。'
        f = self.fixture(first + second, [0, len(first)])
        published = fixtures.DeliveryStateTransitions().review(f, fixtures.DeliveryStateTransitions().explain(f))
        prior_scope = published['_host_state']['request_scope']
        result = self.step(f, 'explain', first[2:] + second[:4])
        self.assertEqual('request_part_outside_current_task', result['protocol_error']['details']['reason'])
        self.assertEqual(prior_scope, result['_host_state']['request_scope'])
        self.assertEqual(published['_host_state']['local_start_parent_round'], result['_host_state']['local_start_parent_round'])

    def test_unknown_argument_names_report_received_and_allowed_fields(self):
        with self.assertRaises(tool.AgentControlledExcerptToolError) as caught:
            tool._validate_args({'action': 'query', 'unexpected': True}, {'query'}, typed_action_fields=True)
        self.assertEqual('args', caught.exception.details['path'])
        self.assertEqual(['action', 'unexpected'], caught.exception.details['received_fields'])
        self.assertIn('action', caught.exception.details['allowed_fields'])
        self.assertNotIn('unexpected', caught.exception.details['allowed_fields'])


if __name__ == '__main__':
    unittest.main()
