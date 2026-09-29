"""Explicit skip policy for the strict existing offline_tests.py entrypoint."""
import unittest
from backend.tests.unit import test_patient_record_pages as pages
from backend.tests.unit import test_patient_record_processing as processing

# Keep unsafe tests visible in the count instead of permitting their effects.
pages.PatientRecordPagesTests.test_cli_without_policy_is_offline = unittest.skip(
    'Strict offline runner forbids subprocess; parser is exercised in-process')(pages.PatientRecordPagesTests.test_cli_without_policy_is_offline)
processing.PatientRecordProcessingTests = unittest.skip(
    'Database integration class: user forbids DB connections')(processing.PatientRecordProcessingTests)

MODULES = [
 'backend.tests.unit.test_patient_record_inline_images',
 'backend.tests.unit.test_patient_record_sourceqa_isolation',
 'backend.tests.unit.test_patient_record_sourceqa_trial',
 'backend.tests.unit.test_patient_record_sourceqa_fix2',
 'backend.tests.unit.test_patient_record_pages',
 'backend.tests.unit.test_patient_record_processing',
 'backend.tests.unit.test_patient_record_reading',
 'backend.tests.unit.test_patient_record_scan_hint',
 'backend.tests.unit.test_patient_record_facts_replay',
]
def load_tests(loader, tests, pattern):
    return unittest.TestSuite(loader.loadTestsFromName(name) for name in MODULES)
