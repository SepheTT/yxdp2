"""Synthetic regression for 2026-11-14: C must still fund the final report."""
from tests.support import test_env  # noqa: F401
import copy
import json
import unittest
from types import SimpleNamespace

from app.services.material_blocks.run_budget import estimate_tokens
from app.services.tool_loop_budget import ToolLoopBudget, ToolLoopBudgetExceeded


TOOLS = [dict(type='function', function=dict(name='read_material', parameters=dict(type='object')))]


def history(text='原始材料' * 20000):
    return [dict(role='system', content='按原任务提交，不能编造。'), dict(role='user', content='检查合成对象'),
        dict(role='assistant', content='已核实的逐字原文', tool_calls=[dict(id='c1', type='function',
            function=dict(name='read_material', arguments='{}'))]),
        dict(role='tool', tool_call_id='c1', content=json.dumps(dict(ok=True, results=[
            dict(source_ref='synthetic-source', content=text + '\n已核实的逐字原文')]), ensure_ascii=False))]


class ClosingCumulativeCapTests(unittest.TestCase):
    def budget(self):
        budget = ToolLoopBudget(SimpleNamespace(skill_tool_loop_max_input_tokens=111616))
        budget.max_total_input, budget.max_attempts = 360000, 60
        return budget

    def transport(self, budget, seen, response=None):
        def call(messages, tools, **kwargs):
            payload = budget.payload(messages, tools, kwargs)
            reserved = budget.reserve_attempt(payload)
            # No cached_tokens: exactly the whole synthetic request was computed.
            budget.record_usage(reserved, dict(prompt_tokens=estimate_tokens(payload)))
            seen.append(copy.deepcopy(payload))
            return response or dict(content='已核实部分；其余未完成，需人工。', finish_reason='stop')
        return call

    def test_closing_compacts_to_remaining_c_not_just_single_request_cap(self):
        budget, seen = self.budget(), []
        budget.total_input = 350379
        messages = history()
        original = copy.deepcopy(messages)
        result = budget.finalize(messages, call_model=self.transport(budget, seen), kwargs={},
            reason='cumulative_input_cap')
        self.assertNotIn('failure', result['audit'])
        self.assertEqual(len(seen), 1)
        self.assertLessEqual(estimate_tokens(seen[0]), 9621)
        self.assertLessEqual(budget.total_input, 360000)
        self.assertIn('已核实的逐字原文', seen[0]['messages'][-2]['content'])
        self.assertIn('synthetic-source', seen[0]['messages'][-2]['content'])
        self.assertEqual(messages, original)

    def test_small_previous_growth_cannot_spend_the_closing_reserve(self):
        budget = self.budget()
        previous = history('短材料')
        budget.reserve_attempt(budget.payload(previous, TOOLS, {}))
        current = [*previous, dict(role='assistant', content='继续'), dict(role='tool', content='小回执')]
        size = estimate_tokens(budget.payload(current, TOOLS, {}))
        growth = budget.admission_tokens(budget.payload(current, TOOLS, {}))
        budget.total_input = 360000 - growth - (size + growth) - 1
        # Previous reserve passes, but cannot cover an uncached current request
        # followed by the next large tool response (bounded only by S).
        self.assertEqual(budget.stop_reason(current, TOOLS, {}), 'cumulative_input_cap')

    def test_nested_transport_also_leaves_room_for_uncached_closing(self):
        budget = self.budget()
        payload = budget.payload(history('短材料'), [], {})
        budget.total_input = budget.max_total_input - budget.max_input
        before = budget.total_input
        with budget.activate(), self.assertRaisesRegex(ToolLoopBudgetExceeded, 'cumulative_input_cap'):
            budget.reserve_attempt(payload)
        self.assertEqual((budget.total_input, budget.attempts), (before, 0))

    def test_unexpected_large_tool_result_still_allows_a_bounded_closing_call(self):
        budget, seen = self.budget(), []
        messages = history('小材料')
        budget.total_input = 220000
        self.assertIsNone(budget.stop_reason(messages, TOOLS, {}))
        self.transport(budget, seen)(messages, TOOLS)
        messages.extend([dict(role='assistant', content='读取'),
            dict(role='tool', content=json.dumps(dict(content='突增原文' * 60000), ensure_ascii=False))])
        self.assertEqual(budget.stop_reason(messages, TOOLS, {}), 'cumulative_input_cap')
        result = budget.finalize(messages, call_model=self.transport(budget, seen), kwargs={},
            reason='cumulative_input_cap')
        self.assertNotIn('failure', result['audit'])
        self.assertEqual(len(seen), 2)
        self.assertLessEqual(budget.total_input, budget.max_total_input)
        self.assertLessEqual(estimate_tokens(seen[-1]), budget.max_input)

    def test_submit_only_closing_also_fits_remaining_c(self):
        budget, seen = self.budget(), []
        budget.total_input = 350379
        result = budget.finalize(history(), call_model=self.transport(budget, seen), kwargs={},
            reason='cumulative_input_cap', submission_tools=TOOLS, submit_tool=lambda _: dict(ok=True))
        self.assertNotIn('failure', result['audit'])
        self.assertEqual(len(seen), 1)
        self.assertLessEqual(budget.total_input, budget.max_total_input)


if __name__ == '__main__':
    unittest.main()
