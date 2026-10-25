"""Literal date arithmetic, ambiguity gaps and value-free trace metadata."""
from tests.support import test_env  # noqa: F401
import json
import unittest

from app.services.material_blocks import compute, consistency
from tests.unit import test_record_calc_missing_loop as fixtures
from tests.unit.test_record_facts_first_stage3 import packet


YEAR_FORMATS = ('2026-08-{day}', '2026/08/{day}', '2026.08.{day}', '2026年8月{day}日')
YEARLESS_FORMATS = ('08-{day}', '08/{day}', '8月{day}日')


class LiteralDates(unittest.TestCase):
    def test_each_date_family_and_written_precision(self):
        for pattern in YEAR_FORMATS + YEARLESS_FORMATS:
            suffixes = ('', ' 10:50', ' 10:50:30') if pattern in YEAR_FORMATS else ('', ' 10:50')
            for suffix in suffixes:
                with self.subTest(pattern=pattern, suffix=suffix):
                    start, stop = (pattern.format(day=day) + suffix for day in ('09', '11'))
                    result = compute.time_difference(start, stop)
                    self.assertEqual(result['value'], 48 if suffix else 2)
                    self.assertEqual(result['crossed_date_days'], 2)
                    self.assertEqual(result['granularity'], 'datetime' if suffix else 'date')

    def test_spacing_unpadded_fields_and_existing_iso(self):
        for start, stop in (
            ('8-9 1:05', '8-9 2:05'), ('8月9日1:05', '8月9日 2:05'),
            ('2026/8/9  1:05', '2026/8/9 2:05'),
            ('2026-08-09T01:05:00+08:00', '2026-08-09T02:05:00+08:00'),
            ('2026-08-09T01:05:00.500', '2026-08-09T02:05:00.500'),
        ):
            with self.subTest(start=start):
                self.assertEqual(compute.time_difference(start, stop)['value'], 1)

    def test_precision_mismatch_for_every_new_family(self):
        for pattern in YEAR_FORMATS + YEARLESS_FORMATS:
            with self.subTest(pattern=pattern):
                start, stop = (pattern.format(day=day) for day in ('09', '11'))
                with self.assertRaisesRegex(ValueError, '起止精度不一致，不能把日期当零点时刻'):
                    compute.time_difference(start, stop + ' 10:50')

    def test_invalid_calendar_and_clock_values_are_not_normalized(self):
        for value in ('13-09', '04-31', '02-30', '08-09 24:00', '08-09 10:60',
                      '08-09 10:50:30', '2026/02/29', '2026年8月32日', '08.09', '未知'):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, '日期或时刻格式无法核对'):
                    compute.time_difference(value, value)

    def test_original_negative_and_timezone_rules(self):
        self.assertEqual(compute.time_difference('2026/08/11', '2026/08/09', allow_negative=True)['value'], -2)
        self.assertEqual(compute.time_difference('08-09 11:00', '08-09 10:00', allow_negative=True)['value'], -1)
        with self.assertRaisesRegex(ValueError, '停止早于开始'):
            compute.time_difference('08-09 11:00', '08-09 10:00')
        with self.assertRaisesRegex(ValueError, '起止时区不一致'):
            compute.time_difference('2026-08-09T01:00+08:00', '2026/08/09 02:00')

    def test_yearless_calendar_gaps_even_when_negative_is_allowed(self):
        cases = (
            ('12-31 10:50', '01-01 10:50', '原文无年份，可能跨年，需人工核对年份'),
            ('08/11', '08/09', '原文无年份，可能跨年，需人工核对年份'),
            ('02-28', '03-01', '原文无年份，区间跨 2 月底，需人工核对年份'),
            ('1月1日 10:50', '3月1日 10:50', '原文无年份，区间跨 2 月底，需人工核对年份'),
            ('02-29 10:00', '02-29 11:00', '原文无年份，区间跨 2 月底，需人工核对年份'),
            ('2026-08-09', '08-11', '起止一个有年份一个没有，需人工核对'),
            ('08-09', '2026年8月11日', '起止一个有年份一个没有，需人工核对'),
        )
        for start, stop, gap in cases:
            for negative in (False, True):
                with self.subTest(start=start, stop=stop, allow_negative=negative):
                    with self.assertRaisesRegex(ValueError, gap):
                        compute.time_difference(start, stop, allow_negative=negative)

    def test_february_boundaries_outside_uncertain_interval(self):
        for start, stop in (('02-27', '02-28'), ('03-01', '03-02')):
            self.assertEqual(compute.time_difference(start, stop)['value'], 1)
        self.assertEqual(compute.time_difference('2024/02/28', '2024/03/01')['value'], 2)
        self.assertEqual(compute.time_difference('2026年2月28日', '2026年3月1日')['value'], 1)

    def test_prefetch_cannot_use_an_unchecked_yearless_anchor(self):
        self.assertIsNone(compute._time('08-09 10:50'))
        for pattern in YEAR_FORMATS:
            m = packet(pattern.format(day='09') + ' 10:50', pattern.format(day='11') + ' 10:50')
            consistency.prepare_order_durations([m])
            self.assertEqual(m['computed_facts'][0]['value'], 48)
        for start, stop in (('08-09 10:50', '08-11 10:50'),
                            ('02-28 10:50', '03-01 10:50'), ('12-31', '01-01')):
            m = packet(start, stop)
            consistency.prepare_order_durations([m])
            self.assertEqual(m['computed_facts'][0]['status'], 'missing')
            legacy = [dict(block_id='record.medications', items=[dict(name='合成药', start_time=start, stop_time=stop)])]
            self.assertEqual(compute.add_computations(legacy), [])


class LiteralDateTool(unittest.TestCase):
    calculate = fixtures.CalculationGapTests.calculate
    assert_gap = fixtures.CalculationGapTests.assert_gap

    def test_tool_accepts_each_literal_family_without_rewriting(self):
        for pattern in YEAR_FORMATS + YEARLESS_FORMATS:
            for suffix, operation, unit, expected in (('', 'days_between', '天', 2),
                                                      (' 10:50', 'hours_between', 'h', 48)):
                with self.subTest(pattern=pattern, operation=operation):
                    values = [pattern.format(day=day) + suffix for day in ('09', '11')]
                    result = self.calculate(operation, values, ['datetime'] * 2, unit)
                    self.assertEqual((result['status'], result['result']), ('computed', expected))
                    self.assertEqual([i['value'] for i in result['inputs']], values)

    def test_invented_year_still_fails_literal_gate(self):
        result = self.calculate('hours_between', ['2026-08-09 10:50', '2026-08-11 10:50'],
                                ['datetime'] * 2, 'h', text='开始08-09 10:50；停止08-11 10:50')
        self.assertEqual(result['status'], 'missing')
        self.assertEqual(set(result['missing']), {'input_value_or_unit_not_in_original'})

    def test_tool_exposes_actionable_year_gaps(self):
        for values, gap in (
            (['12-31 10:50', '01-01 10:50'], '原文无年份，可能跨年，需人工核对年份'),
            (['02-28 10:50', '03-01 10:50'], '原文无年份，区间跨 2 月底，需人工核对年份'),
            (['08-09 10:50', '2026-08-11 10:50'], '起止一个有年份一个没有，需人工核对'),
        ):
            self.assert_gap(self.calculate('hours_between', values, ['datetime'] * 2, 'h'), gap, gap)

    def test_yearless_date_only_still_requires_days(self):
        self.assert_gap(self.calculate('hours_between', ['08-09', '08-11'], ['datetime'] * 2, 'h'),
                        'date_precision_requires_days', '改用 days_between')


class DateTrace(unittest.TestCase):
    setUp = fixtures.DateOnlyRecordCalculationTests.setUp
    dispatch = fixtures.DateOnlyRecordCalculationTests.dispatch
    make = fixtures.DateOnlyRecordCalculationTests.make
    sent_tool = fixtures.DateOnlyRecordCalculationTests.sent_tool
    deliver = fixtures.DateOnlyRecordCalculationTests.deliver

    def test_trace_has_locators_and_fixed_shapes_without_literal_values(self):
        reader, inputs = self.deliver()
        values = ['08-09 10:50', '2026/08/11', '2026年8月9日10:50:30',
                  '2026-08-09T10:50+08:00', '不能进入日志的原文', 12345]
        args = dict(operation='hours_between', output_unit='h', inputs=[
            dict(inputs[0], value=value) for value in values])
        trace = reader.tool_set.observability_args('calculate_record_values', args)
        self.assertEqual([i['value_format'] for i in trace['input_formats']],
                         ['MM-DD HH:MM', 'YYYY/MM/DD', 'YYYY年M月D日 HH:MM:SS',
                          'ISO datetime', 'other', 'number'])
        for item in trace['input_formats']:
            self.assertEqual(item['source_ref'], inputs[0]['source_ref'])
            self.assertEqual(item['subrange'], inputs[0]['subrange'])
        encoded = json.dumps(trace, ensure_ascii=False)
        for value in values:
            self.assertNotIn(str(value), encoded)
        schema = next(s['function'] for s in reader.tool_set.schemas
                      if s['function']['name'] == 'calculate_record_values')
        description = schema['parameters']['properties']['inputs']['items']['properties']['value']['description']
        self.assertEqual(description, '照原文字面写，不补年份、不补时刻、不改写格式。')


class WrittenDatetimes(unittest.TestCase):
    # Printed order sheets glue the stop date to its clock: "08-1808:30".
    ORDER = '注射用奥美拉唑钠 40 mg 静脉滴 08-09 08:59 bid 08-1808:30 2025-08-12 09:45'

    def test_glued_or_spaced_date_and_clock_are_literal(self):
        for value in ('08-09 08:59', '08-0908:59', '08-18 08:30', '08-1808:30', '08-18', '08-09',
                      '2025-08-12 09:45', '2025-08-12'):
            with self.subTest(value=value):
                self.assertTrue(compute.datetime_written_in(value, self.ORDER))

    def test_digits_are_never_borrowed(self):
        for value in ('08-1', '8-18', '08-18 08:3', '08-18 8:30', '08-19', '08-12 09:45:00', '', '2025-08-1'):
            with self.subTest(value=value):
                self.assertFalse(compute.datetime_written_in(value, self.ORDER))
