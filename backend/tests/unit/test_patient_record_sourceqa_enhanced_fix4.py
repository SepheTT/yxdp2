"""Offline regressions for real answer segmentation and rejected review diagnostics."""
from tests.support.model_targets import exact_target
import json
from pathlib import Path
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services import document_source_limited_explanation_service as review
from app.services.patient_record_sourceqa_enhanced import Enhanced, _candidate_from_answer_body
from app.services.source_qa_contract import VERSION


REPLAYS = Path('/Users/ryan/.yxdp2/prp-sourceqa-replays')


def runtime():
    return Enhanced(frozen={'question': 'q', 'version': VERSION, 'max_input_bytes': 100000},
                    resolve_target=MagicMock(), checkpoint=MagicMock())


def unit(sid):
    return {'candidate_id': sid, 'doc_id': 'doc', 'doc_title': '病历', 'page_no': 1,
            'paragraph_id': sid, 'text': '原文', 'chunk_id': sid, 'parse_run_id': 'parse',
            'projection_id': 'projection', 'source_type': 'paragraph'}


class RealAnswerSegments(unittest.TestCase):
    def test_q10_q18_final_generated_answers_have_only_bound_review_segments(self):
        for name, expected_count, withheld_count in [('Q10', 5, 0), ('Q18', 3, 0)]:
            path = REPLAYS / f'{name}-smoke5-state.json'
            if not path.exists():
                self.skipTest('external replay is not available')
            state = json.loads(path.read_text())
            answer = next(json.loads(attempt['raw']) for attempt in reversed(state['attempts'])
                          if json.loads(attempt['raw']).get('kind') == 'answer')
            candidate = _candidate_from_answer_body(answer['body'])
            with self.subTest(name=name):
                self.assertEqual(len(candidate['segments']), expected_count)
                self.assertEqual(len(candidate['untrusted_draft_remarks']), withheld_count)
                self.assertTrue(all(segment['evidence_unit_refs'] for segment in candidate['segments']))
                self.assertLessEqual(len(candidate['segments']), review.MAX_SEGMENTS)
                self.assertEqual(''.join(segment['text'] for segment in candidate['segments']), answer['body'])
                if name == 'Q18':
                    self.assertTrue(all(len(segment['evidence_unit_refs']) <= review.MAX_EVIDENCE_REFS_PER_SEGMENT
                                        and len(segment['text']) <= review.MAX_SEGMENT_CHARS
                                        for segment in candidate['segments']))
                self.assertLessEqual(sum(len(segment['text']) for segment in candidate['segments']), review.MAX_TOTAL_CHARS)
                self.assertTrue({ref for segment in candidate['segments']
                                 for ref in segment['evidence_unit_refs']} <= set(state['sources']))
                self.assertEqual([segment['segment_id'] for segment in candidate['segments']],
                                 [f'segment-{i+1}' for i in range(expected_count)])
                rows = [{'segment_id': segment['segment_id'], 'verdict': 'supported',
                         'evidence_refs': list(segment['evidence_unit_refs'])}
                        for segment in candidate['segments']]
                self.assertEqual(len(review._validated_segment_reviews(candidate, rows)), expected_count)
                for mismatched in (rows[:-1], rows + rows[-1:]):
                    with self.assertRaisesRegex(ValueError, 'limited_explanation_review_invalid'):
                        review._validated_segment_reviews(candidate, mismatched)

    def test_uncited_paragraph_is_attached_and_ids_are_compact(self):
        candidate = _candidate_from_answer_body('标题\n\n事实[S1]\n\n总结\n\n另一事实[S2]')
        self.assertEqual([row['segment_id'] for row in candidate['segments']], ['segment-1', 'segment-2'])
        self.assertEqual([row['evidence_unit_refs'] for row in candidate['segments']], [['S1'], ['S2']])
        self.assertEqual(len(candidate['untrusted_draft_remarks']), 0)

    def test_published_body_includes_uncited_draft_text(self):
        enhanced = runtime()
        enhanced._candidate_segments = _candidate_from_answer_body('标题\n\n事实[S1]\n\n未引总结')['segments']
        enhanced._review_diagnostics = []
        enhanced.receipt['reviews'].append({'source_integrity': 'host_revalidated',
            'support_assessment': 'complete',
            'answer_support': 'direct', 'task_completeness': 'complete',
            'applicability_boundary': 'within_source_scope',
            'segment_reviews': [{'segment_id': 'segment-1', 'verdict': 'supported',
                                 'evidence_unit_refs': ['S1']}]})
        answer = enhanced.publish({'body': '标题\n\n事实[S1]\n\n未引总结', 'completeness': 'answered'})
        self.assertEqual(answer['body'], '标题\n\n事实[S1]\n\n未引总结')
        self.assertIn('标题', answer['body'])
        self.assertIn('未引总结', answer['body'])


class ReviewDiagnostics(unittest.IsolatedAsyncioTestCase):
    async def test_tool_argument_json_is_captured_verbatim_and_truncated_after_validation_failure(self):
        target = exact_target(model_name='qwen3.8-27b', qwen36_thinking_mode='disabled',
                                 qwen36_thinking_source='fixture')
        enhanced = Enhanced(frozen={'question': 'q', 'version': VERSION, 'max_input_bytes': 100000},
                            resolve_target=MagicMock(return_value=target), checkpoint=MagicMock())
        captured = {}

        async def stream(*args, **kwargs):
            payload = json.loads(kwargs['messages'][1]['content'])
            result = {'candidate_hash': payload['candidate']['candidate_hash'],
                      'evidence_hash': payload['evidence_hash'], 'support_assessment': 'complete',
                      'answer_support': 'direct', 'task_completeness': 'complete',
                      'applicability_boundary': 'within_source_scope',
                      'segment_reviews': [], 'extra': 'x' * 3500}
            captured['raw'] = json.dumps(result, ensure_ascii=False, separators=(',', ':'))
            yield SimpleNamespace(type='tool_call_delta', data={'delta': captured['raw']})
            yield SimpleNamespace(type='tool_call_done', data={
                'name': 'submit_patient_sourceqa_semantic_review', 'args': result})
            yield SimpleNamespace(type='terminal_receipt', data={'stop_reason': 'toolUse'})

        with patch('app.llm.chat_stream.stream_chat_completion_to_target', stream):
            with self.assertRaisesRegex(ValueError, 'limited_explanation_review_invalid'):
                await enhanced.assess({'body': '事实[S1]', 'source_ids': ['S1']},
                                      {'S1': unit('S1')}, time.monotonic()+10, 'semantic_review')
        step = enhanced.receipt['steps'][-1]
        self.assertEqual(step['status'], 'failed')
        self.assertEqual(step['invalid_reason'], 'review_fields_extra:extra')
        self.assertEqual(step['raw_excerpt'], captured['raw'][:3000])

    async def test_invalid_review_is_saved_on_the_review_step(self):
        for role, change, expected_reason in [
            ('semantic_review', {'segment_reviews': []}, 'segment_review_count_mismatch'),
        ]:
            enhanced = runtime()
            captured = {}

            async def fake_call(current_role, task, messages, deadline):
                payload = json.loads(messages[1]['content'])
                raw = {'candidate_hash': payload['candidate']['candidate_hash'],
                       'evidence_hash': payload['evidence_hash'], 'support_assessment': 'complete',
                       'answer_support': 'direct', 'task_completeness': 'complete',
                       'applicability_boundary': 'within_source_scope',
                       'segment_reviews': [{'segment_id': 'segment-1', 'verdict': 'supported',
                                            'evidence_refs': ['S1']}]}
                raw.update(change)
                captured['raw'] = raw
                enhanced.receipt['steps'].append({'role': current_role, 'status': 'completed'})
                enhanced._last_review_raw = json.dumps(raw, ensure_ascii=False)
                return raw

            with self.subTest(role=role), patch.object(enhanced, 'call', side_effect=fake_call):
                with self.assertRaises(ValueError):
                    await enhanced.assess({'body': '事实[S1]', 'source_ids': ['S1']},
                                          {'S1': unit('S1')}, time.monotonic()+10, role)
                step = enhanced.receipt['steps'][-1]
                self.assertEqual(step['status'], 'failed')
                self.assertEqual(step['invalid_reason'], expected_reason)
                self.assertEqual(json.loads(step['raw_excerpt']), captured['raw'])
                self.assertLessEqual(len(step['raw_excerpt']), 3000)
