from __future__ import annotations

import os
import unittest
from unittest.mock import patch


class SourceQaDefaultConfigTests(unittest.TestCase):
    def _load_settings(self, *, default: str | None = None):
        clean_env = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("SOURCE_QA_")
        }
        if default is not None:
            clean_env["SOURCE_QA_DEFAULT_ENABLED"] = default
        with patch("app.core.config._load_env_file"), patch.dict(
            os.environ, clean_env, clear=True
        ):
            from app.core.config import get_settings

            get_settings.cache_clear()
            try:
                return get_settings()
            finally:
                get_settings.cache_clear()

    def test_source_qa_is_preferred_default_without_opening_access(self):
        settings = self._load_settings()

        self.assertTrue(settings.source_qa_default_enabled)
        self.assertFalse(settings.source_qa_enabled)
        self.assertEqual(settings.source_qa_allowed_user_ids, ())

    def test_explicit_false_override_keeps_enhanced_as_default(self):
        settings = self._load_settings(default="false")

        self.assertFalse(settings.source_qa_default_enabled)

    def test_explicit_true_override_is_still_supported(self):
        settings = self._load_settings(default="true")

        self.assertTrue(settings.source_qa_default_enabled)


if __name__ == "__main__":
    unittest.main()
