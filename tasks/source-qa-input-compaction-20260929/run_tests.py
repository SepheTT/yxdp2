import json
import sys
import unittest
from pathlib import Path
import backend.tests

modules = sorted('.'.join(p.with_suffix('').parts) for folder in ('unit', 'integration')
                 for p in Path('backend/tests', folder).glob('test_source_qa*.py'))
modules += ['backend.tests.unit.' + n for n in (
    'test_document_source_reading_service', 'test_document_source_anchored_reading',
    'test_document_retrieval_boundary', 'test_document_grounded_dual_layer_rag',
    'test_document_source_limited_explanation_service', 'test_document_evidence_recognition')]
class Result(unittest.TextTestResult):
    records = {}
    def addSuccess(self, t):
        super().addSuccess(t); self.records[t.id()] = 'passed'
    def addFailure(self, t, err):
        super().addFailure(t, err); self.records[t.id()] = 'failed'
    def addError(self, t, err):
        super().addError(t, err); self.records[t.id()] = 'error'
    def addSkip(self, t, reason):
        super().addSkip(t, reason); self.records[t.id()] = 'skipped: ' + reason
suite = unittest.defaultTestLoader.loadTestsFromNames(modules)
r = unittest.TextTestRunner(verbosity=2, resultclass=Result).run(suite)
Path(sys.argv[1]).write_text(json.dumps({'modules': modules, 'tests': r.records,
    'failures': [(t.id(), err) for t, err in r.failures + r.errors]}, ensure_ascii=False, indent=2))
