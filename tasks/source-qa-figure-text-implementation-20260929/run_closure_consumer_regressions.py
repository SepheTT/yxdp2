"""Offline regression coverage of the directly affected consumer entry points."""
import json
import sys
import unittest
from pathlib import Path
import backend.tests  # Installs no-dotenv and local *_test DB/network guards first.
root=Path(__file__).resolve().parents[2]
modules=[
 'test_document_grounded_chat_service','test_document_grounded_dual_layer_rag',
 'test_library_document_chat_service','test_document_source_retrieval_service',
 'test_document_parsed_content_service','test_review_evidence_preview_service',
 'test_general_run_knowledge_source_service','test_general_workflow_runtime',
 'test_general_workflow_grounding','test_general_workflow_v2_grounding',
 'test_kb_preview','test_workflow_grounded_structure_extract',
 'test_document_targeted_publish_gate','test_linearrag','test_linearrag_general',
]
names=['backend.tests.unit.'+m for m in modules]
result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromNames(names))
output={'modules':names,'tests_run':result.testsRun,
 'passed':result.testsRun-len(result.failures)-len(result.errors)-len(result.skipped),
 'failures':[(str(t),v) for t,v in result.failures],
 'errors':[(str(t),v) for t,v in result.errors],
 'skipped':[(str(t),v) for t,v in result.skipped],'successful':result.wasSuccessful()}
(root/'tasks/source-qa-figure-text-implementation-20260929/closure-consumers.json').write_text(json.dumps(output,ensure_ascii=False,indent=2)+'\n')
sys.exit(not result.wasSuccessful())
