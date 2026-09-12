"""F: authoritative receipt/state boundary, no external model or live DB."""
import copy
import json
from uuid import UUID
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from backend.tests.unit import test_agent_composable_completion_loop as fixtures
from app.services import agent_controlled_excerpt_tool_service as qfo
from app.services import agent_default_tool_executor_service as executor
from app.services.agent_runtime_contracts import canonical_sha256


class ComposableToolExecutionFailureTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ComposableCompletionLoopFixedTests()
        self.f.setUp()
        self.invocation = {**self.f.invocation, "args_json": {"action": "query"}}

    def failure(self, prior=None):
        with patch.object(qfo, '_prior_results', return_value=prior or []):
            return qfo.controlled_execution_failure_result(object(), self.invocation, 'agent_tool_deadline_expired')

    def row(self, result):
        return {'invocation_id': self.invocation['invocation_id'], 'receipt_id': 'receipt-1',
                'status': 'failed', 'effect_committed': False, 'error_code': 'agent_tool_deadline_expired',
                'result_json': result, 'evidence_refs': [], 'artifact_refs': []}

    def test_pending_is_not_corrupt_and_cannot_be_adopted(self):
        with self.assertRaisesRegex(qfo.AgentControlledExcerptToolError, 'agent_controlled_tool_pending'):
            qfo._prior_results(object(), self.invocation, self.f.policy,
                              rows_override=[{'status': None, 'job_state': 'running'}])

    def test_database_uuid_failure_is_json_safe_and_keeps_exact_identity(self):
        self.invocation['invocation_id'] = UUID('01a09562-ee2e-71ca-ba8a-6c787dacda6b')
        result = json.loads(json.dumps(self.failure()))
        self.assertEqual(result['execution_failure']['invocation_id'], str(self.invocation['invocation_id']))
        row = self.row(result)
        self.assertTrue(qfo._is_failed_local_task(row, self.invocation, self.f.policy))
        row['invocation_id'] = UUID('01a09562-ee2e-71ca-ba8a-6c787dacda6c')
        self.assertFalse(qfo._is_failed_local_task(row, self.invocation, self.f.policy))

    def test_settled_timeout_allows_parent_round_but_never_reopens_qfo(self):
        result = self.failure()
        row = self.row(result)
        with patch('app.services.agent_tool_causal_order_service.causally_ordered_tool_rows', return_value=[row]):
            qfo.assert_composable_local_model_round(object(), run_id=self.invocation['run_id'],
                attempt_id=self.invocation['attempt_id'], frozen_target=self.invocation['frozen_target_json'], next_round=4)
            prior = qfo._prior_results(object(), self.invocation, self.f.policy)
        self.assertFalse(result['ok'])
        self.assertEqual(result['publication_result']['publication']['status'], 'retrieval_failed')
        self.assertEqual(qfo._expected_actions(prior, self.f.policy, current_round=4), set())
        self.assertNotIn('units', result)
        self.assertNotIn('read_units', result['_host_state'])
        self.assertNotEqual(result['local_completion_reason'], 'model_stopped')

    def test_failure_cannot_erase_prior_consumption_or_deliver_late_units(self):
        result = self.failure(copy.deepcopy(self.f.prior))
        previous = self.f.prior[-1]['_host_state']['reading_budget']
        self.assertEqual(result['_host_state']['reading_budget'], previous)
        self.assertNotIn('read_units', result['_host_state'])

    def test_failed_receipt_identity_evidence_and_state_tampering_still_rejected(self):
        for field in ['attempt', 'evidence', 'state', 'published']:
            row = self.row(self.failure())
            if field == 'attempt': row['result_json']['execution_failure']['attempt_id'] = 'other'
            if field == 'evidence': row['evidence_refs'] = ['late-unit']
            if field == 'state': row['result_json']['_host_state']['reading_budget']['action_count'] += 1
            if field == 'published': row['result_json']['publication_result']['publication']['status'] = 'published'
            with self.subTest(field=field), self.assertRaisesRegex(qfo.AgentControlledExcerptToolError, 'history_invalid'):
                qfo._prior_results(object(), self.invocation, self.f.policy, rows_override=[row])

    def test_unstructured_failed_receipt_is_not_silently_ignored(self):
        with self.assertRaisesRegex(qfo.AgentControlledExcerptToolError, 'history_invalid'):
            qfo._prior_results(object(), self.invocation, self.f.policy, rows_override=[self.row({'error': 'timeout'})])

    def test_dedicated_and_unbound_paths_not_mapped_to_composable_failure(self):
        for frozen in ({}, {'controlled_publication_contract': self.f.contract}):
            self.assertIsNone(qfo.controlled_execution_failure_result(object(),
                {**self.invocation, 'frozen_target_json': frozen}, 'timeout'))

    def test_retrieval_and_embedding_use_smaller_host_deadline(self):
        context = {'controlled_retrieval_policy': {'strategy': 'existing_kb', 'semantic_external_authorized': True}}
        embedding = SimpleNamespace(vector=None, status='timeout', trace={})
        with patch.object(qfo.time, 'monotonic', return_value=100), \
             patch.object(qfo, 'get_settings', return_value=SimpleNamespace(default_agent_kb_retrieval_deadline_seconds=8)), \
             patch('app.services.default_agent_query_embedding_service.embed_default_agent_query', return_value=embedding) as call:
            kwargs, _ = qfo._controlled_retrieval_kwargs('ordinary query', context, deadline_monotonic=102)
        self.assertEqual(call.call_args.kwargs['deadline_monotonic'], 102)
        self.assertEqual(kwargs['deadline_monotonic'], 102)

    def test_expiry_never_settles_unknown_write_effect(self):
        now = datetime.now(timezone.utc)
        row = {'deadline_at': now-timedelta(seconds=1), 'replay_policy': 'never', 'tool_name': 'execute_command',
               'frozen_target_json': {'tool_specs': [{'name': 'execute_command', 'max_effect': 'artifact_write', 'replay_policy': 'never'}]}}
        with patch.object(executor, '_load_job', return_value=row) as load:
            self.assertIsNone(executor.expire_safe_read_tool(object(), invocation_id='call', now=now))
        self.assertFalse(load.call_args.kwargs['lock'])


if __name__ == '__main__':
    unittest.main()
