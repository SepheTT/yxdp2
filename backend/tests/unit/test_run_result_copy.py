"""Presentation-only regressions, with synthetic objects and no model calls."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
from io import BytesIO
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
        projected = views.with_run_warnings(view, raw)
        self.assertIn('没有查完全部必需内容', projected['attention'][0]['text'])
        self.assertIn('联系管理员', projected['attention'][1]['text'])
        self.assertEqual(projected['attention'][1]['originals'], [raw[1]])
        self.assertEqual(projected['state'], 'done')
