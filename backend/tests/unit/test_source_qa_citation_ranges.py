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
