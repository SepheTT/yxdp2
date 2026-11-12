"""A large authorized source directory must not become a model error message."""
import copy
from datetime import datetime, timezone
import json
import hashlib
import unittest
from unittest.mock import patch

from backend.tests.unit import test_composable_tool_execution_failure as fixtures
from app.services import agent_controlled_excerpt_tool_service as qfo
from app.services.agent_runtime_contracts import canonical_sha256
from app.services.agent_tool_gateway_service import _receipt_payload
from app.services.agent_default_tool_executor_service import _safe_dispatch_error_code
from app.services.document_source_quote_publication_service import SCOPE_CONTEXT_TYPE
from app.services.agent_tool_result_projection_service import (
    MODEL_TOOL_RESULT_MAX_CHARS, project_document_source_failure_for_model,
)


def public_text(result):
    return json.dumps({k: v for k, v in result.items() if not k.startswith('_host_')},
                      ensure_ascii=False, separators=(',', ':'))


class ToolResultSizeCapTests(unittest.TestCase):
    def test_wrong_publication_only_verdict_keeps_the_existing_read_workset(self):
        f = fixtures.ComposableToolExecutionFailureTests()
        f.setUp()
        original_prior = copy.deepcopy(f.f.prior)
        inv = copy.deepcopy(f.invocation)
        inv['host_current_round'] = 3
        row = {'status': 'succeeded', 'effect_committed': True, 'result_json': f.f.prior[0]}
        inv['_test_prior_tool_rows'] = [row]
        with patch.object(qfo, '_completion_preflight_secret', return_value=b'offline-test-secret'):
            preflight = qfo.composable_completion_preflight_context(
                run_id=inv['run_id'], attempt_id=inv['attempt_id'],
                frozen_target=inv['frozen_target_json'], candidate_text='结果已发布。',
                candidate_text_hash=hashlib.sha256('结果已发布。'.encode()).hexdigest(),
                current_round=2, tool_rows=[])
            inv['args_json'] = {'action': 'completion_review',
                                'completion_token': preflight['review_context']['completion_token'],
                                'evidence_requirement': 'publication_only'}
            with patch.object(qfo, 'fetch_one', return_value={'response_json': {
                    'composable_completion_preflight': preflight['_host_preflight_state']}}):
                result = qfo.execute_controlled_excerpt_tool(object(), inv)
        self.assertFalse(result['terminal'])
        self.assertEqual(f.f.prior[0]['units'], result['units'])
        self.assertIn('explain', result['allowed_actions'])
        self.assertNotIn('qfo_closed_for_parent_turn', result)
        self.assertEqual(original_prior, f.f.prior)

    def test_dispatch_keeps_typed_safe_code_without_exception_content(self):
        code = 'agent_composable_completion_review_binding_invalid'
        self.assertEqual(code, _safe_dispatch_error_code(qfo.AgentControlledExcerptToolError(code)))
        self.assertEqual('AgentControlledExcerptToolError', _safe_dispatch_error_code(
            qfo.AgentControlledExcerptToolError('secret key=https://example.invalid/private\nsource body')))
        self.assertEqual('ValueError', _safe_dispatch_error_code(ValueError('private source text')))

    def test_completion_review_failure_with_large_scope_is_bounded_on_every_receipt_read(self):
        f = fixtures.ComposableToolExecutionFailureTests()
        f.setUp()
        inv = copy.deepcopy(f.invocation)
        contract = inv['frozen_target_json']['composable_qfo_contract']
        original_doc = contract['document_context']
        contract['document_context'] = {'context_type': SCOPE_CONTEXT_TYPE, 'documents': []}
        contract['document_context']['documents'] = [
            {**original_doc, 'source_document_id': f'doc-{n}', 'document_title': f'公开资料-{n}'}
            for n in range(1500)
        ]
        inv['frozen_target_json']['composable_qfo_contract_hash'] = canonical_sha256(contract)
        for requirement in ('publication_only', 'not_required'):
            inv['args_json'] = dict(action='completion_review', completion_token='invalid',
                                    delivery_coverage='complete', evidence_requirement=requirement)
            with patch.object(qfo, '_prior_results', return_value=[]):
                failed = qfo.controlled_execution_failure_result(object(), inv, 'AgentControlledExcerptToolError')
            self.assertGreater(len(public_text(failed)), MODEL_TOOL_RESULT_MAX_CHARS)
            original = copy.deepcopy(failed)
            row = dict(receipt_id='tool_receipt_1', invocation_id='01a09562-ee2e-71ca-ba8a-6c787dacda6b', tool_name='document_source_quote',
                       args_hash='a' * 64, status='failed', replay_policy='safe',
                       effect_committed=False, termination_eligible=False, result_json=failed,
                       error_code='AgentControlledExcerptToolError', error_message_safe='failed',
                       business_refs=[], evidence_refs=[], artifact_refs=[], created_at=datetime.now(timezone.utc))
            for _ in range(2):  # Immediate response and replay use the same projection.
                projected = _receipt_payload(row)['result']
                self.assertLess(len(public_text(projected)), MODEL_TOOL_RESULT_MAX_CHARS)
                self.assertNotIn('publication_result', projected)
                self.assertEqual([], projected['allowed_actions'])
                self.assertTrue(projected['qfo_closed_for_parent_turn'])
                self.assertIn('缩小问题', projected['result_size_limit']['instruction'])
                self.assertIn('read_ref/next_cursor', projected['result_size_limit']['instruction'])
                self.assertEqual(original['_host_state_hash'], projected['_host_state_hash'])
                self.assertEqual(original, failed)

    def test_normal_result_and_unrelated_tool_are_unchanged(self):
        for value in ({'ok': True, 'units': [{'text': '已读原文'}], 'next_cursor': {'read_ref': 'issued'}},
                      {'ok': False, 'publication_result': {'publication': {'status': 'retrieval_failed'}}}):
            self.assertIs(value, project_document_source_failure_for_model('document_source_quote', value))
        unrelated = {'ok': False, 'publication_result': {'text': '中' * 300000}}
        self.assertIs(unrelated, project_document_source_failure_for_model('other_tool', unrelated))

    def test_oversized_published_evidence_is_not_rewritten_as_failure(self):
        value = {'ok': True, 'publication_result': {'publication': {'status': 'published', 'text': '中' * 300000}}}
        self.assertIs(value, project_document_source_failure_for_model('document_source_quote', value))
