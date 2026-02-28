"""Tests for require_admin dependency (PR3)."""
from __future__ import annotations

import unittest
from unittest.mock import patch

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.api.deps import require_admin


def _make_app() -> FastAPI:
    app = FastAPI()

    @app.get("/protected")
    def protected(role: str = Depends(require_admin)):
        return {"role": role}

    return app


class TestRequireAdmin(unittest.TestCase):
    """T-A1 ~ T-A4: require_admin dependency tests."""

    def setUp(self):
        self.app = _make_app()
        self.client = TestClient(self.app, raise_server_exceptions=False)

    # T-A1: missing header → 403
    @patch("app.api.deps.get_settings")
    def test_missing_header_returns_403(self, mock_settings):
        mock_settings.return_value.admin_token = "secret"
        resp = self.client.get("/protected")
        self.assertEqual(resp.status_code, 403)
        self.assertIn("missing admin token", resp.json()["detail"])

    # T-A2: wrong token → 403
    @patch("app.api.deps.get_settings")
    def test_wrong_token_returns_403(self, mock_settings):
        mock_settings.return_value.admin_token = "secret"
        resp = self.client.get("/protected", headers={"X-Admin-Token": "wrong"})
        self.assertEqual(resp.status_code, 403)
        self.assertIn("invalid admin token", resp.json()["detail"])

    # T-A3: correct token → 200
    @patch("app.api.deps.get_settings")
    def test_correct_token_returns_200(self, mock_settings):
        mock_settings.return_value.admin_token = "secret"
        resp = self.client.get("/protected", headers={"X-Admin-Token": "secret"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"role": "admin"})

    # T-A4: ADMIN_TOKEN not configured (empty) → 403
    @patch("app.api.deps.get_settings")
    def test_unconfigured_token_returns_403(self, mock_settings):
        mock_settings.return_value.admin_token = ""
        resp = self.client.get("/protected", headers={"X-Admin-Token": "anything"})
        self.assertEqual(resp.status_code, 403)
        self.assertIn("not configured", resp.json()["detail"])


if __name__ == "__main__":
    unittest.main()
