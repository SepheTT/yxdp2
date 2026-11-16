"""Record loop control regressions; synthetic inputs and offline model transport."""
from tests.support import test_env  # noqa: F401
import copy
import json
import unittest
from unittest.mock import patch

from tests.unit import test_record_skill_input as helpers
from tests.unit import test_s3_record_budget_report as s3
from tests.unit.test_patient_record_material_blocks import plan, declaration


class RecordLoopCloseoutTests(unittest.TestCase):
    setUp = helpers.RecordSkillInputTests.setUp
    make = helpers.RecordSkillInputTests.make
    dispatch = helpers.RecordSkillInputTests.dispatch
    add_rows = helpers.RecordSkillInputTests.add_rows
    empty_report = helpers.RecordSkillInputTests.empty_report
    def runtime(self, model, **kwargs):
        with patch('app.services.tool_runtime.general_skill_text.declared_source_tools',
                return_value={'patient_record_read_original'}):
            return s3.S3BudgetReportTests.runtime(self, model, **kwargs)

    def call(self, name, args):
        return dict(tool_calls=[dict(id='call', type='function', function=dict(
            name=name, arguments=json.dumps(args)))])

    def valid_report(self, ref='record-procedure-0'):
        report = self.empty_report()
        report['facts'] = [dict(fact_id='f', dimension='other',
            record_refs=[dict(source_ref=ref)])]
        return report

    def test_first_navigation_shows_whole_record_scale_beside_two_selected_pages(self):
        overview = dict(total=10, document_type_counts={'类型甲': 10}, items=[
            dict(document_id=str(i), type='类型甲', start_page=i+1, end_page=i+1)
            for i in range(10)])
        with patch('app.services.material_blocks.assembly.Preparation.record_overview', return_value=overview):
            reader = self.make(plan([declaration('record.original_pages', {'pages': [1, 2]})]))
        message = json.loads(reader.message()['content'])
        self.assertEqual(message['record_overview']['total'], 10)
        self.assertEqual(message['record_overview']['document_type_counts'], {'类型甲': 10})
        self.assertIs(message['record_overview']['citation_eligible'], False)
        self.assertEqual(len(message['record_index']['items']), 2)
        self.assertFalse(reader.delivery.ranges)

    def test_missing_authorized_overview_does_not_infer_whole_size_from_selection(self):
        reader = self.make(plan([declaration('record.original_pages', {'pages': [1, 2]})]))
        self.assertNotIn('record_overview', reader.navigation())

    def test_overview_budget_exhaustion_keeps_initialization_and_does_not_retry(self):
        from app.services.material_blocks.run_budget import BudgetExceeded
        with patch('app.services.material_blocks.assembly.Preparation.record_overview',
                side_effect=BudgetExceeded('prefetch_response_cap')) as overview:
            reader = self.make(plan([]))
        self.assertEqual(overview.call_count, 1)
        self.assertNotIn('record_overview', reader.navigation())
        self.assertTrue(any(s.get('step') == 'record_overview_unavailable' for s in reader.steps))

    def test_reference_only_delivery_does_not_satisfy_original_reading(self):
        from app.services.material_blocks.skill_input import RecordSkillInput
        original = RecordSkillInput.input_sent
        def delivered(reader, messages):
            original(reader, messages)
            reader.delivery.ranges['reference-only'] = [(0, 10)]
            reader.delivery.supplement_receipts['reference-only'] = dict(role='reference')
            reader.delivery.ranges['kb-only'] = [(0, 10)]
            reader.delivery.kb_content['kb-only'] = '合成参考资料'
        seen = []
        def model(messages, tools, **kwargs):
            seen.append(messages)
            return dict(content=json.dumps(self.empty_report()))
        with patch.object(RecordSkillInput, 'input_sent', delivered):
            result = self.unread_runtime(model)
        self.assertEqual(len(seen), 3)
        self.assertEqual(sum(s.get('tool') == 'patient_record_source_tool_reminder'
            for s in result['trace']['steps']), 2)

    def test_candidate_and_prior_safe_facts_both_survive_bad_repair(self):
        self.add_rows('procedure', 2)
        reader = self.make(plan([declaration('record.procedures')]))
        reader.input_sent([reader.message()])
        reader.finish(self.valid_report())
        candidate = self.valid_report('record-procedure-1')
        candidate['issues'] = [dict(problem='格式不完整')]
        reader.finish(candidate, preserve_previous=True)
        terminal = reader.finish('invalid repair', terminal=True)
        refs = {r['source_ref'] for f in terminal['output_object']['facts'] for r in f['record_refs']}
        self.assertEqual(refs, {'record-procedure-0', 'record-procedure-1'})

    def test_identity_error_is_not_a_closing_format_repair(self):
        from app.services import patient_record_result_contract as gate
        reader = self.make()
        for code in ('SUPPLEMENT_FILE_HASH_CHANGED', 'SUPPLEMENT_PARSE_IDENTITY_CHANGED'):
            with self.subTest(code=code), patch.object(gate.contexts, 'start_run_context', side_effect=ValueError(code)):
                result = reader.finish(self.empty_report())
                self.assertFalse(result['format_repair_only'])

    def test_ledger_zero_original_delivery_names_missing_read_but_read_original_does_not(self):
        materials = plan([declaration('record.medications'), declaration('record.procedures')])
        reader = self.make(materials)
        self.assertIn('未读取病历原文', reader.finish(self.empty_report())['output'])
        self.add_rows('procedure', 1)
        reader = self.make(materials)
        reader.input_sent([reader.message()])
        self.assertNotIn('未读取病历原文', reader.finish(self.valid_report())['output'])

    def unread_runtime(self, model):
        materials = plan([declaration('record.original_pages', {'pages': [1]})])
        with patch.object(s3, 'plan', return_value=materials):
            return self.runtime(model)

    def test_second_unread_reminder_supplies_callable_navigation_and_allows_read(self):
        seen = []
        def model(messages, tools, **kwargs):
            seen.append(copy.deepcopy(messages))
            if len(seen) == 3:
                return self.call('patient_record_read_original', {'page_no': 1})
            return dict(content=json.dumps(self.valid_report('record')))
        result = self.unread_runtime(model)
        reminders = [s for s in result['trace']['steps']
            if s.get('tool') == 'patient_record_source_tool_reminder']
        self.assertEqual(len(reminders), 2)
        self.assertEqual(len(seen), 4)
        self.assertIn('patient_record_read_original', seen[2][-1]['content'])
        self.assertIn('read_ref', seen[2][-1]['content'])
        self.assertEqual(result['output_object']['material_coverage']['original_read_count'], 1)
        self.assertNotIn('未读取病历原文', result['output'])

    def test_third_zero_read_report_stops_explicitly_without_automatic_read(self):
        seen = []
        def model(messages, tools, **kwargs):
            seen.append(copy.deepcopy(messages))
            return dict(content=json.dumps(self.empty_report()))
        result = self.unread_runtime(model)
        self.assertEqual(len(seen), 3)
        self.assertIn('未读取病历原文', result['output'])
        self.assertEqual(result['output_object']['analysis_completion'], 'not_completed')
        self.assertFalse(any(n == 'patient_record_read_original' for n, _ in self.calls))

    def test_empty_successful_read_is_not_original_delivery(self):
        from app.services.tool_runtime.registry import ToolDispatchResult
        original = self.dispatch
        def empty(name, args):
            result = original(name, args)
            if name == 'patient_record_read_original':
                return ToolDispatchResult(dict(result.payload, items=[]))
            return result
        self.dispatch = empty
        seen = []
        def model(messages, tools, **kwargs):
            seen.append(messages)
            if len(seen) == 1:
                return self.call('patient_record_read_original', {'page_no': 1})
            return dict(content=json.dumps(self.empty_report()))
        result = self.unread_runtime(model)
        self.assertEqual(len(seen), 4)
        self.assertIn('未读取病历原文', result['output'])
        self.assertEqual(sum(n == 'patient_record_read_original' for n, _ in self.calls), 1)

    def test_malformed_third_unread_report_gets_no_additional_format_round(self):
        seen = []
        def model(messages, tools, **kwargs):
            seen.append(messages)
            return dict(content='invalid report')
        result = self.unread_runtime(model)
        self.assertEqual(len(seen), 3)
        self.assertIn('未读取病历原文', result['output'])

    def test_prefetched_sent_original_needs_no_reminder_or_extra_call(self):
        self.add_rows('procedure', 1)
        seen = []
        def model(messages, tools, **kwargs):
            seen.append(messages)
            return dict(content=json.dumps(self.valid_report()))
        result = self.runtime(model)
        self.assertEqual(len(seen), 1)
        self.assertFalse(any(s.get('tool') == 'patient_record_source_tool_reminder'
            for s in result['trace']['steps']))
        self.assertEqual(result['output_object']['analysis_completion'], 'completed')

    def closing(self, first, repaired=None, *, bounded=False, exhaust=False):
        self.add_rows('procedure', 1)
        seen = []
        def model(messages, tools, **kwargs):
            seen.append((copy.deepcopy(messages), copy.deepcopy(tools)))
            if tools:
                if bounded:
                    return self.call('patient_record_read_original', {'page_no': 1})
                if len(seen) == 1:
                    return self.call('record_finding', dict(label='合成条件', status='out_of_record'))
                return self.call('finish_findings', {})
            if exhaust:
                from app.services.tool_loop_budget import ACTIVE_TOOL_LOOP_BUDGET
                budget = ACTIVE_TOOL_LOOP_BUDGET.get()
                budget.max_attempts = budget.attempts
            raw = first if sum(not t for _, t in seen) == 1 else repaired or first
            return dict(content=json.dumps(raw), finish_reason='stop')
        result = self.runtime(model, steps=1 if bounded else 7)
        return result, seen

    def test_closing_shape_only_gets_one_tool_free_repair_for_three_object_types(self):
        for label in ('用药', '医保收费', '检查检验'):
            with self.subTest(object=label):
                bad = self.valid_report()
                bad['issues'] = [dict(problem=label)]
                result, seen = self.closing(bad, self.valid_report())
                self.assertEqual(sum(not t for _, t in seen), 2)
                repair = json.loads(seen[-1][0][-2]['content'])
                self.assertIn('报告未通过来源/格式核验', repair['instruction'])
                self.assertIn(dict(path='issues[0]', reason='issue_shape_invalid'), repair['errors'])
                self.assertEqual(result['output_object']['analysis_completion'], 'completed')
                self.assertEqual(result['output_object']['facts'][0]['record_evidence_status'], 'verified')

    def test_closing_second_bad_shape_stays_incomplete_without_third_repair(self):
        bad = self.valid_report(); bad['issues'] = [dict(problem='格式不完整')]
        result, seen = self.closing(bad)
        self.assertEqual(sum(not t for _, t in seen), 2)
        self.assertEqual(result['output_object']['analysis_completion'], 'not_completed')
        self.assertEqual(len(result['output_object']['facts']), 1)

    def test_closing_mixed_source_rejection_does_not_get_format_retry(self):
        bad = self.valid_report('unserved')
        bad['issues'] = [dict(problem='格式不完整')]
        result, seen = self.closing(bad, self.valid_report())
        self.assertEqual(sum(not t for _, t in seen), 1)
        self.assertFalse(result['output_object']['facts'])

    def test_closing_repair_keeps_original_interruption_and_respects_attempt_cap(self):
        bad = self.valid_report(); bad['issues'] = [dict(problem='格式不完整')]
        result, seen = self.closing(bad, self.valid_report(), bounded=True)
        self.assertEqual(sum(not t for _, t in seen), 2)
        self.assertTrue(result['output_object']['material_coverage']['interrupted'])
        self.assertEqual(result['output_object']['material_coverage']['stop_reason'], 'max_steps')
        result, seen = self.closing(bad, self.valid_report(), exhaust=True)
        self.assertEqual(sum(not t for _, t in seen), 1)
        self.assertEqual(result['output_object']['analysis_completion'], 'not_completed')


if __name__ == '__main__':
    unittest.main()
