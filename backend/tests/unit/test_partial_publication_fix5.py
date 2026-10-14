"""Fix5: mixed evidence publishes only the safe, clearly labeled text."""
import json
import time
import unittest
from unittest.mock import MagicMock, patch

from app.services import document_source_limited_explanation_service as review
from app.services.patient_record_sourceqa_enhanced import Enhanced, _output_tool
from backend.tests.unit.test_patient_record_sourceqa_enhanced_runtime import unit
from backend.tests.unit import test_document_source_limited_explanation_service as fixtures
from backend.tests.unit.test_document_source_quote_publication_service import _bound_context


class MixedPublication(unittest.TestCase):
    def checked(self, verdicts, support='partial', boundary='within_source_scope'):
        return dict(reviewer_kind='isolated_same_route_semantic_review',
                    source_integrity='host_revalidated', support_assessment=support,
                    answer_support='direct', task_completeness='complete',
                    applicability_boundary=boundary,
                    segment_reviews=[dict(segment_id=f'segment-{i}', verdict=verdict,
                                          evidence_unit_refs=['S1'])
                                     for i, verdict in enumerate(verdicts, 1)])

    def test_q10_shape_keeps_unsupported_and_labels_it(self):
        checked = self.checked(['supported'] * 3 + ['unsupported', 'supported'])
        self.assertEqual(review.review_publication_outcome(checked), 'published_with_notice')
        issues = review.publication_issues(checked, [{'segment_id': 'segment-4',
            'message': '氢化泼尼松仅见于备注栏', 'missing_evidence': '麻醉中用药原文'}])
        segments = [dict(segment_id=f'segment-{i}', text=f'正文{i}') for i in range(1, 6)]
        body = review._publication_body_segments(segments, issues)
        self.assertIn('正文4', body)
        self.assertIn('正文4\n\n【未经核实：氢化泼尼松仅见于备注栏', body)
        self.assertEqual(body.count('【未经核实：'), 1)

    def test_conflict_is_removed_and_listed(self):
        checked = self.checked(['supported', 'conflict'])
        self.assertEqual(review.review_publication_outcome(checked), 'published_with_notice')
        issues = review.publication_issues(checked, [{'segment_id': 'segment-2',
            'message': '与原文相反', 'missing_evidence': '原文'}])
        body = review._publication_body_segments([
            {'segment_id': 'segment-1', 'text': '正确内容'},
            {'segment_id': 'segment-2', 'text': '矛盾内容'}], issues)
        self.assertNotIn('矛盾内容', body)
        self.assertIn('与原文矛盾，未显示：与原文相反', body)
        self.assertEqual(review.review_publication_outcome(self.checked(['conflict'] * 2)), 'withheld')

    def test_whole_unit_vetoes(self):
        for support, boundary in [('unsupported', 'within_source_scope'),
                                  ('conflict', 'within_source_scope'),
                                  ('partial', 'overreaches_source_scope')]:
            self.assertEqual(review.review_publication_outcome(
                self.checked(['supported', 'unsupported'], support, boundary)), 'withheld')
        self.assertEqual(review.review_publication_outcome({}), 'withheld')
        self.assertEqual(review.review_publication_outcome(self.checked(['supported'] * 2, 'complete')), 'verified')

    def test_mainline_publication_replay_keeps_original_segment_ids(self):
        fixture = fixtures.LimitedExplanationFixedEvidenceTests()
        _, units = fixture._candidate()
        candidate = review.build_explanation_candidate(question='q', segments=[
            {'text': '正确第一段', 'evidence_refs': ['unit-1']},
            {'text': '矛盾第二段', 'evidence_refs': ['unit-2']},
            {'text': '正确第三段', 'evidence_refs': ['unit-1']}], read_units=units)
        issued, raw = fixture._review_v3(candidate, units, support='partial')
        raw['segment_reviews'] = [
            {'segment_id': 'segment-1', 'verdict': 'supported', 'evidence_refs': ['unit-1']},
            {'segment_id': 'segment-2', 'verdict': 'conflict', 'evidence_refs': []},
            {'segment_id': 'segment-3', 'verdict': 'supported', 'evidence_refs': ['unit-1']}]
        result = review.build_limited_explanation_result(
            context=_bound_context(), candidate=candidate, review=raw,
            selected_candidates=units, candidate_count=len(units), reading_trace={},
            review_context=issued, diagnostics=[{'segment_id': 'segment-2',
                'message': '与原文相反', 'missing_evidence': '原文'}])
        publication = result['publication']
        self.assertEqual([row['segment_id'] for row in publication['segments']], ['segment-1', 'segment-3'])
        self.assertNotIn('矛盾第二段', publication['body_markdown'])
        self.assertIn('与原文矛盾，未显示：与原文相反', publication['body_markdown'])
        review.validate_limited_explanation_publication(publication, context=_bound_context())


class ServerHashBinding(unittest.IsolatedAsyncioTestCase):
    async def test_patient_q10_five_segments_and_conflict_retained(self):
        enhanced = Enhanced(frozen={'max_input_bytes': 96000}, resolve_target=MagicMock(), checkpoint=MagicMock())
        enhanced._candidate_segments = [dict(segment_id=f'segment-{i}', text=f'正文{i}\n\n')
                                        for i in range(1, 6)]
        enhanced._review_diagnostics = [{'segment_id': 'segment-4',
            'message': '氢化泼尼松仅见于备注栏', 'missing_evidence': '麻醉中用药原文'}]
        checked = MixedPublication().checked(['supported'] * 3 + ['unsupported', 'supported'])
        enhanced.receipt['reviews'].append(checked)
        published = enhanced.publish({'body': '原答案', 'completeness': 'answered'})
        self.assertIn('正文4\n\n【未经核实：氢化泼尼松仅见于备注栏】', published['body'])
        self.assertEqual(len(enhanced.receipt['answer_segments']), 5)
        checked['segment_reviews'][3]['verdict'] = 'conflict'
        published = enhanced.publish({'body': '原答案', 'completeness': 'answered'})
        self.assertIn('正文4', published['body'])
        self.assertEqual([row['segment_id'] for row in enhanced.receipt['answer_segments']],
                         ['segment-1', 'segment-2', 'segment-3', 'segment-4', 'segment-5'])
        self.assertEqual(enhanced.receipt['publication_issues'][-1]['verdict'], 'conflict')
        self.assertEqual(enhanced.receipt['publication_issues'][-1]['reason'], '氢化泼尼松仅见于备注栏')

    async def test_wrong_or_missing_model_hashes_are_ignored(self):
        required = _output_tool('semantic_review')[0]['function']['parameters']['required']
        self.assertNotIn('candidate_hash', required)
        self.assertNotIn('evidence_hash', required)
        for hash_fields in ({'candidate_hash': 'sha256:wrong', 'evidence_hash': 'sha256:wrong'}, {}):
            enhanced = Enhanced(frozen={'question': 'q', 'version': 'source-qa/v2', 'max_input_bytes': 96000},
                                resolve_target=MagicMock(), checkpoint=MagicMock())
            async def fake_call(role, task, messages, deadline):
                payload = json.loads(messages[1]['content'])
                enhanced._sent = payload
                return dict(**hash_fields, support_assessment='complete', answer_support='direct',
                    task_completeness='complete', applicability_boundary='within_source_scope',
                    segment_reviews=[{'segment_id': s['segment_id'], 'verdict': 'supported',
                                      'evidence_refs': ['S1']} for s in payload['candidate']['segments']])
            with patch.object(enhanced, 'call', side_effect=fake_call):
                self.assertTrue(await enhanced.assess({'body': '事实[S1]', 'source_ids': ['S1']},
                                                       {'S1': unit('S1')}, time.monotonic()+10, 'semantic_review'))
            checked = enhanced.receipt['reviews'][-1]
            self.assertEqual(checked['candidate_hash'], enhanced._sent['candidate']['candidate_hash'])
            self.assertEqual(checked['evidence_hash'], enhanced._sent['evidence_hash'])


class SegmentVerdictNormalization(unittest.IsolatedAsyncioTestCase):
    async def test_segment_partial_is_treated_as_unverified_not_supported(self):
        # Real Q10 (2026-09-29): qwen returned verdict "partial" for one segment
        # despite the schema enum; it must become "unknown", never "supported".
        enhanced = Enhanced(frozen={'question': 'q', 'version': 'source-qa/v2', 'max_input_bytes': 96000},
                            resolve_target=MagicMock(), checkpoint=MagicMock())
        async def fake_call(role, task, messages, deadline):
            payload = json.loads(messages[1]['content'])
            return dict(support_assessment='partial', answer_support='direct',
                task_completeness='complete', applicability_boundary='within_source_scope',
                segment_reviews=[{'segment_id': s['segment_id'], 'verdict': 'partial',
                                  'evidence_refs': ['S1']} for s in payload['candidate']['segments']])
        with patch.object(enhanced, 'call', side_effect=fake_call):
            verified = await enhanced.assess({'body': '事实[S1]', 'source_ids': ['S1']},
                                             {'S1': unit('S1')}, time.monotonic()+10, 'semantic_review')
        self.assertFalse(verified)
        checked = enhanced.receipt['reviews'][-1]
        self.assertEqual([row['verdict'] for row in checked['segment_reviews']], ['unknown'])
        self.assertEqual(review.review_publication_outcome(checked), 'withheld')
        self.assertEqual(enhanced.receipt['verdict_normalizations'],
                         [{'role': 'semantic_review', 'partial_to_unknown': ['segment-1']}])


class TaskCompletenessDerivation(unittest.IsolatedAsyncioTestCase):
    async def test_task_completeness_is_derived_from_answer_support(self):
        # Real Q10/Q13 (2026-09-29): answer_support=partial with task_completeness=complete.
        enhanced = Enhanced(frozen={'question': 'q', 'version': 'source-qa/v2', 'max_input_bytes': 96000},
                            resolve_target=MagicMock(), checkpoint=MagicMock())
        async def fake_call(role, task, messages, deadline):
            payload = json.loads(messages[1]['content'])
            return dict(support_assessment='partial', answer_support='partial',
                task_completeness='complete', applicability_boundary='within_source_scope',
                segment_reviews=[{'segment_id': s['segment_id'], 'verdict': 'supported',
                                  'evidence_refs': ['S1']} for s in payload['candidate']['segments']])
        with patch.object(enhanced, 'call', side_effect=fake_call):
            await enhanced.assess({'body': '事实[S1]', 'source_ids': ['S1']},
                                  {'S1': unit('S1')}, time.monotonic()+10, 'semantic_review')
        checked = enhanced.receipt['reviews'][-1]
        self.assertEqual(checked['task_completeness'], 'partial')
        self.assertEqual(enhanced.receipt['verdict_normalizations'],
                         [{'role': 'semantic_review', 'task_completeness': ['complete', 'partial']}])
