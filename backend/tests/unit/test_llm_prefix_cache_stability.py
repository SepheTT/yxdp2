"""Changing host reminders must not rewrite messages already sent."""
from tests.support import test_env  # noqa: F401
import copy
import unittest
from types import SimpleNamespace
from app.services.structured_table_result_service import TableRowAccumulator
from app.services.tool_loop_budget import ToolLoopBudget


class ReminderPrefixTests(unittest.TestCase):
    def accumulator(self, *, items=False):
        a=TableRowAccumulator(item_contract={'object_collection':'table_objects'} if items else None)
        a.loop_budget=ToolLoopBudget(SimpleNamespace())
        a.steps=[]
        if items:a.item_snapshot={'object_ids':['object'],'check_ids':['first','second']}
        return a

    def test_item_count_changes_append_without_rewriting_previous_request(self):
        a=self.accumulator(items=True)
        messages=[{'role':'system','content':'fixed policy'}, {'role':'user','content':'fixed input'}]
        a.compact_history(messages,[{'function':{'name':'append_table_rows'}}],{})
        first=copy.deepcopy(messages)
        self.assertIn('已保存0项，尚余2项',first[-1]['content'])
        messages.extend([{'role':'assistant','content':'submitted'}, {'role':'tool','content':'saved'}])
        a.item_rows[('object','first')]={}
        a.compact_history(messages,[{'function':{'name':'append_table_rows'}}],{})
        second=copy.deepcopy(messages)
        self.assertEqual(second[:len(first)],first)
        self.assertIn('已保存1项，尚余1项',second[-1]['content'])
        messages.extend([{'role':'assistant','content':'submitted next'}, {'role':'tool','content':'saved next'}])
        a.item_rows[('object','second')]={}
        a.compact_history(messages,[{'function':{'name':'append_table_rows'}}],{})
        self.assertEqual(messages[:len(second)],second)
        self.assertIn('已保存2项，尚余0项',messages[-1]['content'])
        self.assertIn('最后只输出{"complete":true}',messages[-1]['content'])

    def test_unchanged_reminder_is_not_duplicated(self):
        a=self.accumulator(items=True);messages=[];tools=[{}]
        a.compact_history(messages,tools,{})
        first=copy.deepcopy(messages)
        a.compact_history(messages,tools,{})
        self.assertEqual(messages,first)

    def test_reader_reminder_retirement_and_reactivation_preserve_prefix(self):
        a=self.accumulator();messages=[{'role':'system','content':'fixed'}];tools=[{}]
        a.reads_since_submit=2
        a.compact_history(messages,tools,{})
        first=copy.deepcopy(messages)
        a.reads_since_submit=0
        a.compact_history(messages,tools,{})
        self.assertEqual(messages,first)
        a.reads_since_submit=3
        a.compact_history(messages,tools,{})
        self.assertEqual(messages[:len(first)],first)
        self.assertIn('已连续读取3次',messages[-1]['content'])

    def test_pending_tool_pair_defers_reminder_and_preserves_prefix(self):
        a=self.accumulator(items=True)
        messages=[{'role':'assistant','tool_calls':[{'id':'pending','function':{'name':'read'}}]}]
        first=copy.deepcopy(messages)
        a.compact_history(messages,[{}],{})
        self.assertEqual(messages,first)
