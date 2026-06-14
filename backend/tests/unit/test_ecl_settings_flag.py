"""A2.1: global ECL kill-switch Settings flag.

EVIDENCE_CONVERGENCE_ENABLED defaults OFF → the Evidence Convergence Layer is
dormant (zero behavior change for existing skills/callers). Idiom mirrors
backend/tests/unit/test_config_pdf_ocr_defaults.py.
"""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch


class TestEclFlag(unittest.TestCase):
    def _settings(self, env: dict):
        clean = {k: v for k, v in os.environ.items() if k != "EVIDENCE_CONVERGENCE_ENABLED"}
        clean.update(env)
        with patch("app.core.config._load_env_file"), patch.dict(os.environ, clean, clear=True):
            from app.core.config import get_settings
            get_settings.cache_clear()
            try:
                return get_settings()
            finally:
                get_settings.cache_clear()

    def test_default_off(self):
        self.assertFalse(self._settings({}).evidence_convergence_enabled)

    def test_env_on(self):
        self.assertTrue(self._settings({"EVIDENCE_CONVERGENCE_ENABLED": "true"}).evidence_convergence_enabled)

    def test_env_off_explicit(self):
        self.assertFalse(self._settings({"EVIDENCE_CONVERGENCE_ENABLED": "false"}).evidence_convergence_enabled)


if __name__ == "__main__":
    unittest.main()
