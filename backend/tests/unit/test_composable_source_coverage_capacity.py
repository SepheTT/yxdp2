"""Constructed large KB scopes: capacity, reading semantics and receipt binding.

No retrieval/provider calls; these do not establish medical answer quality.
"""
import copy
import json
import unittest
from unittest.mock import patch

from app.services import agent_composable_delivery_service as delivery
from app.services import agent_composable_parent_boundary_service as parent
from app.services import agent_controlled_excerpt_tool_service as tool
from app.services import document_evidence_presentation_service as presentation
from app.services import document_source_limited_explanation_service as explanation
from app.services.agent_runtime_contracts import canonical_sha256
from app.services.document_source_quote_publication_service import (
    SCOPE_CONTEXT_TYPE, bind_controlled_excerpt_publication,
    validate_controlled_excerpt_result_for_commit,
)
from app.services.document_source_reading_service import ReadingBudget


def size(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))


def original_coverage(state, requirement):
    """Pre-fix coverage wire, including the original unique-unit count rule."""
    coverage = delivery.source_coverage(state, delivery_requirement=requirement)
    coverage.pop('unread_sources_summary', None)
    coverage['sources'] = []
    for availability in state['source_availability']:
        reads = {str(u.get('chunk_id') or u.get('source_unit_id') or u.get('candidate_id'))
                 for u in state['read_units'] if u.get('doc_id') == availability['doc_id']}
        coverage['sources'].append({**availability, 'read_unit_count': len(reads),
            'unread_projected_unit_count': max(0, availability['projected_unit_count'] - len(reads))})
    coverage['bounded_read_result_text'] = delivery.bounded_read_result_text(coverage)
    return coverage


class SourceCoverageCapacityTests(unittest.TestCase):
    def fixture(self, count, status_policy='host-owned-notice/v2'):
        from backend.tests.unit.test_composable_delivery_boundary import DeliveryStateTransitions
        f = DeliveryStateTransitions().fixture()
        requirement = {**f.contract['document_context']['delivery_requirement'],
                       'bounded_status_policy': status_policy}
        documents = [f.base.context]
        for index in range(1, count):
            documents.append(bind_controlled_excerpt_publication({**f.base.context,
                'source_document_id': f'unread-{index:04d}', 'document_title': f'未读资料{index:04d}.pdf'}))
        f.base.context = bind_controlled_excerpt_publication({
            'context_type': SCOPE_CONTEXT_TYPE, 'scope_kind': 'knowledge_base',
            'documents': documents, 'delivery_requirement': requirement})
        f.contract['document_context'] = f.base.context
        f.invocation['frozen_target_json']['composable_qfo_contract_hash'] = canonical_sha256(f.contract)
        state = f.prior[0]['_host_state']
        state['source_availability'] = [{
            'schema_version': 'bound-projection-availability/v1',
            'doc_id': doc['source_document_id'], 'active_parse_run_id': doc['parse_run_id'],
            'active_projection_id': doc['retrieval_projection_id'],
            'projected_unit_count': 12, 'excluded_unit_count': 2, 'unresolved_projected_unit_count': 1,
            'excluded_page_numbers': [7, 9], 'receipt_hash': 'a' * 64,
            'whole_source_coverage_proven': False, 'evidence_role': 'availability_only',
            'instruction': 'Excluded pages are absent from this fixed retrieval projection. '
                           'This is not proof of absence in the document. ' * 4,
        } for doc in documents]
        f.prior[0]['_host_state_hash'] = canonical_sha256(state)
        return f, state, requirement

    def review_context(self, f, state, coverage):
        candidate = explanation.build_explanation_candidate(question='请说明两个步骤。',
            segments=[{'text': f.first['text'], 'evidence_refs': ['unit:first']}],
            read_units=state['read_units'], source_coverage=coverage)
        return explanation.build_isolated_review_context(context=f.base.context,
            question='请说明两个步骤。', candidate=candidate, read_units=state['read_units'],
            revision_index=0, include_read_workset=True,
            tool_contract_version=f.policy['tool_contract_version'], source_coverage=coverage)

    def test_large_scope_review_and_wire_size_are_bounded_by_reading(self):
        measurements = []
        for count in (50, 500, 917):
            f, state, requirement = self.fixture(count)
            before = copy.deepcopy(state)
            coverage = delivery.source_coverage(state, delivery_requirement=requirement)
            old = original_coverage(state, requirement)
            self.assertEqual(old['bounded_read_result_text'], coverage['bounded_read_result_text'])
            self.assertIn('1 份资料中的 1 个完整资料单元', coverage['bounded_read_result_text'])
            self.assertEqual([f.first['doc_id']], [s['doc_id'] for s in coverage['sources']])
            self.assertEqual(count - 1, coverage['unread_sources_summary']['source_count'])
            self.assertEqual(12 * (count - 1), coverage['unread_sources_summary']['projected_unit_count'])
            self.assertEqual(2 * (count - 1), coverage['unread_sources_summary']['excluded_unit_count'])
            self.assertEqual(count - 1, coverage['unread_sources_summary']['unresolved_projected_unit_count'])
            review = self.review_context(f, state, coverage)
            for key in ('evidence', 'evidence_model_view'):
                self.assertEqual(1, len(review[key]['documents']))
                self.assertEqual(coverage, review[key]['source_coverage'])
            wire = explanation.project_isolated_review_model_request(review)
            reserve = tool._maximum_reviewer_input_bytes(invocation=f.invocation,
                context=f.base.context, host_state=state, projection=f.invocation['host_context'], policy=f.policy)
            self.assertLess(reserve, 130_000)
            self.assertLess(size(review), 60_000)
            measurements.append((size(review), size(wire), reserve))
            self.assertEqual(before, state)
        for column in zip(*measurements):
            self.assertLess(max(column) - min(column), 1000)

    def test_small_scopes_keep_entire_context_and_hashes_identical(self):
        for count in (1, 3, 8):
            for status_policy in ('host-owned-notice/v2', 'host-bounded-status/v1'):
                f, state, requirement = self.fixture(count, status_policy)
                old = original_coverage(state, requirement)
                coverage = delivery.source_coverage(state, delivery_requirement=requirement)
                self.assertEqual(old, coverage)
                self.assertEqual(self.review_context(f, state, old), self.review_context(f, state, coverage))

    def test_read_counts_deduplicate_units_per_document_and_include_uncited_reads(self):
        f, state, requirement = self.fixture(500)
        state['read_units'] += [copy.deepcopy(f.first),
            {'doc_id': f.first['doc_id'], 'source_unit_id': 'another'},
            {'doc_id': 'unread-0499', 'candidate_id': 'unit:uncited'}]
        coverage = delivery.source_coverage(state, delivery_requirement=requirement)
        self.assertEqual([2, 1], [s['read_unit_count'] for s in coverage['sources']])
        self.assertEqual(498, coverage['unread_sources_summary']['source_count'])
        self.assertEqual(original_coverage(state, requirement)['bounded_read_result_text'],
                         coverage['bounded_read_result_text'])

    def test_zero_reads_known_availability_is_distinct_from_unknown(self):
        _, state, requirement = self.fixture(500)
        state['read_units'] = []
        coverage = delivery.source_coverage(state, delivery_requirement=requirement)
        self.assertEqual([], coverage['sources'])
        self.assertTrue(coverage['availability_known'])
        self.assertFalse(coverage['whole_source_coverage_proven'])
        self.assertEqual(500, coverage['unread_sources_summary']['source_count'])
        self.assertEqual(original_coverage(state, requirement)['bounded_read_result_text'],
                         coverage['bounded_read_result_text'])
        unknown = delivery.source_coverage({'read_units': []})
        self.assertFalse(unknown['availability_known'])
        self.assertNotIn('unread_sources_summary', unknown)
        self.assertIn('未核实', coverage['bounded_read_result_text'])
        self.assertIn('Excluded or unread ranges can contain the answer', coverage['policy'])

    def test_generator_compacts_full_or_already_filtered_availability_including_zero_reads(self):
        for read in (True, False):
            _, state, requirement = self.fixture(500)
            if not read:
                state['read_units'] = []
            coverage = delivery.source_coverage(state, delivery_requirement=requirement)
            original = copy.deepcopy(state)
            for availability in (state['source_availability'], delivery.model_source_availability(state)):
                payload = {'source_availability': availability, 'source_coverage': coverage}
                view = presentation.generator_view(payload)
                self.assertNotIn('source_availability', view)
                self.assertLess(size(view), 5000)
                self.assertEqual(coverage, view['source_coverage'])
                self.assertEqual(view, presentation.generator_view(view))
            self.assertEqual(original, state)

    def test_query_budget_preserves_explain_and_does_not_expose_full_availability(self):
        for presented in (False, True):
            f, state, _ = self.fixture(917)
            policy = {**f.policy, 'evidence_presentation': presented,
                      'evidence_presentation_version': presentation.CURRENT_VERSION}
            if presented:
                f.base.context[presentation.CONTEXT_KEY] = presentation.CURRENT_VERSION
            result = tool._budgeted_result(object(), invocation=f.invocation,
                context=f.base.context, prior=[], budget=ReadingBudget(48_000, 12, action_count=1),
                policy=policy, phase='query', status='ok', allowed_actions=[], host_state=state)
            self.assertIn('explain', result['allowed_actions'])
            self.assertNotIn('publication_result', result)
            self.assertEqual(917, len(result['_host_state']['source_availability']))
            if 'source_availability' in result:
                self.assertEqual(1, len(result['source_availability']))
            public = {k: v for k, v in result.items() if not k.startswith('_')}
            self.assertLess(size(public), 40_000)

    def test_large_scope_host_notice_binding_survives_publish_and_commit(self):
        from backend.tests.unit.test_composable_delivery_boundary import DeliveryStateTransitions
        f, _, _ = self.fixture(500)
        transitions = DeliveryStateTransitions()
        draft = transitions.explain(f)
        coverage = draft['reviewer_context']['evidence']['source_coverage']
        self.assertEqual(coverage, draft['candidate']['host_notice']['coverage'])
        explanation._host_notice(draft['candidate'], coverage)
        changed = copy.deepcopy(coverage)
        changed['unread_sources_summary']['source_count'] -= 1
        with self.assertRaisesRegex(ValueError, 'host_notice_invalid'):
            explanation._host_notice(draft['candidate'], changed)
        result = transitions.review(f, draft)
        publication = result['publication_result']['publication']
        self.assertEqual('published', publication['status'])
        self.assertEqual(draft['candidate']['host_notice'], publication['host_notice'])
        validate_controlled_excerpt_result_for_commit(result['publication_result'], context=f.base.context)

    def test_large_scope_host_status_binding_and_whole_source_absence_guard(self):
        f, state, requirement = self.fixture(500, 'host-bounded-status/v1')
        coverage = delivery.source_coverage(state, delivery_requirement=requirement)
        candidate = explanation.build_explanation_candidate(question='请说明两个步骤。',
            segments=[{'text': f.first['text'], 'evidence_refs': ['unit:first']},
                      {'text': coverage['bounded_read_result_text'], 'evidence_refs': []}],
            read_units=state['read_units'], source_coverage=coverage)
        review = explanation.build_isolated_review_context(context=f.base.context,
            question='请说明两个步骤。', candidate=candidate, read_units=state['read_units'],
            revision_index=0, include_read_workset=True,
            tool_contract_version=f.policy['tool_contract_version'], source_coverage=coverage)
        explanation.project_isolated_review_model_request(review)
        explanation._host_status_binding(candidate, coverage)
        changed = copy.deepcopy(coverage)
        changed['unread_sources_summary']['projected_unit_count'] -= 1
        with self.assertRaisesRegex(ValueError, 'host_status_invalid'):
            explanation._host_status_binding(candidate, changed)
        args = {'answer_support': 'partial', 'applicability_boundary': 'within_source_scope',
                'segment_verdicts': ['supported', 'supported'],
                'segment_support_bases': ['source_text', 'bounded_read_result']}
        explanation.bind_review_decisions(review, args, dispatched_review_context_hash=review['review_context_hash'])
        args['segment_support_bases'][0] = 'whole_source_coverage'
        with self.assertRaises(ValueError):
            explanation.bind_review_decisions(review, args, dispatched_review_context_hash=review['review_context_hash'])

    def test_large_scope_rejection_keeps_revision_and_fresh_review_available(self):
        from backend.tests.unit.test_composable_delivery_boundary import DeliveryStateTransitions
        f, _, _ = self.fixture(500)
        transitions = DeliveryStateTransitions()
        draft = transitions.explain(f)
        rejected = transitions.review(f, draft, verdict='unknown')
        self.assertIn('revise', rejected['allowed_actions'])
        self.assertEqual(1, len(rejected['source_coverage']['sources']))
        revised = f.step({'action': 'revise', 'base_candidate_hash': draft['candidate']['candidate_hash'],
            'explanation_segments': [{'text': f.first['text'], 'evidence_refs': ['unit:first']}]})
        self.assertIn('review', revised['allowed_actions'])
        self.assertNotEqual(draft['candidate']['candidate_hash'], revised['candidate']['candidate_hash'])
        self.assertEqual(499, revised['reviewer_context']['evidence']['source_coverage']['unread_sources_summary']['source_count'])
        self.assertEqual('published', transitions.review(f, revised)['publication_result']['publication']['status'])

    def test_parent_receipt_summarizes_full_host_availability(self):
        f, state, _ = self.fixture(500)
        invocation = {**f.invocation, 'host_current_round': 2}
        invocation['frozen_target_json'].update(composable_parent_boundary_version=parent.VERSION,
            composable_parent_runtime_contract={'max_model_attempts': 48})
        local = {'phase': 'review', 'status': 'success', 'local_completion': True,
                 '_host_state': state, '_host_state_hash': canonical_sha256(state)}
        with patch.object(parent, '_rows', return_value=[]), patch.object(parent, 'fetch_all', return_value=[]), \
                patch.object(tool, '_completion_preflight_secret', return_value=b'offline-coverage-test'):
            result = parent.attach(object(), invocation, local)
            boundary = result['parent_boundary']
            self.assertEqual(1, len(boundary['completed_results'][0]['source_scope']))
            self.assertEqual(499, boundary['completed_results'][0]['unread_sources_summary']['source_count'])
            self.assertLess(size(boundary), 7000)
            self.assertTrue(tool._verify_completion_preflight(boundary['completion_token'],
                {k: v for k, v in boundary.items() if k != 'completion_token'}))
            self.assertEqual(canonical_sha256(result['_host_state']), result['_host_state_hash'])
