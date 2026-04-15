from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch


def _load_script_module():
    script_path = Path(__file__).resolve().parents[3] / "scripts" / "cleanup_storage_legacy.py"
    spec = importlib.util.spec_from_file_location("cleanup_storage_legacy_script", script_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("failed to load cleanup_storage_legacy.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestCleanupStorageLegacyScript(unittest.TestCase):
    def test_lock_busy_returns_distinct_exit_code(self):
        from app.core.advisory_locks import LOCK_BUSY_EXIT_CODE, StorageMaintenanceLocked

        module = _load_script_module()
        with patch.object(module, "main", side_effect=StorageMaintenanceLocked("storage maintenance already running")):
            exit_code = module._run_main()

        self.assertEqual(exit_code, LOCK_BUSY_EXIT_CODE)


if __name__ == "__main__":
    unittest.main()
