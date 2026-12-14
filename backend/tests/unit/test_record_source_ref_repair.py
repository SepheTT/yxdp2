"""One record-ID repair for a no-result report; synthetic objects, no real model."""
from tests.support import test_env  # noqa: F401
import copy
import json
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from app.services.check_result_completion import derive
from tests.unit import test_record_skill_input as helpers
from tests.unit import test_s3_record_budget_report as s3
from tests.unit.test_patient_record_material_blocks import plan, declaration
from tests.unit.test_record_skill_input import gate, digest

# Object-neutral fixtures: medication, charge/insurance and lab/exam.
OBJECTS = ('用药对象甲', '收费对象甲', '检验对象甲')
LOOP_RULE = '先用读取工具读取'
PARENT_REFUSES = 'parent-pool-refuses-after-local-reservation'
TOOL_CALL_ANSWER = 'closing-answers-with-a-tool-call'


def _parent_refusal():
    """Local attempt reserved, then the parent pool refuses: no request goes out."""
    from app.services.tool_loop_budget import ACTIVE_TOOL_LOOP_BUDGET, ToolLoopBudgetExceeded
    ACTIVE_TOOL_LOOP_BUDGET.get().attempts += 1
    raise ToolLoopBudgetExceeded('cumulative_input_cap')
FINAL_RULE = '现在不能再调用任何读取工具'


class _Base(unittest.TestCase):
    dispatch = helpers.RecordSkillInputTests.dispatch
    make = helpers.RecordSkillInputTests.make
    empty_report = helpers.RecordSkillInputTests.empty_report
    runtime = s3.S3BudgetReportTests.runtime

    def setUp(self):
        helpers.RecordSkillInputTests.setUp(self)
        real_context = self.context

        # Real runs reject an ID that is no returned receipt with this reason.
        def receipt_context(conn, run_id, ref):
            if ref not in self.sources:
                raise HTTPException(404, 'PATIENT_RECORD_SOURCE_INVALID')
            return real_context, {}, {}
        self.stack.enter_context(patch.object(gate.contexts, 'receipt_context', side_effect=receipt_context))

    def add_object(self, word, n=0):
        text = f'{word}：2026-10-01；合成原文。'
        ref = f'record-procedure-{n}'
        self.sources[ref] = dict(self.source, source_ref=ref, page_no=n+1, unit_id=f'unit{n}',
            excerpt=text, start=0, end=len(text), unit_length=len(text), content_hash=digest(text))
        self.rows['procedure'].append(dict(fact_id=f'object{n}', quality='needs_review',
            fields=dict(name=word, date='2026-10-01'),
            sources=[dict(page_no=n+1, unit_id=f'unit{n}', start=0, end=len(text))]))
        return ref

    def report(self, *refs, issues=None):
        draft = self.empty_report()
        draft['facts'] = [dict(fact_id=f'f{i}', dimension='other', record_refs=[dict(source_ref=r)])
                          for i, r in enumerate(refs)]
        if issues:
            draft['issues'] = issues
        return json.dumps(draft, ensure_ascii=False)

    def reader(self, material_plan=None):
        reader = self.make(material_plan or plan([declaration('record.procedures')]))
        reader.input_sent([reader.message()])
        return reader

    @staticmethod
    def deliveries(result, delivery='sent'):
        return [s for s in result['trace']['steps'] if s.get('tool') == 'patient_record_source_repair'
                and s.get('delivery') == delivery]

    def assert_at_most_one_repair(self, result, calls):
        """Upper bound under any path: one reference request built, one model call carrying it."""
        self.assertLessEqual(len(self.repairs(result, 'source_ref')), 1)
        self.assertLessEqual(sum(s.get('tool') == 'patient_record_source_repair'
                                 for s in result['trace']['steps']), 1)
        self.assertLessEqual(self.repair_requests(calls), 1)

    @staticmethod
    def repair_requests(calls):
        """Model calls whose pending request (last non-system message) is the repair instruction."""
        def asks(messages):
            last = next((m for m in reversed(messages) if m.get('role') != 'system'), {})
            return last.get('role') == 'user' and 'source_ref_rule' in str(last.get('content'))
        return sum(asks(m) for m, _ in calls)

    @staticmethod
    def repairs(result, kind=None):
        return [s for s in result['trace']['steps'] if s.get('tool') == 'patient_record_report_repair'
                and (kind is None or s.get('kind') == kind)]


class SourceRepairFlagTests(_Base):
    def test_three_objects_all_invalid_ids_trigger_and_valid_ids_do_not(self):
        for word in OBJECTS:
            with self.subTest(word=word):
                self.setUp()
                ref = self.add_object(word)
                bad = self.reader().finish(self.report('page_no=3', f'{word} p1'))
                self.assertEqual(bad['status'], 'success')
                self.assertTrue(bad['source_repair_required'])
                self.assertFalse(bad['repair_required'])
                self.assertEqual({r['reason'] for r in bad['audit']['rejections']},
                                 {'PATIENT_RECORD_SOURCE_INVALID', 'record_evidence_missing'})
                self.assertEqual(bad['output_object']['analysis_completion'], 'not_completed')
                good = self.reader().finish(self.report(ref))
                self.assertFalse(good['source_repair_required'])
                self.assertEqual(good['output_object']['analysis_completion'], 'completed')

    def test_partially_verified_report_keeps_existing_local_rejection(self):
        ref = self.add_object(OBJECTS[0])
        result = self.reader().finish(self.report(ref, 'page_no=9'))
        self.assertFalse(result['source_repair_required'])
        self.assertIn('PATIENT_RECORD_SOURCE_INVALID', {r['reason'] for r in result['audit']['rejections']})
        self.assertEqual(len(result['output_object']['facts']), 1)

    def test_confirmed_absence_plus_one_invalid_id_is_a_result_not_a_repair(self):
        for word in OBJECTS:
            with self.subTest(word=word):
                reader = self.make()
                helpers.RecordAbsenceCompletionTests.search_receipt(self, reader, word)
                draft = json.loads(self.report('page_no=3'))
                draft['notes'] = [dict(text=f'在整份病历范围内，未检索到“{word}”的记录。', fact_ids=[])]
                result = reader.finish(draft)
                self.assertFalse(result['source_repair_required'])
                self.assertEqual(result['output_object']['analysis_completion'], 'completed')

    def test_non_question_ledger_mode_never_triggers(self):
        reader = self.reader(plan([declaration('record.medications')]))
        self.assertNotEqual(reader.plan['ledger_mode'], 'not_applicable')
        result = reader.finish(self.report('page_no=3'))
        self.assertFalse(result['source_repair_required'])

    def test_other_reasons_cancel_and_degraded_do_not_trigger(self):
        self.add_object(OBJECTS[1])
        reader = self.reader()
        not_delivered = dict(self.source, source_ref='record-other', page_no=7, unit_id='other')
        self.sources['record-other'] = not_delivered
        with patch.object(gate.evidence, 'lookup', return_value=None):
            self.assertFalse(reader.finish(self.report('record-other'))['source_repair_required'])
        self.assertFalse(self.reader().finish(self.report('page_no=3'), stop_reason='cancelled')['source_repair_required'])
        self.assertFalse(self.reader().finish('[坏稿', terminal=True)['source_repair_required'])


class SourceRepairRuntimeTests(_Base):
    def model(self, drafts, *, read_first=True, closing=None, calls=None):
        """Main loop: optional read, then drafts in order; closing call returns `closing`."""
        calls = [] if calls is None else calls
        queue = list(drafts)

        def call(messages, tools, **kwargs):
            calls.append((copy.deepcopy(messages), bool(tools)))
            if not tools:
                value = closing.pop(0) if isinstance(closing, list) else closing
                if value == PARENT_REFUSES:
                    _parent_refusal()
                if value == TOOL_CALL_ANSWER:
                    return dict(tool_calls=[dict(id='late', type='function', function=dict(
                        name='patient_record_read_original', arguments='{"page_no":1}'))])
                if isinstance(value, BaseException):
                    raise value
                return dict(content=value, finish_reason='stop')
            if read_first and len(calls) == 1 or not queue:
                return dict(tool_calls=[dict(id=f'r{len(calls)}', type='function', function=dict(
                    name='patient_record_read_original', arguments='{"page_no":1}'))])
            value = queue.pop(0)
            if isinstance(value, BaseException):
                raise value
            return dict(content=value, finish_reason='stop')
        return call, calls

    def test_loop_repair_once_then_valid_ids_complete_for_each_object(self):
        for word in OBJECTS:
            with self.subTest(word=word):
                self.setUp()
                ref = self.add_object(word)
                call, calls = self.model([self.report('page_no=3'), self.report(ref)])
                result = self.runtime(call)
                self.assertEqual(len(calls), 3)
                repair = json.loads(calls[2][0][-1]['content'])
                self.assertIn(LOOP_RULE, repair['source_ref_rule'])
                self.assertIn('不得为保留结论随意挑一个合法编号', repair['source_ref_rule'])
                self.assertEqual(len(self.repairs(result, 'source_ref')), 1)
                self.assertEqual([s['phase'] for s in self.deliveries(result)], ['loop'])
                self.assertEqual(result['output_object']['facts'][0]['record_evidence_status'], 'verified')
                self.assertEqual(derive(result['output_object'], status=result['status'])['state'], 'complete')

    def test_loop_second_invalid_draft_closes_on_existing_path(self):
        self.add_object(OBJECTS[0])
        call, calls = self.model([self.report('page_no=3'), self.report('page_no=4')])
        result = self.runtime(call)
        self.assertEqual(len(calls), 3)
        self.assertEqual(len(self.repairs(result)), 1)
        self.assertEqual(result['status'], 'success')
        self.assertFalse(result['output_object']['facts'])
        self.assertEqual(derive(result['output_object'], status=result['status'])['state'], 'incomplete')

    def test_one_repair_across_loop_and_closing(self):
        self.add_object(OBJECTS[2])
        # Loop repair, then the model only reads until the step cap; closing is still invalid.
        call, calls = self.model([self.report('page_no=3')], closing=[self.report('page_no=5')])
        result = self.runtime(call, steps=3)
        [step] = self.repairs(result, 'source_ref')
        self.assertNotIn('phase', step)  # spent in the main loop, then refused at closing
        self.assertGreater(sum(bool(tools) for _, tools in calls), 2)  # it read again after the repair
        self.assertEqual(len(self.repairs(result)), 1)
        self.assertEqual(sum(not tools for _, tools in calls), 1)
        self.assertEqual([s['phase'] for s in self.deliveries(result)], ['loop'])
        self.assertFalse(self.deliveries(result, 'not_sent'))
        self.assertFalse(any(s.get('tool') == 'patient_record_report_repair_finalize'
                             for s in result['trace']['steps']))
        self.assertEqual(derive(result['output_object'], status=result['status'])['state'], 'incomplete')

    def test_closing_repair_uses_closing_rule_and_can_recover(self):
        for word in OBJECTS:
            with self.subTest(word=word):
                self.setUp()
                ref = self.add_object(word)
                call, calls = self.model([], closing=[self.report('page_no=3'), self.report(ref)])
                result = self.runtime(call, steps=1)
                closing_calls = [m for m, tools in calls if not tools]
                self.assertEqual(len(closing_calls), 2)
                rule = next(json.loads(m['content']) for m in closing_calls[1]
                            if m.get('role') == 'user' and 'source_ref_rule' in str(m.get('content')))
                self.assertIn(FINAL_RULE, rule['source_ref_rule'])
                self.assertNotIn('补读', rule['instruction'])
                [step] = self.repairs(result, 'source_ref')
                self.assertEqual(step['phase'], 'finalize')
                self.assertEqual([s['phase'] for s in self.deliveries(result, 'attempted')], ['finalize'])
                self.assertEqual(result['output_object']['facts'][0]['record_evidence_status'], 'verified')

    def test_closing_repair_call_failure_keeps_first_candidate_path(self):
        self.add_object(OBJECTS[1])
        call, calls = self.model([], closing=[self.report('page_no=3'), TimeoutError('synthetic')])
        result = self.runtime(call, steps=1)
        self.assertEqual(sum(not tools for _, tools in calls), 2)
        self.assertEqual(len(self.repairs(result, 'source_ref')), 1)
        self.assertEqual(len(self.deliveries(result, 'attempted')), 1)
        self.assert_at_most_one_repair(result, calls)
        self.assertEqual(result['status'], 'success')
        self.assertFalse(result['output_object']['facts'])
        self.assertEqual(derive(result['output_object'], status=result['status'])['state'], 'incomplete')

    def test_format_and_source_in_one_draft_is_one_message_and_uses_allowance(self):
        self.add_object(OBJECTS[0])
        mixed = self.report('page_no=3', issues=[dict(problem='格式不合格')])
        call, calls = self.model([mixed, self.report('page_no=4')])
        result = self.runtime(call)
        self.assertEqual(len(calls), 3)
        repair = json.loads(calls[2][0][-1]['content'])
        reasons = {e['reason'] for e in repair['errors']}
        self.assertIn('issue_shape_invalid', reasons)
        self.assertIn('PATIENT_RECORD_SOURCE_INVALID', reasons)
        self.assertIn('source_ref_rule', repair)
        self.assertEqual(len(self.repairs(result)), 1)

    def test_format_only_repair_does_not_use_reference_allowance(self):
        ref = self.add_object(OBJECTS[2])
        call, calls = self.model(['[报告缺结构', self.report('page_no=3'), self.report(ref)])
        result = self.runtime(call)
        self.assertEqual(len(calls), 4)
        self.assertNotIn('source_ref_rule', json.loads(calls[2][0][-1]['content']))
        self.assertIn('source_ref_rule', json.loads(calls[3][0][-1]['content']))
        self.assertEqual([s.get('kind') for s in self.repairs(result)], [None, 'source_ref'])
        self.assertEqual(result['output_object']['facts'][0]['record_evidence_status'], 'verified')

    def budget_after_bad_draft(self, bad, remaining):
        """Leave `remaining` model attempts right after the first all-invalid draft."""
        from app.services.material_blocks.skill_input import RecordSkillInput
        real_finish = RecordSkillInput.finish

        def finish(reader, value, **kwargs):
            result = real_finish(reader, value, **kwargs)
            if value == bad and not kwargs.get('terminal') and not kwargs.get('preserve_previous'):
                reader.loop_budget.max_attempts = reader.loop_budget.attempts + remaining
            return result
        return patch.object(RecordSkillInput, 'finish', autospec=True, side_effect=finish)

    def loop_stops_after_bad_draft(self, bad):
        """Stop the loop right after the draft; closing keeps room for a retry."""
        from app.services.material_blocks.skill_input import RecordSkillInput
        real_finish = RecordSkillInput.finish

        def finish(reader, value, **kwargs):
            result = real_finish(reader, value, **kwargs)
            if value == bad and not kwargs.get('terminal') and not kwargs.get('preserve_previous'):
                reader.loop_budget.stop_reason = lambda *args, **kw: 'time_cap'
            return result
        return patch.object(RecordSkillInput, 'finish', autospec=True, side_effect=finish)

    def test_a_only_closing_budget_left_sends_closing_wording_once(self):
        for word in OBJECTS:
            with self.subTest(word=word):
                self.setUp()
                ref = self.add_object(word)
                bad = self.report('page_no=3')
                call, calls = self.model([bad], closing=[self.report(ref)])
                with self.budget_after_bad_draft(bad, 1):
                    result = self.runtime(call)
                self.assertEqual(len(calls), 3)
                closing_messages, tools = calls[2]
                self.assertFalse(tools)
                rules = [json.loads(m['content']) for m in closing_messages if m.get('role') == 'user'
                         and 'source_ref_rule' in str(m.get('content'))]
                self.assertEqual(len(rules), 1)
                self.assertIn(FINAL_RULE, rules[0]['source_ref_rule'])
                self.assertNotIn(LOOP_RULE, json.dumps(closing_messages, ensure_ascii=False))
                self.assertNotIn('补读', rules[0]['instruction'])
                self.assertEqual([s['phase'] for s in self.deliveries(result, 'attempted')], ['finalize'])
                self.assertFalse(any(s.get('tool') == 'patient_record_report_repair_finalize'
                                     for s in result['trace']['steps']))
                self.assertEqual(result['output_object']['facts'][0]['record_evidence_status'], 'verified')

    def test_pending_loop_request_refused_by_parent_pool_is_labelled_and_bounded(self):
        self.add_object(OBJECTS[1])
        bad = self.report('page_no=3')
        call, calls = self.model([bad], closing=[PARENT_REFUSES])
        with self.budget_after_bad_draft(bad, 1):
            result = self.runtime(call)
        self.assertEqual(len(calls), 3)  # the closing call was attempted, refused before sending
        self.assertFalse(self.deliveries(result))
        [step] = self.deliveries(result, 'refused_by_budget')
        self.assertEqual((step['phase'], step['reason']), ('finalize', 'cumulative_input_cap'))
        self.assert_at_most_one_repair(result, calls)
        self.assertEqual(derive(result['output_object'], status=result['status'])['state'], 'incomplete')

    def test_pending_loop_request_closing_quota_unsent_is_attempted_once(self):
        from app.llm.provider_quota import ProviderQuotaExhausted
        self.add_object(OBJECTS[0])
        bad = self.report('page_no=3')
        call, calls = self.model([bad], closing=[ProviderQuotaExhausted(request_sent=False)])
        with self.budget_after_bad_draft(bad, 1):
            result = self.runtime(call)
        self.assertEqual(len(calls), 3)
        [step] = self.deliveries(result, 'attempted')
        self.assertEqual(step['phase'], 'finalize')
        self.assert_at_most_one_repair(result, calls)
        self.assertEqual(derive(result['output_object'], status=result['status'])['state'], 'incomplete')

    def test_closing_repair_refused_by_parent_pool_is_labelled_and_bounded(self):
        self.add_object(OBJECTS[2])
        call, calls = self.model([], closing=[self.report('page_no=3'), PARENT_REFUSES])
        result = self.runtime(call, steps=1)
        self.assertEqual(sum(not tools for _, tools in calls), 2)
        self.assertFalse(self.deliveries(result))
        [step] = self.deliveries(result, 'refused_by_budget')
        self.assertEqual((step['phase'], step['reason']), ('finalize', 'cumulative_input_cap'))
        self.assertFalse(result['output_object']['facts'])
        self.assert_at_most_one_repair(result, calls)
        self.assertEqual(derive(result['output_object'], status=result['status'])['state'], 'incomplete')

    def test_pending_loop_request_tool_call_answer_is_not_retried(self):
        self.add_object(OBJECTS[1])
        bad = self.report('page_no=3')
        call, calls = self.model([bad], closing=[TOOL_CALL_ANSWER, self.report('page_no=4')])
        with self.loop_stops_after_bad_draft(bad):
            result = self.runtime(call)
        self.assertEqual(self.repair_requests(calls), 1)
        self.assertEqual(sum(not tools for _, tools in calls), 1)
        [step] = self.deliveries(result, 'attempted')
        self.assertEqual(step['reason'], 'finalize_returned_tool_calls')
        self.assert_at_most_one_repair(result, calls)
        self.assertEqual(derive(result['output_object'], status=result['status'])['state'], 'incomplete')

    def test_closing_repair_tool_call_answer_is_not_retried_and_keeps_first_draft(self):
        self.add_object(OBJECTS[2])
        call, calls = self.model([], closing=[self.report('page_no=3'), TOOL_CALL_ANSWER, self.report('page_no=4')])
        result = self.runtime(call, steps=1)
        self.assertEqual(self.repair_requests(calls), 1)
        self.assertEqual(sum(not tools for _, tools in calls), 2)
        [step] = self.deliveries(result, 'attempted')
        self.assertEqual(step['reason'], 'finalize_returned_tool_calls')
        self.assertFalse(result['output_object']['facts'])
        self.assert_at_most_one_repair(result, calls)

    def test_closing_without_repair_keeps_tool_call_retry(self):
        ref = self.add_object(OBJECTS[0])
        call, calls = self.model([], closing=[TOOL_CALL_ANSWER, self.report(ref)])
        result = self.runtime(call, steps=1)
        self.assertEqual(sum(not tools for _, tools in calls), 2)
        self.assertEqual(self.repair_requests(calls), 0)
        self.assertEqual(result['output_object']['facts'][0]['record_evidence_status'], 'verified')

    def test_b_no_budget_left_makes_no_model_call_and_is_labelled_refused(self):
        self.add_object(OBJECTS[0])
        bad = self.report('page_no=3')
        call, calls = self.model([bad])
        with self.budget_after_bad_draft(bad, 0):
            result = self.runtime(call)
        self.assertEqual(len(calls), 2)
        self.assertFalse(self.deliveries(result))
        self.assertEqual(len(self.deliveries(result, 'refused_by_budget')), 1)
        self.assert_at_most_one_repair(result, calls)
        self.assertEqual(result['output_object']['material_coverage']['stop_reason'], 'model_attempt_cap')
        self.assertEqual(derive(result['output_object'], status=result['status'])['state'], 'incomplete')

    def test_quota_error_on_loop_repair_call_keeps_existing_semantics(self):
        from app.llm.provider_quota import ProviderQuotaExhausted
        self.add_object(OBJECTS[1])
        quota = ProviderQuotaExhausted(request_sent=True)
        call, calls = self.model([self.report('page_no=3'), quota])
        with self.assertRaises(ProviderQuotaExhausted) as raised:
            self.runtime(call)
        self.assertIs(raised.exception, quota)
        self.assertEqual(len(calls), 3)
        self.assertIn('source_ref_rule', json.loads(calls[2][0][-1]['content']))

    def test_cancel_after_invalid_draft_sends_no_repair(self):
        self.add_object(OBJECTS[2])
        bad = self.report('page_no=3')
        state = dict(cancelled=False)
        call, calls = self.model([bad])

        def cancelling(messages, tools, **kwargs):
            response = call(messages, tools, **kwargs)
            if response.get('content') == bad:
                state['cancelled'] = True
            return response
        with patch('app.services.deep_agent_tool_runtime_service._general_run_cancel_requested',
                   side_effect=lambda *a: state['cancelled']):
            result = self.runtime(cancelling)
        self.assertEqual(result['status'], 'cancelled')
        self.assertEqual(len(calls), 2)


if __name__ == '__main__':
    unittest.main()
