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
        s.vlm_ocr_api_base = "https://example.invalid/api/paas/v4"
        s.vlm_ocr_max_pages = 100
        return s

    def _adapter_status(self, *, ready=True, provider="mineru_api"):
        return {
            "ocr_provider": provider,
            "ocr_provider_label": "MinerU 精准解析" if provider == "mineru_api" else provider,
            "ocr_provider_configured": ready,
            "ocr_adapter_ready": ready,
            "ocr_adapter_reachable": ready,
            "ocr_adapter_error": None if ready else "adapter_not_ready",
            "ocr_provider_runtime_switchable": False,
        }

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
    @patch("app.services.ocr_adapter_status_service.get_ocr_adapter_status")
    @patch("app.services.system_settings_service.get_settings")
    @patch("app.services.system_settings_service.fetch_one")
    def test_engine_info_lists_current_strategies(self, mock_fetch, mock_settings, mock_adapter_status, _mock_router):
        from app.services.system_settings_service import get_pdf_engine_info

        mock_fetch.return_value = {"setting_value_json": json.dumps("fast")}
        mock_settings.return_value = self._settings()
        mock_adapter_status.return_value = self._adapter_status()

        info = get_pdf_engine_info(MagicMock())
        self.assertEqual(info["default_engine"], "fast")
        self.assertEqual(info["available_engines"], ["fast", "vlm_ocr", "force_vlm_ocr"])
        self.assertEqual(info["ocr_provider"], "mineru_api")
        self.assertEqual(info["ocr_provider_label"], "MinerU 精准解析")
        self.assertTrue(info["ocr_adapter_ready"])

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

    @patch("app.services.document_ingest_contract.unified_ingest_mode", return_value="active")
    @patch("app.services.knowledge_ocr_policy_service.get_ocr_policy")
    @patch("app.services.ocr_adapter_status_service.get_ocr_adapter_status")
    @patch("app.parsing.pdf_router._is_router_enabled", return_value=True)
    def test_library_mineru_readiness_requires_actual_mineru_and_explicit_policy(
        self, _mock_router, mock_adapter_status, mock_policy, _mock_mode
    ):
        from app.services.system_settings_service import build_library_mineru_readiness_report

        mock_adapter_status.return_value = self._adapter_status(ready=True, provider="vllm")
        mock_policy.return_value = {"mode": "disabled", "configured": False}

        report = build_library_mineru_readiness_report(MagicMock())

        self.assertFalse(report["ready"])
        self.assertIn("provider_not_mineru", report["blocking_reasons"])
        self.assertIn("ocr_policy_not_local_trusted", report["blocking_reasons"])

    @patch("app.services.document_ingest_contract.unified_ingest_mode", return_value="active")
    @patch("app.services.knowledge_ocr_policy_service.get_ocr_policy")
    @patch("app.services.ocr_adapter_status_service.get_ocr_adapter_status")
    @patch("app.parsing.pdf_router._is_router_enabled", return_value=True)
    def test_library_mineru_readiness_accepts_ready_local_trusted_adapter(
        self, _mock_router, mock_adapter_status, mock_policy, _mock_mode
    ):
        from app.services.system_settings_service import build_library_mineru_readiness_report

        mock_adapter_status.return_value = self._adapter_status(ready=True, provider="mineru_api")
        mock_policy.return_value = {"mode": "local_trusted", "configured": True}

        report = build_library_mineru_readiness_report(MagicMock())

        self.assertTrue(report["ready"])
        self.assertEqual(report["blocking_reasons"], [])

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

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=False)
    @patch("app.services.system_settings_service.get_settings")
    @patch("app.services.system_settings_service.fetch_one")
    def test_pdf_engine_health_reports_configuration_blockers_without_probe(self, mock_fetch, mock_settings, _mock_router):
        from app.services.system_settings_service import build_pdf_engine_health_report

        mock_fetch.return_value = {"setting_value_json": json.dumps("force_vlm_ocr")}
        mock_settings.return_value = self._settings(default="force_vlm_ocr", vlm_enabled=False, internal_token="")

        report = build_pdf_engine_health_report(MagicMock(), run_live_probe=True)

        self.assertFalse(report["decision"]["ready_for_force_vlm_ocr"])
        self.assertEqual(
            report["decision"]["blocking_reasons"],
            ["router_disabled", "vlm_ocr_disabled", "internal_token_missing"],
        )
        self.assertTrue(report["live_probe"]["requested"])
        self.assertFalse(report["live_probe"]["ran"])
        self.assertEqual(report["live_probe"]["skipped_reason"], "configuration_blocked")
        self.assertFalse(report["sanitization"]["synthetic_pdf_used"])
        self.assertTrue(report["sanitization"]["raw_text_omitted"])
        self.assertTrue(report["sanitization"]["file_path_omitted"])
        self.assertTrue(report["sanitization"]["token_omitted"])

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=True)
    @patch("app.parsing.pdf_router.parse_pdf_routed")
    @patch("app.services.system_settings_service._write_synthetic_pdf_engine_probe")
    @patch("app.services.ocr_adapter_status_service.get_ocr_adapter_status")
    @patch("app.services.system_settings_service.get_settings")
    @patch("app.services.system_settings_service.fetch_one")
    def test_pdf_engine_health_live_probe_is_sanitized_success(
        self,
        mock_fetch,
        mock_settings,
        mock_adapter_status,
        mock_write_probe,
        mock_parse,
        _mock_router,
    ):
        from app.parsing.types import ParseResult
        from app.services.system_settings_service import build_pdf_engine_health_report

        mock_fetch.return_value = {"setting_value_json": json.dumps("force_vlm_ocr")}
        mock_settings.return_value = self._settings(default="force_vlm_ocr", vlm_enabled=True, internal_token="secret-token")
        mock_adapter_status.return_value = self._adapter_status()
        mock_write_probe.return_value = Path("/tmp/pdf-engine-health-synthetic.pdf")
        mock_parse.return_value = ParseResult(
            text="synthetic OCR text that must not leak",
            pages=[{"page_no": 1, "text": "synthetic OCR text that must not leak", "source": "vlm_ocr"}],
            total_pages=1,
            ocr_pages=1,
            parse_status="success",
            parse_failed_pages=0,
            skipped_pages=0,
            parse_sources=["force_vlm_ocr"],
        )

        report = build_pdf_engine_health_report(MagicMock(), run_live_probe=True)

        self.assertTrue(report["decision"]["ready_for_force_vlm_ocr"])
        self.assertEqual(report["decision"]["blocking_reasons"], [])
        self.assertEqual(report["schema_version"], "pdf_engine_force_vlm_ocr_health/v2")
        self.assertEqual(report["configuration"]["default_engine"], "force_vlm_ocr")
        self.assertIn("router_enabled", report["configuration"])
        self.assertEqual(report["configuration"]["ocr_provider"], "mineru_api")
        self.assertTrue(report["configuration"]["ocr_adapter_ready"])
        self.assertTrue(report["live_probe"]["ran"])
        self.assertTrue(report["live_probe"]["passed"])
        self.assertEqual(report["live_probe"]["parse_sources"], ["force_vlm_ocr"])
        self.assertTrue(report["sanitization"]["synthetic_pdf_used"])
        mock_parse.assert_called_once()
        _args, kwargs = mock_parse.call_args
        self.assertEqual(kwargs["parse_strategy"], "force_vlm_ocr")
        self.assertEqual(kwargs["vlm_page_limit_mode"], "fail")

        serialized = json.dumps(report, ensure_ascii=False)
        self.assertNotIn("synthetic OCR text", serialized)
        self.assertNotIn("secret-token", serialized)
        self.assertNotIn("/tmp/pdf-engine-health-synthetic.pdf", serialized)

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=True)
    @patch("app.parsing.pdf_router.parse_pdf_routed")
    @patch("app.services.system_settings_service._write_synthetic_pdf_engine_probe")
    @patch("app.services.ocr_adapter_status_service.get_ocr_adapter_status")
    @patch("app.services.system_settings_service.get_settings")
    @patch("app.services.system_settings_service.fetch_one")
    def test_pdf_engine_health_omits_unrecognized_parse_sources(
        self,
        mock_fetch,
        mock_settings,
        mock_adapter_status,
        mock_write_probe,
        mock_parse,
        _mock_router,
    ):
        from app.parsing.types import ParseResult
        from app.services.system_settings_service import build_pdf_engine_health_report

        mock_fetch.return_value = {"setting_value_json": json.dumps("force_vlm_ocr")}
        mock_settings.return_value = self._settings(default="force_vlm_ocr", vlm_enabled=True, internal_token="token")
        mock_adapter_status.return_value = self._adapter_status()
        mock_write_probe.return_value = Path("/tmp/pdf-engine-health-synthetic.pdf")
        mock_parse.return_value = ParseResult(
            text="text",
            pages=[],
            total_pages=1,
            ocr_pages=1,
            parse_status="success",
            parse_failed_pages=0,
            skipped_pages=0,
            parse_sources=["韩吉华_secret_source", "force_vlm_ocr"],
        )

        report = build_pdf_engine_health_report(MagicMock(), run_live_probe=True)

        self.assertEqual(
            report["live_probe"]["parse_sources"],
            ["unrecognized_parse_source_omitted", "force_vlm_ocr"],
        )
        self.assertFalse(report["decision"]["ready_for_force_vlm_ocr"])
        self.assertEqual(report["decision"]["blocking_reasons"], ["live_probe_failed"])
