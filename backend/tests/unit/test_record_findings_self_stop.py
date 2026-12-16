"""Synthetic working findings and rotating-call closeout; no model or DB."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import hashlib
import json
import unittest
from unittest.mock import Mock, patch

from app.services.material_blocks.skill_input import (
    FINDING_INSTRUCTION, RECORD_CONTEXT_WINDOW_NOTICE, RecordSkillInput, skill_report_prompt,
)
from app.services.patient_record_output_budget import encoded
from app.services.tool_runtime.registry import ToolDispatchResult
from tests.unit.test_patient_record_material_blocks import declaration, plan
from tests.unit import test_record_skill_input as fixtures
from tests.unit import test_record_history_compaction as history
from tests.unit import test_record_calc_missing_loop as loop
from tests.unit import test_tool_loop_repeat_finalize as table_loop
from tests.unit import test_empty_tool_repeat as empty_loop


class RecordFindingTests(unittest.TestCase):
    def test_absence_empty_quotes_are_omitted_without_weakening_supported(self):
        reader, _ = self.ready()
        reader.searched.append('合成条件')
        for status in ('not_found', 'out_of_record', 'supported', 'contradicted'):
            for blank in ('', '  '):
                with self.subTest(status=status, blank=blank):
                    result = reader.dispatch('record_finding', dict(label='合成条件',
                        status=status, quote=blank, source_ref=blank)).payload
                    self.assertEqual(result['ok'], status in ('not_found', 'out_of_record'), result)

    def test_absence_blank_normalization_is_shared_by_batch_forms_and_keeps_guards(self):
        reader, _ = self.ready()
        rows = [dict(label='范围外', status='out_of_record', quote='', source_ref=' ')]
        for findings in (rows, json.dumps(rows)):
            self.assertTrue(reader.dispatch('record_finding', dict(findings=findings)).payload['ok'])
        unsearched = reader.dispatch('record_finding', dict(label='未查条件', status='not_found', quote='', source_ref='')).payload
        self.assertEqual(unsearched['error_code'], 'finding_not_searched')
        nonempty = reader.dispatch('record_finding', dict(label='范围外', status='out_of_record', source_ref='unserved', quote='')).payload
        self.assertEqual(nonempty['error_code'], 'finding_source_not_delivered')
        for invalid in (None, 0, []):
            self.assertEqual(reader.dispatch('record_finding', dict(label='范围外', status='out_of_record',
                quote=invalid, source_ref='')).payload['error_code'], 'finding_arguments_invalid')

    setUp = fixtures.RecordSkillInputTests.setUp
    dispatch = fixtures.RecordSkillInputTests.dispatch
    sent_tool = fixtures.RecordSkillInputTests.sent_tool
    original = history.RecordHistoryCompactionTests.original
    pressure = history.RecordHistoryCompactionTests.pressure

    def make(self):
        return fixtures.RecordSkillInputTests.make(self, findings_enabled=True)

    def ready(self):
        reader = self.make()
        message = self.original(reader)
        reader.input_sent([message])
        return reader, message

    def finding(self, reader, **changes):
        args = dict(label='用药线索', status='supported', source_ref='record', quote='未使用阿司匹林')
        args.update(changes)
        return reader.tool_set.executors['record_finding'](args).payload

    def test_argument_errors_name_field_length_and_limit_without_trace_values(self):
        reader, _ = self.ready()
        for field, length, limit in [('label',61,60), ('quote',121,120), ('note',125,120)]:
            with self.subTest(field=field):
                args = dict(label='合成线索', status='supported', source_ref='record', quote='未使用阿司匹林')
                args[field] = '合' * length
                result = reader.dispatch('record_finding', args).payload
                self.assertFalse(result['ok'])
                for text in (field, str(length), str(limit)):
                    self.assertIn(text, result['error'])
                preview = reader.tool_set.result_trace_preview('record_finding', result)
                self.assertEqual(preview['error_fields'], [dict(field=field, code='maxLength')])
                self.assertNotIn('合' * 10, encoded([preview, reader.steps]))
        # 'unknown' is now a legitimate limit-source value elsewhere in trace.
        # A distinct invalid value keeps the whole-trace no-leak guarantee.
        invalid_status = 'unknown_record_finding_status_synthetic'
        result = reader.dispatch('record_finding', dict(label='合成',status=invalid_status)).payload
        self.assertIn(invalid_status, result['error'])
        self.assertNotIn(invalid_status, encoded(reader.steps))
        self.assertEqual(reader.steps[-1]['error_fields'],[dict(field='status',code='enum')])

    def test_whitespace_quote_maps_to_real_contiguous_delivered_interval(self):
        text = '前言：甲药\n  10\u3000mg，每日一次。末尾'
        self.source.update(excerpt=text, start=50, end=50+len(text), unit_length=50+len(text),
            content_hash=hashlib.sha256(text.encode()).hexdigest())
        reader = self.make()
        _, message = self.sent_tool(reader, 'patient_record_read_original',dict(page_no=1))
        reader.input_sent([message])
        quote = '甲药 10 mg，每日一次。'
        result = self.finding(reader, quote=quote)
        self.assertTrue(result['ok'], result)
        finding = result['findings'][0]
        a, b = finding['subrange']['start'], finding['subrange']['end']
        self.assertEqual((a,b), (53, 50+text.index('末尾')))
        self.assertEqual(finding['quote'], text[a-50:b-50])
        self.assertTrue(reader.delivery.allows('record', a, b))
        self.assertTrue(self.finding(reader, quote='甲药10mg，每日一次。')['unchanged'])
        for wrong in ('甲药10mg,每日一次。', '甲药11mg，每日一次。', '甲药10mg一次。', '甲药10MG，每日一次。'):
            self.assertEqual(self.finding(reader, quote=wrong)['error_code'], 'finding_quote_not_literal')
        reader.delivery.ranges['record'] = [(a,a+2),(a+3,b)]
        self.assertEqual(self.finding(reader, quote=quote)['error_code'], 'finding_quote_not_delivered')

    def test_batch_findings_validate_each_and_keep_successes(self):
        reader, _ = self.ready()
        args = dict(findings=[dict(label='第一条',status='out_of_record'),
            dict(label='第二条',status='out_of_record',note='注'*121),
            dict(label='第三条',status='supported',source_ref='record',quote='未使用阿司匹林')])
        result = reader.dispatch('record_finding', args).payload
        self.assertTrue(result['ok'])
        self.assertEqual(result['recorded_count'], 2)
        self.assertEqual([r['ok'] for r in result['results']], [True,False,True])
        self.assertEqual([r['index'] for r in result['results']], [0,1,2])
        self.assertEqual(set(reader.findings), {'第一条','第三条'})
        self.assertFalse(result['unchanged'])
        again = reader.dispatch('record_finding', args).payload
        self.assertTrue(again['unchanged'])
        self.assertNotIn('未使用阿司匹林', encoded(reader.tool_set.result_trace_preview('record_finding', again)))
        self.assertFalse(reader.dispatch('record_finding', dict(findings=args['findings']*7)).payload['ok'])
        # A JSON-encoded array is decoded, not rejected as a type error.
        decoded = reader.dispatch('record_finding', dict(findings=json.dumps(args['findings'][:1], ensure_ascii=False))).payload
        self.assertTrue(decoded['ok'])
        self.assertEqual(decoded['recorded_count'], 1)

    def test_rejected_batch_rows_get_notes_hint_without_becoming_saved_evidence(self):
        reader, _ = self.ready()
        bad = dict(label='未核实线索', status='supported', source_ref='record', quote='合成不存在片段')
        batch = dict(findings=[dict(label='范围外', status='out_of_record'), bad])
        first = reader.dispatch('record_finding', batch).payload
        second = reader.dispatch('record_finding', batch).payload
        self.assertTrue(first['ok'])
        self.assertFalse(first['results'][1]['repeated_rejection'])
        self.assertIn('notes', second['results'][1]['error'])
        self.assertNotIn(bad['label'], reader.findings)
        changed = reader.dispatch('record_finding', dict(bad, quote='另一合成不存在片段')).payload
        self.assertFalse(changed['repeated_rejection'])
        self.assertIn('请修正后重试', changed['error'])

    def test_success_returns_full_list_overwrites_label_and_redacts_trace(self):
        reader, _ = self.ready()
        first = self.finding(reader)
        self.assertTrue(first['ok'], first)
        self.assertEqual(first['findings'], [dict(label='用药线索', status='supported',
            source_ref='record', page_no=1, quote='未使用阿司匹林', subrange=dict(start=0, end=len('未使用阿司匹林')))])
        second = self.finding(reader, label='第二线索', status='contradicted')
        self.assertEqual(len(second['findings']), 2)
        overwritten = self.finding(reader, status='not_found', source_ref=None, quote=None)
        # Optional fields are omitted, not null: the model gets a repairable error.
        self.assertFalse(overwritten['ok'])
        overwritten = reader.dispatch('record_finding', dict(label='用药线索', status='out_of_record', note='范围外')).payload
        self.assertTrue(overwritten['ok'])
        self.assertEqual(len(overwritten['findings']), 2)
        self.assertEqual(overwritten['findings'][0]['status'], 'out_of_record')
        self.assertEqual(first['findings'][0]['status'], 'supported')
        self.assertIn('已记录2条', overwritten['notice'])
        self.assertIn('报告中的病历引用可直接使用这些 source_ref', overwritten['notice'])
        trace = [s for s in reader.steps if s.get('step') == 'record_finding']
        self.assertEqual(len(trace), 4)
        self.assertEqual(trace[0], dict(step='record_finding', ok=True))
        self.assertFalse(trace[2]['ok'])
        observed = reader.tool_set.observability_args('record_finding', dict(label='用药线索',
            status='supported', source_ref='record', quote='未使用阿司匹林', note='内部笔记'))
        self.assertEqual(observed, dict(parameter_names=['label','note','quote','source_ref','status']))
        self.assertNotIn('未使用阿司匹林', encoded(trace))
        self.assertNotIn('findings', reader.tool_set.result_trace_preview('record_finding', first))

    def test_returned_but_unsent_source_is_rejected(self):
        reader = self.make()
        _, message = self.sent_tool(reader, 'patient_record_read_original', dict(page_no=1))
        denied = self.finding(reader)
        self.assertFalse(denied['ok'])
        self.assertIn('未在本次运行实际交付', denied['error'])
        self.assertFalse(reader.findings)
        reader.input_sent([message])
        self.assertTrue(self.finding(reader, quote=self.source['excerpt'][:5])['ok'])

    def test_identical_finding_is_unchanged_without_mutating_list(self):
        reader, _ = self.ready()
        first = self.finding(reader, note='合成笔记')
        saved, entry = deepcopy(reader.findings), reader.findings['用药线索']
        second = self.finding(reader, note='合成笔记')
        self.assertTrue(second['ok'])
        self.assertTrue(second['unchanged'])
        self.assertEqual(second['findings'], first['findings'])
        self.assertEqual(reader.findings, saved)
        self.assertIs(reader.findings['用药线索'], entry)
        self.assertEqual(second['notice'], '该条已记录且内容未变；所有条件或线索都已记录后请调用 finish_findings 结束核查。')
        for key, value in (('status', 'contradicted'), ('source_ref', 'record2'),
                           ('quote', '未使用'), ('note', '新笔记')):
            with self.subTest(key=key):
                reader.findings = deepcopy(saved)
                reader.delivery.ranges['record2'] = reader.delivery.ranges['record']
                self.sources['record2'] = dict(self.source, source_ref='record2')
                changes = dict(note='合成笔记')
                changes[key] = value
                changed = self.finding(reader, **changes)
                self.assertTrue(changed['ok'], changed)
                self.assertNotIn('unchanged', changed)

    def test_quote_must_be_verbatim_and_inside_delivered_range(self):
        reader, _ = self.ready()
        for changes in (dict(source_ref='foreign'), dict(quote='使用阿司匹林100mg')):
            with self.subTest(changes=changes):
                denied = self.finding(reader, **changes)
                self.assertFalse(denied['ok'])
                self.assertIn('请修正后重试', denied['error'])
        reader.delivery.ranges['record'] = [(0, 2)]
        denied = self.finding(reader)
        self.assertFalse(denied['ok'])
        self.assertIn('逐字片段', denied['error'])
        # A later occurrence in a delivered interval is valid even if an earlier
        # identical occurrence was not delivered.
        reader.delivery.ranges['record'] = [(15, self.source['end'])]
        self.assertTrue(self.finding(reader)['ok'])

    def test_required_quote_and_schema_errors_are_repairable(self):
        reader, _ = self.ready()
        for args in (dict(label='线索', status='supported', source_ref='record'),
                     dict(label='线索', status='contradicted', source_ref='record'),
                     dict(label='线索', status='supported', quote='原文'),
                     dict(label='线索', status='not_found', quote='原文'),
                     dict(label='线索', status='invalid'),
                     dict(label='线' * 61, status='not_found'),
                     dict(label='线索', status='not_found', note='注' * 121),
                     dict(label='线索', status='supported', source_ref='record', quote='原' * 121),
                     dict(label=' ', status='not_found')):
            with self.subTest(args=args):
                result = reader.dispatch('record_finding', args).payload
                self.assertFalse(result['ok'])
                self.assertIn('请修正后重试', result['error'])
        self.assertFalse(reader.findings)
        # not_found means looked up and not seen: reading pages, or searching for something else, does not earn it.
        refused = reader.dispatch('record_finding', dict(label='抑酸药/胃黏膜保护剂使用', status='not_found')).payload
        self.assertFalse(refused['ok'])
        self.assertIn('按“抑酸药”“胃黏膜保护剂使用”等关键词', refused['error'])
        reader.searched = ['甲泼尼龙', '冲击']
        self.assertFalse(reader.dispatch('record_finding', dict(label='抑酸药/胃黏膜保护剂使用', status='not_found')).payload['ok'])
        reader.searched.append('胃黏膜')
        self.assertTrue(reader.dispatch('record_finding', dict(label='抑酸药/胃黏膜保护剂使用', status='not_found')).payload['ok'])
        reader.findings.clear()
        reader.searched = ['not_found']
        for status in ('not_found', 'out_of_record'):
            self.assertTrue(reader.dispatch('record_finding', dict(label=status, status=status)).payload['ok'])

    def test_context_window_preserves_recent_latest_list_and_registered_original(self):
        reader, original = self.ready()
        messages = [original]
        for n in range(5):
            payload = self.finding(reader, label=f'条件{n}')
            reader.returned('record_finding', payload)
            messages.append(dict(role='tool', tool_call_id=f'finding{n}', content=encoded(payload)))
        reader.input_sent(messages)
        latest, ranges, source = deepcopy(messages[-1]), deepcopy(reader.delivery.ranges), deepcopy(self.source)
        self.pressure(reader, messages, share=.9)
        reader.compact_history(messages, [], {})
        self.assertEqual(json.loads(messages[0]['content']),
                         dict(tool='patient_record_read_original', notice=RECORD_CONTEXT_WINDOW_NOTICE))
        self.assertEqual(messages[-2], latest)
        self.assertEqual(len(json.loads(latest['content'])['findings']), 5)
        reader.input_sent(messages)
        self.assertEqual(reader.delivery.ranges, ranges)
        self.assertEqual(self.source, source)
        # A quote can still be checked after the history only contains receipts.
        self.assertTrue(self.finding(reader, label='补充条件')['ok'])

    def test_failed_closing_preserves_six_verified_quotes_as_manual_without_conclusions(self):
        for reason in ('finalize_returned_tool_calls', 'cumulative_input_cap', 'time_cap', None):
            with self.subTest(reason=reason):
                reader, _ = self.ready()
                for n in range(6):
                    self.assertTrue(self.finding(reader, label=f'条件{n}', note='不能作为结论的笔记')['ok'])
                result = reader.finish('', failure_reason=reason, bounded=reason != 'finalize_returned_tool_calls',
                    stop_reason='findings_complete' if reason == 'finalize_returned_tool_calls' else reason)
                report = result['output_object']
                self.assertEqual(report['analysis_completion'], 'not_completed')
                self.assertEqual(len(report['facts']), 6)
                self.assertEqual(result['audit']['facts'], report['facts'])
                self.assertEqual(report['issues'], [])
                for fact in report['facts']:
                    self.assertEqual(fact['record_evidence_status'], 'verified')
                    self.assertEqual(fact['review_status'], 'needs_manual')
                    self.assertEqual(fact['assertion'], '未使用阿司匹林')
                    self.assertEqual(fact['record_refs'][0]['source_ref'], 'record')
                self.assertEqual(result['output'].count('【需人工】已保存原文线索'), 6)
                self.assertNotIn('不能作为结论的笔记', result['output'])
                self.assertIn('不形成临床结论', result['output'])

    def test_failed_closing_does_not_preserve_unquoted_or_no_longer_valid_findings(self):
        reader, _ = self.ready()
        self.assertTrue(self.finding(reader)['ok'])
        self.assertTrue(reader.dispatch('record_finding', dict(label='范围外', status='out_of_record')).payload['ok'])
        self.sources.clear()  # The final report must revalidate, never trust a saved success alone.
        result = reader.finish('', failure_reason='finalize_empty_output')
        self.assertFalse(result['output_object']['facts'])
        self.assertEqual(result['output_object']['analysis_completion'], 'not_completed')

    def test_bounded_valid_report_keeps_saved_verified_quotes_for_generic_objects(self):
        for label, quote in (('用药原文', '合成医嘱：阿司匹林100mg每日一次'),
                ('收费原文', '合成收费：床位费每日一次'), ('检验原文', '合成检验：血钾4.0mmol/L')):
            with self.subTest(label=label):
                reader = self.make()
                reader.input_sent([self.original(reader, text=quote)])
                self.assertTrue(self.finding(reader, label=label, quote=quote)['ok'])
                draft = dict(encounter_ref={k:self.context[k] for k in ('encounter_id','version_id')},
                    facts=[], issues=[], notes=[], ledger=[], gaps=[])
                result = reader.finish(draft, bounded=True, stop_reason='cumulative_input_cap')
                report = result['output_object']
                self.assertEqual(len(report['facts']), 1)
                self.assertEqual(report['facts'][0]['finding_label'], label)
                self.assertEqual(report['facts'][0]['review_status'], 'needs_manual')
                self.assertEqual(report['facts'][0]['record_evidence_status'], 'verified')
                self.assertEqual(report['facts'][0]['assertion'], quote)
                self.assertNotEqual(report['analysis_completion'], 'completed')
                self.assertEqual(report['issues'], [])

    def test_failed_closing_detail_uses_chinese_and_keeps_raw_audit_reason(self):
        reader, _ = self.ready()
        self.finding(reader)
        result = reader.finish('', bounded=True, failure_reason='cumulative_input_cap',
            stop_reason='cumulative_input_cap')
        degradation = result['output_object']['report_degradation']
        self.assertEqual(degradation['reason'], 'cumulative_input_cap')
        self.assertNotIn('cumulative_input_cap', degradation['detail'])
        self.assertNotIn('cumulative_input_cap', result['output'])
        self.assertIn('本次检查已达到使用限额', degradation['detail'])

    def test_budget_refused_closing_keeps_verified_findings_without_model_call(self):
        # Exercise admission -> failed finalize -> real report validation, rather
        # than supplying a failure string directly to finish(). Finding labels
        # describe conditions, so quotes survive as manual facts, not issues.
        for reason in ('cumulative_input_cap', 'time_cap'):
            with self.subTest(reason=reason):
                reader = self.make()
                message = self.original(reader, text='合成对象原文：已记录；尚需判断。')
                reader.input_sent([message])
                labels = ('用药条件', '医保收费条件', '检查检验条件')
                for label in labels:
                    saved = self.finding(reader, label=label, quote='合成对象原文：已记录',
                        note='这条笔记不是已核实的问题结论')
                    self.assertTrue(saved['ok'], saved)
                # A rejected quote and an unquoted scope entry cannot become
                # verified facts merely because the execution was interrupted.
                rejected = self.finding(reader, label='无效引文', quote='原文中没有这句话')
                self.assertFalse(rejected['ok'])
                unquoted = reader.dispatch('record_finding',
                    dict(label='范围外条件', status='out_of_record')).payload
                self.assertTrue(unquoted['ok'], unquoted)
                budget = reader.loop_budget
                if reason == 'cumulative_input_cap':
                    budget.total_input = budget.max_total_input
                else:
                    budget.clock = lambda: budget.started + budget.max_seconds + 1
                model = Mock(side_effect=AssertionError('No model call is allowed after admission refusal'))
                closing = budget.finalize([message], call_model=model, kwargs={}, reason=reason)
                self.assertEqual(closing['status'], 'failed')
                self.assertEqual(closing['audit']['failure'], reason)
                model.assert_not_called()
                result = reader.finish('', bounded=True, failure_reason=closing['audit']['failure'],
                    stop_reason=reason)
                report = result['output_object']
                self.assertEqual(result['status'], 'success')
                self.assertEqual(report['analysis_completion'], 'not_completed')
                self.assertEqual({f['finding_label'] for f in report['facts']}, set(labels))
                self.assertEqual(result['audit']['preserved_manual_findings'], len(labels))
                self.assertEqual(report['issues'], [])
                self.assertTrue(any(g['code'] == 'coverage_incomplete' for g in report['gaps']))
                self.assertEqual(report['material_coverage']['stop_reason'], reason)
                self.assertTrue(report['material_coverage']['interrupted'])
                for fact in report['facts']:
                    self.assertEqual(fact['review_status'], 'needs_manual')
                    self.assertEqual(fact['record_evidence_status'], 'verified')
                    self.assertEqual(fact['record_refs'][0]['source_ref'], 'record')
                    self.assertEqual(fact['record_refs'][0]['excerpt'], '合成对象原文：已记录')
                self.assertEqual(result['output'].count('【需人工】已保存原文线索'), len(labels))
                self.assertNotIn('未见问题', result['output'])
                self.assertNotIn('这条笔记不是已核实的问题结论', result['output'])

    def test_prompt_and_bound_document_tool_boundary(self):
        reader = self.make()
        self.assertIn(FINDING_INSTRUCTION, json.loads(reader.message()['content'])['instruction'])
        self.assertIn(FINDING_INSTRUCTION, skill_report_prompt(self.context, ledger=False, findings_enabled=True))
        self.assertNotIn('record_finding', skill_report_prompt(self.context, facts_first=False))
        from app.services.tool_runtime.bound_document_input import BoundDocumentInput
        from app.services.tool_runtime.registry import RuntimeToolSet
        bound = BoundDocumentInput.__new__(BoundDocumentInput)
        bound.findings = {}  # Attribute presence must not enable the inherited tool.
        bound.tool_set = RuntimeToolSet(schemas=[], executors={})
        bound._install_tools()
        self.assertIn('calculate_record_values', bound.tool_set.executors)
        self.assertNotIn('record_finding', bound.tool_set.executors)
        self.assertNotIn('record_finding', bound.tool_set.redact_args_table)

    def test_findings_default_off_in_tools_and_all_input_modes(self):
        reader = fixtures.RecordSkillInputTests.make(self)
        self.assertFalse(reader.findings_enabled)
        self.assertNotIn('record_finding', reader.tool_set.executors)
        self.assertNotIn('record_finding', reader.tool_set.redact_args_table)
        self.assertNotIn('record_finding', str(reader.tool_set.schemas))
        for mode in ('fast', 'catalogue', 'minimal'):
            with self.subTest(mode=mode):
                reader.input_mode = mode
                reader.material_summary = {}
                self.assertNotIn(FINDING_INSTRUCTION, reader.message()['content'])
        self.assertNotIn(FINDING_INSTRUCTION, skill_report_prompt(self.context))

    def test_findings_enabled_in_all_input_modes(self):
        reader = self.make()
        for mode in ('fast', 'catalogue', 'minimal'):
            with self.subTest(mode=mode):
                reader.input_mode = mode
                reader.material_summary = {}
                self.assertIn(FINDING_INSTRUCTION, reader.message()['content'])


class NonConsecutiveRepeatTests(unittest.TestCase):
    setUp = loop.RecordRepeatTests.setUp
    dispatch = loop.RecordRepeatTests.dispatch
    empty_report = loop.RecordRepeatTests.empty_report
    exercise = loop.RecordRepeatTests.exercise

    def run_sequence(self, sequence, **kwargs):
        return self.exercise(ledger=False, success=True, call_sequence=sequence, **kwargs)

    def test_rotating_third_success_warns_fourth_stops_and_finalizes(self):
        result, requests, dispatched, state = self.run_sequence([1, 2, 1, 2, 1, 1])
        steps = result['trace']['steps']
        warning = [s for s in steps if s.get('tool') == 'tool_call_repeat_warning'
                   and s.get('repeat_kind') == 'non_consecutive']
        self.assertEqual([s['repeat_count'] for s in warning], [3])
        stops = [s for s in steps if s.get('tool') == 'tool_call_repeat_stop']
        self.assertEqual(len(stops), 1)
        self.assertEqual(stops[0]['repeat_kind'], 'non_consecutive')
        self.assertEqual(stops[0]['repeat_count'], 4)
        self.assertEqual(stops[0]['disposition'], 'submit_only_finalize')
        self.assertEqual(len(dispatched), 6)
        self.assertEqual(state['closing'], 1)
        self.assertEqual(requests[-1][1], [])
        self.assertIn('已成功完成3次', str(requests[5][0]))

    def test_two_occurrences_do_not_warn_or_stop(self):
        result, requests, _, state = self.run_sequence([1, 2, 1])
        self.assertFalse(any(s.get('tool') in ('tool_call_repeat_stop', 'tool_call_repeat_warning')
                             for s in result['trace']['steps']))
        self.assertEqual(state['closing'], 0)
        self.assertNotIn('[宿主重复检索提醒]', str(requests))

    def test_parallel_duplicates_count_once_and_failed_calls_do_not_count(self):
        result, _, _, state = self.run_sequence([1, 2, 1], duplicates=3)
        self.assertEqual(state['closing'], 0)
        self.assertFalse(any(s.get('repeat_kind') == 'non_consecutive' for s in result['trace']['steps']))
        result, _, _, _ = self.exercise(ledger=False, failure=True)
        self.assertFalse(any(s.get('repeat_kind') == 'non_consecutive' for s in result['trace']['steps']))

    def test_table_continuous_repeat_guard_is_unchanged(self):
        result, _, _ = table_loop.RepeatRuntimeTests.exercise(self)
        self.assertFalse(any(s.get('repeat_kind') == 'non_consecutive' for s in result['trace']['steps']))
        self.assertEqual(result['output_object']['completion']['stop_reason'], 'tool_call_repeated')

    def test_record_check_items_excludes_findings_and_rotating_repeat_guard(self):
        sequence = [1, 2] * 4
        result, requests, dispatched, _ = self.exercise(ledger=True, success=True, call_sequence=sequence)
        self.assertEqual(result['status'], 'success')
        self.assertEqual(len(dispatched), len(sequence))
        for messages, tools in requests:
            self.assertNotIn('record_finding', [s['function']['name'] for s in tools])
            self.assertNotIn(FINDING_INSTRUCTION, str(messages))
            self.assertNotIn('[宿主重复检索提醒]', str(messages))
        self.assertFalse(any(s.get('repeat_kind') == 'non_consecutive'
                             or s.get('tool') in ('tool_call_repeat_warning', 'tool_call_repeat_stop')
                             for s in result['trace']['steps']))

    def test_record_without_check_items_enables_findings_tool_and_prompt(self):
        _, requests, _, _ = self.run_sequence([1])
        messages, tools = requests[0]
        self.assertIn('record_finding', [s['function']['name'] for s in tools])
        self.assertIn(FINDING_INSTRUCTION, messages[0]['content'])
        self.assertTrue(any(FINDING_INSTRUCTION in str(m.get('content'))
                            for m in messages[1:] if m.get('role') == 'user'))

    def test_non_record_successful_rotating_calls_are_not_stopped(self):
        args = [dict(name=name) for name in ('A', 'B') * 4]
        payloads = [dict(ok=True, result_count=1, results=[dict(content='合成资料')]) for _ in args]
        result, requests, dispatched, _ = empty_loop.EmptyRepeatRuntimeTests.exercise(
            self, args, table=None, payloads=payloads)
        self.assertEqual(len(dispatched), 8)
        self.assertFalse(any(s.get('repeat_kind') == 'non_consecutive' for s in result['trace']['steps']))
        self.assertNotIn('[宿主重复检索提醒]', str(requests))


class FindingReminderAndSubmitTests(unittest.TestCase):
    setUp = loop.RecordRepeatTests.setUp
    empty_report = loop.RecordRepeatTests.empty_report
    exercise = loop.RecordRepeatTests.exercise

    def dispatch(self, name, args):
        if args.get('synthetic_failure'):
            raise ValueError('synthetic failure')
        return loop.RecordRepeatTests.dispatch(self, name, args)

    @staticmethod
    def read(n=0, **kwargs):
        return ('patient_record_read_original', dict(page_no=1, start=n, **kwargs))

    @staticmethod
    def finding(**changes):
        # These rounds test the loop, not absence: out_of_record needs no search before it.
        return ('record_finding', dict(label='线索', status='out_of_record', **changes))

    def run_rounds(self, rounds, **kwargs):
        return self.exercise(ledger=False, tool_rounds=rounds, **kwargs)

    def reminders(self, result):
        return [s for s in result['trace']['steps'] if s.get('step') == 'record_finding_reminder']

    def blocked_payloads(self, requests):
        # The last request includes the full tool history, without counting
        # the same response again each time the model receives that history.
        return [p for m in requests[-1][0] if m.get('role') == 'tool'
                for p in [json.loads(m['content'])]
                if p.get('error_code') == 'RECORD_FINDING_REQUIRED_BEFORE_MORE_READS']

    def test_nine_reads_in_one_reply_count_one_block_and_model_can_repair(self):
        result, requests, _, state = self.run_rounds([[self.read(n) for n in range(9)],
            [self.finding()], [self.read(10)]])
        self.assertEqual(len(self.blocked_payloads(requests)), 3)
        self.assertEqual([s['blocked_count'] for s in result['trace']['steps']
            if s.get('phase') == 'record_finding_required'], [1,1,1])
        self.assertEqual(state['closing'], 0)
        self.assertIn(self.read(10), self.calls)

    def test_batch_read_counts_once_and_findings_reset_by_successful_row(self):
        reads = [('patient_record_read_original', dict(page_no=1,unit_ids=[f'u{i}' for i in range(20)],start=n))
            for n in range(7)]
        batch = ('record_finding', dict(findings=[dict(label='有效',status='out_of_record'),dict(label='错误',status='supported')]))
        result, requests, _, _ = self.run_rounds([reads[:3],reads[3:6],reads[6:],[batch],[self.read(20)]])
        self.assertEqual(len([n for n,_ in self.calls if n == 'patient_record_read_original']), 7,
            [s for s in result['trace']['steps'] if s.get('tool') in ('record_finding','tool_loop_finalize')])
        self.assertEqual(len(self.blocked_payloads(requests)), 1)
        self.assertEqual([s['reads_since_finding'] for s in self.reminders(result)], [6])

    def test_unchanged_batch_rows_count_individually_but_new_row_resets_streak(self):
        rows = [dict(label=f'线索{i}',status='out_of_record') for i in range(3)]
        batch = ('record_finding',dict(findings=rows))
        result, _, _, state = self.run_rounds([[batch],[batch]])
        self.assertEqual(state['closing'], 1)
        stop, = self.closeout_steps(result, 'findings_complete_submit')
        self.assertEqual(stop['trigger'], 'unchanged_findings')
        self.assertEqual(stop['unchanged_count'], 3)
        result, _, _, state = self.run_rounds([[batch],
            [('record_finding',dict(findings=[*rows,dict(label='新线索',status='out_of_record')]))]])
        self.assertEqual(state['closing'], 0)

    def test_seventh_original_read_is_blocked_before_dispatch_and_delivery(self):
        from app.services.material_blocks.skill_input import RecordSkillInput
        returned = RecordSkillInput.returned
        deliveries = []
        def observe(reader, name, payload, args=None):
            if name == 'patient_record_read_original':
                deliveries.append(deepcopy(payload))
            return returned(reader, name, payload, args)
        with patch.object(RecordSkillInput, 'returned', observe):
            result, requests, _, state = self.run_rounds(
                [[self.read(n) for n in range(6)], [self.read(6)]])
        self.assertEqual([a['start'] for n, a in self.calls if n == 'patient_record_read_original'], list(range(6)))
        self.assertEqual(len(deliveries), 6)
        payloads = self.blocked_payloads(requests)
        self.assertEqual(payloads, [dict(ok=False, error_code='RECORD_FINDING_REQUIRED_BEFORE_MORE_READS',
            notice='已连续读取原文6次未记录发现。先用 record_finding 记下已读原文中与检查条件相关的已核实事实（没有相关内容的条件记 not_found），记录成功后再继续读取。')])
        self.assertEqual(state['closing'], 0)
        self.assertEqual([s['reads_since_finding'] for s in self.reminders(result)], [6])

    def test_blocked_reads_do_not_enter_incomplete_or_completed_repeat_counts(self):
        # A signature with three prior successes must not hit its fourth-success
        # stop; a signature with four failures must not hit its fifth-failure stop.
        for failed in (False, True):
            with self.subTest(failed=failed):
                self.calls.clear()
                target = self.read(0, **({'synthetic_failure': True} if failed else {}))
                rounds = [[target, self.read(n)] for n in range(1, 5 if failed else 4)]
                if failed:
                    rounds.append([self.read(4), self.read(5)])
                rounds.append([target, target])
                result, requests, _, state = self.run_rounds(rounds)
                self.assertEqual(len(self.blocked_payloads(requests)), 2)
                self.assertEqual(state['closing'], 0)
                self.assertFalse(any(s.get('tool') == 'tool_call_repeat_stop'
                    for s in result['trace']['steps']))
                self.assertEqual([s['repeat_count'] for s in result['trace']['steps']
                    if s.get('tool') == 'tool_call_repeat_warning'], [] if failed else [3])
                self.assertEqual(len({p['notice'] for p in self.blocked_payloads(requests)}), 1)

    def test_successful_finding_resets_read_and_block_counts(self):
        rounds = [[self.read(n) for n in range(6)], [self.read(6), self.read(6)],
                  [self.finding()], [self.read(n) for n in range(6, 12)], [self.read(12), self.read(12)]]
        result, requests, _, state = self.run_rounds(rounds)
        self.assertEqual(len([n for n, _ in self.calls if n == 'patient_record_read_original']), 12)
        self.assertEqual(len(self.blocked_payloads(requests)), 4)
        self.assertEqual([s['blocked_count'] for s in result['trace']['steps']
            if s.get('phase') == 'record_finding_required'], [1, 1, 1, 1])
        self.assertEqual([s['reads_since_finding'] for s in self.reminders(result)], [6, 6])
        self.assertEqual(state['closing'], 0)

    def test_finding_after_third_block_in_same_reply_is_saved_and_resets_counts(self):
        finding = dict(label='新线索', status='supported', source_ref='record', quote='未使用阿司匹林')
        rounds = [[self.read(n) for n in range(6)], [self.read(6)], [self.read(7)],
                  [self.read(8), ('record_finding', finding), *[self.read(n) for n in range(9, 15)]],
                  [self.read(15), ('finish_findings', {})]]
        result, requests, _, _ = self.run_rounds(rounds)
        steps = result['trace']['steps']
        closing, = [s for s in steps if s.get('tool') == 'tool_loop_finalize']
        self.assertEqual(closing['reason'], 'findings_complete')
        self.assertNotIn('tool_loop_findings_required_reached', result['warnings'])
        self.assertEqual([s['blocked_count'] for s in steps
            if s.get('phase') == 'record_finding_required'], [1, 2, 3, 1])
        self.assertEqual([s['reads_since_finding'] for s in self.reminders(result)], [6, 6])
        self.assertEqual([a['start'] for n, a in self.calls if n == 'patient_record_read_original'],
            [*range(6), *range(9, 15)])
        payloads = [json.loads(m['content']) for m in requests[-1][0] if m.get('role') == 'tool']
        saved, = [p for p in payloads if p.get('tool') == 'record_finding' and p.get('ok')]
        row, = saved['findings']
        self.assertEqual({key: row[key] for key in finding}, finding)

    def test_third_block_finalizes_with_findings_required_and_preserves_unread_coverage(self):
        rounds = [[self.read(n) for n in range(6)], [self.read(6)],
                  [('record_finding', dict(label='错误', status='supported'))],
                  [('read_skill_kb_section', dict(section='合成资料'))], [self.read(6)], [self.read(6)],
                  [self.read(7)]]
        result, requests, _, state = self.run_rounds(rounds)
        self.assertEqual(len(self.blocked_payloads(requests)), 3)
        self.assertEqual(state['closing'], 1)
        self.assertEqual(requests[-1][1], [])
        self.assertEqual(result['status'], 'success')
        self.assertEqual(next(s for s in result['trace']['steps']
            if s.get('tool') == 'tool_loop_finalize')['reason'], 'findings_required')
        stop = next(s for s in result['trace']['steps'] if s.get('tool') == 'record_finding_required_stop')
        self.assertEqual((stop['blocked_count'], stop['disposition']), (3, 'submit_only_finalize'))
        self.assertIn('tool_loop_findings_required_reached', result['warnings'])
        report = result['output_object']
        self.assertEqual(report['analysis_completion'], 'not_completed')
        self.assertGreater(report['material_coverage']['pending_count'], 0)
        self.assertTrue(all(o['check_status'] == 'not_checked' for o in report['material_coverage']['objects']
            if o['delivery_status'] == 'not_delivered'))
        self.assertIn('连续读取原文后未记录发现，已停止继续读取', result['output'])
        self.assertFalse(any(s.get('tool') == 'tool_call_repeat_stop' for s in result['trace']['steps']))

    def test_findings_required_is_incomplete_even_when_material_was_delivered(self):
        result, _, _, _ = self.run_rounds([[self.read(n) for n in range(6)],
            *[ [self.read(6)] for _ in range(3)]], complete_report=True)
        self.assertEqual(result['output_object']['analysis_completion'], 'partial')
        self.assertEqual(result['output_object']['material_coverage']['pending_count'], 0)

    def test_findings_disabled_does_not_gate_original_reads(self):
        # Isolate N1 from the check-items path's independent two-read submit gate.
        with patch('app.services.structured_table_result_service.TableRowAccumulator.before_read', return_value=None):
            result, requests, _, _ = self.exercise(ledger=True,
                tool_rounds=[[self.read(n) for n in range(start, min(start + 4, 10))] for start in (0, 4, 8)])
        self.assertEqual(len([n for n, _ in self.calls if n == 'patient_record_read_original']), 10)
        self.assertEqual(self.blocked_payloads(requests), [])
        self.assertNotIn('findings_required', str(result['trace']['steps']))

    def test_search_and_reference_reads_are_not_gated_or_reset_blocks(self):
        searches = [('patient_record_search', dict(keywords=['合成线索'])),
                    ('search_skill_kb', dict(query='合成资料')),
                    ('read_skill_kb_section', dict(section='合成章节'))]
        result, requests, _, state = self.run_rounds([[self.read(n) for n in range(6)],
            [self.read(6)], searches, [self.read(6)]])
        self.assertTrue(all((name, dict(args, page_size=20) if name == 'patient_record_search' else args)
                            in self.calls for name, args in searches))
        self.assertEqual(len(self.blocked_payloads(requests)), 2)
        self.assertEqual(state['closing'], 0)

    def test_same_round_reads_gate_sequentially_and_successful_finding_reopens(self):
        result, requests, _, _ = self.run_rounds([[self.read(n) for n in range(5)],
            [self.read(5), self.read(6), self.finding(), self.read(7)]])
        self.assertEqual([a['start'] for n, a in self.calls if n == 'patient_record_read_original'], [0, 1, 2, 3, 4, 5, 7])
        self.assertEqual(len(self.blocked_payloads(requests)), 1)
        self.assertEqual([s['reads_since_finding'] for s in self.reminders(result)], [6])

    def test_finalize_sees_all_saved_findings_after_repeated_compaction(self):
        from app.services.material_blocks.skill_input import RecordSkillInput
        compact = RecordSkillInput.compact_history
        readers = []
        rounds, expected = [], []
        for n in range(9):
            ref, quote = f'synthetic-page-{n + 2}', f'第{n + 2}页合成已核实线索'
            text = (quote + '。') * 600
            self.sources[ref] = dict(self.source, source_ref=ref, page_no=n + 2,
                unit_id=f'unit-{n + 2}', excerpt=text, start=0, end=len(text), unit_length=len(text),
                content_hash=fixtures.digest(text))
            expected.append(dict(label=f'条件{n}', status='supported', source_ref=ref, quote=quote))
        for start in (0, 3, 6):
            rounds.extend([[('patient_record_read_original', dict(page_no=n + 2)) for n in range(start, start + 3)],
                           [('record_finding', f) for f in expected[start:start + 3]]])
        sources = deepcopy(self.sources)
        def checked_compact(reader, messages, tools, kwargs, force=False):
            readers[:] = [reader]
            ranges, materials = deepcopy(reader.delivery.ranges), deepcopy(reader.materials)
            compact(reader, messages, tools, kwargs, force=force)
            self.assertEqual(reader.delivery.ranges, ranges)
            self.assertEqual(reader.materials, materials)
            self.assertEqual(self.sources, sources)
        with patch.object(RecordSkillInput, 'compact_history', checked_compact):
            result, requests, _, state = self.run_rounds(rounds + [[('finish_findings', {})]])
        windows = [s for s in result['trace']['steps'] if s.get('step') == 'record_context_window']
        self.assertGreaterEqual(len(windows), 2)
        self.assertTrue(all(s['input_tokens_after'] < s['input_tokens_before'] for s in windows))
        self.assertEqual(state['closing'], 1)
        final_messages, tools = requests[-1]
        self.assertEqual(tools, [])
        payloads = [json.loads(m['content']) for m in final_messages if m.get('role') == 'tool']
        snapshots = [p for p in payloads if p.get('tool') == 'record_finding']
        self.assertEqual(snapshots[-1]['findings'], [dict(f, page_no=n + 2,
            subrange=dict(start=0,end=len(f['quote']))) for n, f in enumerate(expected)])
        self.assertTrue(any(p == dict(tool='record_finding', notice=RECORD_CONTEXT_WINDOW_NOTICE)
            for p in snapshots[:-1]))
        self.assertEqual(len(readers[0].findings), 9)
        for finding in expected:
            source = sources[finding['source_ref']]
            self.assertEqual(readers[0].delivery.ranges[finding['source_ref']], [(0, source['end'])])
            self.assertTrue(readers[0]._location_delivered(dict(page_no=source['page_no'],
                unit_id=source['unit_id'], start=0, end=source['end'])))
        self.assertTrue(any(p == dict(tool='patient_record_read_original', notice=RECORD_CONTEXT_WINDOW_NOTICE)
            for p in payloads))

    def test_following_a_catalogue_cursor_compacts_only_previous_navigation(self):
        from app.services.tool_runtime.registry import ToolDispatchResult

        name = 'patient_record_list_records'
        original_dispatch = self.dispatch
        content = '合成分类字段。' * 160

        def dispatch(tool, args):
            if tool != name:
                return original_dispatch(tool, args)
            page = args.get('cursor', 0) + 1
            item = dict(fact_id=f'item{page}', pages=[page], fields={'name': content}, citation_eligible=False)
            if page == 2:
                item['source_ref'] = 'synthetic-source'
            return ToolDispatchResult(dict(ok=True, tool=tool, status='complete', page=page,
                items=[item], has_more=page < 4, next_cursor=page if page < 4 else None,
                **{k: self.context[k] for k in ('general_run_id', 'encounter_id', 'version_id', 'parse_run_id')}))

        self.dispatch = dispatch
        rounds = [[(name, dict(category='other', detail=True, **({'cursor': cursor} if cursor else {})))]
            for cursor in range(4)]
        result, requests, _, _ = self.run_rounds(rounds)

        def pages(request):
            return [p for m in request[0] if m.get('role') == 'tool'
                for p in [json.loads(m['content'])] if p.get('tool') == name]

        self.assertIn(content, encoded(pages(requests[1])[0]))
        self.assertEqual(pages(requests[2])[0]['items'], [dict(fact_id='item1', pages=[1])])
        last = pages(requests[4])
        self.assertEqual(last[1]['items'][0]['fields']['name'], content)
        self.assertEqual(last[-1]['items'][0]['fields']['name'], content)
        self.assertEqual(sum(s.get('pages', 0) for s in result['trace']['steps']
            if s.get('step') == 'record_catalogue_history_compaction'), 2)

    def test_six_reads_remind_once_successful_finding_resets_then_six_remind_again(self):
        rounds = [[self.read(n) for n in range(5)], [self.read(5)], [self.read(6)], [self.finding()],
                  [self.read(n) for n in range(7, 12)], [self.read(12)]]
        result, requests, _, _ = self.run_rounds(rounds)
        self.assertEqual([s['reads_since_finding'] for s in self.reminders(result)], [6, 6])
        notice = '[宿主边查边存提醒] 已连续读取原文6次未记录发现；请先用 record_finding 记下已核实的条件或线索（含 not_found），全部条件都有记录后直接提交报告。'
        for index, count in ((1, 0), (2, 1), (3, 1), (5, 1), (6, 2)):
            self.assertEqual(sum(m.get('content') == notice for m in requests[index][0]), count)

    def test_each_read_in_one_round_counts_and_every_six_remind_again(self):
        # Identical parallel reads each count, independent of the repeat guard's deduplication.
        result, requests, _, _ = self.run_rounds([[self.read()] * 6, [self.finding()], [self.read(1)] * 6])
        self.assertEqual([s['reads_since_finding'] for s in self.reminders(result)], [6, 6])
        self.assertEqual(sum('[宿主边查边存提醒]' in str(m.get('content')) for m in requests[-1][0]), 2)

    def test_failed_reads_do_not_count_and_failed_finding_does_not_reset(self):
        rounds = [[self.read(n) for n in range(5)]]
        rounds += [[self.read(10, synthetic_failure=True)], [('record_finding', dict(label='错误', status='supported'))],
                   [self.read(6)]]
        result, requests, _, _ = self.run_rounds(rounds)
        self.assertEqual([s['reads_since_finding'] for s in self.reminders(result)], [6])
        self.assertNotIn('[宿主边查边存提醒]', str(requests[-2][0]))

    def test_five_quote_rejections_continue_with_notes_instead_of_stopping_run(self):
        rejected = ('record_finding', dict(label='线索', status='supported', source_ref='record', quote='合成不存在片段'))
        result, requests, _, state = self.run_rounds([[self.read()], *[[rejected]] * 5], complete_report=True)
        self.assertEqual(state['closing'], 0)
        previews = [json.loads(s['result_preview']) for s in result['trace']['steps']
            if s.get('tool') == 'record_finding' and s.get('result_preview')]
        self.assertEqual(len(previews), 5)
        self.assertTrue(all(p['error_code'] == 'finding_quote_not_literal' for p in previews))
        self.assertTrue(previews[-1]['repeated_rejection'])
        self.assertNotIn('合成不存在片段', str(result['trace']))
        self.assertFalse(any(s.get('tool') == 'tool_call_repeat_stop' for s in result['trace']['steps']))
        replies = [json.loads(m['content']) for m in requests[-1][0] if m.get('role') == 'tool'
            and json.loads(m['content']).get('tool') == 'record_finding']
        self.assertIn('notes', replies[1]['error'])
        self.assertIn('需人工', replies[1]['error'])
        self.assertNotIn('请修正后重试', replies[1]['error'])

    def test_repeated_schema_rejection_continues_and_other_failed_tools_still_stop(self):
        invalid = ('record_finding', dict(label='合' * 61, status='out_of_record'))
        result, requests, _, state = self.run_rounds([[self.read()], *[[invalid]] * 5])
        self.assertEqual(state['closing'], 0)
        replies = [json.loads(m['content']) for m in requests[-1][0] if m.get('role') == 'tool'
            and json.loads(m['content']).get('tool') == 'record_finding']
        self.assertIn('notes', replies[1]['error'])
        failed = self.read(synthetic_failure=True)
        result, _, _, state = self.run_rounds([[failed]] * 5)
        self.assertEqual(state['closing'], 1)
        self.assertTrue(any(s.get('tool') == 'tool_call_repeat_stop' for s in result['trace']['steps']))

    def test_third_unchanged_finalizes_without_tools_or_budget_degradation(self):
        result, requests, _, state = self.run_rounds(
            [[self.read()], *[[self.finding()]] * 4], complete_report=True)
        self.assertEqual(state['closing'], 1)
        self.assertEqual(len(requests), 6)
        self.assertEqual(requests[-1][1], [])
        self.assertIn('按原任务报告格式提交最终报告', requests[-1][0][-1]['content'])
        self.assertNotIn('预算已耗尽', requests[-1][0][-1]['content'])
        steps = result['trace']['steps']
        self.assertEqual([s['unchanged_count'] for s in steps if s.get('step') == 'findings_complete_submit'], [3])
        closing = next(s for s in steps if s.get('tool') == 'tool_loop_finalize')
        self.assertEqual(closing['reason'], 'findings_complete')
        self.assertNotIn('failure', closing)
        self.assertFalse(any(s.get('tool') in ('tool_call_repeat_stop', 'tool_call_repeat_warning') for s in steps))
        self.assertEqual(result['status'], 'success')
        # A normal closeout like explicit finish: the report is not degraded;
        # coverage is judged from the saved denominator at display time.
        self.assertEqual(result['output_object']['analysis_completion'], 'completed')
        self.assertNotIn('coverage_incomplete', [g['code'] for g in result['output_object']['gaps']])
        for text in ('未能形成完整结果', '预算收尾', '需人工复核'):
            self.assertNotIn(text, result['output'])
        self.assertNotIn('tool_loop_findings_complete_reached', result.get('warnings', []))
        payloads = [json.loads(m['content']) for m in requests[-1][0] if m.get('role') == 'tool'
                    and m.get('tool_call_id', '').startswith('script')]
        self.assertEqual(sum(p.get('unchanged') is True for p in payloads), 3)

    def test_other_success_or_changed_finding_breaks_unchanged_streak(self):
        for interrupt in (self.read(1), self.finding(note='改变')):
            with self.subTest(interrupt=interrupt):
                rounds = [[self.finding()]] * 3 + [[interrupt], [self.finding()], [self.finding()]]
                result, _, _, state = self.run_rounds(rounds)
                self.assertEqual(state['closing'], 0)
                self.assertFalse(any(s.get('step') == 'findings_complete_submit' for s in result['trace']['steps']))
                self.assertFalse(any(s.get('repeat_kind') == 'non_consecutive' for s in result['trace']['steps']))

    def test_same_round_unchanged_count_failed_tool_does_not_interrupt(self):
        result, requests, _, state = self.run_rounds([[self.finding()],
            [self.finding(), self.read(0, synthetic_failure=True), self.finding(), self.finding(), self.read(99)]])
        self.assertEqual(state['closing'], 1)
        self.assertEqual(requests[-1][1], [])
        self.assertEqual(next(s for s in result['trace']['steps'] if s.get('tool') == 'tool_loop_finalize')['reason'],
                         'findings_complete')
        self.assertNotIn(('patient_record_read_original', dict(page_no=1, start=99)), self.calls)

    def test_findings_complete_does_not_hide_missing_coverage_or_closing_failure(self):
        rounds = [[self.finding()]] * 4
        for fail in (False, True):
            with self.subTest(finalizer_fails=fail):
                result, _, _, _ = self.run_rounds(rounds, finalizer_fails=fail)
                self.assertNotEqual(result['output_object']['analysis_completion'], 'completed')
                self.assertIn('coverage_incomplete', [g['code'] for g in result['output_object']['gaps']])
                closing = next(s for s in result['trace']['steps'] if s.get('tool') == 'tool_loop_finalize')
                self.assertEqual(closing['reason'], 'findings_complete')
                self.assertEqual('failure' in closing, fail)

    def test_finish_findings_closes_tools_and_reports_without_stop_reason(self):
        result, requests, _, state = self.run_rounds(
            [[self.read()], [self.finding()], [('finish_findings', {})], [self.read(1)]], complete_report=True)
        self.assertEqual(state['closing'], 1)
        self.assertEqual(requests[-1][1], [])
        self.assertIn('按原任务报告格式提交最终报告', requests[-1][0][-1]['content'])
        steps = result['trace']['steps']
        self.assertEqual([s['trigger'] for s in steps if s.get('step') == 'findings_complete_submit'], ['finish_findings'])
        self.assertEqual(next(s for s in steps if s.get('tool') == 'tool_loop_finalize')['reason'], 'findings_complete')
        self.assertEqual(result['output_object']['analysis_completion'], 'completed')
        self.assertNotIn('停止原因', result['output'])
        self.assertNotIn('tool_loop_findings_complete_reached', result.get('warnings', []))

    def test_runtime_keeps_six_findings_when_both_closing_calls_return_tools(self):
        findings = [('record_finding', dict(label=f'条件{n}', status='supported',
            source_ref='record', quote='未使用阿司匹林')) for n in range(6)]
        result, requests, _, state = self.run_rounds(
            [[self.read()], findings, [('finish_findings', {})]], finalizer_tool_calls=True)
        self.assertEqual(state['closing'], 2)
        self.assertEqual(result['status'], 'success')
        report = result['output_object']
        self.assertEqual(report['analysis_completion'], 'not_completed')
        self.assertEqual(len(report['facts']), 6)
        self.assertTrue(all(f['review_status'] == 'needs_manual' for f in report['facts']))
        self.assertEqual({f['finding_label'] for f in report['facts']}, {f'条件{n}' for n in range(6)})
        self.assertEqual(result['output'].count('【需人工】已保存原文线索'), 6)
        closing = next(s for s in result['trace']['steps'] if s.get('tool') == 'tool_loop_finalize')
        self.assertEqual(closing['failure'], 'finalize_returned_tool_calls')
        self.assertFalse(any(m.get('role') == 'tool' or 'tool_calls' in m for m in requests[-1][0]))

    def test_finish_findings_without_any_finding_is_rejected_and_loop_continues(self):
        result, requests, _, state = self.run_rounds([[('finish_findings', {})], [self.read()]])
        self.assertEqual(state['closing'], 0)
        self.assertFalse(any(s.get('step') == 'findings_complete_submit' for s in result['trace']['steps']))
        payload = next(json.loads(m['content']) for m in requests[1][0] if m.get('role') == 'tool')
        self.assertIs(payload['ok'], False)
        self.assertIn('record_finding', payload['error'])

    def test_incomplete_coverage_after_findings_complete_names_no_stop_reason(self):
        result, _, _, _ = self.run_rounds([[self.finding()], [('finish_findings', {})]])
        details = [g['detail'] for g in result['output_object']['gaps'] if g['code'] == 'coverage_incomplete']
        self.assertTrue(details)
        self.assertFalse(any('停止原因' in d for d in details))

    def closeout_fixture(self, *, declare=True, readable=True, read_tool=True,
                         object_id='charge', attempts=None):
        original = RecordSkillInput.__init__

        def configure(reader, **kwargs):
            block = {'medication': 'record.medications', 'lab': 'record.key_labs'}.get(
                object_id, 'record.original_pages')
            params = {'pages': [2], 'deliver_originals': False} if block == 'record.original_pages' else {}
            ledger_mode = 'medication_entries' if block == 'record.medications' else 'not_applicable'
            material_plan = plan([declaration(block, params)], ledger_mode=ledger_mode)
            version = kwargs['version']
            with patch('app.services.material_blocks.skill_input.default_plan', return_value=material_plan):
                original(reader, **{**kwargs, 'version': {**version, 'skill_config': {
                    **version['skill_config'], 'material_plan': material_plan if declare else None}}})
            # Freeze one authoritative object without any prefetched receipt.
            obj = dict(block_id=block, object_id=object_id,
                       locations=[dict(page_no=1, unit_id='unit', start=0, end=self.source['end'])]
                       if readable else [])
            reader.preparation.enumerated_objects.clear()
            reader.preparation.enumerated_objects[(block, object_id)] = obj
            if not read_tool:
                reader.tool_set.schemas[:] = [s for s in reader.tool_set.schemas
                    if s['function']['name'] != 'patient_record_read_original']
            if attempts is not None:
                reader.loop_budget.max_attempts = attempts

        return patch.object(RecordSkillInput, '__init__', configure)

    @staticmethod
    def closeout_steps(result, step):
        return [s for s in result['trace']['steps'] if s.get('step') == step]

    def test_both_exits_defer_until_same_batch_read_is_sent_for_generic_objects(self):
        for object_id in ('charge', 'medication', 'lab'):
            for trigger in ('unchanged_findings', 'finish_findings'):
                with self.subTest(object_id=object_id, trigger=trigger), self.closeout_fixture(object_id=object_id):
                    # Read first, then reach the unchanged threshold in the same reply.
                    candidate = ([self.finding()] * 3 if trigger == 'unchanged_findings'
                                 else [('finish_findings', {})])
                    result, requests, _, state = self.run_rounds(
                        [[self.finding()], [self.read(), *candidate], [('finish_findings', {})]])
                    deferred, = self.closeout_steps(result, 'findings_closeout_coverage')
                    self.assertEqual((deferred['trigger'], deferred['pending_count']), (trigger, 1))
                    self.assertEqual(deferred['reason'], 'required_material_pending')
                    self.assertIn('patient_record_read_original', [s['function']['name'] for s in requests[2][1]])
                    self.assertEqual(sum('[宿主收尾核对]' in m['content'] for m in requests[2][0]
                                         if m.get('role') == 'system'), 1)
                    submitted, = self.closeout_steps(result, 'findings_complete_submit')
                    self.assertEqual(submitted['trigger'], 'finish_findings')
                    self.assertEqual(state['closing'], 1)
                    self.assertEqual(result['output_object']['material_coverage']['required_delivered_count'], 1)
                    if trigger == 'finish_findings':
                        payload, = [json.loads(m['content']) for m in requests[2][0]
                            if m.get('tool_call_id') == 'script2-1' and m['role'] == 'tool']
                        self.assertEqual(payload['error_code'], 'REQUIRED_MATERIAL_PENDING')
                        self.assertNotIn('工具即将关闭', payload['notice'])

    def test_both_exits_allow_closeout_without_a_readable_obligation(self):
        cases = [(dict(declare=False), None), (dict(readable=False), 'no_readable_location'),
                 (dict(read_tool=False), 'read_tool_unavailable')]
        for config, reason in cases:
            for candidate in ([self.finding()] * 3, [('finish_findings', {})]):
                with self.subTest(config=config, trigger=candidate[0][0]), self.closeout_fixture(**config):
                    result, requests, _, state = self.run_rounds([[self.finding()], candidate])
                    self.assertEqual(state['closing'], 1)
                    self.assertEqual(requests[-1][1], [])
                    self.assertEqual(result['output_object']['material_coverage']['required_pending_count'], 1)
                    self.assertEqual([s['reason'] for s in self.closeout_steps(result, 'findings_closeout_coverage')],
                                     [reason] if reason else [])

    def test_same_unit_repeated_prefix_does_not_cover_tail_and_hint_uses_valid_continuation(self):
        original = self.dispatch
        prefix = dict(self.source, source_ref='prefix', end=3, excerpt=self.source['excerpt'][:3])
        suffix = dict(self.source, source_ref='suffix', start=3, excerpt=self.source['excerpt'][3:])

        def paged(name, args):
            result = original(name, args)
            if name != 'patient_record_read_original':
                return result
            continued = args.get('continuation') == 'prefix'
            source = suffix if continued else prefix
            return ToolDispatchResult(dict(result.payload, items=[dict(text=source['excerpt'], source=source)],
                                            has_more=not continued, continuation=None if continued else 'prefix'))

        close = ('finish_findings', {})
        with self.closeout_fixture(), patch.object(self, 'dispatch', paged):
            result, requests, _, _ = self.run_rounds([[self.finding()], [self.read()], [self.read()], [close],
                [('patient_record_read_original', dict(continuation='prefix'))], [close]])
        deferred, = self.closeout_steps(result, 'findings_closeout_coverage')
        self.assertEqual(deferred['pending_count'], 1)
        self.assertIn('{"continuation": "prefix"}', requests[4][0][-1]['content'])
        self.assertEqual(result['output_object']['material_coverage']['required_pending_count'], 0)

    def test_requested_detail_is_an_obligation_even_without_material_declaration(self):
        self.rows['lab_result'] = [dict(fact_id='lab', fields=dict(name='合成检验'),
            sources=[dict(page_no=1, unit_id='unit')])]
        detail = ('patient_record_list_records', dict(category='lab_result', detail=True))
        close = ('finish_findings', {})
        with self.closeout_fixture(declare=False):
            result, _, _, _ = self.run_rounds([[detail], [self.finding()], [close], [self.read()], [close]])
        deferred, = self.closeout_steps(result, 'findings_closeout_coverage')
        self.assertEqual(deferred['pending_count'], 1)
        coverage = result['output_object']['material_coverage']
        lab, = [obj for obj in coverage['objects'] if obj['block_id'] == 'record.key_labs']
        self.assertTrue(lab['required_delivery'])
        self.assertEqual(lab['delivery_status'], 'delivered')

    def test_original_protections_win_over_findings_closeout(self):
        close = ('finish_findings', {})
        repeat = self.read(synthetic_failure=True)
        cases = [
            ('model_attempt_cap', [[self.finding()]] * 24, 8),
            ('tool_call_repeated', [[self.finding()], [close], *([[repeat]] * 6)], None),
            ('findings_required', [[self.finding()], [self.read(n) for n in range(6)],
                [self.read(6)], [self.read(7)], [self.read(8), close]], None),
        ]
        for reason, rounds, attempts in cases:
            with self.subTest(reason=reason), self.closeout_fixture(attempts=attempts):
                result, requests, _, state = self.run_rounds(rounds)
                self.assertEqual(state['closing'], 1)
                self.assertFalse(self.closeout_steps(result, 'findings_complete_submit'))
                self.assertEqual(requests[-1][1], [])
                report = result['output_object']
                self.assertEqual(report['analysis_completion'], 'not_completed')
                self.assertTrue(report['material_coverage']['interrupted'])
                self.assertEqual(report['material_coverage']['stop_reason'], reason)
                if reason == 'model_attempt_cap':
                    self.assertTrue(self.closeout_steps(result, 'findings_closeout_coverage'))
                    self.assertLessEqual(len(requests), attempts)
                    self.assertEqual(report['material_coverage']['required_pending_count'], 1)

    def test_cancellation_after_coverage_deferral_uses_existing_cancel_result(self):
        from app.services import deep_agent_tool_runtime_service as runtime
        original = RecordSkillInput.returned
        cancelled = False

        def returned(reader, name, payload, args):
            nonlocal cancelled
            original(reader, name, payload, args)
            cancelled |= payload.get('error_code') == 'REQUIRED_MATERIAL_PENDING'

        with (self.closeout_fixture(), patch.object(RecordSkillInput, 'returned', returned),
              patch.object(runtime, '_general_run_cancel_requested', side_effect=lambda *_: cancelled)):
            result, requests, _, state = self.run_rounds([[self.finding()], [('finish_findings', {})], [self.read()]])
        self.assertEqual(result['status'], 'cancelled')
        self.assertEqual(result['output_object']['material_coverage']['stop_reason'], 'cancelled')
        self.assertFalse(any(s.get('tool') == 'tool_loop_finalize' for s in result['trace']['steps']))
        self.assertEqual(state['closing'], 0)
        self.assertEqual(len(requests), 2)

    def test_check_items_six_reads_have_no_finding_reminder(self):
        result, requests, _, _ = self.exercise(ledger=True,
            tool_rounds=[[self.read(n)] for n in range(12)])
        self.assertEqual(self.reminders(result), [])
        self.assertNotIn('[宿主边查边存提醒]', str(requests))
        self.assertNotIn('findings_complete_submit', str(result['trace']['steps']))


if __name__ == '__main__':
    unittest.main()


class QuestionScopedCompletionTests(unittest.TestCase):
    setUp = fixtures.RecordSkillInputTests.setUp
    empty_report = fixtures.RecordSkillInputTests.empty_report
    add_rows = fixtures.RecordSkillInputTests.add_rows
    pending_reader = fixtures.RecordSkillInputTests.pending_reader
    dispatch = fixtures.RecordSkillInputTests.dispatch
    findings_enabled = True

    def make(self, *args, **kwargs):
        return fixtures.RecordSkillInputTests.make(self, *args, findings_enabled=self.findings_enabled, **kwargs)

    def finish(self, record):
        reader = self.pending_reader(12)
        reader.input_sent([reader.message()])
        if record:
            reader.searched = ['线索']  # as after a patient_record_search for it
            self.assertIs(reader.tool_set.executors['record_finding'](
                dict(label='线索', status='not_found')).payload['ok'], True)
        draft = self.empty_report()
        draft['facts'] = [deepcopy(next(iter(reader.delivery.facts.values())))]
        return reader.finish(draft)

    def test_recorded_findings_count_unread_objects_instead_of_owing_them(self):
        result = self.finish(record=True)
        report = result['output_object']
        coverage = report['material_coverage']
        self.assertGreater(coverage['pending_count'], 0)
        self.assertIs(coverage['question_scoped'], True)
        self.assertEqual(report['analysis_completion'], 'completed')
        self.assertNotIn('coverage_incomplete', [g['code'] for g in report['gaps']])
        self.assertIn(f"已读取病历原文 {coverage['original_read_count']} 条", result['output'])
        self.assertIn(f"预整理条目 {coverage['expected_count']} 条，本次交付 {coverage['delivered_count']} 条", result['output'])

    def test_question_without_findings_normal_report_completes(self):
        report = self.finish(record=False)['output_object']
        self.assertIs(report['material_coverage']['question_scoped'], True)
        self.assertEqual(report['analysis_completion'], 'completed')
        self.assertNotIn('coverage_incomplete', [g['code'] for g in report['gaps']])

    def test_question_mode_does_not_depend_on_findings_tool(self):
        self.findings_enabled = False
        result = self.finish(record=False)
        self.assertIs(result['output_object']['material_coverage']['question_scoped'], True)
        self.assertEqual(result['output_object']['analysis_completion'], 'completed')
        self.assertNotIn('coverage_incomplete', [g['code'] for g in result['output_object']['gaps']])

    def test_question_unread_counts_only_affect_the_read_projection(self):
        from app.services.check_result_completion import derive
        from app.services.batch_check_service import project_item
        from tests.unit.test_batch_check_export import item
        result = self.finish(record=False)
        report = result['output_object']
        before = deepcopy(report)
        completion = derive(report,status='success')
        self.assertEqual(report['analysis_completion'],'completed')
        self.assertEqual(completion['state'],'coverage_unknown')
        self.assertIn('按本次问题整理',completion['scope_note'])
        projected = project_item(item(),dict(run_id='c',status='success'),report)
        self.assertEqual((projected['status'],projected['analysis_completion']),('success','completed'))
        self.assertEqual(projected['result_completion']['state'],'coverage_unknown')
        self.assertFalse(projected['retry_available'])
        self.assertEqual(report,before)

    def test_question_model_admitted_gap_still_downgrades_the_real_finish(self):
        from app.services.check_result_completion import derive
        reader = self.pending_reader(12)
        reader.input_sent([reader.message()])
        draft = self.empty_report()
        draft['gaps'] = [dict(code='coverage_incomplete',fact_ids=[],detail='合成病程、检验及手术记录未完整读取')]
        report = reader.finish(draft)['output_object']
        self.assertTrue(any(g['code']=='coverage_incomplete' and g.get('detail_origin')=='model'
            for g in report['gaps']))
        self.assertNotEqual(report['analysis_completion'],'completed')
        self.assertEqual(derive(report,status='success')['state'],'incomplete')


class ScopedDefaultFieldGapTests(unittest.TestCase):
    setUp = fixtures.RecordSkillInputTests.setUp
    empty_report = fixtures.RecordSkillInputTests.empty_report
    add_rows = fixtures.RecordSkillInputTests.add_rows
    dispatch = fixtures.RecordSkillInputTests.dispatch
    add_basics = fixtures.RecordSkillInputTests.add_basics

    def finish(self, findings_enabled, record, delivered=True):
        from tests.unit.test_record_skill_input import plan, declaration
        self.add_basics()
        reader = fixtures.RecordSkillInputTests.make(self, plan([declaration('record.basics')]),
                                                     findings_enabled=findings_enabled)
        if not delivered:  # leave part of the search scope unread
            material = reader.materials[0]
            material['items'] = material['items'][:2]
            kept = {r['source_ref'] for i in material['items'] for r in i['record_refs']}
            material['originals'] = [o for o in material['originals'] if o['source']['source_ref'] in kept]
        reader.input_sent([reader.message()])
        if record:
            reader.searched = ['线索']  # as after a patient_record_search for it
            reader.tool_set.executors['record_finding'](dict(label='线索', status='not_found'))
        draft = self.empty_report()
        draft['facts'] = [deepcopy(next(iter(reader.delivery.facts.values())))]
        return reader.finish(draft)

    def test_scoped_run_omits_unrequested_default_field_gaps(self):
        result = self.finish(True, True)
        self.assertIn('体重', json.dumps(result['output_object']['material_coverage'], ensure_ascii=False))
        self.assertNotIn('病历未记录体重', result['output'])
        self.assertFalse(any(g['code'] == 'record_evidence_missing' for g in result['output_object']['gaps']))

    def test_unscoped_runs_keep_default_field_gaps(self):
        for findings_enabled, record in ((False, False), (True, False)):
            with self.subTest(findings_enabled=findings_enabled):
                self.assertIn('病历未记录体重', self.finish(findings_enabled, record)['output'])

    def test_unread_default_field_scope_does_not_make_scoped_run_partial(self):
        self.assertEqual(self.finish(True, True, delivered=False)['output_object']['analysis_completion'], 'completed')
        self.assertEqual(self.finish(False, False, delivered=False)['output_object']['analysis_completion'], 'completed')
