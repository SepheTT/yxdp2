"""Locate opt-in real patient record fixtures without copying them into tests."""
import os
import json
import unittest
from pathlib import Path


def resolve_real_fixture(relative, *, required=None):
    relative = Path(relative)
    if not relative.parts or not relative.parts[0].startswith(('patient_record', 'patient_identity')) or '..' in relative.parts:
        raise ValueError('patient_record_fixture_relative_path_required')
    repo_fixtures = Path(os.environ.get(
        'PRP_REPO_FIXTURES_DIR', Path(__file__).resolve().parents[1] / 'fixtures')).expanduser()
    archive_fixtures = Path(os.environ.get(
        'PRP_REAL_FIXTURES_DIR', '~/.yxdp2/prp-repo-archive/fixtures')).expanduser()
    for base in (repo_fixtures, archive_fixtures):
        path = base / relative
        if path.exists() and (required is None or (path / required).exists()):
            return path
    unittest.TestCase().skipTest('真实病历夹具不在仓库内：' + str(relative))


class LazyRealJSON:
    """Defer loading so a missing fixture skips the test, not module import."""

    def __init__(self, relative):
        self.relative = relative

    def _value(self):
        return json.loads(resolve_real_fixture(self.relative).read_text())

    def __getitem__(self, key):
        return self._value()[key]

    def __iter__(self):
        return iter(self._value())
