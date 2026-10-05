"""Backend test package.

Cache-reset coupling now lives in ``app.core.config.reset_runtime_caches`` so
tests no longer need to monkey-patch ``get_settings.cache_clear()`` at import
time.
"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from .support import test_env as _test_env  # noqa: F401  Initialize before app imports.
