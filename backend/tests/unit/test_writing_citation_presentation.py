"""Citation display does not replace or grant source audit credit."""
from copy import deepcopy
import unittest

from tests.unit.test_record_writing import engine, original, record_resolver
from tests.unit.test_record_writing_deterministic import body, generated, result
from app.services import author_result_service as author


def project(text, sources):
    e = engine([original(source, f'u{i}', f'receipt-{i}') for i, source in enumerate(sources, 1)])
    e.semantic_review = False
    e.review = dict(status='not_requested', batches=[])
    generated(e, body(e, text))
    with record_resolver(e):
        e.audit_prose()
    report = result(e)['output_object']
    unchanged = deepcopy(report)
    view = author.project_record_writing(e.version, report)
    assert report == unchanged
    refs = [view['refs'][key]['source_ref'] for key in view['sources']['context']]
    return view, refs


class WritingCitationPresentationTests(unittest.TestCase):
    def test_orders_and_filters_by_own_literal_matches_across_three_objects(self):
        for title, first, second in (
            ('用药', '20mg', '5ml'),
            ('收费', '2025-08-07', '5次'),
            ('检验', '20mmol/L', '5ml'),
        ):
            with self.subTest(title=title):
                view, refs = project(f'{title}{first}，数量{second}。[S1][S2][S3]',
                    ['另一条原文。', '数量'+second, f'{first}，数量{second}。'])
                self.assertEqual(refs, ['receipt-3','receipt-2'])
                self.assertNotIn('[S1]', view['sections']['context'])
                self.assertNotIn('待核', view['sections']['context'])
                self.assertIn('[S1]', view['record_writing']['prose'])

    def test_same_abbreviated_field_and_value_retains_an_original(self):
        for field in ('ABC：24.5。', 'ABC\n24.5。'):
            with self.subTest(field=field):
                view, refs = project('用量20mg，指标 ABC 24.5。[S1][S2][S3][S4][S5]',
                    ['甲项另有数字。', '用量20mg。', field, 'DEF：24.5。', 'ABC\n\n24.5。'])
                self.assertEqual(refs, ['receipt-2', 'receipt-3'])
                self.assertIn('【出处：R1、R2】', view['sections']['context'])

    def test_no_comparable_positive_literal_keeps_originals_for_manual_review(self):
        view, refs = project('用量20mg。[S1][S2]', ['原记录之一。','原记录之二。'])
        self.assertEqual(refs, ['receipt-1','receipt-2'])
        self.assertIn('待核', view['sections']['context'])

    def test_other_originals_with_qualitative_facts_remain_clickable(self):
        for fact in ('出现皮疹', '重复结算', '样本溶血'):
            with self.subTest(fact=fact):
                _, refs = project(f'原日期2025-08-07，{fact}。[S1][S2][S3]',
                    [f'{fact}。', '日期2025-08-07。', '单元资料。'])
                self.assertEqual(refs, ['receipt-2', 'receipt-1'])

    def test_date_spelling_still_requires_a_complete_matching_date(self):
        for title in ('用药', '收费', '检验'):
            for text, matched in (
                ('2025/08/07 12:30', True), ('08-07', False), ('2025-08-08 12:30', False),
            ):
                with self.subTest(title=title, text=text):
                    view, _ = project(f'{title}日期2025-08-07。[S1]', [f'{title}日期{text}。'])
                    self.assertEqual('待核' not in view['sections']['context'], matched)
