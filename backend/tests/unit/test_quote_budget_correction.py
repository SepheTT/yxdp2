"""Generic sent-text correction and cache-aware cumulative budget regression."""
from tests.support import test_env  # noqa: F401
import copy
import json
from types import SimpleNamespace
import unittest

from app.services.check_items_contract import resolve_item_basis
from app.services.structured_table_result_service import TableRowAccumulator
from app.services.tool_loop_budget import ToolLoopBudget
from tests.unit import test_check_items_basis_correction as correction_fixture


class QuoteHintTests(unittest.TestCase):
    def fixture(self, text):
        helper = correction_fixture.BasisCorrection()
        f = helper.fixture('record')
        self.addCleanup(helper.doCleanups)
        self.addCleanup(f.doCleanups)
        ref = f.window('reference', text)
        f.acc.item_input.packet_scope = True
        f.acc.item_input.input_gaps = []
        return f, ref

    def rejected(self, f, ref, quote, **kwargs):
        accepted, rejected = resolve_item_basis([dict(source_ref=ref, quote=quote)],
            registry=f.registry, run_id='run', context=f.context, conn=None,
            delivery=f.delivery, packet_scope=True, **kwargs)
        self.assertFalse(accepted)
        self.assertEqual(rejected[0]['code'], 'quote_not_actually_sent')
        return rejected[0]

    def test_one_character_typo_receipt_points_to_exact_original_and_retry_passes(self):
        text = '禁止与伊曲康唑合用。'
        quote = '禁止与伊取康唑合用。'
        f, ref = self.fixture('本节原文：' + text + '其他说明。')
        row = f.row(basis=[f.claim(f.object_ref), dict(source_ref=ref, quote=quote)])
        receipt = f.append([row])
        gap = next(g for g in receipt['correction_rows'][0]['gaps'] if g['code'] == 'citation_rejected')
        rejected = gap['rejected_citations'][0]
        self.assertEqual(rejected['suggested_quote'], text)
        self.assertEqual(rejected['first_difference_position'], 5)
        self.assertIn('第5字', rejected['reason'])
        self.assertIn('请照抄这段原文', rejected['reason'])
        self.assertIn(text, rejected['reason'])
        self.assertEqual(f.acc.item_rows['o0', 'c0']['conclusion_code'], 'manual_required')
        row['basis'][1]['quote'] = rejected['suggested_quote']
        f.append([row])
        self.assertEqual(f.acc.item_rows['o0', 'c0']['conclusion_code'], 'issue')

    def test_closest_fragment_is_selected_within_the_same_sent_source(self):
        f, ref = self.fixture('前段无关说明。禁止与伊曲康唑合用。末段无关说明。')
        rejected = self.rejected(f, ref, '禁止与伊取康唑合用。')
        self.assertEqual(rejected['suggested_quote'], '禁止与伊曲康唑合用。')
        self.assertEqual(rejected['first_difference_position'], 5)

    def test_no_similar_fragment_keeps_original_receipt(self):
        from app.services.check_items_contract import CITATION_CORRECTION_REASONS
        f, ref = self.fixture('甲乙丙丁戊己庚辛')
        receipt = f.append([f.row(basis=[f.claim(f.object_ref), dict(source_ref=ref, quote='完全无关文字')])])
        rejected = receipt['correction_rows'][0]['gaps'][-1]['rejected_citations'][0]
        self.assertNotIn('suggested_quote', rejected)
        self.assertEqual(rejected['reason'], CITATION_CORRECTION_REASONS['quote_not_actually_sent'])

    def test_unsent_and_out_of_scope_text_never_enters_hint(self):
        text = '禁止与伊曲康唑合用。'
        f, ref = self.fixture('甲乙丙丁戊己庚辛' + text)
        window = f.registry.delivery_windows[ref]
        window['sent_ranges'] = [[0, 8]]
        self.assertNotIn('suggested_quote', self.rejected(f, ref, text.replace('曲', '取')))
        window['sent_ranges'] = [[0, len(window['text'])]]
        self.assertNotIn('suggested_quote', self.rejected(f, ref, text.replace('曲', '取'), source_ranges={ref: [(0, 8)]}))

    def test_long_hint_is_bounded_and_includes_first_difference(self):
        text = '甲' * 260 + '乙丙丁' + '戊' * 260
        f, ref = self.fixture(text)
        rejected = self.rejected(f, ref, text.replace('乙', '错'))
        hint = rejected['suggested_quote']
        self.assertLessEqual(len(hint), 240)
        self.assertIn('乙', hint)
        self.assertIn(hint, text)
        self.assertEqual(rejected['first_difference_position'], 261)


class BudgetPressureTests(unittest.TestCase):
    def accumulator(self):
        acc = TableRowAccumulator(item_contract=dict(object_collection='table_objects'))
        acc.loop_budget = ToolLoopBudget(SimpleNamespace())
        acc.loop_budget.max_input = 100000
        acc.loop_budget.max_total_input = 200000
        acc.item_snapshot = dict(object_ids=['o'], check_ids=['c'])
        acc.steps = []
        return acc

    def cumulative_rounds(self, totals):
        acc = self.accumulator()
        messages = [dict(role='user', content='已交付的合成任务')]
        acc.item_input = SimpleNamespace(delivery=SimpleNamespace(returned=lambda *args: None))
        for total in totals:
            acc.loop_budget.total_input = total
            acc.compact_history(messages, [{}], {})
            # Cumulative use only reminds; reads stay open before and after saving.
            self.assertFalse(acc.budget_pressure)
            self.assertIsNone(acc.before_read('search_skill_kb', {}))
            acc.returned('append_table_rows', dict(ok=True, read_batch_closed=True))
            self.assertIsNone(acc.before_read('search_skill_kb', {}))
        return [m['content'] for m in messages if '累计输入额度' in (m.get('content') or '')]

    def test_cumulative_plus_closing_reserve_reminds_once_at_65_percent_without_pausing_reads(self):
        # total + the bounded closing request (S=100000) against cap 200000.
        notices = self.cumulative_rounds([29999, 30000, 33000, 40000])
        self.assertEqual(len(notices), 1)
        self.assertIn('65%', notices[0])
        self.assertIn('先把已查清的项保存，再继续查剩下的', notices[0])

    def test_cumulative_reminds_again_after_crossing_80_percent(self):
        notices = self.cumulative_rounds([30000, 40000, 60000, 65000, 70000])
        self.assertEqual(len(notices), 2)
        self.assertIn('65%', notices[0])
        self.assertIn('80%', notices[1])

    def test_single_request_pressure_still_triggers_without_cumulative_cap(self):
        acc = self.accumulator()
        acc.loop_budget.max_total_input = None
        acc.loop_budget.max_input = 1000
        tools = [{}]

        below = [dict(role='user', content='甲' * 76)]
        self.assertEqual(acc.loop_budget.estimate_tokens(acc.loop_budget.payload(below, tools, {})), 649)
        acc.compact_history(below, tools, {})
        self.assertFalse(acc.budget_pressure)
        self.assertIsNone(acc.before_read('search_skill_kb', {}))

        at_threshold = [dict(role='user', content='甲' * 78)]
        self.assertEqual(acc.loop_budget.estimate_tokens(acc.loop_budget.payload(at_threshold, tools, {})), 650)
        acc.compact_history(at_threshold, tools, {})
        self.assertTrue(acc.budget_pressure)
        self.assertEqual(acc.before_read('search_skill_kb', {})['error'], 'table_submit_required')

    def compact_case(self, *, filler, cached=None, tools=None, previous_tools=None, force=False, max_input=1000):
        acc = self.accumulator()
        acc.loop_budget.max_input = max_input
        if cached is not None:
            acc.loop_budget.record_usage(None, dict(prompt_tokens=10000,
                prompt_tokens_details=dict(cached_tokens=cached)))
        if previous_tools is not None:
            from app.services.tool_loop_budget import request_growth
            _, acc.loop_budget.last_request = request_growth(None,
                acc.loop_budget.payload([dict(role='user', content='earlier')], previous_tools, {}))
        stale = json.dumps(dict(results=[dict(source_ref='r', content='原文' * filler)]), ensure_ascii=False)
        messages = [dict(role='tool', content=stale),
                    dict(role='assistant', tool_calls=[dict(id='saved', function=dict(name='append_table_rows'))]),
                    dict(role='tool', tool_call_id='saved', content='{}'),
                    dict(role='user', content='保留任务说明' * 1200)]
        acc.sent_hashes.add(acc._digest(stale))
        before = copy.deepcopy(messages)
        acc.compact_history(messages, tools or [], {}, force=force)
        return acc, messages, before

    def test_small_saving_without_stats_preserves_messages_and_sent_hashes(self):
        acc, messages, before = self.compact_case(filler=250)
        self.assertEqual(messages, before)
        self.assertEqual(acc.sent_hashes, {acc._digest(before[0]['content'])})
        self.assertFalse(acc.steps)

    def test_large_saving_without_stats_compacts(self):
        acc, messages, _ = self.compact_case(filler=10000)
        self.assertNotIn('content', json.loads(messages[0]['content'])['results'][0])
        self.assertEqual(acc.steps[0]['tool'], 'table_context_compaction')

    def test_cache_loss_exceeds_savings_skip_even_when_forced(self):
        acc, messages, before = self.compact_case(filler=10000, cached=9900, force=True)
        self.assertEqual(messages, before)
        self.assertFalse(acc.steps)

    def test_cache_loss_skips_when_next_round_still_fits(self):
        acc, messages, before = self.compact_case(filler=10000, cached=9900, max_input=100000)
        self.assertEqual(messages, before)
        self.assertFalse(acc.steps)

    def test_compaction_required_when_next_round_would_exceed_request_ceiling(self):
        # Unprofitable by cache cost, but without it the next round cannot be sent.
        acc, messages, _ = self.compact_case(filler=10000, cached=9900, max_input=15000)
        self.assertNotIn('content', json.loads(messages[0]['content'])['results'][0])
        self.assertEqual(acc.steps[0]['tool'], 'table_context_compaction')

    def test_saving_exceeds_measured_cache_loss_compacts(self):
        acc, messages, _ = self.compact_case(filler=10000, cached=1000)
        self.assertNotIn('content', json.loads(messages[0]['content'])['results'][0])
        self.assertEqual(acc.steps[0]['tool'], 'table_context_compaction')

    def test_measured_zero_cache_hits_allow_small_positive_saving(self):
        acc, messages, _ = self.compact_case(filler=250, cached=0)
        self.assertNotIn('content', json.loads(messages[0]['content'])['results'][0])
        self.assertTrue(acc.steps)

    def test_missing_usage_resets_cache_estimate_without_changing_accounting(self):
        budget = ToolLoopBudget(SimpleNamespace())
        budget.total_input = 9000
        budget.record_usage(1000, dict(prompt_tokens=10000,
            prompt_tokens_details=dict(cached_tokens=9500)))
        self.assertEqual(budget.total_input, 8500)
        self.assertEqual(budget.last_cache_hit_ratio, 0.95)
        budget.record_usage(None, {})
        self.assertIsNone(budget.last_cache_hit_ratio)
        self.assertEqual(budget.total_input, 8500)

    def test_changed_closing_tools_have_no_prefix_cache_to_lose(self):
        acc, messages, _ = self.compact_case(filler=250, cached=9900, previous_tools=[{}], force=True)
        self.assertNotIn('content', json.loads(messages[0]['content'])['results'][0])
        self.assertTrue(acc.steps)


if __name__ == '__main__':
    unittest.main()
