"""Offline test launcher; redact diagnostics and record exact executed counts."""
import json
import os
from pathlib import Path
import re
import sys
import unittest

def main():
    mode = sys.argv[1]
    root = Path(__file__).resolve().parents[4]
    evidence = Path(__file__).resolve().parent
    os.chdir(root)
    os.environ['YXDP2_TEST_MODE'] = '1'
    os.environ['PYTHONPYCACHEPREFIX'] = '/tmp/reconcile-round2-pycache'
    # A new named test database. No local config or environment secrets are loaded.
    os.environ['TEST_PG_DSN'] = ''.join(('postgresql', '://', 'postgres', ':', 'postgres', '@',
                                      '127.0.0.1', ':5432/', 'reconcile_round2_final2_20261013_test'))
    os.environ['TEST_ISOLATION_REPORT_DIR'] = str(evidence / ('isolation-' + mode))
    sys.path[:0] = [str(root / 'backend'), str(root)]
    
    
    class SafeLog:
        def __init__(self, path):
            self.file = path.open('w')
        def write(self, text):
            text = re.sub(r'(?i)(?:postgres(?:ql)?|redis)://[^\s\"\']+', '[connection redacted]', text)
            text = re.sub(r'(?i)\b([A-Z_]*(?:KEY|TOKEN|SECRET|PASSWORD|DSN))\s*[=:]\s*[^\s,;]+', r'\1=[redacted]', text)
            return self.file.write(text)
        def flush(self):
            self.file.flush()
    
    
    log = SafeLog(evidence / (mode + '.log'))
    sys.stdout = sys.stderr = log
    from tests.support import test_env  # noqa: E402,F401
    
    if mode == 'pg':
        modules = ['tests.unit.test_reconcile_lost_runtime_runs_pg', 'tests.unit.test_reconcile_stale_runtime_runs_pg']
    elif mode == 'unit':
        modules = json.loads((evidence.parent / 'unit-modules.json').read_text())
        modules += ['tests.unit.test_agent_authoring_experimental_api', 'tests.unit.test_reconcile_stale_runtime_runs_pg']
    else:
        manifest = json.loads((root / 'scripts/acceptance/offline_manifest.json').read_text())
        modules = [module for group in manifest.values() for module in group]
    (evidence / (mode + '-modules.json')).write_text(json.dumps(modules, indent=2) + '\n')
    suite = unittest.defaultTestLoader.loadTestsFromNames(modules)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    summary = dict(mode=mode, modules=len(modules), executed=result.testsRun,
                   failures=len(result.failures), errors=len(result.errors), skipped=len(result.skipped),
                   success=result.wasSuccessful() and not result.skipped)
    if mode == 'acceptance':
        summary['groups'] = len(manifest)
    (evidence / (mode + '-summary.json')).write_text(json.dumps(summary, indent=2) + '\n')
    log.flush()
    sys.stdout = sys.__stdout__
    sys.stderr = sys.__stderr__
    print(json.dumps(summary))
    raise SystemExit(0 if summary['success'] else 1)


if __name__ == "__main__":
    main()
