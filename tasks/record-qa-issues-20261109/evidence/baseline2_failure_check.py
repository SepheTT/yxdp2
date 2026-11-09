"""Recheck named pre-existing failures against d8b1f57d3 in memory only."""
from tests.support import test_env  # noqa: F401
import subprocess
import importlib
import unittest
import sys
for name in ('patient_record_runtime_source','patient_record_medication_service','patient_record_medication_tool',
             'patient_record_sourceqa_index','patient_record_sourceqa_reading','patient_record_sourceqa_facts',
             'patient_record_sourceqa_service','source_qa_failure'):
    mod=importlib.import_module('app.services.'+name)
    source=subprocess.check_output(['git','show','d8b1f57d3:backend/app/services/'+name+'.py'],text=True)
    exec(compile(source,'<d8b1f57d3-'+name+'>','exec'),mod.__dict__)
print('BASE=d8b1f57d3; eight changed modules restored in memory; isolated *_test database.',flush=True)
suite=unittest.defaultTestLoader.loadTestsFromNames([
    'backend.tests.unit.test_patient_record_qa_comparison',
    'backend.tests.unit.test_patient_record_sourceqa_lock_boundary',
    'backend.tests.unit.test_patient_record_facts_pause_pg'])
result=unittest.TextTestRunner(verbosity=1).run(suite)
sys.exit(not result.wasSuccessful())
