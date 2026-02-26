from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

try:
    from fastapi import HTTPException
    from starlette.requests import Request

    _FASTAPI_OK = True
except Exception:  # noqa: BLE001
    HTTPException = Exception  # type: ignore[assignment]
    Request = object  # type: ignore[assignment]
    _FASTAPI_OK = False

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


@unittest.skipUnless(_FASTAPI_OK, "fastapi/starlette is not installed")
class ReviewApiDebugOverrideTests(unittest.TestCase):
    def setUp(self) -> None:
        self._old_token = os.environ.get("DEBUG_OVERRIDE_TOKEN")

    def tearDown(self) -> None:
        if self._old_token is None:
            os.environ.pop("DEBUG_OVERRIDE_TOKEN", None)
        else:
            os.environ["DEBUG_OVERRIDE_TOKEN"] = self._old_token
        from app.core.config import get_settings

        get_settings.cache_clear()

    def _request(self) -> Request:
        scope = {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/reviews",
            "headers": [(b"x-operator-id", b"unit_tester")],
            "client": ("127.0.0.1", 54321),
        }
        return Request(scope)

    def test_authorize_debug_override_no_reason(self) -> None:
        from app.api.v1.reviews import _authorize_debug_override

        runtime_options = {"strict_mode": True}
        _authorize_debug_override(runtime_options, self._request(), debug_token=None)
        self.assertIsNone(runtime_options.get("debug_override_reason"))
        self.assertFalse(runtime_options.get("debug_override_authorized"))

    def test_authorize_debug_override_with_valid_token(self) -> None:
        from app.api.v1.reviews import _authorize_debug_override
        from app.core.config import get_settings

        os.environ["DEBUG_OVERRIDE_TOKEN"] = "token-123"
        get_settings.cache_clear()
        runtime_options = {"debug_override_reason": "legacy migration"}
        _authorize_debug_override(runtime_options, self._request(), debug_token="token-123")

        self.assertEqual(runtime_options.get("debug_override_reason"), "legacy migration")
        self.assertTrue(runtime_options.get("debug_override_authorized"))
        self.assertEqual(runtime_options.get("debug_override_actor"), "unit_tester")
        self.assertEqual(runtime_options.get("debug_override_source"), "api/reviews")
        self.assertTrue(runtime_options.get("debug_override_requested_at"))

    def test_authorize_debug_override_rejects_invalid_token(self) -> None:
        from app.api.v1.reviews import _authorize_debug_override
        from app.core.config import get_settings

        os.environ["DEBUG_OVERRIDE_TOKEN"] = "token-123"
        get_settings.cache_clear()
        runtime_options = {"debug_override_reason": "legacy migration"}
        with self.assertRaises(HTTPException):
            _authorize_debug_override(runtime_options, self._request(), debug_token="wrong")


if __name__ == "__main__":
    unittest.main()
