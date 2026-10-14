"""Performance sampling must tolerate noise without hiding real regressions."""
import os
import unittest
from unittest.mock import Mock, patch

from tests.support.timing import SCALE_ENV, assert_warm_min_duration


class WarmPerformanceTests(unittest.TestCase):
    def measure(self, durations, *, operation=None, check_result=None):
        clock = [point for duration in durations for point in (100, 100 + duration)]
        env = {k: v for k, v in os.environ.items() if k != SCALE_ENV}
        with patch.dict(os.environ, env, clear=True),                 patch('tests.support.timing.time.monotonic', side_effect=clock) as timer:
            result = assert_warm_min_duration(self, operation or Mock(return_value='valid'),
                threshold=2.5, check_result=check_result or Mock())
        self.assertEqual(timer.call_count, 6)
        return result

    def test_slow_samples_do_not_hide_one_sample_within_original_threshold(self):
        operation = Mock(side_effect=['warm', 'first', 'second', 'third'])
        checked = Mock()
        self.assertEqual(self.measure([2.627, 2.4, 2.616],
            operation=operation, check_result=checked), 'third')
        self.assertEqual(operation.call_count, 4)
        self.assertEqual([call.args[0] for call in checked.call_args_list],
                         ['warm', 'first', 'second', 'third'])

    def test_all_slow_samples_fail_with_all_measurements(self):
        with self.assertRaisesRegex(AssertionError, 'warm durations='):
            self.measure([2.627, 2.616, 2.7])

    def test_equality_to_original_threshold_still_fails(self):
        with self.assertRaises(AssertionError):
            self.measure([2.5, 2.5, 2.5])

    def test_fast_sample_cannot_hide_wrong_warm_or_measured_result(self):
        for bad_index in range(4):
            with self.subTest(bad_index=bad_index):
                values = ['valid'] * 4
                values[bad_index] = 'wrong'
                with self.assertRaisesRegex(AssertionError, 'wrong'):
                    self.measure([1, 1, 1], operation=Mock(side_effect=values),
                        check_result=lambda result: self.assertEqual(result, 'valid'))

    def test_operation_error_is_not_retried_into_a_passing_sample(self):
        operation = Mock(side_effect=['valid', RuntimeError('query failed'), 'valid', 'valid'])
        with self.assertRaisesRegex(RuntimeError, 'query failed'):
            self.measure([1, 1, 1], operation=operation)
        self.assertEqual(operation.call_count, 2)


class PerfTimeScaleTests(unittest.TestCase):
    def run_with_scale(self, scale, durations):
        clock = [point for duration in durations for point in (100, 100 + duration)]
        with patch.dict(os.environ, {SCALE_ENV: scale}),                 patch('tests.support.timing.time.monotonic', side_effect=clock):
            return assert_warm_min_duration(self, Mock(return_value='valid'),
                threshold=2.5, check_result=Mock())

    def test_scale_only_widens_the_time_limit(self):
        self.assertEqual(self.run_with_scale('2', [4.3, 4.4, 4.5]), 'valid')
        with self.assertRaisesRegex(AssertionError, r'scale 2'):
            self.run_with_scale('2', [5.0, 5.1, 5.2])

    def test_scale_never_hides_wrong_results(self):
        clock = [point for duration in [1, 1, 1] for point in (100, 100 + duration)]
        with patch.dict(os.environ, {SCALE_ENV: '2'}),                 patch('tests.support.timing.time.monotonic', side_effect=clock):
            with self.assertRaisesRegex(AssertionError, 'wrong'):
                assert_warm_min_duration(self, Mock(side_effect=['valid', 'wrong', 'valid', 'valid']),
                    threshold=2.5, check_result=lambda value: self.assertEqual(value, 'valid'))

    def test_scale_below_one_or_invalid_is_rejected(self):
        for raw in ('0.5', 'abc', '-2'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                self.run_with_scale(raw, [1, 1, 1])

