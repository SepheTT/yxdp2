"""Offline contracts for inline handwriting notices and cited Markdown lists."""
import unittest
from unittest.mock import MagicMock, patch

from app.services import document_source_limited_explanation_service as review
from app.services import patient_record_inline_images as images
from app.services.patient_record_sourceqa_enhanced import Enhanced, _candidate_from_answer_body


def runtime(body, sources):
    enhanced = Enhanced(frozen={}, resolve_target=MagicMock(), checkpoint=MagicMock())
    enhanced._candidate_segments = _candidate_from_answer_body(body)['segments']
    enhanced._review_sources = sources
    enhanced._review_diagnostics = []
    enhanced.receipt['reviews'].append({
        'reviewer_kind': 'isolated_same_route_semantic_review',
        'source_integrity': 'host_revalidated', 'support_assessment': 'complete',
        'answer_support': 'direct', 'task_completeness': 'complete',
        'applicability_boundary': 'within_source_scope',
        'segment_reviews': [{'segment_id': segment['segment_id'], 'verdict': 'supported',
                             'evidence_unit_refs': segment['evidence_unit_refs']}
                            for segment in enhanced._candidate_segments]})
    return enhanced


class HandwritingNotice(unittest.TestCase):
    def test_repeated_unit_markers_are_full_once_with_summary_and_short_followups(self):
        raw = '我接受术后疼痛治疗，已经签字确认'
        unit = {'evidence_text': raw, 'page_no': 27, 'source_unit_id': 'unit-1',
                'system_annotations': [
                    {'kind': 'handwriting_inline', 'char_offset': raw.index('接受')},
                    {'kind': 'handwriting_inline', 'char_offset': raw.index('签字')} ]}
        body = '第一段[S1]\n\n第二段[S1]\n\n第三段[S2]'
        enhanced = runtime(body, {'S1': unit, 'S2': unit})
        enhanced._candidate_segments = [
            {'segment_id': f'segment-{i}', 'text': f'第{name}段[S{1 if i < 3 else 2}]' + ('\n\n' if i < 3 else ''),
             'evidence_unit_refs': [f'S{1 if i < 3 else 2}']}
            for i, name in enumerate(('一', '二', '三'), 1)]
        answer = enhanced.publish({'body': body, 'completeness': 'answered'})
        self.assertEqual(enhanced.receipt['handwriting_summary'],
                         '本答案引用的原文中有 2 处未识别的手写内容（第 27 页），请核对原页')
        segments = enhanced.receipt['answer_segments']
        self.assertEqual(len(segments[0]['handwriting_notices']), 2)
        self.assertEqual(segments[1]['handwriting_notices'], ['含手写，见上'])
        self.assertEqual(segments[2]['handwriting_notices'], ['含手写，见上'])
        self.assertEqual(answer['body'].count('引用原文含未识别的手写内容：'), 2)
        self.assertEqual(answer['body'].count('含手写，见上'), 2)
        self.assertLess(answer['body'].index('本答案引用的原文中有 2 处'), answer['body'].index('第一段'))

    def test_marker_warns_about_negation_but_signature_is_unchanged(self):
        self.assertIn('肯定或否定', images.MARKERS['handwriting_inline'])
        self.assertEqual(images.MARKERS['signature'], '［签名］')
        self.assertIn(images.MARKERS['handwriting_inline'], images.render_text(
            '我接受术后疼痛治疗', [{'kind': 'handwriting_inline', 'char_offset': 1}]))

    def test_cited_handwriting_has_nearby_notice_in_body_and_segment(self):
        raw = '我对以上情况表示理解，我接受术后疼痛治疗(使用镇痛泵)'
        unit = {'evidence_text': raw, 'page_no': 27,
                'system_annotations': [{'kind': 'handwriting_inline', 'char_offset': raw.index('接受')}]}
        enhanced = runtime('家属表示接受[S1]\n\n另一项[S2]', {'S1': unit, 'S2': {'evidence_text': '另一项', 'page_no': 2}})
        answer = enhanced.publish({'body': '家属表示接受[S1]\n\n另一项[S2]', 'completeness': 'answered'})
        self.assertIn('引用原文含未识别的手写内容', answer['body'])
        self.assertIn('第 27 页', answer['body'])
        self.assertIn('我' + images.MARKERS['handwriting_inline'] + '接受术后疼痛治疗', answer['body'])
        self.assertEqual(enhanced.receipt['publication_outcome'], 'verified')
        self.assertEqual(len(enhanced.receipt['answer_segments'][0]['handwriting_notices']), 1)
        self.assertEqual(enhanced.receipt['answer_segments'][1]['handwriting_notices'], [])
        self.assertLess(answer['body'].index('家属表示接受'), answer['body'].index('引用原文含'))
        self.assertLess(answer['body'].index('引用原文含'), answer['body'].index('另一项[S2]'))

    def test_uncited_handwriting_and_cited_plain_unit_have_no_notice(self):
        enhanced = runtime('正常结论[S2]', {'S1': {'evidence_text': '我接受', 'page_no': 27,
            'system_annotations': [{'kind': 'handwriting_inline', 'char_offset': 1}]},
            'S2': {'evidence_text': '正常', 'page_no': 3}})
        answer = enhanced.publish({'body': '正常结论[S2]', 'completeness': 'answered'})
        self.assertNotIn('手写内容', answer['body'])
        self.assertEqual(enhanced.receipt['answer_segments'][0]['handwriting_notices'], [])

    def test_public_result_keeps_handwriting_notice_and_fix5_review_label(self):
        from app.services.patient_record_sourceqa_service import public_result
        raw = '我接受术后疼痛治疗'
        unit = {'text': raw, 'evidence_text': raw, 'page_no': 27,
                'chunk_id': 'chunk-1', 'source_unit_id': 'unit-1', 'representation': 'full_text',
                'system_annotations': [{'kind': 'handwriting_inline', 'char_offset': 1}]}
        sources = {'S1': unit, 'S2': {'text': '正常记录', 'page_no': 2,
                                    'chunk_id': 'chunk-2', 'source_unit_id': 'unit-2',
                                    'representation': 'full_text'}}
        enhanced = runtime('正常记录[S2]\n\n待核对[S1]', sources)
        enhanced.receipt['reviews'][-1]['support_assessment'] = 'partial'
        enhanced.receipt['reviews'][-1]['segment_reviews'][1]['verdict'] = 'unknown'
        enhanced._review_diagnostics = [{'segment_id': 'segment-2', 'message': '原文选择未知',
                                         'missing_evidence': '原页手写内容'}]
        answer = enhanced.publish({'body': '正常记录[S2]\n\n待核对[S1]', 'completeness': 'answered'})
        with patch('app.services.patient_record_qa_evidence.register', return_value={}), \
             patch('app.services.patient_record_qa_evidence.mark_returned'):
            result = public_result(None, {'qa_run_id': 'q', 'version_id': 'v'}, answer, sources)
        result.update(enhanced.receipt)
        self.assertEqual(result['publication_outcome'], 'published_with_notice')
        self.assertIn('【未经核实：', result['answer_body'])
        self.assertIn('引用原文含未识别的手写内容', result['answer_body'])
        self.assertEqual(len(result['answer_segments'][1]['handwriting_notices']), 1)


class CitedListOrTable(unittest.TestCase):
    def test_q13_list_after_cited_colon(self):
        body = '根据体温记录单（第64页）OCR文本[S1]：\n\n- 08:00 37.2\n- 12:00 37.5'
        candidate = _candidate_from_answer_body(body)
        self.assertEqual(len(candidate['segments']), 1)
        self.assertIn('37.2', candidate['segments'][0]['text'])
        self.assertEqual(candidate['segments'][0]['evidence_unit_refs'], ['S1'])
        self.assertEqual(candidate['untrusted_draft_remarks'], [])

    def test_markdown_table_after_cited_colon(self):
        candidate = _candidate_from_answer_body('体温记录：[S1]\n\n时间 | 体温\n--- | ---\n08:00 | 37.2')
        self.assertEqual(len(candidate['segments']), 1)
        self.assertIn('37.2', candidate['segments'][0]['text'])

    def test_q06_five_readings_after_cited_colon(self):
        body = '体温记录如下：[S1]\n\n' + '\n'.join(f'- {i}: 37.{i}' for i in range(5))
        candidate = _candidate_from_answer_body(body)
        self.assertEqual(len(candidate['segments']), 1)
        self.assertEqual(candidate['segments'][0]['text'].count('37.'), 5)

    def test_q03_numbered_list_and_overflow_inherit_refs(self):
        intro = '记录项目：[S1]'
        body = intro + '\n\n' + '\n'.join(f'{i}. ' + '读数' * 110 for i in range(1, 7))
        candidate = _candidate_from_answer_body(body)
        self.assertGreater(len(candidate['segments']), 1)
        self.assertEqual(candidate['untrusted_draft_remarks'], [])
        self.assertEqual(''.join(s['text'] for s in candidate['segments']), body)
        for segment in candidate['segments']:
            self.assertTrue(segment['text'])
            self.assertEqual(segment['evidence_unit_refs'], ['S1'])
            self.assertLessEqual(len(segment['text']), review.MAX_SEGMENT_CHARS)

    def test_plain_uncited_paragraph_is_attached(self):
        candidate = _candidate_from_answer_body('记录项目：[S1]\n\n这些结论并无引用')
        self.assertEqual(len(candidate['segments']), 1)
        self.assertEqual(len(candidate['untrusted_draft_remarks']), 0)

    def test_list_after_non_colon_intro_is_attached(self):
        candidate = _candidate_from_answer_body('记录项目[S1]\n\n- 37.2\n- 37.3')
        self.assertEqual(len(candidate['segments']), 1)
        self.assertEqual(len(candidate['untrusted_draft_remarks']), 0)


if __name__ == '__main__':
    unittest.main()
