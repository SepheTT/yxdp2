"""Record read-then-free: actual delivery, capacity recovery and citation parity."""
from tests.support import test_env  # noqa: F401
import copy
import hashlib
import json
import math
import unittest
import uuid
from unittest.mock import patch

from app.services.material_blocks.skill_input import (
    FAST_INSTRUCTION, ORIGINAL_REREAD_INSTRUCTION, skill_report_prompt,
)
from app.services.material_blocks.run_budget import estimate_tokens
from app.services.patient_record_output_budget import encoded
from app.services.tool_loop_budget import request_growth
from app.services import patient_record_result_contract as gate
from app.services.patient_record_run_context import receipt_context as resolve_receipt_context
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

    def short_originals(self, reader, *, page_no=1):
        """Physical page read: short units with register()'s full receipt shape."""
        call_id = str(uuid.UUID(int=page_no))
        items = []
        for n in range(18):
            text = ('病程记录：患者诉症状减轻，继续观察用药与检查结果。' * 10)[:30 + n * 10]
            start = n * 3
            source = dict(source_ref=str(uuid.UUID(int=page_no * 100 + n)),
                qa_run_id=self.context['qa_run_id'], general_run_id=self.context['general_run_id'],
                tool_call_id=call_id, encounter_id=self.context['encounter_id'],
                version_id=self.context['version_id'], parse_run_id=self.context['parse_run_id'],
                upload_document_id=self.context['document_id'], page_no=page_no, unit_id=f'unit-{page_no}-{n}',
                representation='full_text', start=start, end=start + len(text), excerpt=text,
                quality={'page_grade':'needs_review'},
                original_page_url=f'/api/v1/patient-records/versions/v/pages/{page_no}.png',
                returned_to=self.context['user_id'], content_hash=hashlib.sha256(text.encode()).hexdigest(),
                citation_eligible=True, returned=True, returned_at='2026-10-22T00:00:00+00:00',
                next_location=[page_no, f'unit-{page_no}-{n+1}', 'full_text', 0, True])
            self.sources[source['source_ref']] = source
            items.append(dict(text=text, source=copy.deepcopy(source), coordinates=[10, 20, 300, 40],
                structure_defect=None, quality='needs_review', table_header='', header_source=None,
                table_rows=[], adjacent_units=dict(previous_unit_id=None, next_unit_id=f'unit-{page_no}-{n+1}'),
                usage_restrictions=[], notice='请核对原页；表格结构存在风险时不推测错位格子的含义。'))
        payload = dict(ok=True, status='complete', items=items, continuation=items[-1]['source']['source_ref'],
            **{k:self.context[k] for k in ('general_run_id', 'encounter_id', 'version_id', 'parse_run_id')})
        reader.returned('patient_record_read_original', payload)
        return dict(role='tool', tool_call_id=call_id, content=encoded(payload))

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
        return json.loads(message['content'])['refs'][0]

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

    def test_at_65_percent_replaces_full_original_with_one_message_receipt(self):
        reader = self.make()
        messages = [self.original(reader)]
        reader.input_sent(messages)
        before = self.pressure(reader, messages)
        reader.loop_budget.max_input = before / .65  # Exercise the boundary itself.
        text = self.source['excerpt']
        reader.compact_history(messages, [], {})
        reduced = json.loads(messages[0]['content'])
        self.assertEqual(set(reduced), {'ok', 'compacted', 'notice', 'refs'})
        self.assertTrue(reduced['ok'])
        self.assertEqual(reduced['compacted'], 'previously_delivered_original')
        receipt = self.receipt(messages[0])
        self.assertEqual(receipt, dict(source_ref='record', start=0, end=len(text),
            page_no=1, unit_id='unit'))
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

    def test_real_short_units_shrink_below_40_percent_with_exact_refs_and_one_notice(self):
        reader = self.make()
        message = self.short_originals(reader)
        original = json.loads(message['content'])
        original_size = len(message['content'])
        expected_refs = [{k:item['source'][k] for k in ('source_ref', 'page_no', 'unit_id', 'start', 'end')}
                         for item in original['items']]
        self.assertTrue(all(30 <= len(item['text']) <= 200 for item in original['items']))
        messages = [message]
        reader.input_sent(messages)
        ranges, sources = copy.deepcopy(reader.delivery.ranges), copy.deepcopy(self.sources)
        self.pressure(reader, messages)
        reader.compact_history(messages, [], {})
        reduced = json.loads(message['content'])
        self.assertLess(len(message['content']), original_size * .40)
        self.assertEqual(reduced['refs'], expected_refs)
        self.assertEqual(len(reduced['refs']), 18)
        self.assertEqual(set(reduced), {'ok', 'compacted', 'notice', 'refs', 'continuation'})
        self.assertEqual(reduced['continuation'], original['continuation'])
        self.assertEqual(message['content'].count('"notice"'), 1)
        for key in ('text', 'excerpt', 'content', 'text_hash', 'content_hash', 'coordinates',
                    'quality', 'structure_defect', 'qa_run_id'):
            self.assertNotIn('"' + key + '"', message['content'])
        self.assertIn(hashlib.sha256(encoded(reduced).encode()).hexdigest(), reader.sent_hashes)
        once, steps = copy.deepcopy(messages), copy.deepcopy(reader.steps)
        # Even if the callback is invoked again, no new evidence is activated.
        with patch.object(reader.delivery, 'receive', side_effect=AssertionError('reactivation')):
            reader.input_sent(messages)
        reader.compact_history(messages, [], {}, force=True)
        self.assertEqual(messages, once)
        self.assertEqual(reader.steps, steps)
        self.assertEqual(reader.delivery.ranges, ranges)
        self.assertEqual(self.sources, sources)

    def test_unsent_real_short_units_are_not_compacted(self):
        reader = self.make()
        messages = [self.short_originals(reader)]
        self.pressure(reader, messages)
        before = copy.deepcopy(messages)
        reader.compact_history(messages, [], {}, force=True)
        self.assertEqual(messages, before)
        self.assertEqual(reader.delivery.ranges, {})
        self.assertFalse(reader.sent_hashes)

    def test_messages_that_would_grow_stay_intact_even_when_other_messages_shrink(self):
        reader = self.make()
        source = dict(source_ref='tiny', page_no=1, start=0, end=1)
        reader.materials = [dict(block_id='record.diagnoses', coverage={}, items=[],
            originals=[dict(source=source, text='短')])]
        messages = [self.short_originals(reader), reader.message()]
        payloads = [dict(items=[dict(source=source, text='短')]), dict(source=source, content='短')]
        for n, payload in enumerate(payloads):
            reader.returned('patient_record_read_original', payload)
            messages.append(dict(role='tool', content=encoded(payload), tool_call_id=f'tiny-{n}'))
        reader.input_sent(messages)
        unchanged = copy.deepcopy(messages[1:])
        self.pressure(reader, messages)
        reader.compact_history(messages, [], {})
        self.assertEqual(json.loads(messages[0]['content'])['compacted'], 'previously_delivered_original')
        self.assertEqual(messages[1:4], unchanged)

    def test_equal_length_message_is_not_replaced(self):
        reader = self.make()
        payload = dict(source_kind='record')
        receipt = dict(ok=True, compacted='previously_delivered_original',
            notice='此前已交付原文，需要原文措辞时按 source_ref 补读。', refs=[])
        payload['padding'] = ''
        payload['padding'] = '填' * (len(encoded(receipt)) - len(encoded(payload)))
        message = dict(role='tool', content=encoded(payload))
        self.assertEqual(len(message['content']), len(encoded(receipt)))
        reader.returned('read_skill_kb_section', payload)
        messages = [self.short_originals(reader), message]
        reader.input_sent(messages)
        unchanged = copy.deepcopy(message)
        self.pressure(reader, messages)
        reader.compact_history(messages, [], {})
        self.assertEqual(message, unchanged)
        self.assertIn('refs', json.loads(messages[0]['content']))

    def test_record_source_kind_compacts_reference_tool_without_page_or_unit(self):
        reader = self.make()
        source = dict(source_ref='snapshot', page_no=None, start=2, end=1002, content='快照原文。' * 200)
        payload = dict(source_kind='record', results=[source])
        reader.returned('read_record_reference', payload)
        messages = [dict(role='tool', content=encoded(payload))]
        reader.input_sent(messages)
        self.pressure(reader, messages)
        reader.compact_history(messages, [], {})
        self.assertEqual(self.receipt(messages[0]), dict(source_ref='snapshot', page_no=None, start=2, end=1002))

    def test_multiple_real_page_reads_cross_pressure_threshold_and_write_back(self):
        reader = self.make()
        messages = [self.short_originals(reader, page_no=page) for page in range(1, 5)]
        reader.input_sent(messages)
        ranges = copy.deepcopy(reader.delivery.ranges)
        before = self.pressure(reader, messages)
        self.assertGreaterEqual(before, reader.loop_budget.max_input * .65)
        reader.compact_history(messages, [], {})
        after = estimate_tokens(reader.loop_budget.payload(messages, [], {}))
        self.assertLess(after, before * .40)
        self.assertTrue(all(len(json.loads(message['content'])['refs']) == 18 for message in messages[:4]))
        step = next(step for step in reader.steps if step['step'] == 'record_context_compaction')
        self.assertEqual((step['messages'], step['input_tokens_before'], step['input_tokens_after']), (4, before, after))
        reader.input_sent(messages)
        self.assertEqual(reader.delivery.ranges, ranges)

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
        self.assertEqual(sum(bool(json.loads(m['content']).get('items'))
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

    def test_high_cache_hit_ratio_still_writes_at_least_20_percent_savings(self):
        reader = self.make()
        messages = [self.original(reader),
                    dict(role='system', content='不可压缩的任务要求' * 1000)]
        reader.input_sent(messages)
        before = self.pressure(reader, messages, ratio=.95)
        reader.compact_history(messages, [], {})
        self.assertEqual(self.receipt(messages[0])['source_ref'], 'record')
        after = estimate_tokens(reader.loop_budget.payload(messages, [], {}))
        self.assertGreaterEqual(before - after, before * .20)
        self.assertLess(before - after, before * .95)  # The old cache gate would reject this.

    def test_exceeding_input_cap_writes_even_below_20_percent_savings(self):
        reader = self.make()
        messages = [self.original(reader, text='原文。' * 200),
                    dict(role='system', content='不可压缩的任务要求' * 3000)]
        reader.input_sent(messages)
        before = self.pressure(reader, messages, ratio=.95)
        reader.loop_budget.max_input = before - 1
        reader.compact_history(messages, [], {})
        self.assertEqual(self.receipt(messages[0])['source_ref'], 'record')
        after = estimate_tokens(reader.loop_budget.payload(messages, [], {}))
        self.assertGreater(before - after, 0)
        self.assertLess(before - after, before * .20)
        self.assertLessEqual(after, reader.loop_budget.max_input)

    def test_below_20_percent_keeps_messages_hashes_and_audit_unless_required(self):
        for ratio in (None, 0, .95):
            for force in (False, True):
                with self.subTest(ratio=ratio, force=force):
                    reader = self.make()
                    messages = [self.original(reader, text='原文。' * 200),
                                dict(role='system', content='不可压缩的任务要求' * 3000)]
                    reader.input_sent(messages)
                    self.pressure(reader, messages, ratio=ratio)
                    before, hashes, steps = copy.deepcopy(messages), set(reader.sent_hashes), copy.deepcopy(reader.steps)
                    reader.compact_history(messages, [], {}, force=force)
                    self.assertEqual(messages, before)
                    self.assertEqual(reader.sent_hashes, hashes)
                    self.assertEqual(reader.steps, steps)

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
                    # candidate frees enough capacity, without a 400-character floor.
                    payload = dict(items=[item], snippet='导航' * 5000)
                    reader.returned('patient_record_search', payload)
                    message = dict(role='tool', content=encoded(payload))
                    reader.input_sent([message])
                    messages = [message]
                    self.pressure(reader, messages)
                    reader.compact_history(messages, [], {})
                    reduced = json.loads(message['content'])
                    self.assertNotIn(key, reduced['items'][0])
                    receipt = reduced['items'][0]['previously_delivered_original']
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

    def test_six_report_refs_survive_compaction_and_invalid_receipt_ids_still_reject(self):
        reader = self.make()
        text = '已交付的病历原文。' * 1000
        self.source.update(excerpt=text, end=len(text), unit_length=len(text), content_hash=hashlib.sha256(text.encode()).hexdigest())
        self.sources = {f'record-{n}':dict(self.source, source_ref=f'record-{n}', unit_id=f'unit-{n}') for n in range(6)}
        _, message = self.sent_tool(reader, 'patient_record_read_original', {'page_no':1})
        messages = [message]
        reader.input_sent(messages)
        draft = dict(encounter_ref={k:self.context[k] for k in ('encounter_id','version_id')},
            facts=[dict(fact_id=f'f{n}', dimension='other', record_refs=[dict(source_ref=f'record-{n}')]) for n in range(6)],
            issues=[], ledger=[], notes=[], gaps=[])
        # Exercise the real receipt ownership query (the DB transport alone is fake).
        def lookup(conn, sql, params):
            self.assertEqual(params[1], 'run')
            return dict(qa_run_id=self.context['qa_run_id']) if params[0] in self.sources else None
        with patch.object(gate.contexts, 'receipt_context', side_effect=resolve_receipt_context), \
                patch.object(gate.contexts, 'fetch_one', side_effect=lookup):
            before = gate.validate_report(None, 'run', copy.deepcopy(draft), self.registry, model_delivery=reader.delivery)
            self.assertEqual(len(before['output_object']['facts']), 6, before['audit'])
            self.pressure(reader, messages)
            reader.compact_history(messages, [], {})
            self.assertEqual([r['source_ref'] for r in json.loads(message['content'])['refs']], list(self.sources))
            reader.input_sent(messages)
            after = gate.validate_report(None, 'run', copy.deepcopy(draft), self.registry, model_delivery=reader.delivery)
            self.assertEqual(after, before)
            for fact in draft['facts']:
                fact['record_refs'][0]['source_ref'] += '-not-a-receipt'
            rejected = gate.validate_report(None, 'run', draft, self.registry, model_delivery=reader.delivery)
            self.assertFalse(rejected['output_object']['facts'])
            reasons = [r['reason'] for r in rejected['audit']['rejections']]
            self.assertEqual(reasons.count('PATIENT_RECORD_SOURCE_INVALID'), 6)
            self.assertEqual(reasons.count('record_evidence_missing'), 6)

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
