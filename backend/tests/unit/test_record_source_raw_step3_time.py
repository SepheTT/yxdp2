"""Only a declared, same-detail record timestamp may become object time."""
from copy import deepcopy
import unittest

from app.services.record_source_raw_time import bind_recorded_time


POLICY = dict(mode='same_detail_line_timestamp', format='iso_ymd_hm',
    allow_empty_title=True, title_suffixes=['记录'])


def span(text, value):
    start = text.index(value)
    return [[start, start + len(value)]]


class DeclaredRecordTime(unittest.TestCase):
    def test_undeclared_time_returns_no_projection_and_does_not_mutate(self):
        text = '2026-01-02 10:30 甲记录\n条目甲'
        locations = span(text, '条目甲'); before = deepcopy(locations)
        self.assertIsNone(bind_recorded_time(text, locations, None))
        self.assertEqual(locations, before)

    def test_timestamp_is_raw_and_only_exact_time_substring_is_evidence(self):
        for raw in ('2026-01-02 10:30', '2026-01-0210:30'):
            with self.subTest(raw=raw):
                text = f'{raw} 合成记录\n条目甲'
                result = bind_recorded_time(text, span(text, '条目甲'), POLICY)
                self.assertEqual(result, dict(value=raw, role='recorded_time_raw',
                    source_ranges=[[0, len(raw)]], gap=None))

    def test_empty_title_and_markdown_prefix_are_explicitly_allowed(self):
        text = '# 2026-01-02 10:30\n条目甲'
        result = bind_recorded_time(text, span(text, '条目甲'), POLICY)
        self.assertEqual(result['value'], '2026-01-02 10:30')
        self.assertEqual(result['source_ranges'], [[2, 18]])
        strict = dict(POLICY, allow_empty_title=False)
        self.assertEqual(bind_recorded_time(text, span(text, '条目甲'), strict)['gap'],
            'raw_time_no_bound_owner')

    def test_nearest_owner_is_bounded_by_next_declared_record_title(self):
        text = '2026-01-02 10:30 甲记录\n条目甲\n2026-01-03 11:40 乙记录\n条目乙'
        self.assertEqual(bind_recorded_time(text, span(text, '条目甲'), POLICY)['value'],
            '2026-01-02 10:30')
        result = bind_recorded_time(text, span(text, '条目乙'), POLICY)
        self.assertEqual(result['value'], '2026-01-03 11:40')
        self.assertEqual(result['source_ranges'], span(text, '2026-01-03 11:40'))

    def test_object_crossing_titles_or_whole_multi_record_parent_has_no_single_time(self):
        text = '2026-01-02 10:30 甲记录\n条目甲\n2026-01-03 11:40 乙记录\n条目乙'
        for locations in ([[text.index('条目甲'), len(text)]], [[0, len(text)]],
                [*span(text, '条目甲'), *span(text, '条目乙')]):
            with self.subTest(locations=locations):
                result = bind_recorded_time(text, locations, POLICY)
                self.assertIsNone(result['value'])
                self.assertEqual(result['source_ranges'], [])
                self.assertEqual(result['gap'], 'raw_time_crosses_record_boundaries')

    def test_text_before_first_title_never_borrows_the_following_record_time(self):
        text = '前置未定块\n2026-01-02 10:30 合成记录\n条目甲'
        result = bind_recorded_time(text, span(text, '前置未定块'), POLICY)
        self.assertIsNone(result['value'])
        self.assertEqual(result['gap'], 'raw_time_before_first_record')

    def test_body_event_dates_and_unapproved_title_do_not_define_record_time(self):
        for text in ('辅助文字2026-01-02 10:30：条目甲',
                '2026-01-02\n条目甲', '2026-01-02 10:30 检验事件\n条目甲'):
            with self.subTest(text=text):
                result = bind_recorded_time(text, span(text, '条目甲'), POLICY)
                self.assertIsNone(result['value'])
                self.assertEqual(result['gap'], 'raw_time_no_bound_owner')

    def test_invalid_calendar_title_blocks_previous_owner_instead_of_borrowing_time(self):
        for raw in ('2026-01-00 10:30', '2026-02-29 10:30', '2026-01-02 24:00'):
            with self.subTest(raw=raw):
                text = f'2026-01-01 10:30 甲记录\n条目甲\n{raw} 乙记录\n条目乙'
                result = bind_recorded_time(text, span(text, '条目乙'), POLICY)
                self.assertIsNone(result['value'])
                self.assertEqual(result['gap'], 'raw_time_invalid_calendar')

    def test_no_cross_detail_admission_owner_is_invented(self):
        # A BASIC_INFO record-time label elsewhere in an admission category is
        # not an owner of this independent diagnosis detail.
        text = '初步栏目：\n条目甲'
        result = bind_recorded_time(text, span(text, '条目甲'), POLICY)
        self.assertIsNone(result['value'])
        self.assertEqual(result['gap'], 'raw_time_no_bound_owner')

    def test_identical_policy_is_business_independent(self):
        results = []
        for domain in ('用药', '医保收费', '检查检验'):
            text = f'2026-01-02 10:30 合成记录\n{domain}条目甲'
            results.append(bind_recorded_time(text, span(text, domain + '条目甲'), POLICY))
        self.assertEqual(results, [dict(value='2026-01-02 10:30', role='recorded_time_raw',
            source_ranges=[[0, 16]], gap=None)] * 3)


if __name__ == '__main__':
    unittest.main()
