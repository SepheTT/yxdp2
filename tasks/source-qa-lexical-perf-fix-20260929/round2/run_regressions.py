"""Offline targeted regression suite; backend.tests installs isolated test env first."""
import json
import sys
import unittest
from pathlib import Path
import backend.tests  # noqa: F401; MUST precede application imports

root = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(root/'scripts'))  # Existing script imports use this supported path.
prefixes = ('test_retrieval', 'test_query_priority', 'test_vector_', 'test_pg_', 'test_document_dual_layer', 'test_source_qa_', 'test_document_source_reading', 'test_document_source_anchored',
    'test_document_reading_', 'test_document_retrieval_', 'test_document_rag_vnext_',
    'test_document_structure_', 'test_document_visual_', 'test_document_evidence_',
    'test_document_source_limited_', 'test_document_source_quote_', 'test_canonical_ingest_',
    'test_document_table_', 'test_agent_medical_document_evidence',
    'test_document_source_continuations', 'test_source_continuation_freeze', 'test_source_read_lifecycle')
paths = sorted(p for p in (root/'backend/tests').rglob('test_*.py')
               if p.name.startswith(prefixes) or any(k in p.name for k in ('retrieval', 'qdrant', 'pg_fts', 'dual_layer')) or p.name == 'test_figure_text_consumer_boundaries.py')
names = ['.'.join(p.relative_to(root).with_suffix('').parts) for p in paths]
suite = unittest.defaultTestLoader.loadTestsFromNames(names)
result = unittest.TextTestRunner(verbosity=2).run(suite)
output = {'modules': names, 'tests_run': result.testsRun,
          'passed': result.testsRun-len(result.failures)-len(result.errors)-len(result.skipped),
          'failures': [(str(t), v) for t,v in result.failures],
          'errors': [(str(t), v) for t,v in result.errors],
          'skipped': [(str(t), v) for t,v in result.skipped],
          'successful': result.wasSuccessful()}
(root/'tasks/source-qa-lexical-perf-fix-20260929/round2/regressions.json').write_text(
    json.dumps(output, ensure_ascii=False, indent=2)+'\n')
sys.exit(not result.wasSuccessful())
