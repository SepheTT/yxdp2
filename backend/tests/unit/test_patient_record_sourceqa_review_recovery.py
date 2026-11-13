"""Failed review preparation preserves the existing unverified publication path."""
from tests.support import test_env  # noqa: F401
import json
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from app.services.patient_record_sourceqa_enhanced import Enhanced, _candidate_from_answer_body
from app.services.patient_record_sourceqa_service import publication
from app.services.source_qa_contract import parse_answer, VERSION
from tests.unit.test_patient_record_sourceqa_enhanced_fix4 import unit


class ReviewPreparationRecovery(unittest.IsolatedAsyncioTestCase):
    def runtime(self):
        return Enhanced(frozen={'question': '核对已读资料', 'version': VERSION, 'max_input_bytes': 200000},
                        resolve_target=MagicMock(), checkpoint=MagicMock())

    async def test_uncited_partial_and_insufficient_answers_survive_review_preparation_failure(self):
        for domain in ('用药', '医保收费', '检查检验'):
            for completeness in ('partial', 'insufficient'):
                with self.subTest(domain=domain, completeness=completeness):
                    body = f'{domain}资料需要进一步核实。'
                    answer = parse_answer(json.dumps(dict(kind='answer', body=body,
                        completeness=completeness)), {}, transport_complete=True)
                    runtime = self.runtime()
                    with patch.object(runtime, 'call', new_callable=AsyncMock) as call:
                        result = await runtime.finalize(answer, {}, time.monotonic()+30)
                    self.assertEqual(result['body'], body)
                    self.assertEqual(result['source_ids'], [])
                    self.assertEqual(result['completeness'], 'partial')
                    self.assertEqual(runtime.receipt['publication_outcome'], 'unverified_with_notice')
                    self.assertEqual(runtime.receipt['semantic_review'], 'error')
                    self.assertEqual(len(runtime.receipt['review_failures']), 2)
                    call.assert_not_called()
                    published = publication(result, {})
                    self.assertEqual(published['status'], 'partial')
                    self.assertTrue(published['gaps'])

    async def test_read_partial_answer_keeps_its_citation_when_review_is_unavailable(self):
        sources = {'S1': unit('合成原文')}
        answer = parse_answer(json.dumps(dict(kind='answer', body='一项已读取[S1]，其余待核实。',
            completeness='partial')), sources, transport_complete=True)
        runtime = self.runtime()
        with patch.object(runtime, 'call', side_effect=TimeoutError('review_unavailable')):
            result = await runtime.finalize(answer, sources, time.monotonic()+30)
        self.assertEqual(result['body'], answer['body'])
        self.assertEqual(publication(result, sources)['source_ids'], ['S1'])
        self.assertEqual(runtime.receipt['publication_outcome'], 'unverified_with_notice')

    async def test_coverage_veto_still_withholds_an_uncited_negative_answer(self):
        runtime = self.runtime()
        answer = dict(kind='answer', body='未见相关资料。', completeness='insufficient', source_ids=[])
        with patch('app.services.patient_record_sourceqa_facts.negative_issue', return_value={'reason':'coverage_missing'}):
            self.assertIsNone(await runtime.finalize(answer, {}, time.monotonic()+30))
        self.assertEqual(runtime.receipt['publication_outcome'], 'withheld')

    def test_strict_reference_checks_are_unchanged(self):
        with self.assertRaisesRegex(ValueError, 'patient_record_review_reference_capacity_unavailable'):
            _candidate_from_answer_body('仅待核实')
        for body in ('无引用结论', '无效引用[S9]'):
            with self.subTest(body=body), self.assertRaises(ValueError):
                parse_answer(json.dumps(dict(kind='answer', body=body, completeness='answered')),
                             {}, transport_complete=True)


if __name__ == '__main__':
    unittest.main()
