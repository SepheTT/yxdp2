"""Prove the no-status test catches the old SQL, without changing production files."""
from tests.support import test_env  # noqa: F401
import unittest
from unittest.mock import patch
from app.api.v1 import patient_records
from tests.unit.test_patient_record_api import PatientRecordApiTests

original = patient_records.fetch_all


def old_query(conn, query, *args, **kwargs):
    return original(conn, query.replace('%s::text IS NULL OR v.status=%s', '%s IS NULL OR v.status=%s'), *args, **kwargs)


with patch.object(patient_records, 'fetch_all', side_effect=old_query):
    suite = unittest.TestSuite([PatientRecordApiTests('test_versions_without_status_returns_all_versions')])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.wasSuccessful():
        raise SystemExit('Regression test failed to detect the old query')
