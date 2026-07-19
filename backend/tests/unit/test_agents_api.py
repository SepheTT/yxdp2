from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user, get_db
from app.api.v1.agents import router
from app.schemas.auth import CurrentUser


def current(role: str = "member") -> CurrentUser:
    return CurrentUser(user_id=f"{role}-1", role=role, display_name=role, auth_method="test")


class AgentsApiTests(unittest.TestCase):
    def setUp(self):
        self.app = FastAPI()
        self.app.include_router(router, prefix="/api/v1")
        self.app.dependency_overrides[get_db] = lambda: MagicMock()
        self.app.dependency_overrides[get_current_user] = lambda: current()

    def tearDown(self):
        self.app.dependency_overrides.clear()

    @patch("app.api.v1.agents.get_settings", return_value=SimpleNamespace(feature_agent_catalog_v1=False))
    def test_flag_off_fails_closed(self, _settings):
        response = TestClient(self.app).get("/api/v1/agents")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["detail"], "agent_catalog_disabled")

    @patch("app.api.v1.agents.list_agent_catalog")
    @patch("app.api.v1.agents.get_settings", return_value=SimpleNamespace(feature_agent_catalog_v1=True))
    def test_list_passes_actor_and_filters(self, _settings, service):
        service.return_value = {"items": [], "page": 1, "page_size": 24, "total": 0, "filter": "system"}
        response = TestClient(self.app).get("/api/v1/agents?filter=system&q=PPI")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(service.call_args.kwargs["subject"]["user_id"], "member-1")
        self.assertEqual(service.call_args.kwargs["catalog_filter"], "system")

    @patch("app.api.v1.agents.list_agent_catalog", side_effect=ValueError("agent_catalog_filter_invalid"))
    @patch("app.api.v1.agents.get_settings", return_value=SimpleNamespace(feature_agent_catalog_v1=True))
    def test_unfrozen_filter_fails_closed_at_api_boundary(self, _settings, _service):
        response = TestClient(self.app).get("/api/v1/agents?filter=shared")
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["detail"], "agent_catalog_filter_invalid")

    @patch("app.api.v1.agents.list_agent_catalog")
    @patch("app.api.v1.agents.get_settings", return_value=SimpleNamespace(feature_agent_catalog_v1=True))
    def test_viewer_can_browse_without_receiving_launch_permission_from_api(self, _settings, service):
        self.app.dependency_overrides[get_current_user] = lambda: current("viewer")
        service.return_value = {
            "items": [{
                "agent_key": "ppi",
                "availability": {"can_browse": True, "can_launch": False, "mode": "browse_only"},
            }],
            "page": 1,
            "page_size": 24,
            "total": 1,
            "filter": "all",
        }
        response = TestClient(self.app).get("/api/v1/agents")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(service.call_args.kwargs["subject"]["role"], "viewer")
        self.assertFalse(response.json()["data"]["items"][0]["availability"]["can_launch"])

    @patch("app.api.v1.agents.get_agent_catalog_detail", return_value=None)
    @patch("app.api.v1.agents.get_settings", return_value=SimpleNamespace(feature_agent_catalog_v1=True))
    def test_unavailable_detail_is_not_disclosed(self, _settings, _service):
        response = TestClient(self.app).get("/api/v1/agents/hidden")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["detail"], "agent_not_available")


if __name__ == "__main__":
    unittest.main()
