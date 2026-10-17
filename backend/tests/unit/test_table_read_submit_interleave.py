"""Submitted source history shrinks; host evidence and partial rows survive."""
from tests.support import test_env  # noqa: F401
import copy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services.structured_table_result_service import TableRowAccumulator, TABLE_BASIS_PROMPT
from app.services.tool_loop_budget import ToolLoopBudget
from tests.unit import test_table_output_truncation as fixture


class TableHistoryTests(unittest.TestCase):
    def setUp(self, max_input=None):
        self.acc = TableRowAccumulator()
        # History is compacted only under input pressure (a cache miss costs the whole request).
        self.budget = ToolLoopBudget(SimpleNamespace(**({'skill_tool_loop_max_input_tokens': max_input} if max_input else {})))
        self.steps = []
        self.acc.bind_budget(self.budget, self.steps)
        self.hit = dict(source_ref='s1', page_no=1, content='合成逐字原文。'*1000)
        self.messages = [dict(role='tool', tool_call_id='read1', content=json.dumps(
            dict(ok=True, results=[self.hit], continuation='next'), ensure_ascii=False))]

    def submit(self, ref='s1', quote='合成逐字原文。'):
        source = dict(source_ref='s1', document_id='doc', document_name='合成资料',
                      page_no=1, excerpt=self.hit['content'])
        with patch('app.services.structured_table_result_service.delivered_sources', return_value=[source]):
            return self.acc.append(dict(start_row=0, columns=['内容'], rows=[dict(
                cells={'内容':'合成'}, basis=[dict(source_ref=ref, quote=quote, page_no=1)])]))

    def test_only_actually_sent_and_submitted_sources_are_compacted(self):
        self.setUp(max_input=5000)  # under input pressure
        original = copy.deepcopy(self.messages)
        self.submit()
        self.budget.stop_reason(self.messages, [dict(type='function')], {})
        self.assertEqual(self.messages, original)  # dispatch alone is not delivery
        self.budget.input_sent(self.messages)
        self.budget.stop_reason(self.messages, [dict(type='function')], {})
        reduced = json.loads(self.messages[0]['content'])
        self.assertNotIn('content', reduced['results'][0])
        receipt = reduced['results'][0]['previously_delivered_original']
        self.assertEqual(receipt['source_ref'], 's1')
        self.assertEqual(receipt['page_no'], 1)
        self.assertEqual(receipt['chars'], len(self.hit['content']))
        self.assertEqual(reduced['continuation'], 'next')
        table, _ = self.acc.finish('{"complete":true}')
        self.assertEqual(table['rows'][0]['basis'][0]['quote'], '合成逐字原文。')
        self.assertEqual(table['rows'][0]['status'], '已核对依据')
        self.assertEqual(self.steps[0]['tool'], 'table_context_compaction')

    def test_below_input_pressure_history_is_never_rewritten(self):
        original = copy.deepcopy(self.messages)
        self.budget.input_sent(self.messages)
        self.submit()
        self.budget.stop_reason(self.messages, [dict(type='function')], {})
        self.assertEqual(self.messages[0], original[0])
        self.assertFalse([s for s in self.steps if s.get('tool') == 'table_context_compaction'])

    def test_current_section_stays_full_for_multiple_batches_until_next_read(self):
        self.setUp(max_input=5000)  # under input pressure
        self.acc.returned('read_skill_kb_section', dict(ok=True, results=[self.hit]))
        self.budget.input_sent(self.messages)
        self.submit()
        self.acc.returned('append_table_rows', dict(ok=True, read_batch_closed=True))
        self.budget.stop_reason(self.messages, [dict(type='function')], {})
        self.assertEqual(json.loads(self.messages[0]['content'])['results'][0], self.hit)
        self.acc.returned('read_skill_kb_section', dict(ok=True, results=[dict(source_ref='s2')]))
        self.budget.stop_reason(self.messages, [dict(type='function')], {})
        self.assertNotIn('content', json.loads(self.messages[0]['content'])['results'][0])

    def test_mixed_section_compacts_only_submitted_ref_and_preserves_unread_tail(self):
        payload = json.loads(self.messages[0]['content'])
        other = dict(source_ref='s2', page_no=2, content='尚未提交的完整原文')
        payload['results'].append(other)
        self.messages[0]['content'] = json.dumps(payload, ensure_ascii=False)
        self.budget.input_sent(self.messages)
        self.submit()
        self.acc.compact_history(self.messages, [], {}, force=True)
        reduced = json.loads(self.messages[0]['content'])
        self.assertNotIn('content', reduced['results'][0])
        self.assertEqual(reduced['results'][1], other)

    def test_unsubmitted_or_rejected_sources_keep_originals(self):
        for bad in ('unsubmitted', 'forged', 'bad_quote'):
            with self.subTest(bad=bad):
                self.setUp()
                if bad != 'unsubmitted':
                    self.submit(ref='forged' if bad=='forged' else 's1',
                                quote='未交付原文' if bad=='bad_quote' else '合成逐字原文。')
                self.budget.input_sent(self.messages)
                self.budget.stop_reason(self.messages, [], {})
                self.assertEqual(json.loads(self.messages[0]['content'])['results'][0], self.hit)

    def test_nudge_after_two_reads_and_before_input_pressure_no_duplicate(self):
        self.acc.returned('read_skill_kb_section', dict(ok=True, results=[self.hit]))
        self.budget.stop_reason(self.messages, [dict(type='function')], {})
        self.assertEqual(len(self.messages), 1)
        self.acc.returned('read_skill_kb_section', dict(ok=True, results=[self.hit]))
        self.budget.stop_reason(self.messages, [dict(type='function')], {})
        self.assertIn('append_table_rows', self.messages[-1]['content'])
        self.assertIn('已保存0行', self.messages[-1]['content'])
        self.budget.stop_reason(self.messages, [dict(type='function')], {})
        self.assertEqual(len(self.messages), 2)
        self.acc.returned('append_table_rows', dict(ok=False))
        self.budget.stop_reason(self.messages, [dict(type='function')], {})
        self.assertEqual(len(self.messages), 2)
        reminder = self.messages[-1].copy()
        self.submit()
        self.acc.returned('append_table_rows', dict(ok=True, read_batch_closed=True))
        self.budget.stop_reason(self.messages, [dict(type='function')], {})
        self.assertEqual(len(self.messages), 2)
        self.assertEqual(self.messages[-1], reminder)
        self.assertIsNone(self.acc.reminder)
        self.setUp()
        self.budget.max_input = 5000
        self.acc.returned('read_skill_kb_section', dict(ok=True, results=[self.hit]))
        self.budget.stop_reason(self.messages, [dict(type='function')], {})
        self.assertIn('输入预算', self.messages[-1]['content'])

    def test_prompt_explicitly_orders_each_read_and_save(self):
        self.assertIn('读一节→立即用append_table_rows提交这一节整理出的行→再读下一节', TABLE_BASIS_PROMPT)
        self.assertIn('已提交的行会被平台保存', TABLE_BASIS_PROMPT)


class TableInterleavePG(unittest.TestCase):
    setUpClass = classmethod(fixture.TableOutputTruncationPG.setUpClass.__func__)
    tearDownClass = classmethod(fixture.TableOutputTruncationPG.tearDownClass.__func__)
    connection = fixture.TableOutputTruncationPG.connection
    setUp = fixture.TableOutputTruncationPG.setUp
    guide = fixture.TableOutputTruncationPG.guide
    draft = fixture.TableOutputTruncationPG.draft
    assets = fixture.TableOutputTruncationPG.assets
    run_book = fixture.TableOutputTruncationPG.run_book

    def test_36_pages_alternate_save_and_read_under_small_input_cap(self):
        result, seen, _ = self.run_book(max_input=40000)
        table = result['output_object']
        self.assertEqual(len(table['rows']), 180)
        self.assertEqual(table['completion']['status'], 'complete')
        self.assertEqual(table['completion']['last_basis_page_no'], 36)
        self.assertTrue(table['reading_progress'][0]['complete'])
        self.assertEqual([r['basis'][0]['page_no'] for r in table['rows']],
                         [p for p in range(1,37) for _ in range(5)])
        self.assertTrue(any(s['tool']=='table_context_compaction' for s in result['trace']['steps']))
        self.assertNotIn('tool_loop_max_steps_reached', result['warnings'])

    def test_read_ahead_model_responds_to_host_reminder(self):
        result, seen, _ = self.run_book(max_input=40000, wait_for_reminder=True)
        self.assertEqual(len(result['output_object']['rows']), 180)
        self.assertEqual(result['output_object']['completion']['status'], 'complete')
        self.assertTrue(any('[宿主表格提交提醒]' in (m.get('content') or '') for request in seen for m in request))

    def test_ignored_submit_gate_keeps_rows_and_unread_progress(self):
        result, _, book = self.run_book(max_input=40000, stop_submitting_after=2)
        table = result['output_object']
        self.assertEqual(len(table['rows']), 10)
        self.assertEqual(table['completion']['status'], 'partial')
        self.assertEqual(table['completion']['reason'], 'execution_interrupted')
        self.assertEqual(table['completion']['last_basis_page_no'], 2)
        self.assertEqual(table['completion']['row_count'], 10)
        self.assertFalse(table['reading_progress'][0]['complete'])
        self.assertGreater(table['reading_progress'][0]['last_delivered_page_no'], 2)
        self.assertEqual(table['reading_progress'][0]['last_delivered_page_no'], 4)
        self.assertEqual(result['verification_status'], 'needs_manual')
        self.assertEqual(book['整理状态']['B2'].value, 10)
