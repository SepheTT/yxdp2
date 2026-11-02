"""Bounded record working context; synthetic receipts, no patient DB/provider."""
from tests.support import test_env  # noqa: F401
import copy
import hashlib
import json
import unittest
from unittest.mock import patch

from app.services import patient_record_result_contract as gate
from app.services.material_blocks.run_budget import estimate_tokens
from app.services.material_blocks.skill_input import (
    RECORD_CONTEXT_WINDOW_NOTICE, RECORD_CONTEXT_WINDOW_TRIGGER_RATIO,
    RECORD_RECENT_TOOL_WINDOW_RATIO,
)
from app.services.patient_record_output_budget import encoded
from app.services.tool_loop_budget import request_growth
from tests.unit import test_record_skill_input as fixtures
from tests.unit.test_patient_record_result_contract import fixture


class RecordContextWindowTests(unittest.TestCase):
    setUp = fixtures.RecordSkillInputTests.setUp
    make = fixtures.RecordSkillInputTests.make
    dispatch = fixtures.RecordSkillInputTests.dispatch
    empty_report = fixtures.RecordSkillInputTests.empty_report

    def start(self):
        reader = self.make(findings_enabled=True)
        messages = [dict(role='system', content='合成系统规则，不可改写'),
                    dict(role='user', content='合成核查任务，不可改写'), reader.message()]
        reader.input_sent(messages)
        return reader, messages

    def append(self, reader, messages, name, payload, args=None):
        call_id = f'call-{len(messages)}'
        reader.returned(name, payload)
        messages.extend([
            dict(role='assistant', content='模型原始说明', reasoning_content='模型原始思考字段',
                 tool_calls=[dict(id=call_id, type='function',
                     function=dict(name=name, arguments=encoded(args or {})))]),
            dict(role='tool', tool_call_id=call_id, content=encoded(payload)),
        ])
        return messages[-1]

    def read(self, reader, messages, number, *, text=None):
        text = text or ('合成线索为阳性。其余为离线测试填充。' * 250)
        ref = f'synthetic-{number}'
        source = dict(self.source, source_ref=ref, page_no=number + 1,
            unit_id=f'unit-{number}', excerpt=text, start=0, end=len(text), unit_length=len(text),
            content_hash=hashlib.sha256(text.encode()).hexdigest())
        self.sources[ref] = source
        payload = dict(ok=True, items=[dict(text=text, source=copy.deepcopy(source))],
            **{k:self.context[k] for k in ('general_run_id', 'encounter_id', 'version_id', 'parse_run_id')})
        message = self.append(reader, messages, 'patient_record_read_original', payload,
                              dict(page_no=number + 1))
        return ref, message

    def save(self, reader, messages, ref, **overrides):
        args = dict(label='合成条件', status='supported', source_ref=ref, quote='合成线索为阳性。')
        args.update(overrides)
        payload = reader.dispatch('record_finding', args).payload
        self.assertTrue(payload['ok'], payload)
        return self.append(reader, messages, 'record_finding', payload, args)

    def send(self, reader, messages):
        budget = reader.loop_budget
        self.assertIsNone(budget.stop_reason(messages, reader.tool_set.schemas, {}))
        payload = budget.payload(messages, reader.tool_set.schemas, {})
        budget.admit(payload)
        # Model transport is synthetic. Preserve the real request-shape/cache
        # comparison without spending attempts or changing any configured cap.
        budget.last_request = request_growth(budget.last_request, payload)[1]
        reader.input_sent(messages)
        self.assert_pairs(messages)
        return estimate_tokens(payload)

    def assert_pairs(self, messages):
        pending, seen = set(), set()
        for message in messages:
            if message['role'] == 'assistant':
                self.assertFalse(pending)
                for call in message.get('tool_calls') or []:
                    self.assertNotIn(call['id'], seen)
                    pending.add(call['id'])
                    seen.add(call['id'])
                    self.assertIsInstance(json.loads(call['function']['arguments']), dict)
            elif message['role'] == 'tool':
                self.assertIn(message['tool_call_id'], pending)
                pending.remove(message['tool_call_id'])
            else:
                self.assertFalse(pending)
        self.assertFalse(pending)

    def test_sixty_large_reads_have_bounded_per_request_input_and_latest_snapshot(self):
        reader, messages = self.start()
        fixed = copy.deepcopy(messages)
        limits = (reader.loop_budget.max_input, reader.loop_budget.max_total_input,
                  reader.loop_budget.max_attempts)
        sizes, latest = [], None
        for number in range(60):
            ref, result = self.read(reader, messages, number)
            fresh = copy.deepcopy(result)
            sizes.append(self.send(reader, messages))
            self.assertEqual(result, fresh)  # A new result is seen at least once.
            if number % 3 == 0:
                latest = self.save(reader, messages, ref)
                snapshot = copy.deepcopy(latest)
                sizes.append(self.send(reader, messages))
            if latest is not None:
                self.assertEqual(latest, snapshot)
            self.assertEqual(messages[:3], fixed)
        self.assertEqual((reader.loop_budget.max_input, reader.loop_budget.max_total_input,
                          reader.loop_budget.max_attempts), limits)
        self.assertLessEqual(max(sizes), limits[0])
        # A sawtooth around a fixed threshold, not a rising 60-read history.
        largest_append = max(b - a for a, b in zip(sizes, sizes[1:]))
        self.assertLessEqual(max(sizes[-20:]),
            limits[0] * RECORD_CONTEXT_WINDOW_TRIGGER_RATIO + largest_append + 1000)
        self.assertLessEqual(max(sizes[-20:]), max(sizes[15:40]) + 1500)
        self.assertEqual(json.loads(latest['content'])['findings'],
                         [{k:v for k,v in f.items() if k != 'note'} for f in reader.findings.values()])
        windows = [s for s in reader.steps if s['step'] == 'record_context_window']
        self.assertGreater(len(windows), 3)
        self.assertTrue(all(s['input_tokens_after'] < s['input_tokens_before'] for s in windows))
        self.assertTrue(all(s['recent_tool_window_tokens'] ==
            int(limits[0] * RECORD_RECENT_TOOL_WINDOW_RATIO) for s in windows))
        self.assertNotIn('合成线索', encoded(windows))
        self.assertNotIn('source_ref', encoded(windows))

    def test_evicted_guideline_search_keeps_citable_ids_without_text(self):
        reader, messages = self.start()
        guideline = '合成指南条款正文。' * 400
        kb = dict(ok=True, results=[dict(source_ref='kbref-1', document_name='合成指南.pdf', page_no=4,
            content=guideline), dict(source_ref='kbref-2', document_name='合成指南.pdf', page_no=7, content=guideline)])
        message = self.append(reader, messages, 'search_skill_kb', kb, dict(query='合成'))
        self.send(reader, messages)
        for number in range(30):
            ref, _ = self.read(reader, messages, number)
            self.send(reader, messages)
            if number % 3 == 0:
                self.save(reader, messages, ref)
                self.send(reader, messages)
        stub = json.loads(message['content'])
        self.assertEqual(stub['notice'], RECORD_CONTEXT_WINDOW_NOTICE)
        self.assertEqual([b['source_ref'] for b in stub['basis_refs']], ['kbref-1', 'kbref-2'])
        self.assertEqual(stub['basis_refs'][0], dict(source_ref='kbref-1', document_name='合成指南.pdf', page_no=4))
        self.assertNotIn('合成指南条款正文', message['content'])

    def test_recent_tail_and_protocol_fields_survive_parallel_results_and_failed_snapshot(self):
        reader, messages = self.start()
        _, old = self.read(reader, messages, 0)
        self.send(reader, messages)
        # One assistant with two parallel calls, each with its own tool reply.
        _, first = self.read(reader, messages, 1)
        _, second = self.read(reader, messages, 2)
        messages[-4]['tool_calls'].extend(messages[-2]['tool_calls'])
        del messages[-2]
        self.send(reader, messages)
        snapshot = self.save(reader, messages, 'synthetic-2')
        self.send(reader, messages)
        failed = self.append(reader, messages, 'record_finding',
                             dict(ok=False, tool='record_finding', error='合成错误'))
        self.send(reader, messages)
        before = copy.deepcopy(messages)
        reader.compact_history(messages, reader.tool_set.schemas, {}, force=True)
        self.assert_pairs(messages)
        for message, previous in zip(messages, before):
            self.assertEqual({k:v for k,v in message.items() if k not in ('content', 'tool_calls')},
                             {k:v for k,v in previous.items() if k not in ('content', 'tool_calls')})
            if message['role'] == 'assistant':
                self.assertEqual(message['content'], previous['content'])
                self.assertEqual(message['tool_calls'], previous['tool_calls'])
        self.assertEqual(snapshot['content'], before[-3]['content'])
        self.assertEqual(failed, before[-1])
        self.assertEqual(second, before[7])
        self.assertEqual(json.loads(old['content']),
                         dict(tool='patient_record_read_original', notice=RECORD_CONTEXT_WINDOW_NOTICE))
        self.assertNotIn('synthetic-0', old['content'])
        self.assertNotIn('refs', old['content'])

    def test_unseen_identical_reread_and_pending_finding_arguments_are_not_removed(self):
        reader, messages = self.start()
        _, old = self.read(reader, messages, 0)
        self.send(reader, messages)
        payload = json.loads(old['content'])
        fresh = self.append(reader, messages, 'patient_record_read_original', payload)
        untouched = copy.deepcopy(fresh)
        pending = dict(id='pending', type='function', function=dict(name='record_finding',
            arguments=encoded(dict(note='未执行的参数' * 3000))))
        messages.append(dict(role='assistant', content=None, tool_calls=[pending]))
        arguments = pending['function']['arguments']
        reader.loop_budget.max_input = 2000
        reader.compact_history(messages, [], {}, force=True)
        self.assertEqual(fresh, untouched)
        self.assertEqual(pending['function']['arguments'], arguments)
        self.assertNotEqual(old['content'], fresh['content'])

    def test_large_completed_finding_arguments_become_json_without_losing_latest_snapshot(self):
        reader, messages = self.start()
        ref, _ = self.read(reader, messages, 0)
        self.send(reader, messages)
        snapshot = self.save(reader, messages, ref)
        function = messages[-2]['tool_calls'][0]['function']
        function['arguments'] = encoded(dict(findings=[dict(label=f'条件{n}', status='supported',
            source_ref=ref, quote='合成线索为阳性。', note='合成说明' * 30) for n in range(20)]))
        self.send(reader, messages)
        expected = copy.deepcopy(snapshot)
        reader.compact_history(messages, [], {}, force=True)
        self.assertEqual(json.loads(function['arguments']), dict(notice=RECORD_CONTEXT_WINDOW_NOTICE))
        self.assertEqual(snapshot, expected)
        self.assert_pairs(messages)

    def test_evicted_record_refs_still_validate_report_and_manual_saved_findings(self):
        reader, messages = self.start()
        _, _, _, report = fixture()
        text = self.source['excerpt'] + '合成线索为阳性。' + '离线填充。' * 2000
        source = dict(self.source, excerpt=text, end=len(text), unit_length=len(text),
                      content_hash=hashlib.sha256(text.encode()).hexdigest())
        self.sources['record'] = source
        old = self.append(reader, messages, 'patient_record_read_original',
                          dict(ok=True, items=[dict(text=text, source=copy.deepcopy(source))]))
        self.send(reader, messages)
        self.save(reader, messages, 'record')
        self.send(reader, messages)
        ref = self.registry.receipts[0].source_ref
        old_ref = report['issues'][0]['basis_refs'][0]['source_ref']
        report['issues'][0]['basis_refs'][0]['source_ref'] = ref
        report['issues'][0]['reasoning'] = report['issues'][0]['reasoning'].replace(old_ref, ref)
        reader.delivery.kb_content[ref] = '应核对用药'
        before = gate.validate_report(None, 'run', copy.deepcopy(report), self.registry, model_delivery=reader.delivery)
        self.assertEqual(before['output_object']['record_evidence_status'], 'verified', before['audit'])
        for n in range(4):
            self.read(reader, messages, n)
            self.send(reader, messages)
        ranges, sources, materials = (copy.deepcopy(reader.delivery.ranges), copy.deepcopy(self.sources),
                                     copy.deepcopy(reader.materials))
        reader.compact_history(messages, [], {}, force=True)
        self.assertEqual(json.loads(old['content'])['notice'], RECORD_CONTEXT_WINDOW_NOTICE)
        with patch.object(reader.delivery, 'receive', side_effect=AssertionError('delivery reactivation')):
            reader.input_sent(messages)
        after = gate.validate_report(None, 'run', copy.deepcopy(report), self.registry, model_delivery=reader.delivery)
        self.assertEqual(after, before)
        self.assertEqual((reader.delivery.ranges, self.sources, reader.materials), (ranges, sources, materials))
        facts = reader._manual_finding_facts()
        self.assertEqual(len(facts), 1)
        self.assertEqual(facts[0]['record_evidence_status'], 'verified')

    def test_fixed_input_can_reduce_recent_tail_and_irreducible_input_caps_without_model_call(self):
        reader, messages = self.start()
        ref, _ = self.read(reader, messages, 0)
        self.send(reader, messages)
        latest = self.save(reader, messages, ref)
        self.send(reader, messages)
        for n in (1, 2):
            self.read(reader, messages, n)
            reader.input_sent(messages)
        messages[0]['content'] = '固定任务' * 20000
        fixed, snapshot = copy.deepcopy(messages[:3]), copy.deepcopy(latest)
        # All raw tool data can be removed, so this large fixed task still fits.
        self.assertIsNone(reader.loop_budget.stop_reason(messages, [], {}))
        self.assertLessEqual(estimate_tokens(reader.loop_budget.payload(messages, [], {})), reader.loop_budget.max_input)
        self.assertEqual(messages[:3], fixed)
        messages[0]['content'] *= 2
        self.assertEqual(reader.loop_budget.stop_reason(messages, [], {}), 'input_cap')
        model = unittest.mock.Mock(side_effect=AssertionError('oversized request sent'))
        closing = reader.loop_budget.finalize(messages, call_model=model, kwargs={}, reason='input_cap')
        model.assert_not_called()
        self.assertEqual(closing['audit']['failure'], 'input_cap')
        self.assertEqual(latest, snapshot)

    def test_findings_disabled_retains_original_compaction_and_no_window_trace(self):
        reader = self.make()
        messages = []
        self.read(reader, messages, 0, text='离线原文。' * 3000)
        reader.input_sent(messages)
        with patch.object(reader, '_apply_context_window', side_effect=AssertionError('wrong runtime')):
            reader.compact_history(messages, [], {}, force=True)
        reduced = json.loads(messages[-1]['content'])
        self.assertEqual(reduced['compacted'], 'previously_delivered_original')
        self.assertTrue(reduced['refs'])
        self.assertFalse(any(s['step'] == 'record_context_window' for s in reader.steps))


if __name__ == '__main__':
    unittest.main()
