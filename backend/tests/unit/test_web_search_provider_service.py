from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class _FakeKeyManager:
    current_kid = "test-kid"

    def encrypt(self, plaintext: str) -> str:
        return f"test-kid:iv:enc:{plaintext}"

    def decrypt(self, value: str) -> str:
        return str(value).rsplit(":", 1)[-1]


class _FakeResponse:
    def __init__(self, status_code: int, payload=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}

    def json(self):
        return self._payload


class TestWebSearchProviderSettings(unittest.TestCase):
    def test_enabling_requires_key_when_not_configured(self):
        from app.services.web_search_provider_service import update_web_search_settings

        with patch("app.services.web_search_provider_service.fetch_one", return_value=None), \
             patch("app.services.web_search_provider_service.key_status_payload", return_value={}), \
             self.assertRaises(ValueError) as ctx:
            update_web_search_settings(object(), enabled=True, api_key="", max_results_default=5)

        self.assertEqual(str(ctx.exception), "web_search_api_key_required")

    def test_update_encrypts_key_and_get_hides_key(self):
        from app.services import web_search_provider_service as svc

        state = {"row": None}

        def fake_fetch_one(_conn, _query, _params=()):
            return dict(state["row"]) if state["row"] else None

        def fake_execute(_conn, _query, params=()):
            state["row"] = {
                "provider_id": params[0],
                "provider_name": params[1],
                "display_name": params[2],
                "api_base": params[3],
                "api_key_cipher": params[4],
                "api_key_kid": params[5],
                "status": params[6],
                "settings_json": {"max_results_default": 8},
                "updated_at": "now",
                "updated_by": params[8],
            }

        with patch("app.services.web_search_provider_service.fetch_one", side_effect=fake_fetch_one), \
             patch("app.services.web_search_provider_service.execute", side_effect=fake_execute), \
             patch("app.services.web_search_provider_service.get_key_manager", return_value=_FakeKeyManager()), \
             patch("app.services.web_search_provider_service.key_status_payload", return_value={"key_mode": "persistent_v1"}), \
             patch("app.services.web_search_provider_service.get_settings", return_value=SimpleNamespace(tool_runtime_network_tools_enabled=True, web_search_api_base="")):
            result = svc.update_web_search_settings(
                object(),
                enabled=True,
                api_key="tavily-secret",
                max_results_default=8,
                updated_by="admin-1",
            )

        self.assertTrue(result["configured"])
        self.assertTrue(result["enabled"])
        self.assertTrue(result["ready"])
        self.assertNotIn("tavily-secret", str(result))
        self.assertEqual(state["row"]["api_key_cipher"], "test-kid:iv:enc:tavily-secret")

    def test_update_without_key_preserves_existing_cipher(self):
        from app.services import web_search_provider_service as svc

        state = {
            "row": {
                "provider_id": "tavily",
                "provider_name": "tavily",
                "display_name": "Tavily",
                "api_base": "https://api.tavily.com",
                "api_key_cipher": "old-cipher",
                "api_key_kid": "old-kid",
                "status": "enabled",
                "settings_json": {"max_results_default": 5},
                "updated_at": "before",
                "updated_by": "admin-0",
            }
        }

        def fake_fetch_one(_conn, _query, _params=()):
            return dict(state["row"]) if state["row"] else None

        def fake_execute(_conn, _query, params=()):
            state["row"] = {
                **state["row"],
                "api_key_cipher": params[4],
                "api_key_kid": params[5],
                "status": params[6],
                "settings_json": {"max_results_default": 3},
                "updated_by": params[8],
            }

        key_manager = _FakeKeyManager()
        with patch("app.services.web_search_provider_service.fetch_one", side_effect=fake_fetch_one), \
             patch("app.services.web_search_provider_service.execute", side_effect=fake_execute), \
             patch("app.services.web_search_provider_service.get_key_manager", return_value=key_manager), \
             patch.object(key_manager, "encrypt", wraps=key_manager.encrypt) as mock_encrypt, \
             patch("app.services.web_search_provider_service.key_status_payload", return_value={}), \
             patch("app.services.web_search_provider_service.get_settings", return_value=SimpleNamespace(tool_runtime_network_tools_enabled=True, web_search_api_base="")):
            result = svc.update_web_search_settings(
                object(),
                enabled=True,
                api_key=None,
                max_results_default=3,
                updated_by="admin-1",
            )

        self.assertTrue(result["configured"])
        self.assertEqual(state["row"]["api_key_cipher"], "old-cipher")
        self.assertEqual(state["row"]["api_key_kid"], "old-kid")
        mock_encrypt.assert_not_called()


class TestWebSearchSettingsApiAuth(unittest.TestCase):
    def test_web_search_settings_routes_require_admin(self):
        from app.api.deps import get_current_user, get_db
        from app.api.v1.settings import router
        from app.schemas.auth import CurrentUser

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_db] = lambda: object()
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            user_id="member-1",
            role="member",
            display_name="Member",
            auth_method="test",
        )
        client = TestClient(app, raise_server_exceptions=False)

        self.assertEqual(client.get("/settings/web-search").status_code, 403)
        self.assertEqual(client.put("/settings/web-search", json={"enabled": False}).status_code, 403)
        self.assertEqual(client.post("/settings/web-search/test", json={"query": "PPI"}).status_code, 403)


class TestTavilyProvider(unittest.TestCase):
    def _provider(self):
        from app.services.web_search_provider_service import ResolvedWebSearchProvider

        return ResolvedWebSearchProvider(
            provider_id="tavily",
            provider_name="tavily",
            api_base="https://api.tavily.com",
            api_key="secret",
            max_results_default=5,
        )

    def test_tavily_success_maps_results_and_filters_unsafe_urls(self):
        from app.services.web_search_provider_service import tavily_search

        response = _FakeResponse(
            200,
            {
                "results": [
                    {"title": "Good", "url": "https://example.com/a#frag", "content": "Useful snippet"},
                    {"title": "Bad", "url": "http://127.0.0.1/admin", "content": "private"},
                ]
            },
        )
        with patch("app.services.web_search_provider_service.httpx.post", return_value=response) as mock_post, \
             patch("app.services.web_search_provider_service.get_settings", return_value=SimpleNamespace(web_search_timeout_seconds=10)):
            payload = tavily_search(self._provider(), query="PPI evidence", max_results=5)

        self.assertTrue(payload["ok"])
        self.assertEqual(payload["provider"], "tavily")
        self.assertEqual(payload["result_count"], 1)
        self.assertEqual(payload["results"][0]["url"], "https://example.com/a")
        body = mock_post.call_args.kwargs["json"]
        self.assertFalse(body["include_answer"])
        self.assertFalse(body["include_raw_content"])
        self.assertFalse(body["include_images"])

    def test_tavily_auth_and_rate_limit_errors_are_structured(self):
        from app.services.web_search_provider_service import tavily_search

        with patch("app.services.web_search_provider_service.httpx.post", return_value=_FakeResponse(401)), \
             patch("app.services.web_search_provider_service.get_settings", return_value=SimpleNamespace(web_search_timeout_seconds=10)):
            auth = tavily_search(self._provider(), query="PPI", max_results=3)
        with patch("app.services.web_search_provider_service.httpx.post", return_value=_FakeResponse(429)), \
             patch("app.services.web_search_provider_service.get_settings", return_value=SimpleNamespace(web_search_timeout_seconds=10)):
            limited = tavily_search(self._provider(), query="PPI", max_results=3)

        self.assertEqual(auth["error"], "web_search_auth_failed")
        self.assertEqual(limited["error"], "web_search_rate_limited")

    def test_run_web_search_reports_disabled_provider(self):
        from app.services.web_search_provider_service import run_web_search

        row = {
            "provider_id": "tavily",
            "provider_name": "tavily",
            "api_base": "https://api.tavily.com",
            "api_key_cipher": "test-kid:iv:enc:secret",
            "api_key_kid": "test-kid",
            "status": "disabled",
            "settings_json": {"max_results_default": 4},
        }
        with patch("app.services.web_search_provider_service.fetch_one", return_value=row):
            payload = run_web_search(object(), query="PPI", max_results=None)

        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"], "web_search_disabled")
        self.assertEqual(payload["max_results"], 4)


if __name__ == "__main__":
    unittest.main()
