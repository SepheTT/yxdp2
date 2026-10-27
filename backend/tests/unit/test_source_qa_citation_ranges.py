import json
import unittest
from app.services import source_qa_contract as contract, source_qa_service as qa


class CitationRangeTests(unittest.TestCase):
    def parse(self, body, sources=None, *, enabled=True, completeness='insufficient'):
        frozen = contract.freeze(question='q', actor='u', session_id='s', context={}, history=[], scope={})
        if not enabled:
            frozen.pop('citation_format_policy', None)
        raw = json.dumps(dict(kind='answer', body=body, completeness=completeness))
        return qa.parse_with_name_fallback(raw, sources if sources is not None else {f'S{i}':{} for i in range(1,10)}, frozen, None)[0]

    def test_known_range_is_expanded_without_changing_claims(self):
        got = self.parse('资料未提供该人数。现有材料谈论其他主题[S2-S4]。')
        self.assertEqual(got['body'], '资料未提供该人数。现有材料谈论其他主题[S2][S3][S4]。')
        self.assertEqual(got['source_ids'], ['S2','S3','S4'])
        self.assertTrue(got['citation_normalizations'])

    def test_whole_reading_range_gets_one_correction_then_is_accepted(self):
        # 10-26 middle machine: "全文未提及…[S1-S113]" cited every read unit.
        frozen = contract.freeze(question='q', actor='u', session_id='s', context={}, history=[], scope={})
        sources = {f'S{i}': {} for i in range(1, 31)}
        raw = json.dumps(dict(kind='answer', body='全文未提及[S1-S30]。', completeness='insufficient'))
        with self.assertRaisesRegex(ValueError, 'source_qa_citation_range_too_wide'):
            qa.parse_with_name_fallback(raw, sources, frozen, None, strict_ranges=True)
        self.assertEqual(30, len(qa.parse_with_name_fallback(raw, sources, frozen, None)[0]['source_ids']))
        narrow = json.dumps(dict(kind='answer', body='未提及[S1-S10]。', completeness='insufficient'))
        self.assertEqual(10, len(qa.parse_with_name_fallback(narrow, sources, frozen, None, strict_ranges=True)[0]['source_ids']))

    def test_host_evidence_notice_is_never_doubled(self):
        from app.services.document_evidence_status_service import NOTICE
        self.assertEqual('答案[S1]。', contract.strip_recognition_notice('答案[S1]。\n\n' + NOTICE + '\n\n' + NOTICE))
        self.assertEqual('答案[S1]。', contract.strip_recognition_notice('答案[S1]。'))

    def test_unknown_holes_reverse_and_ambiguous_ranges_rejected(self):
        for body, sources in [('规定[S2-S4]', {'S2':{}, 'S4':{}}),
                              ('规定[S2-S99]', None), ('规定[S4-S2]', None),
                              ('规定[S2/S4]', None), ('规定[S02-S4]', None)]:
            with self.subTest(body=body), self.assertRaises(ValueError):
                self.parse(body, sources)

    def test_listed_sources_are_split_into_single_citations(self):
        # 10-22 middle machine: "[S2, S4]" made the whole NSAIDs answer unpublished.
        got = self.parse('出血风险[S2, S4]；肾功能[S1、S3-S4]；吻合口[S5，S6]。')
        self.assertEqual(got['body'], '出血风险[S2][S4]；肾功能[S1][S3][S4]；吻合口[S5][S6]。')
        self.assertEqual(got['source_ids'], ['S2','S4','S1','S3','S5','S6'])
        for body, sources in [('规定[S2, S99]', None), ('规定[S2, 原文]', None)]:
            with self.subTest(body=body), self.assertRaises(ValueError):
                self.parse(body, sources)

    def test_range_only_frozen_requests_still_reject_lists(self):
        frozen = contract.freeze(question='q', actor='u', session_id='s', context={}, history=[], scope={})
        frozen['citation_format_policy'] = contract.CITATION_FORMAT_POLICY
        raw = json.dumps(dict(kind='answer', body='规定[S2-S3]；另见[S2, S4]', completeness='partial'))
        with self.assertRaisesRegex(ValueError, 'citation_syntax'):
            qa.parse_with_name_fallback(raw, {f'S{i}':{} for i in range(1,10)}, frozen, None)

    def test_old_frozen_requests_keep_strict_format(self):
        with self.assertRaisesRegex(ValueError, 'citation_syntax'):
            self.parse('规定[S2-S4]', enabled=False)

    def test_unicode_dash_repetition_and_singletons(self):
        got=self.parse('规定[S2–S3]；规定[S2][S3—S4]。')
        self.assertEqual(got['body'], '规定[S2][S3]；规定[S2][S3][S4]。')
        self.assertEqual(got['source_ids'], ['S2','S3','S4'])

    def test_expansion_does_not_bypass_output_size_or_external_links(self):
        for body in ['字'*7900 + '[S1-S9]'*20, '[S2-S4](https://invalid.example)']:
            with self.assertRaises(ValueError):self.parse(body)

    def test_no_answer_can_have_no_citation_but_answered_still_requires_one(self):
        self.assertEqual(self.parse('本次资料不足。', {})['source_ids'], [])
        with self.assertRaises(ValueError):self.parse('有结论。', {}, completeness='answered')

if __name__ == '__main__':unittest.main()
