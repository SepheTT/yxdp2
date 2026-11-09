"""Re-run the two failing modules with original production code in memory.
No checkout/reset/file replacement; existing isolated test environment only.
"""
import tests
import subprocess
import importlib
import unittest
import sys
for name in ('patient_record_medication_tool', 'patient_record_sourceqa_facts',
             'source_qa_contract', 'source_qa_failure', 'source_qa_service'):
    mod = importlib.import_module('app.services.' + name)
    code = subprocess.check_output(['git', 'show', '7fc297182:backend/app/services/' + name + '.py'], text=True)
    exec(compile(code, '<git-base-' + name + '>', 'exec'), mod.__dict__)
print('BASE=7fc297182; all five modified backend modules restored in memory; app imports from worktree.', flush=True)
suite = unittest.defaultTestLoader.loadTestsFromNames([
    'tests.unit.test_patient_record_qa_comparison',
    'tests.unit.test_patient_record_sourceqa_lock_boundary'])
result = unittest.TextTestRunner(verbosity=1).run(suite)
sys.exit(not result.wasSuccessful())
