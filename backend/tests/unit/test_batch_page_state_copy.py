"""Model-free regressions for stale batch-result state and copy."""
from tests.support import test_env  # noqa: F401
import copy
import unittest
from unittest.mock import patch

from app.services import batch_check_service as batch, batch_report_service as reports
from app.services import skill_result_view_service as views
from tests.unit.test_batch_check_export import report


def timeout_item():
    return dict(item_index=0, encounter_id='e', version_id='v', child_run_id='c', child_id='c',
        profile='encounter_batch_v1', status='pending', error_code=batch.CHILD_TIMEOUT_CODE,
        safe_reason='子检查超时/仍在运行，可稍后继续核对')


class BatchPageStateCopyTests(unittest.TestCase):
    def test_execution_copy_uses_child_state_even_without_timeout_marker(self):
        for label in ('用药检查', '医保收费检查', '检查检验核对'):
            for ledger_status in ('running', 'failed'):
                for child_status in ('cancelled', 'failed', 'running', 'cancel_requested'):
                    with self.subTest(label=label, ledger=ledger_status, child=child_status):
                        item = {**timeout_item(), 'status': ledger_status, 'error_code': None}
                        before = copy.deepcopy(item)
                        projected = batch.project_item(item, dict(run_id='c', status=child_status), None, record_label=label)
                        self.assertEqual(projected['execution_status'], child_status)
                        self.assertEqual(item, before, 'display must not rewrite the saved ledger')

    def test_timeout_marker_does_not_override_terminal_child_in_either_projection(self):
        for label in ('用药检查', '医保收费检查', '检查检验核对'):
            for status, expected in (('cancelled', '已停止'), ('failed', '失败')):
                with self.subTest(label=label, status=status):
                    item, child = timeout_item(), dict(run_id='c', status=status)
                    before = copy.deepcopy(item)
                    projected = batch.project_item(item, child, None, record_label=label)
                    self.assertEqual(projected['execution_status'], status)
                    self.assertEqual(projected['status'], 'not_completed')
                    self.assertIsNone(projected['error_code'])
                    self.assertIn(expected, projected['safe_reason'])
                    row = views.project_batch_row(views._row(item, child, [], label=label, parent_status='failed'))
                    self.assertEqual(row['execution_status'], status)
                    self.assertEqual(row['bucket'], 'not_finished')
                    self.assertIn(expected, row['summary'])
                    self.assertNotIn('仍在运行', str(row))
                    if status == 'cancelled':
                        for text in (projected['safe_reason'], row['summary']):
                            self.assertNotIn('用户', text)
                            self.assertNotIn('系统因', text)
                    self.assertEqual(item, before, 'read projection must not change the saved ledger')

    def test_timeout_success_keeps_report_identity_validation_and_completion(self):
        item = timeout_item()
        child = dict(run_id='c', status='success', legacy_complete=True)
        saved = report()
        saved.update(issues=[], ledger=[], ledger_missing_entries=[], material_coverage={})
        projected = batch.project_item(item, child, saved)
        self.assertEqual(projected['execution_status'], 'success')
        self.assertEqual(projected['status'], 'success')
        self.assertIsNone(projected['safe_reason'])
        self.assertIsNone(projected['error_code'])
        invalid = {**saved, 'encounter_ref': dict(encounter_id='other', version_id='v')}
        self.assertEqual(batch.project_item(item, child, invalid)['error_code'], 'workflow_batch_report_identity_invalid')
        self.assertIsNone(batch.project_item(item, child, None)['report_url'])

    def test_only_live_children_may_keep_running_copy_and_disable_retry(self):
        for status in ('queued', 'running', 'cancel_requested'):
            with self.subTest(status=status):
                projected = batch.project_item(timeout_item(), dict(run_id='c', status=status), None)
                self.assertEqual(projected['execution_status'], status)
                self.assertFalse(projected['retry_available'])
                self.assertEqual(projected['error_code'], batch.CHILD_TIMEOUT_CODE)
                if status == 'cancel_requested':
                    self.assertIn('取消', projected['safe_reason'])
                    self.assertNotIn('仍在运行', projected['safe_reason'])

    def test_terminal_summary_clears_stale_unfinished_but_retains_real_retry(self):
        for parent_status in ('failed', 'cancelled'):
            with self.subTest(parent_status=parent_status):
                child = dict(run_id='c', parent_run_id='p', status='cancelled')
                with patch.object(batch, 'authorized_parent', return_value=(dict(status=parent_status, user_id='u'),
                        dict(inputs=dict(encounters=[{}]), wrapper_version_id='w'))), \
                     patch.object(batch, 'batch_parent_access', return_value=(True, None)), \
                     patch('app.services.patient_record_run_context.load_user'), \
                     patch.object(batch.store, 'items', return_value=[timeout_item()]), \
                     patch.object(batch, 'fetch_one', return_value=child), \
                     patch.object(batch, 'item_record_readable', return_value=True), \
                     patch('app.services.patient_record_report_presentation.record_identity', return_value=dict(label='合成资料')):
                    projected = batch.summary(None, 'p', user_id='u')
                self.assertFalse(projected['unfinished'])
                self.assertTrue(projected['can_continue'])
                self.assertEqual(projected['counts']['not_completed'], 1)

    def test_failed_parent_without_report_reproduces_waiting_api_state(self):
        view = reports._view(dict(run_id='p', status='failed', user_id='u'), None, {}, user_id='u', role='member')
        self.assertEqual(view['status'], 'waiting')
        self.assertFalse(view['can_generate'])
