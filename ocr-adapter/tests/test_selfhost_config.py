from __future__ import annotations

import importlib
import os
import unittest
from unittest.mock import patch


class SelfhostConfigTest(unittest.TestCase):
    def _settings(self, **env):
        with patch.dict(os.environ, env, clear=True):
            import app.config as cfg

            importlib.reload(cfg)
            cfg.get_settings.cache_clear()
            return cfg, cfg.get_settings()

    def test_selfhost_requires_api_base(self):
        cfg, s = self._settings(OCR_BACKEND="mineru_selfhost", ADAPTER_INTERNAL_TOKEN="t")
        with self.assertRaises(cfg.AdapterConfigError):
            s.validate()

    def test_selfhost_valid(self):
        cfg, s = self._settings(
            OCR_BACKEND="mineru_selfhost",
            ADAPTER_INTERNAL_TOKEN="t",
            MINERU_SELFHOST_API_BASE="http://10.35.0.2:8000",
        )
        s.validate()  # no raise
        self.assertEqual(s.mineru_selfhost_backend, "hybrid-auto-engine")


if __name__ == "__main__":
    unittest.main()
