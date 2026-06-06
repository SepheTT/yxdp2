from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock, patch


class OcrAdapterStatusServiceTests(unittest.TestCase):
    def _settings(self, *, api_base="http://ocr-adapter:8090/api/paas/v4", ready_url=""):
        settings = MagicMock()
        settings.vlm_ocr_api_base = api_base
        settings.ocr_adapter_ready_url = ready_url
        return settings

    @patch("app.services.ocr_adapter_status_service.urllib.request.urlopen")
    @patch("app.services.ocr_adapter_status_service.get_settings")
    def test_ready_url_is_derived_from_adapter_root(self, mock_settings, mock_urlopen):
        from app.services.ocr_adapter_status_service import get_ocr_adapter_status

        mock_settings.return_value = self._settings()
        response = MagicMock()
        response.status = 200
        response.read.return_value = json.dumps({
            "status": "ready",
            "backend": "mineru_api",
            "configured": True,
        }).encode("utf-8")
        response.__enter__.return_value = response
        response.__exit__.return_value = False
        mock_urlopen.return_value = response

        status = get_ocr_adapter_status(timeout_seconds=0.1)

        request = mock_urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "http://ocr-adapter:8090/ready")
        self.assertEqual(status["ocr_provider"], "mineru_api")
        self.assertEqual(status["ocr_provider_label"], "MinerU 精准解析")
        self.assertTrue(status["ocr_adapter_ready"])
        self.assertFalse(status["ocr_provider_runtime_switchable"])

    @patch("app.services.ocr_adapter_status_service.urllib.request.urlopen")
    @patch("app.services.ocr_adapter_status_service.get_settings")
    def test_unreachable_adapter_returns_unknown_without_url(self, mock_settings, mock_urlopen):
        from app.services.ocr_adapter_status_service import get_ocr_adapter_status

        mock_settings.return_value = self._settings()
        mock_urlopen.side_effect = OSError("down")

        status = get_ocr_adapter_status(timeout_seconds=0.1)

        self.assertEqual(status["ocr_provider"], "unknown")
        self.assertEqual(status["ocr_adapter_error"], "adapter_unreachable")
        self.assertNotIn("api_base", status)
        self.assertNotIn("url", json.dumps(status))


if __name__ == "__main__":
    unittest.main()
