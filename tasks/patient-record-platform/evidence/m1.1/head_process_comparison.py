import tests
import subprocess
import unittest
from app.core import database_pg
from app.services import document_rag_reset_service
for module in (database_pg, document_rag_reset_service):
    path = 'backend/' + module.__name__.replace('.', '/') + '.py'
    source = subprocess.check_output(['git', 'show', 'HEAD:' + path], text=True)
    exec(compile(source, module.__file__, 'exec'), module.__dict__)
suite = unittest.defaultTestLoader.loadTestsFromNames([
    'tests.unit.test_document_distillation_process_identity',
    'tests.integration.test_document_distillation_runtime_queue_e2e.DocumentDistillationRuntimeQueueE2ETests.test_two_worktrees_resolve_disjoint_worker_settings_and_live_receipts',
])
result = unittest.TextTestRunner(verbosity=2).run(suite)
raise SystemExit(not result.wasSuccessful())
