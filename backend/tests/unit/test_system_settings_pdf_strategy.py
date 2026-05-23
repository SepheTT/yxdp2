from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))


class TestSystemSettingsPdfStrategy(unittest.TestCase):
    def _settings(self, *, default="vlm_ocr", vlm_enabled=True):
        s = MagicMock()
        s.pdf_parse_engine_default = default
        s.vlm_ocr_enabled = vlm_enabled
        return s

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=True)
    @patch("app.services.system_settings_service.get_settings")
    @patch("app.services.system_settings_service.fetch_one")
    def test_removed_stored_legacy_uses_configured_default(self, mock_fetch, mock_settings, _mock_router):
        from app.services.system_settings_service import get_kb_default_pdf_parse_strategy

        mock_fetch.return_value = {"setting_value_json": json.dumps("legacy")}
        mock_settings.return_value = self._settings()

        self.assertEqual(get_kb_default_pdf_parse_strategy(MagicMock()), "vlm_ocr")

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=True)
    @patch("app.services.system_settings_service.get_settings")
    @patch("app.services.system_settings_service.fetch_one")
    def test_removed_stored_adaptive_uses_configured_default(self, mock_fetch, mock_settings, _mock_router):
        from app.services.system_settings_service import get_kb_default_pdf_parse_strategy

        mock_fetch.return_value = {"setting_value_json": json.dumps("adaptive")}
        mock_settings.return_value = self._settings(default="fast")

        self.assertEqual(get_kb_default_pdf_parse_strategy(MagicMock()), "fast")

    @patch("app.services.system_settings_service.get_settings")
    @patch("app.services.system_settings_service.fetch_one")
    def test_missing_setting_uses_vlm_default(self, mock_fetch, mock_settings):
        from app.services.system_settings_service import get_kb_default_pdf_parse_strategy

        mock_fetch.return_value = None
        mock_settings.return_value = self._settings(default="vlm_ocr")

        self.assertEqual(get_kb_default_pdf_parse_strategy(MagicMock()), "vlm_ocr")

    def test_set_rejects_removed_legacy_strategy(self):
        from app.services.system_settings_service import set_kb_default_pdf_parse_strategy

        with self.assertRaises(ValueError):
            set_kb_default_pdf_parse_strategy(
                MagicMock(),
                strategy="legacy",
                updated_by="admin",
            )

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=True)
    @patch("app.services.system_settings_service.get_settings")
    @patch("app.services.system_settings_service.fetch_one")
    def test_engine_info_lists_current_strategies(self, mock_fetch, mock_settings, _mock_router):
        from app.services.system_settings_service import get_pdf_engine_info

        mock_fetch.return_value = {"setting_value_json": json.dumps("fast")}
        mock_settings.return_value = self._settings()

        info = get_pdf_engine_info(MagicMock())
        self.assertEqual(info["default_engine"], "fast")
        self.assertEqual(info["available_engines"], ["fast", "vlm_ocr"])

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=True)
    @patch("app.services.system_settings_service.get_settings")
    @patch("app.services.system_settings_service.fetch_one")
    def test_vlm_disabled_falls_back_to_fast(self, mock_fetch, mock_settings, _mock_router):
        from app.services.system_settings_service import get_kb_default_pdf_parse_strategy

        mock_fetch.return_value = {"setting_value_json": json.dumps("vlm_ocr")}
        mock_settings.return_value = self._settings(default="vlm_ocr", vlm_enabled=False)

        self.assertEqual(get_kb_default_pdf_parse_strategy(MagicMock()), "fast")
