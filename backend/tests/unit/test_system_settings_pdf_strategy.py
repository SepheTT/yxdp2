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
    def _settings(self, *, default="vlm_ocr", vlm_enabled=True, internal_token="token"):
        s = MagicMock()
        s.pdf_parse_engine_default = default
        s.vlm_ocr_enabled = vlm_enabled
        s.vlm_ocr_internal_token = internal_token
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

    @patch("app.services.system_settings_service.get_settings")
    @patch("app.services.system_settings_service.fetch_one")
    def test_missing_setting_can_use_force_vlm_default(self, mock_fetch, mock_settings):
        from app.services.system_settings_service import get_kb_default_pdf_parse_strategy

        mock_fetch.return_value = None
        mock_settings.return_value = self._settings(default="force_vlm_ocr")

        self.assertEqual(get_kb_default_pdf_parse_strategy(MagicMock()), "force_vlm_ocr")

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
        self.assertEqual(info["available_engines"], ["fast", "vlm_ocr", "force_vlm_ocr"])

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=True)
    @patch("app.services.system_settings_service.get_settings")
    @patch("app.services.system_settings_service.fetch_one")
    def test_vlm_disabled_falls_back_to_fast(self, mock_fetch, mock_settings, _mock_router):
        from app.services.system_settings_service import get_kb_default_pdf_parse_strategy

        mock_fetch.return_value = {"setting_value_json": json.dumps("vlm_ocr")}
        mock_settings.return_value = self._settings(default="vlm_ocr", vlm_enabled=False)

        self.assertEqual(get_kb_default_pdf_parse_strategy(MagicMock()), "fast")

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=True)
    @patch("app.services.system_settings_service.get_settings")
    @patch("app.services.system_settings_service.fetch_one")
    def test_force_vlm_setting_does_not_silently_fall_back_to_fast(self, mock_fetch, mock_settings, _mock_router):
        from app.services.system_settings_service import get_kb_default_pdf_parse_strategy

        mock_fetch.return_value = {"setting_value_json": json.dumps("force_vlm_ocr")}
        mock_settings.return_value = self._settings(default="vlm_ocr", vlm_enabled=False)

        self.assertEqual(get_kb_default_pdf_parse_strategy(MagicMock()), "force_vlm_ocr")

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=False)
    @patch("app.services.system_settings_service.get_settings")
    @patch("app.services.system_settings_service.fetch_one")
    def test_force_vlm_setting_does_not_fall_back_when_router_disabled(self, mock_fetch, mock_settings, _mock_router):
        from app.services.system_settings_service import get_kb_default_pdf_parse_strategy

        mock_fetch.return_value = {"setting_value_json": json.dumps("force_vlm_ocr")}
        mock_settings.return_value = self._settings(default="vlm_ocr", vlm_enabled=True)

        self.assertEqual(get_kb_default_pdf_parse_strategy(MagicMock()), "force_vlm_ocr")

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=True)
    @patch("app.services.system_settings_service.get_settings")
    @patch("app.services.system_settings_service.execute")
    def test_set_force_vlm_requires_internal_token(self, mock_execute, mock_settings, _mock_router):
        from app.services.system_settings_service import set_kb_default_pdf_parse_strategy

        mock_settings.return_value = self._settings(default="vlm_ocr", vlm_enabled=True, internal_token="")

        with self.assertRaises(ValueError):
            set_kb_default_pdf_parse_strategy(
                MagicMock(),
                strategy="force_vlm_ocr",
                updated_by="admin",
            )
        mock_execute.assert_not_called()

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=False)
    @patch("app.services.system_settings_service.get_settings")
    @patch("app.services.system_settings_service.execute")
    def test_set_vlm_ocr_requires_router_enabled(self, mock_execute, mock_settings, _mock_router):
        from app.services.system_settings_service import set_kb_default_pdf_parse_strategy

        mock_settings.return_value = self._settings(default="force_vlm_ocr", vlm_enabled=True)

        with self.assertRaises(ValueError):
            set_kb_default_pdf_parse_strategy(
                MagicMock(),
                strategy="vlm_ocr",
                updated_by="admin",
            )
        mock_execute.assert_not_called()

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=False)
    @patch("app.services.system_settings_service.get_settings")
    @patch("app.services.system_settings_service.execute")
    def test_set_force_vlm_requires_router_enabled(self, mock_execute, mock_settings, _mock_router):
        from app.services.system_settings_service import set_kb_default_pdf_parse_strategy

        mock_settings.return_value = self._settings(default="vlm_ocr", vlm_enabled=True, internal_token="token")

        with self.assertRaises(ValueError):
            set_kb_default_pdf_parse_strategy(
                MagicMock(),
                strategy="force_vlm_ocr",
                updated_by="admin",
            )
        mock_execute.assert_not_called()

    def test_seed_default_pdf_strategy_does_not_overwrite_explicit_user_setting(self):
        from app.core.database_pg import _seed_default_pdf_parse_strategy_setting

        class RecordingConn:
            def __init__(self):
                self.calls = []

            def execute(self, statement, params=None):
                self.calls.append((str(statement), params or {}))

        conn = RecordingConn()
        _seed_default_pdf_parse_strategy_setting(conn, default_strategy="force_vlm_ocr")

        update_sql = [sql for sql, _params in conn.calls if "UPDATE system_settings" in sql]
        self.assertEqual(len(update_sql), 2)
        for sql in update_sql:
            self.assertIn("AND updated_by IS NULL", sql)
