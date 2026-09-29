import json
import time
import unittest
from unittest.mock import AsyncMock, patch
from backend.tests.unit.test_patient_record_sourceqa_enhanced_fix4 import runtime, unit
from app.services.patient_record_sourceqa_enhanced import _candidate_from_answer_body
from app.services import document_source_limited_explanation_service as review

class Segmentation(unittest.TestCase):
    def test_q11_complete_and_inherited(self):
        body = '引导[S1]\n\n**项目**\n\n' + '\n'.join(f'- 项目{i}' for i in range(19))
        candidate = _candidate_from_answer_body(body)
        self.assertEqual(''.join(s['text'] for s in candidate['segments']), body)
        self.assertEqual(candidate['untrusted_draft_remarks'], [])
        self.assertTrue(all(s['evidence_unit_refs'] == ['S1'] for s in candidate['segments']))

    def test_sections_and_forward_attachment(self):
        body = '# 一\n标题\n\n事实[S1]\n\n说明\n\n\n# 二\n说明\n\n事实[S2]'
        rows = _candidate_from_answer_body(body)['segments']
        self.assertEqual(''.join(s['text'] for s in rows), body)
        self.assertEqual([s['evidence_unit_refs'] for s in rows], [['S1'], ['S2']])
        self.assertTrue(rows[1]['text'].startswith('# 二'))

    def test_q08_overflow_and_unsplittable(self):
        for body in ['事实[S1][S2][S3][S4][S5]', '长句。' * 600 + '[S1]', '字' * 1300 + '[S1]']:
            with self.subTest(size=len(body)):
                rows = _candidate_from_answer_body(body)['segments']
                self.assertEqual(''.join(s['text'] for s in rows), body)
                self.assertTrue(all(s['evidence_unit_refs'] for s in rows))
        rows = _candidate_from_answer_body('句子。' * 600 + '[S1]')['segments']
        self.assertGreater(len(rows), 1)
        self.assertTrue(all(len(s['text']) <= review.MAX_SEGMENT_CHARS for s in rows))

class Degradation(unittest.IsolatedAsyncioTestCase):
    async def test_answerability_error_and_timeout_skip(self):
        for error in [ValueError('structured_output_invalid'), TimeoutError('call timeout')]:
            e = runtime()
            with patch('app.services.document_dual_layer_rag_service._assess_answerability_legacy', side_effect=error):
                value = await e.before_generate({'S1': unit('S1')}, time.monotonic()+10)
            self.assertIsNone(value)
            self.assertEqual(e.receipt['answerability']['status'], 'skipped')
            self.assertIn(str(error), e.receipt['answerability']['reason'])

    async def test_invalid_review_retried_once_and_published_intact(self):
        for raw in [{}, {'issues': 'bad'}]:
            e = runtime()
            with patch.object(e, 'call', new=AsyncMock(return_value=raw)) as call:
                answer = await e.finalize({'body': '标题\n\n事实[S1]\n\n列表内容', 'source_ids': ['S1'], 'completeness': 'answered'}, {'S1': unit('S1')}, time.monotonic()+10)
            self.assertEqual(call.await_count, 2)
            self.assertIn('列表内容', answer['body'])
            self.assertEqual(e.receipt['publication_outcome'], 'unverified_with_notice')
            self.assertEqual(len(e.receipt['review_failures']), 2)

    async def test_valid_veto_stays_withheld_even_when_revision_fails(self):
        for verdict in ['unsupported', 'conflict']:
            e = runtime()
            async def fake(role, task, messages, deadline):
                if role == 'revision': raise ValueError('revision failed')
                return {'support_assessment': verdict, 'answer_support': 'none', 'task_completeness': 'not_answered',
                        'applicability_boundary': 'within_source_scope',
                        'segment_reviews': [{'segment_id': 'segment-1', 'verdict': verdict, 'evidence_refs': ['S1']}]}
            with patch.object(e, 'call', side_effect=fake):
                answer = await e.finalize({'body': '事实[S1]', 'source_ids': ['S1'], 'completeness': 'answered'}, {'S1': unit('S1')}, time.monotonic()+10)
            self.assertIsNone(answer)
            self.assertEqual(e.receipt['publication_outcome'], 'withheld')

    async def test_transport_failure_retries_but_invalid_issue_is_discarded(self):
        valid = {'support_assessment': 'complete', 'answer_support': 'direct', 'task_completeness': 'complete',
                 'applicability_boundary': 'within_source_scope',
                 'segment_reviews': [{'segment_id': 'segment-1', 'verdict': 'supported', 'evidence_refs': ['S1']}]}
        bad = {**valid, 'issues': [{'segment_id': 'segment-1', 'reason': 'bad', 'missing_evidence': 'bad'}]}
        for replies in [[TimeoutError('transport timeout'), TimeoutError('transport timeout')], [bad, bad], [bad, valid]]:
            e = runtime()
            with patch.object(e, 'call', new=AsyncMock(side_effect=replies)) as call:
                result = await e.finalize({'body': '事实[S1]', 'source_ids': ['S1'], 'completeness': 'answered'}, {'S1': unit('S1')}, time.monotonic()+10)
            self.assertEqual(call.await_count, 2 if isinstance(replies[0], TimeoutError) else 1)
            self.assertEqual(result['body'], '事实[S1]')
            self.assertEqual(e.receipt['publication_outcome'], 'unverified_with_notice' if isinstance(replies[0], TimeoutError) else 'verified')

    async def test_revision_failure_uses_original_review_and_full_body(self):
        raw = {'support_assessment': 'partial', 'answer_support': 'partial', 'task_completeness': 'partial',
               'applicability_boundary': 'within_source_scope',
               'segment_reviews': [{'segment_id': 'segment-1', 'verdict': 'supported', 'evidence_refs': ['S1']},
                                   {'segment_id': 'segment-2', 'verdict': 'conflict', 'evidence_refs': ['S2']}]}
        body = '原答案[S1]\n\n冲突也保留[S2]'
        for replies in [[raw, ValueError('revision_invalid')],
                        [raw, {'kind': 'answer', 'body': '新答案[S1]', 'completeness': 'answered'}, {}, {}]]:
            e = runtime()
            with patch.object(e, 'call', new=AsyncMock(side_effect=replies)):
                result = await e.finalize({'body': body, 'source_ids': ['S1','S2'], 'completeness': 'answered'},
                                          {'S1': unit('S1'), 'S2': unit('S2')}, time.monotonic()+10)
            self.assertEqual(e.receipt['publication_outcome'], 'published_with_notice')
            self.assertEqual(''.join(s['text'] for s in e.receipt['answer_segments']), body)
            self.assertIn('冲突也保留', result['body'])

    async def test_valid_scope_and_all_conflict_vetoes(self):
        for scope, verdict in [('overreaches_source_scope', 'supported'), ('within_source_scope', 'conflict')]:
            e = runtime()
            raw = {'support_assessment': 'partial', 'answer_support': 'partial', 'task_completeness': 'partial',
                   'applicability_boundary': scope,
                   'segment_reviews': [{'segment_id': 'segment-1', 'verdict': verdict, 'evidence_refs': ['S1']}]}
            with patch.object(e, 'call', new=AsyncMock(side_effect=[raw, ValueError('revision_invalid')])):
                result = await e.finalize({'body': '事实[S1]', 'source_ids': ['S1'], 'completeness': 'answered'}, {'S1': unit('S1')}, time.monotonic()+10)
            self.assertIsNone(result)

    async def test_capacity_fallback_retains_handwriting_and_cancellation_still_aborts(self):
        e = runtime()
        sources = {f'S{i}': unit(f'S{i}') for i in range(1,6)}
        sources['S1']['system_annotations'] = [{'kind': 'handwriting_inline', 'char_offset': 1}]
        body = '整篇[S1][S2][S3][S4][S5]'
        with patch.object(e, 'call', new=AsyncMock(return_value={})) as call:
            result = await e.finalize({'body': body, 'source_ids': list(sources), 'completeness': 'answered'}, sources, time.monotonic()+10)
        self.assertEqual(call.await_count, 2)
        self.assertEqual(''.join(s['text'] for s in e.receipt['answer_segments']), body)
        self.assertTrue(all(len(s['evidence_unit_refs']) <= review.MAX_EVIDENCE_REFS_PER_SEGMENT
                            for s in e._candidate_segments))
        self.assertTrue(e.receipt['answer_segments'][0]['handwriting_notices'])
        e = runtime()
        with patch.object(e, 'call', new=AsyncMock(side_effect=ValueError('source_qa_cancelled_or_expired'))):
            with self.assertRaisesRegex(ValueError, 'cancelled'):
                await e.finalize({'body': '事实[S1]', 'source_ids': ['S1']}, {'S1':unit('S1')}, time.monotonic()+10)

    async def test_unverified_notice_survives_terminal_history_storage(self):
        from app.services import patient_record_qa_store as store
        e = runtime()
        with patch.object(e, 'call', new=AsyncMock(return_value={})):
            answer = await e.finalize({'body': '完整正文[S1]', 'source_ids':['S1'], 'completeness':'answered'}, {'S1':unit('S1')}, time.monotonic()+10)
        result = {'engine':'source_qa', 'answer_body':answer['body'], **e.receipt}
        with patch.object(store, 'execute') as execute:
            store.write_terminal(object(), 'r', {'status':'partial','result':result,'message_id':'m'})
        restored = json.loads(execute.call_args.args[2][1])
        self.assertEqual(restored['publication_outcome'], 'unverified_with_notice')
        self.assertEqual(restored['answer_body'], '完整正文[S1]')
        self.assertEqual(restored['answer_segments'], result['answer_segments'])
        self.assertEqual(len(restored['review_failures']), 2)
