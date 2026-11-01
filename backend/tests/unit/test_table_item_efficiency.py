"""Table item runs stay bounded: fair batch share, small searches, save as evidence arrives."""
from tests.support import test_env  # noqa: F401
from types import SimpleNamespace
import unittest

from app.services.check_items_contract import SCHEMA, item_prompt, table_declaration
from app.services.runtime_limits import apply_budget, derive_budget
from app.services.structured_table_result_service import TableRowAccumulator
from app.services.tool_loop_budget import ToolLoopBudget

CAPACITY = dict(S=100000, O=8192, capacity_source='registry')
CHECKS = [dict(check_id=f'check_{i}', label=f'合成检查{i}', instruction='按要点核对', source_quote=f'要点{i}')
          for i in range(1, 9)]


class FairShareTests(unittest.TestCase):
    def loop(self, objects):
        loop = ToolLoopBudget(SimpleNamespace())
        frozen = derive_budget(CAPACITY, route='user_table', checks=CHECKS, objects=objects, concurrency=3)
        self.assertTrue(apply_budget(loop, frozen))
        return loop, frozen

    def test_one_object_of_a_batch_gets_its_share_of_the_pool(self):
        loop, frozen = self.loop(60)
        self.assertEqual(loop.max_total_input, -(-frozen['C'] // 60))
        # A larger batch never shrinks each object's share (no batch-wide ceiling).
        big, big_frozen = self.loop(300)
        self.assertEqual(big.max_total_input, loop.max_total_input)
        self.assertEqual(big_frozen['C'], 5 * frozen['C'])

    def test_single_object_run_keeps_the_whole_budget(self):
        loop, frozen = self.loop(1)
        self.assertEqual(loop.max_total_input, frozen['C'])


class PacingTests(unittest.TestCase):
    def test_item_prompt_saves_as_evidence_arrives_and_follows_stated_rules(self):
        prompt = item_prompt(table_declaration(CHECKS, description='逐项检查结果'))
        self.assertIn('立即保存该项', prompt)
        self.assertIn('不改判需人工', prompt)
        record = dict(kind='patient_record_report', schema_version=SCHEMA, object_collection='medication_entries',
                      checks=[dict(c, assessed_basis_roles=['object_original', 'reference_original'],
                                   scope_basis_roles=['object_original']) for c in CHECKS])
        self.assertIn('立即保存该项', item_prompt(record))  # same generic pacing for record item ledgers

    def test_reads_pause_near_the_budget_until_unsaved_checks_are_saved(self):
        acc = TableRowAccumulator(run_id='run', item_contract=table_declaration(CHECKS, description='结果'))
        acc.item_snapshot = dict(object_ids=['o1'], check_ids=[c['check_id'] for c in CHECKS])
        self.assertIsNone(acc.before_read('search_skill_kb', {}))
        acc.budget_pressure = True
        blocked = acc.before_read('search_skill_kb', {})
        self.assertEqual(blocked['error'], 'table_submit_required')
        acc.item_rows = {('o1', c['check_id']): {} for c in CHECKS}
        self.assertIsNone(acc.before_read('search_skill_kb', {}))

    def test_reminder_lists_what_each_unsaved_check_still_needs(self):
        checks = [dict(c, no_concern_basis_roles=['object_original', 'reference_original'] if c['check_id'] == 'check_8'
                       else ['object_original']) for c in CHECKS]
        acc = TableRowAccumulator(run_id='run', item_contract=table_declaration(checks, description='结果'))
        acc.item_snapshot = dict(object_ids=['o1'], check_ids=[c['check_id'] for c in CHECKS])
        acc.item_rows = {('o1', c['check_id']): {} for c in CHECKS[:6]}
        hint = acc.remaining_requirements()
        self.assertNotIn('check_1 ', hint)
        self.assertIn('check_7 合成检查7（未见可疑需对象原文；问题需对象原文+资料原文）', hint)
        self.assertIn('check_8 合成检查8（未见可疑需对象原文+资料原文', hint)
        acc.item_rows.update({('o1', c['check_id']): {} for c in CHECKS[6:]})
        self.assertEqual(acc.remaining_requirements(), '')


class StaleReadCompactionTests(unittest.TestCase):
    def test_uncited_read_before_a_later_save_shrinks_to_a_rereadable_receipt(self):
        import json
        acc = TableRowAccumulator(run_id='run', item_contract=table_declaration(CHECKS, description='结果'))
        # Under input pressure (small ceiling); below it history stays as sent.
        acc.bind_budget(ToolLoopBudget(SimpleNamespace(skill_tool_loop_max_input_tokens=3000)), [])
        acc.item_snapshot = dict(object_ids=['o1'], check_ids=[c['check_id'] for c in CHECKS])
        hit = lambda ref: dict(source_ref=ref, source_chunk_id='chunk-' + ref, content='合成资料原文' * 300)
        # Make stale material dominate: this test exercises profitable compaction,
        # while small savings must now preserve the provider's cached prefix.
        old_hit = hit('r1')
        old_hit['content'] *= 3
        stale = json.dumps(dict(ok=True, results=[old_hit]), ensure_ascii=False)
        fresh = json.dumps(dict(ok=True, results=[hit('r2')]), ensure_ascii=False)
        save = dict(role='assistant', tool_calls=[dict(id='s', function=dict(name='append_table_rows', arguments='{}'))])
        messages = [dict(role='tool', tool_call_id='a', content=stale), save,
                    dict(role='tool', tool_call_id='s', content='{"ok": true}'),
                    dict(role='tool', tool_call_id='b', content=fresh)]
        acc.sent_hashes.update(acc._digest(m['content']) for m in messages if m['role'] == 'tool')
        acc.compact_history(messages, [], {})
        old, new = json.loads(messages[0]['content'])['results'][0], json.loads(messages[3]['content'])['results'][0]
        self.assertNotIn('content', old)
        self.assertIn('source_chunk_id重新读取', old['previously_delivered_original']['notice'])
        self.assertIn('content', new)


if __name__ == '__main__':
    unittest.main()
