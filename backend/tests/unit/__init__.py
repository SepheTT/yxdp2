from pathlib import Path
import sys

# Discovery from either cwd must import this checkout, not an editable install.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.support import test_env as _test_env  # noqa: F401  unittest discovery entrypoint.
