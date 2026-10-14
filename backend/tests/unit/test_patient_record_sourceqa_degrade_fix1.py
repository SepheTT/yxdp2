"""Offline regressions for bounded review candidates and optional issue diagnostics."""
import json
from pathlib import Path
import re
import time
import unittest
from unittest.mock import AsyncMock, patch

from app.services import document_source_limited_explanation_service as review
from app.services.patient_record_sourceqa_enhanced import _candidate_from_answer_body
from backend.tests.unit.test_patient_record_sourceqa_enhanced_fix4 import runtime, unit


from tests.support.real_recording import REAL_EVIDENCE, require_real_recording
RESULTS = REAL_EVIDENCE / 'p2-sourceqa-degrade/results'
REAL_CASES = ('Q05-r1', 'Q05-r2', 'Q07-r1', 'Q07-r2', 'Q10-r1', 'Q10-r2',
              'Q24-r1', 'Q24-r2', 'Q20-r2')
CITATION = re.compile(r'\[(S[1-9][0-9]*)\]')


class BoundedCandidate(unittest.TestCase):
    def assert_reviewable(self, body):
        candidate = _candidate_from_answer_body(body)
        segments = candidate['segments']
        self.assertEqual(''.join(row['text'] for row in segments), body)
        self.assertLessEqual(len(segments), review.MAX_SEGMENTS)
        self.assertEqual([row['segment_id'] for row in segments],
                         [f'segment-{i}' for i in range(1, len(segments) + 1)])
        for row in segments:
            self.assertTrue(row['evidence_unit_refs'])
            self.assertLessEqual(len(row['evidence_unit_refs']), review.MAX_EVIDENCE_REFS_PER_SEGMENT)
            self.assertLessEqual(len(row['text']), review.MAX_SEGMENT_CHARS)
            actual = list(dict.fromkeys(CITATION.findall(row['text'])))
            if actual:
                self.assertEqual(row['evidence_unit_refs'], actual)
        return segments

    def test_saved_real_answer_bodies(self):
        for name in REAL_CASES:
            with self.subTest(name=name):
                body = json.loads(require_real_recording(RESULTS / f'{name}.json').read_text())['result']['result']['answer_body']
                self.assert_reviewable(body)

    def test_citation_dense_single_line_and_inherited_uncited_text(self):
        body = '引导[S1]：' + '事实[S2][S3][S4][S5][S6]，' + '后续说明' * 20
        rows = self.assert_reviewable(body)
        self.assertGreater(len(rows), 1)
        self.assertEqual(set(CITATION.findall(body)),
                         {ref for row in rows for ref in CITATION.findall(row['text'])})

    def test_oversized_single_sentence_is_hard_split_losslessly(self):
        body = '引导[S1][S2]：' + '很长' * 900
        rows = self.assert_reviewable(body)
        self.assertGreater(len(rows), 1)
        self.assertEqual(rows[1]['evidence_unit_refs'], ['S1', 'S2'])

    def test_adjacent_small_segments_merge_to_limit(self):
        body = '\n\n'.join(f'小节{i}[S1]' for i in range(review.MAX_SEGMENTS + 3))
        rows = self.assert_reviewable(body)
        self.assertLessEqual(len(rows), review.MAX_SEGMENTS)

    def test_unmergeable_segments_keep_lossless_ids_for_batching(self):
        body = '\n\n'.join(f'第{i}项[S{i}]' for i in range(1, review.MAX_SEGMENTS * review.MAX_EVIDENCE_REFS_PER_SEGMENT + 2))
        rows = _candidate_from_answer_body(body)['segments']
        self.assertGreater(len(rows), review.MAX_SEGMENTS)
        self.assertEqual(''.join(row['text'] for row in rows), body)


class OptionalIssues(unittest.IsolatedAsyncioTestCase):
    async def test_unmergeable_count_is_reviewed_in_bounded_batches(self):
        from tests.unit.test_patient_record_sourceqa_review_batches import supported
        body = '\n\n'.join(f'第{i}项[S{i}]' for i in range(1, review.MAX_SEGMENTS * review.MAX_EVIDENCE_REFS_PER_SEGMENT + 2))
        enhanced = runtime()
        sources = {f'S{i}': unit(f'S{i}') for i in range(1,26)}
        async def fake(role, task, messages, deadline):
            payload = json.loads(messages[1]['content'])
            self.assertLessEqual(len(payload['candidate']['segments']), review.MAX_SEGMENTS)
            return supported(payload)
        with patch.object(enhanced, 'call', side_effect=fake) as call:
            result = await enhanced.finalize({'body': body, 'source_ids': list(sources), 'completeness': 'answered'},
                                             sources, time.monotonic() + 10)
        self.assertEqual(call.await_count, 2)
        self.assertEqual(result['body'], body)
        self.assertEqual(enhanced.receipt['publication_outcome'], 'verified')
        self.assertNotIn('review_failures', enhanced.receipt)

    async def test_supported_and_duplicate_issues_are_dropped_without_changing_verdict(self):
        for kind in ('supported', 'duplicate'):
            with self.subTest(kind=kind):
                body = '已支持[S1]\n\n待核验[S2]' if kind == 'duplicate' else '已支持[S1]'
                rows = [{'segment_id': 'segment-1', 'verdict': 'supported', 'evidence_refs': ['S1']}]
                if kind == 'duplicate':
                    rows.append({'segment_id': 'segment-2', 'verdict': 'unknown', 'evidence_refs': ['S2']})
                issue = lambda sid: {'segment_id': sid, 'reason': '需核对', 'missing_evidence': '原页'}
                issues = ([issue('segment-1')] if kind == 'supported'
                          else [issue('segment-2'), issue('segment-2')])
                raw = {'support_assessment': 'complete' if kind == 'supported' else 'partial',
                       'answer_support': 'direct' if kind == 'supported' else 'partial',
                       'task_completeness': 'complete' if kind == 'supported' else 'partial',
                       'applicability_boundary': 'within_source_scope', 'segment_reviews': rows,
                       'issues': issues}
                enhanced = runtime()
                sources = {'S1': unit('S1'), 'S2': unit('S2')}
                with patch('app.services.source_qa_service.model_sources',
                           return_value=[{**unit(sid), 'citation': sid} for sid in sources]), \
                     patch.object(enhanced, 'call', new=AsyncMock(return_value=raw)) as call:
                    valid = await enhanced.assess({'body': body, 'source_ids': list(sources)},
                                                  sources, time.monotonic() + 10, 'semantic_review')
                self.assertEqual(call.await_count, 1)
                self.assertEqual(valid, kind == 'supported')
                self.assertEqual([row['verdict'] for row in enhanced.receipt['reviews'][-1]['segment_reviews']],
                                 [row['verdict'] for row in rows])
                self.assertEqual(len(enhanced.receipt['review_issues'][-1]), 0 if kind == 'supported' else 1)
                self.assertIn('issue_targets_supported_segment' if kind == 'supported' else 'issue_segment_duplicate',
                              [item['reason'] for item in enhanced.receipt['review_issue_diagnostics'][-1]['dropped']])


if __name__ == '__main__':
    unittest.main()
