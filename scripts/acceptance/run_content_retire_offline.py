#!/usr/bin/env python3
"""Run content deployment/lifecycle/contract unit suites without local services.

Use from the workspace root with PYTHONPATH=backend:.; PostgreSQL integration
suites remain in the normal acceptance runner and are deliberately not run here.
Failure output contains test IDs and exception types, never assertion operands.
"""
from __future__ import annotations

import builtins
import importlib.util
import io
import os
from pathlib import Path
import socket
import sys
import unittest


def main() -> int:
    root = Path(__file__).resolve().parents[2]
    os.environ['YXDP2_TEST_MODE'] = '1'  # Application settings must skip local config files.
    builtins._yxdp2_test_isolated = True

    def deny_network(*args, **kwargs):
        raise OSError('offline unit suites do not allow network connections')

    socket.socket.connect = deny_network
    socket.create_connection = deny_network
    original_open, original_io_open = builtins.open, io.open

    def guarded_open(original):
        def open_file(file, *args, **kwargs):
            if isinstance(file, (str, bytes, os.PathLike)):
                path = Path(os.fsdecode(file))
                if path.name == '.env' or path.name.startswith('.env.') or 'secrets' in path.parts:
                    raise OSError('offline unit suites do not read local secrets')
            return original(file, *args, **kwargs)
        return open_file

    builtins.open = guarded_open(original_open)
    io.open = guarded_open(original_io_open)

    class SafeResult(unittest.TestResult):
        def addFailure(self, test, err):
            self.failures.append((test, 'assertion operands suppressed'))
            print('FAIL', test.id(), err[0].__name__)

        def addError(self, test, err):
            self.errors.append((test, 'exception details suppressed'))
            print('ERROR', test.id(), err[0].__name__)

    suite = unittest.TestSuite()
    # Load files directly: tests/__init__.py starts infrastructure in the ordinary
    # integration harness, which is outside this offline command's contract.
    for stem in ('content_retire_replace', 'skill_lifecycle_service', 'content_deployment_service', 'content_release_contract', 'content_install_probe_wait', 'content_proof_coverage'):
        name = f'offline_{stem}'
        spec = importlib.util.spec_from_file_location(name, root / f'backend/tests/unit/test_{stem}.py')
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
        except Exception as exc:
            print('IMPORT ERROR', f'test_{stem}.py', type(exc).__name__)
            return 1
        suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(module))
    result = SafeResult()
    suite.run(result)
    print(f'{result.testsRun} run; {result.testsRun - len(result.failures) - len(result.errors) - len(result.skipped)} passed; '
          f'{len(result.failures)} failed; {len(result.errors)} errors; {len(result.skipped)} skipped')
    return int(not result.wasSuccessful())


if __name__ == '__main__':
    raise SystemExit(main())
