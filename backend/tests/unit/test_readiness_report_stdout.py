import contextlib
import importlib.util
import io
import json
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]


def _load():
    spec = importlib.util.spec_from_file_location('readiness', ROOT / 'scripts/report_external_api_readiness.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ReadinessStdoutTests(unittest.TestCase):
    """The verify script parses this stdout as JSON; library notices must not leak into it."""

    def test_library_prints_while_building_go_to_stderr(self):
        module = _load()

        def noisy(_args):
            print('DeprecationWarning: some PDF engine notice')
            return {'ok': True, 'blockers': [], 'warnings': []}

        out, err = io.StringIO(), io.StringIO()
        with patch.object(module, 'build_report', noisy), patch.object(module, '_write_report'), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = module.main([])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out.getvalue())['blockers'], [])
        self.assertIn('DeprecationWarning', err.getvalue())


if __name__ == '__main__':
    unittest.main()
