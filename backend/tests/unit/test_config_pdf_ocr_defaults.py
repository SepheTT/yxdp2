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
        clean_env = {
            k: v for k, v in os.environ.items()
            if not k.startswith("VLM_OCR_") and k != "PDF_PARSE_ENGINE_DEFAULT"
        }
        with patch("app.core.config._load_env_file"), patch.dict(os.environ, clean_env, clear=True):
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

    def test_vlm_ocr_max_pages_supports_long_documents(self):
        s = self._get_clean_settings()
        self.assertEqual(s.vlm_ocr_max_pages, 240)

    def test_vlm_ocr_timeout_seconds_is_180(self):
        s = self._get_clean_settings()
        self.assertEqual(s.vlm_ocr_timeout_seconds, 180)

    def test_vlm_ocr_retry_local_timeout_defaults_true(self):
        s = self._get_clean_settings()
        self.assertTrue(s.vlm_ocr_retry_local_timeout)

    def test_vlm_ocr_retry_local_timeout_can_be_disabled(self):
        clean_env = {
            k: v for k, v in os.environ.items()
            if not k.startswith("VLM_OCR_") and k != "PDF_PARSE_ENGINE_DEFAULT"
        }
        clean_env["VLM_OCR_RETRY_LOCAL_TIMEOUT"] = "false"
        with patch("app.core.config._load_env_file"), patch.dict(os.environ, clean_env, clear=True):
            from app.core.config import get_settings
            get_settings.cache_clear()
            try:
                self.assertFalse(get_settings().vlm_ocr_retry_local_timeout)
            finally:
                get_settings.cache_clear()

    def test_vlm_ocr_api_base_defaults_to_adapter(self):
        """api_base must default to the internal adapter, not a vendor endpoint."""
        s = self._get_clean_settings()
        self.assertEqual(s.vlm_ocr_api_base, "http://ocr-adapter:8090/api/paas/v4")

    def test_vlm_ocr_vendor_key_no_longer_falls_back_to_llm_key(self):
        clean_env = {
            k: v for k, v in os.environ.items()
            if not k.startswith("VLM_OCR_") and k != "PDF_PARSE_ENGINE_DEFAULT"
        }
        clean_env["LLM_API_KEY"] = "llm-key"
        with patch("app.core.config._load_env_file"), patch.dict(os.environ, clean_env, clear=True):
            from app.core.config import get_settings
            get_settings.cache_clear()
            try:
                s = get_settings()
                self.assertFalse(hasattr(s, "vlm_ocr_api_key"))
                self.assertEqual(s.vlm_ocr_internal_token, "")
            finally:
                get_settings.cache_clear()

    def test_deprecated_fields_removed(self):
        """Ensure old per-page fields are no longer in Settings."""
        s = self._get_clean_settings()
        self.assertFalse(hasattr(s, "vlm_ocr_render_dpi"))
        self.assertFalse(hasattr(s, "vlm_ocr_concurrency"))
        self.assertFalse(hasattr(s, "vlm_ocr_render_max_mb"))
        self.assertFalse(hasattr(s, "vlm_ocr_api_key"))
        self.assertFalse(hasattr(s, "odl_force_ocr"))
        self.assertFalse(hasattr(s, "odl_ocr_lang"))

    def test_pdf_parse_engine_default_is_force_vlm_ocr_for_clinical_accuracy(self):
        s = self._get_clean_settings()
        self.assertEqual(s.pdf_parse_engine_default, "force_vlm_ocr")

    def test_removed_pdf_parse_engine_env_falls_back_to_fast(self):
        clean_env = {
            k: v for k, v in os.environ.items()
            if not k.startswith("VLM_OCR_") and k != "PDF_PARSE_ENGINE_DEFAULT"
        }
        clean_env["PDF_PARSE_ENGINE_DEFAULT"] = "legacy"
        with patch("app.core.config._load_env_file"), patch.dict(os.environ, clean_env, clear=True):
            from app.core.config import get_settings
            get_settings.cache_clear()
            try:
                self.assertEqual(get_settings().pdf_parse_engine_default, "fast")
            finally:
                get_settings.cache_clear()

    def test_removed_alias_pdf_parse_engine_env_falls_back_to_fast(self):
        clean_env = {
            k: v for k, v in os.environ.items()
            if not k.startswith("VLM_OCR_") and k != "PDF_PARSE_ENGINE_DEFAULT"
        }
        clean_env["PDF_PARSE_ENGINE_DEFAULT"] = "adaptive"
        with patch("app.core.config._load_env_file"), patch.dict(os.environ, clean_env, clear=True):
            from app.core.config import get_settings
            get_settings.cache_clear()
            try:
                self.assertEqual(get_settings().pdf_parse_engine_default, "fast")
            finally:
                get_settings.cache_clear()

    def test_invalid_pdf_parse_engine_env_falls_back_to_fast(self):
        clean_env = {
            k: v for k, v in os.environ.items()
            if not k.startswith("VLM_OCR_") and k != "PDF_PARSE_ENGINE_DEFAULT"
        }
        clean_env["PDF_PARSE_ENGINE_DEFAULT"] = "bad_engine"
        with patch("app.core.config._load_env_file"), patch.dict(os.environ, clean_env, clear=True):
            from app.core.config import get_settings
            get_settings.cache_clear()
            try:
                self.assertEqual(get_settings().pdf_parse_engine_default, "fast")
            finally:
                get_settings.cache_clear()


if __name__ == "__main__":
    unittest.main()
