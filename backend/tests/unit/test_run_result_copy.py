"""Presentation-only regressions, with synthetic objects and no model calls."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from io import BytesIO
import re
import unittest

from docx import Document
from openpyxl import load_workbook
from app.services import skill_result_view_service as views
from app.services.batch_report_service import append_host_accounting


class RunningBucketTests(unittest.TestCase):
    def test_active_objects_have_their_own_bucket_even_with_partial_findings(self):
        for state in ('pending', 'queued', 'running', 'retrying', 'cancelling', 'cancel_requested', 'enqueueing'):
            for check in (False, True):
                with self.subTest(state=state, check=check):
                    row = dict(state='running', execution_status=state, display='运行中',
                        is_check_result=check, result_completion=dict(state='processing', issue_count=1, manual_count=1))
                    self.assertEqual(views.project_batch_row(row)['bucket'], 'running')
                    self.assertEqual(row['display'], '运行中')
                    self.assertEqual(row['summary'], '')
        self.assertEqual(views.row_bucket(dict(state='done', result_completion=dict(state='processing'))), 'running')

    def test_terminal_parent_does_not_leave_active_objects_in_reports(self):
        shape = dict(version=1, kind='row', conclusion=dict(label='结论', options=['通过']), fields=[], sections=[])
        for parent in ('success', 'failed', 'cancelled', 'partial_failed', 'blocked', 'stopped'):
            for profile in views.BATCH_PROFILES:
                with self.subTest(parent=parent, profile=profile):
                    item = dict(profile=profile, item_index=0, status='queued')
                    before = deepcopy(item)
                    row = views.project_batch_row(views._row(item, None, [], label='合成对象', parent_status=parent))
                    self.assertEqual(row['bucket'], 'not_finished')
                    self.assertEqual(row['result_completion']['state'], 'incomplete')
                    self.assertNotIn('运行中', row['display'] + row['summary'])
                    self.assertEqual(item, before)
                    sheet = load_workbook(BytesIO(views.author_rows_xlsx(shape, [row]))).active
                    self.assertNotIn('运行中', str(list(sheet.values)))
                    raw = BytesIO(); Document().save(raw)
                    doc = Document(BytesIO(append_host_accounting(raw.getvalue(), [row])))
                    text = '\n'.join(p.text for p in doc.paragraphs)
                    self.assertIn('未完成 1 个', text)
                    self.assertNotIn('运行中', text)

    def test_finished_incomplete_stays_unfinished(self):
        self.assertEqual(views.row_bucket(dict(state='not_checked', execution_status='failed')), 'not_finished')
        self.assertEqual(views.row_bucket(dict(state='done', result_completion=dict(state='incomplete'))), 'not_finished')

    def test_child_execution_drives_table_progress_even_if_iteration_receipt_is_older(self):
        for status in views.RUNNING:
            item = dict(profile='user_table_review/v1', item_index=0, status='success')
            child = dict(status=status)
            row = views.project_batch_row(views._row(item, child, [], label='合成对象', parent_status='running'))
            self.assertEqual(row['bucket'], 'running')
            self.assertEqual(row['result_completion']['state'], 'processing')

    def test_active_export_preserves_running_without_claiming_unfinished(self):
        row = views.project_batch_row(dict(label='合成对象', state='running', display='运行中', view=None))
        raw = BytesIO(); Document().save(raw)
        text = '\n'.join(p.text for p in Document(BytesIO(append_host_accounting(raw.getvalue(), [row]))).paragraphs)
        self.assertIn('运行中 1 个', text)
        self.assertIn('未完成 0 个', text)


class PlainLanguageTests(unittest.TestCase):
    def test_table_stop_warning_is_not_shown_again_when_result_explains_it(self):
        from app.services.runtime_limit_visibility import build_visibility, hit

        report = dict(schema_version='check_items/v1', table_review_contract='frozen_table_items_v1',
                      completion=dict(stop_reason='input_cap', expected_pairs=0))
        visibility = build_visibility(report=report, status='success',
                                      trace=dict(limit_hits=[hit('input_cap', effect='incomplete')]))
        completion = dict(visibility['result_completion'], runtime_limits=visibility)
        warnings = ['tool_loop_input_cap_reached', '另一个独立提醒']
        payload = dict(result_completion=completion, warnings=warnings,
                       analysis_result=dict(output_object=report, warnings=warnings))
        for role in ('admin', 'member'):
            result = views.result_reader_view(payload, role=role)
            self.assertEqual(result['reader_warnings'], ['另一个独立提醒'])
            reader = result['result_completion']['reader_attention']
            self.assertEqual(sum('资料太多，部分内容没查完' in item['text'] for item in reader), 1)
        self.assertEqual(payload['warnings'], warnings)

    def test_optional_read_windows_do_not_sound_like_an_unfinished_run(self):
        from app.services.runtime_limit_visibility import build_visibility, hit
        entries = [hit('read_window_cap', effect='unknown', phase='read', unfinished=[dict(
            kind='unread', known=True, remaining=10, scope_ref=dict(kind='file', file_id=file_id))])
            for file_id in ('first', 'second')]
        value = build_visibility(status='success', trace=dict(limit_hits=entries))
        self.assertEqual(value['message'], '有些资料只读了部分，如需确认，请查看原文。')
        self.assertEqual(value['result_completion']['state'], 'coverage_unknown')
        self.assertEqual(len(value['hits']), 2)

    def test_saved_unfinished_reason_uses_the_same_copy_in_all_reader_projections(self):
        from app.services.saved_run_status import _unfinished_summary

        raw = ('尚未形成有已交付病历原文或已核验查找范围支持的有效检查结果，未完成检查')
        for prefix, plain in (('', '没有能对照原文的可用结果'),
                              ('未读取病历原文，', '没读到病历原文，没有可用的检查结果')):
            with self.subTest(prefix=prefix):
                reason = prefix + raw
                completion = dict(state='incomplete', label='未完成', pending=[
                    dict(label='检查范围', reason=reason, next_step='人工核对')])
                row = dict(bucket='not_finished', is_check_result=True, result_completion=completion)
                self.assertEqual(_unfinished_summary('success', completion), plain)
                self.assertEqual(views.row_summary(row), '未完成：' + plain)
                self.assertIn(reason, views.row_summary(row, reader=False))
                message = views.completion_reader_view(completion)['reader_attention'][-1]
                self.assertEqual(message['text'], '检查范围：' + plain)
                self.assertIn(reason, message['originals'][0])

    def test_character_remainder_is_kept_in_details_not_presented_as_unfinished_characters(self):
        from app.services.runtime_limit_visibility import build_visibility, hit
        entry = hit('read_window_cap', effect='incomplete', unfinished=[dict(
            kind='unread', known=True, remaining=10, scope_ref=dict(kind='file'))])
        before = deepcopy(entry)
        value = build_visibility(status='success', trace=dict(limit_hits=[entry]))
        self.assertIn('还有部分内容未处理完', value['message'])
        self.assertNotIn('10字未完成', value['message'])
        self.assertEqual(value['hits'][0]['unfinished'][0]['remaining'], 10)
        self.assertEqual(entry, before)

    def test_historical_unverified_reason_is_readable_without_changing_saved_state(self):
        view = dict(state='manual_required', reasons=['有内容的出处没有对上本次已核对的依据'])
        before = deepcopy(view)
        self.assertEqual(views.attention_messages(view)[0]['text'], '部分内容未能找到对应的已核实原文，请人工核对。')
        self.assertEqual(view, before)

    def test_known_warning_explains_action_unknown_warning_retains_exact_diagnostics(self):
        view = dict(state='done', reasons=[], notes=[])
        raw = ['tool_runtime_required_coverage_failed:missing_section', 'unknown_copy_test_warning']
        projected = views.with_run_warnings(view, raw, admin=True)
        self.assertIn('没有查完全部必需内容', projected['attention'][0]['text'])
        self.assertIn('联系管理员', projected['attention'][1]['text'])
        self.assertEqual(projected['attention'][1]['originals'], [raw[1]])
        self.assertEqual(projected['state'], 'done')


DEGRADED = '收尾未形成可用报告，未完成检查，需人工复核（cumulative_input_cap）（停止原因：本次检查已达到使用限额）'


def degraded_view(pending=True):
    completion = dict(state='incomplete', label='未完成', stop_reasons=[],
                      pending=[dict(label='检查范围', reason=DEGRADED, next_step='重试')] if pending else [])
    return dict(state='manual_required', reasons=[], notes=[], result_completion=completion)


class AttentionPlainTextTests(unittest.TestCase):
    """Display-only wording; saved reasons and warnings stay byte-identical (A4)."""

    def texts(self, view):
        return [m['text'] for m in view['attention']]

    def test_stop_code_already_named_is_dropped_and_unnamed_known_code_is_translated(self):
        view = degraded_view()
        before = deepcopy(view)
        texts = self.texts(views.with_run_warnings(view, []))
        self.assertIn('检查范围：这次没能生成可用的报告，未完成检查，需人工复核（停止原因：本次能处理的资料量已用完）；下一步：重试', texts)
        self.assertFalse(any('cumulative_input_cap' in t for t in texts))
        self.assertEqual(view, before)
        from app.services.runtime_limits import stop_label
        self.assertEqual(views.attention_text('收尾未形成可用报告（cumulative_input_cap）'),
                         '这次没能生成可用的报告（本次能处理的资料量已用完）')
        self.assertEqual(views.attention_text('收尾未形成可用报告（cumulative_input_cap）', reader=False),
                         f'收尾未形成可用报告（{stop_label("cumulative_input_cap")}）')
        # Not a stop code: an unrecognised token is not rewritten or guessed.
        self.assertEqual(views.attention_text('请核对（some_vendor_token）'), '请核对（some_vendor_token）')

    def test_removed_fact_and_issue_numbers_become_unnumbered_and_keep_the_original_text(self):
        notes = ['依据缺口：事实 f1 的病历原文引用未通过核对，已移除，需人工复核',
                 '依据缺口：问题 I2 已移除，需人工复核；原因：引用的病历事实未通过核对；原问题：I2 医嘱单中检出注射用头孢呋辛钠（1.5g），但缺乏给药时间。']
        texts = [views.attention_text(n) for n in notes]
        self.assertEqual(texts[0], '依据缺口：一条病历事实的病历原文引用未通过核对，已移除，需人工复核')
        self.assertEqual(texts[1], '依据缺口：一个问题已移除，需人工复核；原因：引用的病历事实未通过核对；原问题：医嘱单中检出注射用头孢呋辛钠（1.5g），但缺乏给药时间。')
        for text in texts:
            self.assertIsNone(re.search(r'\b[fI]\d+\b', text))

    def test_merged_removed_facts_say_how_many_instead_of_one(self):
        notes = [f'依据缺口：事实 f{i} 的病历原文引用未通过核对，已移除，需人工复核' for i in (1, 2, 3)]
        texts = self.texts(views.with_attention(dict(state='manual_required', reasons=[], notes=notes)))
        self.assertEqual(texts, ['依据缺口：3 条病历事实的病历原文引用未通过核对，已移除，需人工复核'])
        single = self.texts(views.with_attention(dict(state='manual_required', reasons=[], notes=notes[:1])))
        self.assertEqual(single, ['依据缺口：一条病历事实的病历原文引用未通过核对，已移除，需人工复核'])

    def test_report_level_codes_are_silent_only_when_the_page_already_explains_them(self):
        raw = ['patient_record_report_invalid', 'patient_record_report_degraded_needs_manual',
               'patient_record_items_omitted_needs_manual']
        explained = views.with_run_warnings(degraded_view(pending=True), raw)
        self.assertFalse(any('未能说明具体原因' in t or '报告未通过核对' in t for t in self.texts(explained)))
        alone = views.with_run_warnings(degraded_view(pending=False), raw)
        self.assertIn('报告未通过核对，已转人工复核。', self.texts(alone))
        self.assertFalse(any('未能说明具体原因' in t for t in self.texts(alone)))
        self.assertEqual(views.with_run_warnings(degraded_view(), raw, admin=True)['attention_technical'], raw)

    def test_host_repairs_are_silent_note_omission_is_explained_and_new_codes_still_fall_back(self):
        raw = ['encounter_ref_filled_by_host', 'facts[2].dimension_unknown_as_other', 'facts[13].dimension_unknown_as_other',
               'patient_record_note_omitted', 'brand_new_unmapped_code']
        projected = views.with_run_warnings(dict(state='done', reasons=[], notes=[]), raw)
        texts = self.texts(projected)
        self.assertIn('有一条说明不符合格式，已省略；请以列出的结论和原文为准。', texts)
        self.assertEqual(sum('未能说明具体原因' in t for t in texts), 1)
        self.assertTrue(all('originals' not in m for m in projected['attention']))
        self.assertEqual(views.with_run_warnings(dict(state='done', reasons=[], notes=[]), raw, admin=True)['attention_technical'], raw)

    def test_remaining_run_codes_use_existing_words_or_stay_silent(self):
        from app.services.runtime_limits import stop_label
        raw = ['gaps_filled_by_host', 'report_json_wrapper_removed', 'report_json_syntax_repaired',
               'tool_loop_time_cap_reached', 'tool_loop_tool_call_repeated_reached',
               'patient_record_note_fact_unverified', 'patient_record_basis_unverified', 'issue_kept_without_sourceless_fact']
        projected = views.with_run_warnings(dict(state='done', reasons=[], notes=[]), raw)
        texts = self.texts(projected)
        self.assertFalse(any('未能说明具体原因' in t for t in texts))
        time_notice = '检查时间已用完，部分内容没查完，请人工核对。'
        self.assertIn(time_notice, texts)
        self.assertIn('部分内容没查完，请人工核对。', texts)
        self.assertFalse(any(stop_label('tool_call_repeated') in text for text in texts))
        self.assertIn(views.ATTENTION_WORDS['patient_record_note_fact_unverified'], texts)
        self.assertIn(views.ATTENTION_WORDS['patient_record_basis_unverified'], texts)
        self.assertIn(views.REPORT_LEVEL_WORDS['issue_kept_without_sourceless_fact'], texts)
        self.assertEqual(len(texts), 5)
        self.assertNotIn('attention_technical', projected)
        self.assertEqual(views.with_run_warnings(dict(state='done', reasons=[], notes=[]), raw, admin=True)['attention_technical'], raw)
        # A stop the page already states is not said twice; an explaining gap silences the kept-issue code.
        stated = dict(degraded_view(), result_completion=dict(degraded_view()['result_completion'], stop_reasons=[stop_label('time_cap')]))
        again = self.texts(views.with_run_warnings(stated, ['tool_loop_time_cap_reached', 'issue_kept_without_sourceless_fact']))
        self.assertEqual(again.count(time_notice), 1)
        self.assertNotIn(views.REPORT_LEVEL_WORDS['issue_kept_without_sourceless_fact'], again)
        # Unknown stop names are not guessed.
        self.assertIn('未能说明具体原因', self.texts(views.with_run_warnings(dict(state='done', reasons=[], notes=[]),
                                                                    ['tool_loop_brand_new_stop_reached']))[0])

    def test_listed_fact_numbers_are_counted(self):
        text = views.attention_text('依据缺口：问题 I1 已剔除无原文来源的事实 f2、f5，保留已核实事实支持的问题，需人工核对')
        self.assertEqual(text, '依据缺口：一个问题已剔除无原文来源的2 条病历事实，保留已核实事实支持的问题，需人工核对')

    def test_file_notice_needs_input_files_a_declared_file_result_or_produced_files(self):
        def run(**kw):
            row = dict(input_files_json='[]', output_artifacts_json='[]', output_file_id=None,
                       skill_version_snapshot_json='{"output_schema": {"result_contract": {"kind": "patient_record_report"}}}')
            row.update(kw)
            return row
        self.assertFalse(views.run_uses_files(run()))
        self.assertTrue(views.run_uses_files(run(input_files_json='["file-1"]')))
        self.assertTrue(views.run_uses_files(run(output_artifacts_json='[{"name": "整理结果.xlsx"}]')))
        self.assertTrue(views.run_uses_files(run(output_file_id='file-2')))
        self.assertTrue(views.run_uses_files(run(skill_version_snapshot_json='{"output_schema": {"result_contract": {"kind": "file"}}}')))
        self.assertIsNone(views.run_uses_files(dict(skill_version_snapshot_json='{}')))
        notice = views.ATTENTION_WORDS['tool_runtime_file_operations_unavailable']
        raw = ['tool_runtime_file_operations_unavailable']
        view = dict(state='done', reasons=[], notes=[])
        self.assertNotIn(notice, self.texts(views.with_run_warnings(view, raw, uses_files=False)))
        self.assertIn(notice, self.texts(views.with_run_warnings(view, raw, uses_files=True)))
        self.assertIn(notice, self.texts(views.with_run_warnings(view, raw)))
        self.assertEqual(views.with_run_warnings(view, raw, uses_files=False, admin=True)['attention_technical'], raw)


class TrialBudgetStopCopy(unittest.TestCase):
    """2026-11-30 walkthrough: one batch item listed four reasons with "重试" and "补资料" side by side."""

    def completion(self, unread=''):
        stop = '本次试跑已达到使用限额'
        return dict(state='incomplete', label='未完成', scope_note='此技能无逐项清单，覆盖范围由技能自述',
            stop_reasons=[stop], manual=[], pending=[
                dict(label='本次检查', reason=stop, next_step='重试'),
                dict(label='检查范围', reason=f'收尾未形成可用报告，未完成检查，需人工复核（停止原因：{stop}）', next_step='重试'),
                dict(label='检查范围', reason=unread + '尚未形成有已交付病历原文或已核验查找范围支持的有效检查结果，未完成检查',
                     next_step='补资料'),
                dict(label='检查范围', reason=f'存在未交付原文、未完成检查或预算收尾，需人工复核（停止原因：{stop}）',
                     next_step='补资料')])

    def test_budget_stop_is_one_plain_cause_with_one_next_step(self):
        for unread in ('', '未读取病历原文，'):
            with self.subTest(unread=bool(unread)):
                messages = views.completion_reader_view(self.completion(unread))['reader_attention']
                shown = [m['text'] for m in messages if m['text'] != '未完成']
                self.assertEqual(len(shown), 1, shown)
                self.assertEqual(shown[0].count('下一步'), 1)
                self.assertIn('用量已用完', shown[0])
                text = ' '.join(m['text'] for m in messages)
                for word in ('补资料', '重试', '台账', '已交付', '预算收尾', '逐项清单', '技能自述'):
                    self.assertNotIn(word, text)

    def test_workspace_record_batch_packet_carries_reader_causes(self):
        from app.services.workspace_workflow_result import from_preview

        report = dict(kind='encounter_batch_summary_v1', items=[dict(status='not_completed', item_index=0,
                                                                     result_completion=self.completion())])
        packet = from_preview(dict(output_object=report))
        attention = packet['report']['items'][0]['result_completion']['reader_attention']
        self.assertTrue(any('用量已用完' in m['text'] for m in attention))
        self.assertNotIn('reader_attention', report['items'][0]['result_completion'])
        self.assertFalse(packet['complete'])
