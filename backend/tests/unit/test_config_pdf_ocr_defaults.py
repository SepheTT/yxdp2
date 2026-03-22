"""Regression tests for GLM-OCR config defaults.

Locks the new defaults after the layout_parsing migration to prevent
accidental reversion to the old per-page VLM model configuration.
"""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch


class TestGlmOcrConfigDefaults(unittest.TestCase):
    """Verify default values for VLM OCR settings."""

    def _get_clean_settings(self):
        """Load settings with VLM_OCR_* env vars cleared."""
        env_overrides = {
            "VLM_OCR_MODEL": "",
            "VLM_OCR_MAX_PAGES": "",
            "VLM_OCR_TIMEOUT_SECONDS": "",
        }
        # Clear relevant env vars so defaults take effect
        clean_env = {k: v for k, v in os.environ.items()
                     if not k.startswith("VLM_OCR_")}
        with patch.dict(os.environ, clean_env, clear=True):
            # Force re-creation (bypass lru_cache)
            from app.core.config import get_settings
            get_settings.cache_clear()
            try:
                return get_settings()
            finally:
                get_settings.cache_clear()

    def test_vlm_ocr_model_is_glm_ocr(self):
        s = self._get_clean_settings()
        self.assertEqual(s.vlm_ocr_model, "glm-ocr")

    def test_vlm_ocr_max_pages_is_100(self):
        s = self._get_clean_settings()
        self.assertEqual(s.vlm_ocr_max_pages, 100)

    def test_vlm_ocr_timeout_seconds_is_180(self):
        s = self._get_clean_settings()
        self.assertEqual(s.vlm_ocr_timeout_seconds, 180)

    def test_vlm_ocr_api_base_defaults_to_zhipu(self):
        """api_base must default to zhipu platform, not the generic LLM gateway."""
        s = self._get_clean_settings()
        self.assertEqual(s.vlm_ocr_api_base, "https://open.bigmodel.cn/api/paas/v4")

    def test_deprecated_fields_removed(self):
        """Ensure old per-page fields are no longer in Settings."""
        s = self._get_clean_settings()
        self.assertFalse(hasattr(s, "vlm_ocr_render_dpi"))
        self.assertFalse(hasattr(s, "vlm_ocr_concurrency"))
        self.assertFalse(hasattr(s, "vlm_ocr_render_max_mb"))


if __name__ == "__main__":
    unittest.main()
