from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from fastapi import HTTPException

from app.services import table_review_service as t


class AccessDenialLogging(TestCase):
    def test_denial_logs_the_failing_stage_and_cause(self):
        marker = {'kind': 'user_table_review/v1', 'inputs': {'file': 'f'}, 'material_hash': 'h', 'sources': []}
        with patch.object(t, 'marker_for', return_value=({'user_id': 'u'}, marker)), \
                patch.object(t, 'authorize', return_value=None), \
                patch('app.services.patient_record_run_context.load_user', return_value=SimpleNamespace(role='member')), \
                patch('app.services.table_review_entry_service.file_path', side_effect=ValueError('file_unreadable')), \
                self.assertLogs(t.logger, 'WARNING') as logs:
            self.assertEqual(t.execution_access(object(), 'run-1', 'u'), (True, 'TABLE_REVIEW_ACCESS_DENIED'))
        self.assertIn('stage=material', logs.output[0])
        self.assertIn('ValueError:file_unreadable', logs.output[0])

    def test_http_denial_logs_its_detail(self):
        marker = {'kind': 'user_table_review/v1', 'inputs': {'file': 'f'}, 'material_hash': 'h', 'sources': []}
        with patch.object(t, 'marker_for', return_value=({'user_id': 'u'}, marker)), \
                patch.object(t, 'authorize', side_effect=HTTPException(403, 'TABLE_REVIEW_ACCESS_DENIED')), \
                self.assertLogs(t.logger, 'WARNING') as logs:
            self.assertEqual(t.read_access(object(), 'run-1', 'u')[1], 'TABLE_REVIEW_ACCESS_DENIED')
        self.assertIn('stage=authorize', logs.output[0])
        self.assertIn('HTTPException:TABLE_REVIEW_ACCESS_DENIED', logs.output[0])
