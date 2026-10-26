"""A transport retry shares input admission; a new model turn does not."""
from tests.support import test_env  # noqa: F401
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx

from app.llm.content_stream import ContentIdleTimeout
from app.services.tool_loop_budget import ToolLoopBudget
from tests.unit import test_budget_actual_compute as fixtures


class RetryInputTests(unittest.TestCase):
    def setUp(self):
        fixtures.TransportUsageTests.setUp(self)
        self.cfg.llm_retry_attempts = 2
        self.stack.enter_context(patch.object(self.svc.time, 'sleep'))

    def response(self):
        return fixtures.TransportUsageTests.response(self, json=dict(
            choices=[dict(message=dict(content='完成'), finish_reason='stop')],
            usage=fixtures.CACHED))

    def test_cutoff_then_success_uses_only_final_usage(self):
        for failure in (ContentIdleTimeout, httpx.ReadTimeout, httpx.RemoteProtocolError):
            with self.subTest(failure=failure.__name__):
                loop = ToolLoopBudget(self.cfg)
                with patch.object(self.svc, 'guarded_post', side_effect=[failure('cutoff'), self.response()]), loop.activate():
                    result = self.svc._call_llm_with_tools(fixtures.history(1), [])
                self.assertEqual(result['content'], '完成')
                self.assertEqual(loop.total_input, 300)
                self.assertEqual(loop.attempts, 2)

    def test_repeated_cutoffs_keep_one_estimate(self):
        loop = ToolLoopBudget(self.cfg)
        admitted = []
        original = loop.reserve_attempt
        def reserve(*args, **kwargs):
            value = original(*args, **kwargs)
            admitted.append(loop.total_input)
            return value
        with patch.object(loop, 'reserve_attempt', side_effect=reserve), \
                patch.object(self.svc, 'guarded_post', side_effect=ContentIdleTimeout('cutoff')), loop.activate():
            with self.assertRaises(ContentIdleTimeout):
                self.svc._call_llm_with_tools(fixtures.history(1), [])
        self.assertEqual(loop.attempts, 3)
        self.assertTrue(admitted[0] > 0)
        self.assertTrue(admitted == [admitted[0]] * 3, 'retry input was counted again')

    def test_retry_reuses_pool_and_material_input_reservations(self):
        loop = ToolLoopBudget(self.cfg)
        material = SimpleNamespace(remaining=lambda: 900)
        from unittest.mock import Mock
        material.reserve, material.reconcile = Mock(return_value=123), Mock()
        with patch('app.services.material_blocks.run_budget.ACTIVE', SimpleNamespace(get=lambda: material)), \
                patch('app.services.patient_record_models.skill_run_target', return_value=self.target), \
                patch('app.services.runtime_limits.reserve_pool', return_value=dict(run_id='test')) as pool, \
                patch('app.services.runtime_limits.record_pool_usage') as usage, \
                patch.object(self.svc, 'guarded_post', side_effect=[ContentIdleTimeout('cutoff'), self.response()]), \
                loop.activate():
            self.svc._call_llm_with_tools(fixtures.history(1), [], patient_record_run_id='test')
        self.assertEqual(pool.call_count, 1)
        self.assertEqual(usage.call_count, 1)
        # The retry is still counted as an attempt, but adds no input.
        self.assertEqual(material.reserve.call_count, 2)
        self.assertEqual(material.reserve.call_args_list[1].kwargs['tokens'], 0)
        self.assertEqual(material.reconcile.call_count, 1)
        self.assertEqual(material.reconcile.call_args.args[0], 123)

    def test_normal_turns_including_identical_requests_are_separate(self):
        loop = ToolLoopBudget(self.cfg)
        for rounds in (1, 2, 2):
            with patch.object(self.svc, 'guarded_post', return_value=self.response()), loop.activate():
                self.svc._call_llm_with_tools(fixtures.history(rounds), [])
        self.assertEqual(loop.total_input, 900)
        self.assertEqual(loop.attempts, 3)

    def test_two_cutoffs_then_success_use_final_usage_once(self):
        loop = ToolLoopBudget(self.cfg)
        with patch.object(self.svc, 'guarded_post', side_effect=[
                ContentIdleTimeout('cutoff'), ContentIdleTimeout('cutoff'), self.response()]), loop.activate():
            self.svc._call_llm_with_tools(fixtures.history(1), [])
        self.assertEqual(loop.total_input, 300)
        self.assertEqual(loop.attempts, 3)

    def test_append_only_turn_retries_keep_the_original_growth_estimate(self):
        loop = ToolLoopBudget(self.cfg)
        with patch.object(self.svc, 'guarded_post', return_value=self.response()), loop.activate():
            self.svc._call_llm_with_tools(fixtures.history(1), [])
        before = loop.total_input
        reservations = []
        original = loop.reserve_attempt
        def reserve(*args, **kwargs):
            value = original(*args, **kwargs)
            reservations.append(value)
            return value
        with patch.object(loop, 'reserve_attempt', side_effect=reserve), \
                patch.object(self.svc, 'guarded_post', side_effect=ContentIdleTimeout('cutoff')), loop.activate():
            with self.assertRaises(ContentIdleTimeout):
                self.svc._call_llm_with_tools(fixtures.history(2), [])
        self.assertTrue(reservations == [reservations[0]] * 3, 'growth reservation changed on retry')
        self.assertEqual(loop.total_input, before + reservations[0])

    def test_retry_still_obeys_the_attempt_limit(self):
        loop = ToolLoopBudget(self.cfg)
        loop.max_attempts = 2  # One attempt is reserved for finalization.
        with patch.object(self.svc, 'guarded_post', side_effect=ContentIdleTimeout('cutoff')) as post, loop.activate():
            with self.assertRaisesRegex(RuntimeError, 'model_attempt_cap'):
                self.svc._call_llm_with_tools(fixtures.history(1), [])
        self.assertEqual(post.call_count, 1)

    def test_retry_does_not_require_room_for_a_second_input(self):
        loop = ToolLoopBudget(self.cfg)
        def cutoff(*args, **kwargs):
            if loop.attempts == 1:
                loop.max_total_input = loop.total_input
                raise ContentIdleTimeout('cutoff')
            return self.response()
        with patch.object(self.svc, 'guarded_post', side_effect=cutoff), loop.activate():
            self.svc._call_llm_with_tools(fixtures.history(1), [])
        self.assertEqual(loop.total_input, 300)
        self.assertEqual(loop.attempts, 2)
