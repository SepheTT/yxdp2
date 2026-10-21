"""Record read-then-free: actual delivery, cache admission and citation parity."""
from tests.support import test_env  # noqa: F401
import copy
import hashlib
import json
import math
import unittest

from app.services.material_blocks.skill_input import (
    FAST_INSTRUCTION, ORIGINAL_REREAD_INSTRUCTION, skill_report_prompt,
)
from app.services.material_blocks.run_budget import estimate_tokens
from app.services.patient_record_output_budget import encoded
from app.services.tool_loop_budget import request_growth
from app.services import patient_record_result_contract as gate
from tests.unit import test_record_skill_input as record_fixtures
from tests.unit.test_patient_record_result_contract import fixture


class RecordHistoryCompactionTests(unittest.TestCase):
    setUp = record_fixtures.RecordSkillInputTests.setUp
    make = record_fixtures.RecordSkillInputTests.make
    dispatch = record_fixtures.RecordSkillInputTests.dispatch
    sent_tool = record_fixtures.RecordSkillInputTests.sent_tool

    def original(self, reader, *, text=None, page_no=1):
        text = text if text is not None else '未使用阿司匹林；剂量待核对。' * 1000
        self.source.update(excerpt=text, end=len(text), unit_length=len(text),
                           content_hash=hashlib.sha256(text.encode()).hexdigest())
        return self.sent_tool(reader, 'patient_record_read_original', {'page_no':page_no})[1]

    def pressure(self, reader, messages, *, share=.70, ratio=None):
        budget = reader.loop_budget
        budget.last_request = request_growth(None, budget.payload(messages, [], {}))[1]
        budget.last_cache_hit_ratio = ratio
        # The actual next request appends history, preserving the cached prefix.
        messages.append(dict(role='assistant', content='继续检查'))
        before = estimate_tokens(budget.payload(messages, [], {}))
        budget.max_input = math.ceil(before / share)
        return before

    def receipt(self, message):
        return json.loads(message['content'])['items'][0]['previously_delivered_original']

    def test_below_65_percent_leaves_messages_and_delivery_unchanged(self):
        reader = self.make()
        messages = [self.original(reader)]
        reader.input_sent(messages)
        self.pressure(reader, messages, share=.64)
        before, ranges, hashes = copy.deepcopy(messages), copy.deepcopy(reader.delivery.ranges), set(reader.sent_hashes)
        reader.compact_history(messages, [], {})
        self.assertEqual(messages, before)
        self.assertEqual(reader.delivery.ranges, ranges)
        self.assertEqual(reader.sent_hashes, hashes)
        self.assertFalse(any(s.get('step') == 'record_context_compaction' for s in reader.steps))

    def test_at_65_percent_replaces_full_original_with_complete_receipt(self):
        reader = self.make()
        messages = [self.original(reader)]
        reader.input_sent(messages)
        before = self.pressure(reader, messages)
        reader.loop_budget.max_input = before / .65  # Exercise the boundary itself.
        text = self.source['excerpt']
        reader.compact_history(messages, [], {})
        item = json.loads(messages[0]['content'])['items'][0]
        self.assertNotIn('text', item)
        self.assertNotIn('excerpt', item['source'])
        receipt = self.receipt(messages[0])
        self.assertEqual(receipt, dict(source_ref='record', start=0, end=len(text),
            page_no=1, unit_id='unit', chars=len(text),
            text_hash=hashlib.sha256(text.encode()).hexdigest(),
            notice='此前已交付完整原文，需要原文措辞时按 source_ref 补读，不可凭记忆写原文'))
        self.assertNotIn(text[:400], messages[0]['content'])
        self.assertLess(estimate_tokens(reader.loop_budget.payload(messages, [], {})), before)

    def test_unsent_original_is_unchanged_even_when_forced_and_over_cap(self):
        reader = self.make()
        messages = [self.original(reader)]
        before = copy.deepcopy(messages)
        reader.loop_budget.max_input = 1000
        reader.compact_history(messages, [], {}, force=True)
        self.assertEqual(messages, before)
        self.assertEqual(reader.delivery.ranges, {})

    def test_prepared_user_material_becomes_receipt_without_changing_host_material(self):
        record_fixtures.RecordSkillInputTests.add_rows(self, 'diagnosis', 1)
        text = '待核对的诊断原文。' * 200
        source = self.sources['record-diagnosis-0']
        source.update(excerpt=text, end=len(text), unit_length=len(text),
                      content_hash=hashlib.sha256(text.encode()).hexdigest())
        self.rows['diagnosis'][0]['sources'][0]['end'] = len(text)
        reader = self.make()
        messages = [reader.message()]
        reader.input_sent(messages)
        host_materials = copy.deepcopy(reader.materials)
        ranges = copy.deepcopy(reader.delivery.ranges)
        self.pressure(reader, messages, ratio=0)
        reader.compact_history(messages, [], {})
        original = json.loads(messages[0]['content'])['prepared_materials'][0]['originals'][0]
        self.assertNotIn('text', original)
        self.assertEqual(original['previously_delivered_original']['chars'], len(text))
        reader.input_sent(messages)
        self.assertEqual(reader.materials, host_materials)
        self.assertEqual(reader.delivery.ranges, ranges)

    def test_older_duplicates_become_receipts_latest_unsent_read_stays_full(self):
        reader = self.make()
        first = self.original(reader)
        reader.input_sent([first])
        second = copy.deepcopy(first)
        payload = json.loads(second['content'])
        payload['read_sequence'] = 2
        second['content'] = encoded(payload)
        reader.returned('patient_record_read_original', payload)
        reader.input_sent([second])
        latest = copy.deepcopy(second)
        payload['read_sequence'] = 3
        latest['content'] = encoded(payload)
        reader.returned('patient_record_read_original', payload)
        latest_before = copy.deepcopy(latest)
        messages = [first, second, latest]
        self.pressure(reader, messages)
        reader.compact_history(messages, [], {})
        self.assertEqual(self.receipt(first)['source_ref'], 'record')
        self.assertEqual(self.receipt(second)['source_ref'], 'record')
        self.assertEqual(latest, latest_before)
        self.assertEqual(sum('text' in json.loads(m['content'])['items'][0]
                             for m in messages if m['role'] == 'tool'), 1)

    def test_identical_reread_payload_with_new_call_id_is_not_yet_delivered(self):
        reader = self.make()
        first = self.original(reader)
        first['tool_call_id'] = 'old_read'
        reader.input_sent([first])
        messages = [first]
        self.pressure(reader, messages, ratio=0)
        latest = dict(first, tool_call_id='new_read')
        messages.append(latest)
        latest_before = copy.deepcopy(latest)
        reader.compact_history(messages, [], {})
        self.assertEqual(self.receipt(first)['source_ref'], 'record')
        self.assertEqual(latest, latest_before)

    def test_unprofitable_candidate_keeps_exact_messages_hashes_and_audit(self):
        reader = self.make()
        messages = [self.original(reader, text='原文。' * 200)]
        reader.input_sent(messages)
        self.pressure(reader, messages, ratio=.99)
        before, hashes, steps = copy.deepcopy(messages), set(reader.sent_hashes), copy.deepcopy(reader.steps)
        reader.compact_history(messages, [], {})
        self.assertEqual(messages, before)
        self.assertEqual(reader.sent_hashes, hashes)
        self.assertEqual(reader.steps, steps)

    def test_exceeding_input_cap_writes_even_with_high_cache_cost(self):
        reader = self.make()
        messages = [self.original(reader)]
        reader.input_sent(messages)
        before = self.pressure(reader, messages, ratio=.99)
        reader.loop_budget.max_input = before - 1
        reader.compact_history(messages, [], {})
        self.assertEqual(self.receipt(messages[0])['source_ref'], 'record')
        self.assertLessEqual(estimate_tokens(reader.loop_budget.payload(messages, [], {})), reader.loop_budget.max_input)

    def test_force_does_not_override_profitability_unless_required(self):
        reader = self.make()
        messages = [self.original(reader, text='原文。' * 200)]
        reader.input_sent(messages)
        self.pressure(reader, messages, share=.20, ratio=.99)
        before = copy.deepcopy(messages)
        reader.compact_history(messages, [], {}, force=True)
        self.assertEqual(messages, before)

    def test_changed_tools_already_lose_prefix_so_small_savings_are_profitable(self):
        reader = self.make()
        messages = [self.original(reader, text='原文。' * 200)]
        reader.input_sent(messages)
        self.pressure(reader, messages, share=.20, ratio=.99)
        reader.compact_history(messages, [dict(type='function', function=dict(name='new_tool'))], {}, force=True)
        self.assertEqual(self.receipt(messages[0])['source_ref'], 'record')

    def test_unknown_cache_statistics_require_30_percent_savings(self):
        reader = self.make()
        message = self.original(reader, text='原文。' * 200)
        payload = json.loads(message['content'])
        payload['navigation'] = '目录信息' * 2000
        message['content'] = encoded(payload)
        reader.returned('patient_record_read_original', payload)
        reader.input_sent([message])
        messages = [message]
        self.pressure(reader, messages, share=.20)
        before = copy.deepcopy(messages)
        reader.compact_history(messages, [], {}, force=True)
        self.assertEqual(messages, before)

    def test_no_write_when_receipts_cannot_relieve_request_ceiling(self):
        reader = self.make()
        messages = [self.original(reader, text='原文。' * 200)]
        reader.input_sent(messages)
        reader.loop_budget.last_cache_hit_ratio = .99
        messages.append(dict(role='system', content='不可压缩的任务要求' * 3000))
        reader.loop_budget.max_input = 1000
        before = copy.deepcopy(messages)
        reader.compact_history(messages, [], {})
        self.assertEqual(messages, before)

    def test_text_excerpt_content_short_and_long_nested_and_direct_sources(self):
        for key in ('text', 'excerpt', 'content'):
            for nested in (False, True):
                with self.subTest(key=key, nested=nested):
                    reader = self.make()
                    source = dict(source_ref='record', start=0, end=3, page_no=1)
                    item = dict(source=source) if nested else dict(source)
                    item[key] = '短原文'
                    # The short original must also disappear when the whole
                    # candidate is profitable, without a 400-character floor.
                    payload = dict(items=[item], snippet='导航' * 5000)
                    reader.returned('patient_record_search', payload)
                    message = dict(role='tool', content=encoded(payload))
                    reader.input_sent([message])
                    messages = [message]
                    self.pressure(reader, messages)
                    reader.compact_history(messages, [], {})
                    reduced = json.loads(message['content'])
                    self.assertNotIn(key, reduced['items'][0])
                    receipt = self.receipt(message)
                    self.assertEqual((receipt['start'], receipt['end'], receipt['chars']), (0, 3, 3))
                    self.assertNotIn('unit_id', receipt)
                    self.assertEqual(reduced['snippet'], payload['snippet'][:160])

    def test_missing_or_non_integer_coordinates_are_never_original_receipts(self):
        reader = self.make()
        items = [dict(source_ref='record', start=start, end=end, text='原文' * 500)
                 for start, end in ((None, 10), (False, 10), (0, '10'), (0, None))]
        payload = dict(items=items, snippet='导航' * 5000)
        reader.returned('patient_record_search', payload)
        message = dict(role='tool', content=encoded(payload))
        reader.input_sent([message])
        messages = [message]
        self.pressure(reader, messages)
        reader.compact_history(messages, [], {})
        self.assertEqual(json.loads(message['content'])['items'], items)

    def test_delivery_ranges_and_same_report_citation_result_do_not_change(self):
        reader = self.make()
        _, _, _, report = fixture()
        messages = [self.original(reader, text=self.source['excerpt'] + '其他记录。' * 3000)]
        reader.input_sent(messages)
        old_ref = report['issues'][0]['basis_refs'][0]['source_ref']
        ref = self.registry.receipts[0].source_ref
        report['issues'][0]['basis_refs'][0]['source_ref'] = ref
        report['issues'][0]['reasoning'] = report['issues'][0]['reasoning'].replace(old_ref, ref)
        reader.delivery.kb_content[ref] = '应核对用药'
        before = gate.validate_report(None, 'run', copy.deepcopy(report), self.registry, model_delivery=reader.delivery)
        self.assertEqual(before['output_object']['record_evidence_status'], 'verified', before['audit'])
        ranges = copy.deepcopy(reader.delivery.ranges)
        sources = copy.deepcopy(self.sources)
        self.pressure(reader, messages)
        reader.compact_history(messages, [], {})
        self.receipt(messages[0])  # Ensure this was an actual compaction.
        reader.input_sent(messages)
        after = gate.validate_report(None, 'run', copy.deepcopy(report), self.registry, model_delivery=reader.delivery)
        self.assertEqual(reader.delivery.ranges, ranges)
        self.assertEqual(self.sources, sources)
        self.assertEqual(after, before)
        once = copy.deepcopy(messages)
        reader.compact_history(messages, [], {}, force=True)
        self.assertEqual(messages, once)
        self.assertEqual(reader.delivery.ranges, ranges)

    def test_report_and_supplement_prompts_allow_targeted_reread(self):
        self.assertIn(ORIGINAL_REREAD_INSTRUCTION, FAST_INSTRUCTION)
        for ledger in (False, True):
            prompt = skill_report_prompt(self.context, ledger=ledger)
            self.assertIn(ORIGINAL_REREAD_INSTRUCTION, prompt)
            self.assertNotIn('不要重读已交付出处', prompt)
        reader = self.make()
        message = self.original(reader)
        reader.input_sent([message])
        payload = reader.dispatch('patient_record_read_original', {'page_no':1}).payload
        self.assertIn(ORIGINAL_REREAD_INSTRUCTION, payload['report_instruction'])
