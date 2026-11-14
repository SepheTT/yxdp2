"""Cancelled legacy reports: the empty-result submission boundary, offline only."""
from tests.support import test_env  # noqa: F401

import unittest

from app.services.common_result_exit_service import RULE_CHANGE, submit_result, verify_submission


class EmptyCancelledReportSubmission(unittest.TestCase):
    def test_empty_cancelled_report_keeps_floor_without_inventing_a_result(self):
        result = submit_result(dict(status='cancelled', output='', output_object=None,
            patient_record_report_active=True,
            trace=dict(cancelled=True, evidence_floor=dict(schema_version='evidence_floor/v1',
                findings=[], needs_manual=True))),
            run_id='synthetic-empty-run', version=dict(skill_version_id='synthetic-version'))
        self.assertEqual(result['status'], 'cancelled')
        self.assertEqual(result['output'], '')
        self.assertIsNone(result['output_object'])
        self.assertTrue(result['trace']['evidence_floor']['needs_manual'])
        self.assertEqual(result['trace']['evidence_floor']['rule_change'], RULE_CHANGE)
        self.assertIn(RULE_CHANGE, result['warnings'])
        self.assertEqual(result['verification_status'], 'needs_manual')
        self.assertTrue(verify_submission(result, run_id='synthetic-empty-run',
            version_id='synthetic-version'))


if __name__ == '__main__':
    unittest.main()
