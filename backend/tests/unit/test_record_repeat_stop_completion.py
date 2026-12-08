"""Repeat-stop closeout: nothing-new notice, record repeat warning, completion
judged by real item coverage. Synthetic data only, no model/DB."""
from tests.support import test_env  # noqa: F401
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services.patient_record_result_contract import MEDICATION_CHECKS
from app.services.tool_runtime import search_skill_kb_tool as kb
from tests.unit import test_record_skill_input as record_fixture
from tests.unit.test_patient_record_material_blocks import plan
from tests.unit.test_patient_record_result_contract import fixture
from tests.unit import test_record_calc_missing_loop as record_loop
from tests.unit import test_tool_loop_repeat_finalize as table_loop

TABLE_WARNING = ('[宿主重复检索提醒] 相同工具和参数已检索过，请复用已实际交付的原文，'
                 '用append_table_rows提交能核对的项；依据不足明确说明缺口，禁止编造。'
                 '继续重复将停止读取并进入仅提交收尾。')


class NothingNewNoticeTests(unittest.TestCase):
    def search(self, *, default_agent):
        hits = dict(results=[dict(source_chunk_id='c1', content='合成资料')])
        with patch.object(kb, 'build_search_skill_kb_payload_executor', return_value=lambda args: dict(hits)), \
                patch.object(kb, 'augment_query_with_source_constraints',
                             return_value=SimpleNamespace(effective_query='q', source_status='none',
                                                          appended_constraint_count=0, appended_intent_count=0)):
            tool = kb.build_search_skill_kb_runtime_tool(None, skill_id='s', user_id='u', is_admin=False,
                kb_scope=None, linearrag_trace=[], bound_doc_ids=['d'],
                dual_layer_scope=dict(ordinary_kb_doc_ids=['d']) if default_agent else None)
            # The Default Agent searches once per run; its chunk was already read.
            dispatch_ctx = SimpleNamespace(kb_returned_chunk_ids={'c1'} if default_agent else None)
            run = tool.build_executor(SimpleNamespace(audit_source_context={}, run_id=''), dispatch_ctx)
            return [run(dict(query='合成检索')).payload for _ in range(1 if default_agent else 2)]

    def test_skill_notice_forbids_any_repeat_and_says_submit_now(self):
        first, second = self.search(default_agent=False)
        self.assertNotIn('notice', first)
        notice = second['notice']
        self.assertEqual(notice, kb.NOTHING_NEW_NOTICE)
        self.assertIn('本次未取得新的相关原文，不能据此判断资料是否还有相关内容。', notice)
        self.assertNotIn('资料里可能没有', notice)
        for phrase in ('本主题不要再调用 search_skill_kb', '原样重复都不行', '现在就按已有结果提交',
                       '查不到依据的项标为需人工'):
            self.assertIn(phrase, notice)

    def test_default_agent_notice_answers_instead_of_submitting(self):
        notice = self.search(default_agent=True)[0]['notice']
        self.assertEqual(notice, kb.DEFAULT_AGENT_NOTHING_NEW_NOTICE)
        self.assertIn('本次未取得新的相关原文，不能据此判断资料是否还有相关内容。', notice)
        self.assertNotIn('资料里可能没有', notice)
        self.assertIn('本主题不要再调用 search_skill_kb', notice)
        self.assertIn('作答', notice)
        self.assertNotIn('提交', notice)
        self.assertNotIn('需人工', notice)


class RecordRepeatWarningTests(unittest.TestCase):
    setUp = record_loop.RecordRepeatTests.setUp
    dispatch = record_loop.RecordRepeatTests.dispatch
    empty_report = record_loop.RecordRepeatTests.empty_report
    exercise = record_loop.RecordRepeatTests.exercise

    def test_record_report_loop_warns_on_second_and_third_repeat(self):
        result, requests, dispatched, _ = self.exercise(ledger=False, success=True)
        steps = result['trace']['steps']
        self.assertEqual([s['repeat_count'] for s in steps if s.get('tool') == 'tool_call_repeat_warning'], [2, 3])
        self.assertEqual(len(dispatched), 4)  # the stop itself is unchanged
        warnings = [m['content'] for m in requests[3][0]
                    if m.get('role') == 'system' and '[宿主重复检索提醒]' in str(m.get('content'))]
        self.assertEqual(len(warnings), 2)
        self.assertIn('按报告格式提交能判断的结论', warnings[0])
        self.assertNotIn('append_table_rows', warnings[0])
        self.assertNotIn('[宿主重复检索提醒]', str(requests[1][0]))  # first repeat: no warning yet


    def test_redirected_reread_returning_new_rows_gets_no_unchanged_notice(self):
        # A whole-page re-read the host redirected to unsent rows is not an
        # unchanged result; counting stays on the model's arguments.
        from app.services.patient_record_output_budget import REPEATED_RESULT_NOTICE
        from app.services.material_blocks.skill_input import RecordSkillInput
        real = RecordSkillInput.dispatch
        for redirected in (False, True):
            with self.subTest(redirected=redirected):
                self.setUp()
                def dispatch(reader, name, args, redirected=redirected):
                    result = real(reader, name, args)
                    if redirected and name == 'patient_record_read_original' and getattr(reader, 'sent_hashes', None):
                        result.payload['reread_redirected'] = dict(page_no=1, reason='first_packet_partial',
                                                                   first_packet_rows=1, skipped_packets=0)
                    return result
                with patch.object(RecordSkillInput, 'dispatch', dispatch):
                    result, requests, _, _ = self.exercise(ledger=False, tool_rounds=[
                        [('patient_record_read_original', dict(page_no=1))]] * 3)
                # Each read as first sent: the newest tool message of the next request.
                reads = [json.loads([m for m in messages if m.get('role') == 'tool'][-1]['content'])
                         for messages, _ in requests[1:4]]
                notices = [REPEATED_RESULT_NOTICE.strip() in str(r.get('notice') or '') for r in reads]
                self.assertEqual(notices, [False, not redirected, not redirected])
                steps = result['trace']['steps']
                self.assertEqual([s['repeat_count'] for s in steps if s.get('tool') == 'tool_call_repeat_warning'], [2, 3])

class TablePathUnchangedTests(unittest.TestCase):
    exercise = table_loop.RepeatRuntimeTests.exercise

    def test_table_warning_text_and_timing_unchanged(self):
        result, seen, _ = self.exercise()
        steps = result['trace']['steps']
        self.assertEqual([s['repeat_count'] for s in steps if s.get('tool') == 'tool_call_repeat_warning'], [2, 3])
        self.assertTrue(any(m.get('content') == TABLE_WARNING for m in seen[3][0]))
        self.assertEqual(result['output_object']['completion']['stop_reason'], 'tool_call_repeated')


class RepeatStopCompletionTests(unittest.TestCase):
    setUp = record_fixture.RecordSkillInputTests.setUp
    dispatch = record_fixture.RecordSkillInputTests.dispatch
    make = record_fixture.RecordSkillInputTests.make
    sent_tool = record_fixture.RecordSkillInputTests.sent_tool

    def finish(self, judged, *, stop_reason='tool_call_repeated'):
        self.medications = [dict(entry_id=f'drug{n}', name=f'药品{n}', classification='drug', source_role='order',
                                 sources=[dict(page_no=1, unit_id='unit')]) for n in range(2)]
        _, _, _, draft = fixture()
        draft['issues'][0].update(reasoning='合成推理', basis_refs=[])
        draft['gaps'] = [dict(code='basis_not_found', fact_ids=[])]
        dims = {k: dict(verdict='checked', reason='合成核对') for k in MEDICATION_CHECKS}
        draft['ledger'] = [dict(entry_id=e, dimensions=dims) for e in judged]
        reader = self.make(plan())
        _, message = self.sent_tool(reader, 'patient_record_read_original', {'page_no': 1})
        reader.input_sent([reader.message(), message])
        result = reader.finish(json.dumps(draft), bounded=True, stop_reason=stop_reason)
        self.assertEqual(result['status'], 'success')
        return result['output_object'], result['output']

    def test_repeat_stop_never_proves_completion_and_keeps_needs_manual(self):
        report, output = self.finish(['drug0', 'drug1'])
        self.assertEqual(report['analysis_completion'], 'partial')
        self.assertEqual(report['ledger_status'], 'partial')
        self.assertEqual([r['verdict'] for r in report['ledger']], ['no_concern', 'no_concern'])
        self.assertEqual([g['code'] for g in report['gaps']], ['basis_not_found', 'coverage_incomplete'])
        self.assertIn('信息缺口：模型标注：未找到可核对的依据，需人工核实', output)
        self.assertNotIn('信息缺口：basis_not_found', output)
        self.assertEqual(report['material_coverage']['pending_count'], 0)

    def test_unfinished_item_keeps_run_partial_and_is_listed(self):
        report, output = self.finish(['drug0'])
        self.assertEqual(report['analysis_completion'], 'partial')
        self.assertEqual(report['ledger_status'], 'partial')
        rows = {r['entry_id']: r for r in report['ledger']}
        self.assertEqual(rows['drug0']['verdict'], 'no_concern')
        self.assertEqual(rows['drug1']['verdict'], 'not_checked')
        self.assertTrue(rows['drug1']['reason'].startswith('未完成判断'))
        self.assertIn('药品1：没查成', output)
        codes = [g['code'] for g in report['gaps']]
        self.assertIn('basis_not_found', codes)
        self.assertIn('coverage_incomplete', codes)

    def test_other_budget_stops_still_count_as_incomplete(self):
        for stop in ('max_steps', 'time_cap', 'provider_error'):
            with self.subTest(stop=stop):
                report, _ = self.finish(['drug0', 'drug1'], stop_reason=stop)
                self.assertEqual(report['analysis_completion'], 'partial')
                self.assertIn('coverage_incomplete', [g['code'] for g in report['gaps']])


if __name__ == '__main__':
    unittest.main()
