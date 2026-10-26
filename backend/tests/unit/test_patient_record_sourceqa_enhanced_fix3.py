"""Offline regression for the enhanced model input projection."""
import json
import time
import unittest
from unittest.mock import MagicMock, patch

from app.services.patient_record_sourceqa_enhanced import Enhanced
from app.services.source_qa_contract import VERSION
from app.services.source_qa_service import model_sources
from app.services.source_qa_model_view import VERSION_V1 as MODEL_VIEW_POLICY, compact_payload  # records stay on v1


def source(index, *, large=False):
    text = 'x' * 2048 if large else '原文第%d条' % index
    return {
        'candidate_id': f'opaque-{index}', 'doc_id': 'doc', 'doc_title': '住院病历',
        'page_no': index, 'paragraph_id': f'p{index}', 'text': text,
        'chunk_id': f'chunk-{index}', 'parse_run_id': 'parse', 'projection_id': 'projection',
        'source_type': 'paragraph', 'source_scope': 'patient_record',
        'table_headers': ['项目', '结果'],
        'source_identity': {'private': '身份' * (2048 if large else 2)},
        'exact_evidence_scope': {'private': '范围' * (2048 if large else 2)},
        'physical_spans': [{'private': '区间' * (2048 if large else 2)}],
        'search_text': '检索' * (1024 if large else 2),
        'evidence_text': text, 'evidence_text_hash': 'secret-hash',
    }


def runtime(limit=96000):
    return Enhanced(frozen={'question': '问题', 'version': VERSION, 'max_input_bytes': limit,
                            'model_view_policy': MODEL_VIEW_POLICY, 'history': []},
                    resolve_target=MagicMock(), checkpoint=MagicMock())


class Projection(unittest.IsolatedAsyncioTestCase):
    async def test_review_and_recheck_use_generation_projection_with_usage(self):
        sources = {'S1': source(1), 'S2': source(2)}
        sources['S1']['text'] = '原文［未识别手写］已签名'
        sources['S1']['evidence_text'] = sources['S1']['text']
        sources['S1']['system_annotations'] = [{'citable': False, 'notice': '含手写，请核对原页'}]
        expected = compact_payload({'sources': model_sources(sources, VERSION),
                                    'reading_scope': []})['sources']
        answer = {'body': '答案[S1]', 'source_ids': ['S1']}
        enhanced = runtime()

        async def capture(role, task, messages, deadline):
            evidence = json.loads(messages[1]['content'])['evidence']
            self.assertEqual(evidence, [
                {**expected[0], 'usage': 'candidate_cited'},
                {**expected[1], 'usage': 'read_context'},
            ])
            for item, original, ref in zip(evidence, sources.values(), sources):
                self.assertEqual(item['unit_ref'], original['candidate_id'])
                self.assertEqual(item['citation'], ref)
                self.assertEqual(item['document_title'], original['doc_title'])
                self.assertEqual(item['page_no'], original['page_no'])
                self.assertEqual(item['text'], original['text'])
                self.assertEqual(item['table_header_context'], {'text': '项目\n结果', 'citable': False})
                for key in ('source_identity', 'exact_evidence_scope', 'physical_spans',
                            'search_text', 'evidence_text', 'evidence_text_hash', 'chunk_id'):
                    self.assertNotIn(key, item)
            self.assertIn('［未识别手写］', evidence[0]['text'])
            self.assertIn('手写内容未识别', str(evidence[0]['system_annotations']))
            payload = json.loads(messages[1]['content'])
            from app.services.source_qa_contract import digest
            self.assertEqual(payload['evidence_hash'], 'sha256:' + digest(evidence))
            return {'candidate_hash': payload['candidate']['candidate_hash'],
                    'evidence_hash': payload['evidence_hash'], 'support_assessment': 'complete',
                    'answer_support': 'direct', 'task_completeness': 'complete',
                    'applicability_boundary': 'within_source_scope',
                    'segment_reviews': [{'segment_id': 'segment-1', 'verdict': 'supported',
                                         'evidence_refs': ['S1']}]}

        with patch.object(enhanced, 'call', side_effect=capture):
            for role in ('semantic_review', 'semantic_recheck'):
                self.assertTrue(await enhanced.assess(answer, sources, time.monotonic() + 10, role))
        self.assertIs(enhanced._review_sources, sources)
        self.assertEqual(sources['S1']['source_identity'], source(1)['source_identity'])

    async def test_q11_size_projection_fits_and_unprojected_input_exceeds_limit(self):
        sources = {f'S{i}': source(i, large=True) for i in range(1, 13)}
        enhanced = runtime()
        captured = {}

        async def capture(role, task, messages, deadline):
            captured['messages'] = messages
            raise RuntimeError('captured')

        with patch.object(enhanced, 'call', side_effect=capture), self.assertRaisesRegex(RuntimeError, 'captured'):
            await enhanced.assess({'body': '答案[S1]', 'source_ids': ['S1']},
                                  sources, time.monotonic() + 10, 'semantic_review')
        projected_bytes = len(json.dumps(captured['messages'], ensure_ascii=False).encode())
        raw_evidence = [{'unit_ref': sid, **unit,
                         'usage': 'candidate_cited' if sid == 'S1' else 'read_context'}
                        for sid, unit in sources.items()]
        raw_messages = json.loads(json.dumps(captured['messages'], ensure_ascii=False))
        raw_payload = json.loads(raw_messages[1]['content'])
        raw_payload['evidence'] = raw_evidence
        raw_messages[1]['content'] = json.dumps(raw_payload, ensure_ascii=False)
        raw_bytes = len(json.dumps(raw_messages, ensure_ascii=False).encode())
        self.assertEqual(len(sources), 12)
        self.assertLessEqual(projected_bytes, 96000)
        self.assertGreater(raw_bytes, 96000)
        from app.services.source_qa_service import generation_messages
        generation, generation_bytes = generation_messages(
            enhanced.frozen, sources, [{'reads': [{'citation': f'S{i}', 'page_no': i}
                                                    for i in range(1, 13)]}], [], False,
            answerability={'resolved_claims': [{'claim': '第%d条原文' % i,
                                                 'evidence_refs': [f'S{i}']}
                                                for i in range(1, 13)],
                           'unresolved_claims': []})
        self.assertEqual(json.loads(generation[1]['content'])['sources'],
                         [{k: v for k, v in item.items() if k != 'usage'}
                          for item in json.loads(captured['messages'][1]['content'])['evidence']])
        self.assertLessEqual(projected_bytes, generation_bytes)

    async def test_revision_sources_use_same_projection(self):
        sources = {f'S{i}': source(i, large=True) for i in range(1, 13)}
        enhanced = runtime()
        answer = {'kind': 'answer', 'body': '答案[S1]', 'completeness': 'answered', 'source_ids': ['S1']}
        calls = []

        async def capture(role, task, messages, deadline):
            payload = json.loads(messages[1]['content'])
            calls.append((role, payload))
            if role == 'revision':
                self.assertEqual(payload['sources'], compact_payload({
                    'sources': model_sources(sources, VERSION), 'reading_scope': []})['sources'])
                self.assertNotIn('source_identity', json.dumps(payload['sources'], ensure_ascii=False))
                from app.services.source_qa_service import generation_messages
                _, generation_bytes = generation_messages(enhanced.frozen, sources,
                    [{'reads': [{'citation': f'S{i}', 'page_no': i} for i in range(1, 13)]}],
                    [], False, answerability={'resolved_claims': [
                        {'claim': '第%d条原文' % i, 'evidence_refs': [f'S{i}']}
                        for i in range(1, 13)], 'unresolved_claims': []})
                self.assertLessEqual(len(json.dumps(messages, ensure_ascii=False).encode()), generation_bytes)
                return {'kind': 'answer', 'body': '修订[S1]', 'completeness': 'answered'}
            return {'candidate_hash': payload['candidate']['candidate_hash'],
                    'evidence_hash': payload['evidence_hash'], 'support_assessment': 'complete',
                    'answer_support': 'direct', 'task_completeness': 'complete',
                    'applicability_boundary': 'within_source_scope',
                    'segment_reviews': [{'segment_id': 'segment-1',
                                         'verdict': 'unsupported' if role == 'semantic_review' else 'supported',
                                         'evidence_refs': ['S1']}]}

        with patch.object(enhanced, 'call', side_effect=capture):
            result = await enhanced.finalize(answer, sources, time.monotonic() + 10)
        self.assertEqual(result['body'], '修订[S1]')
        self.assertEqual([role for role, _ in calls], ['semantic_review', 'revision', 'semantic_recheck'])
