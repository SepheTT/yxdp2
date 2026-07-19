from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user, get_db
from app.api.v1.agent_admin import router
from app.schemas.auth import CurrentUser


def current(role="admin"):
    return CurrentUser(user_id=f"{role}-1", role=role, display_name=role, auth_method="test")


class AgentAdminApiTests(unittest.TestCase):
    def setUp(self):
        self.app = FastAPI()
        self.app.include_router(router, prefix="/api/v1")
        self.app.dependency_overrides[get_db] = lambda: MagicMock()

    def tearDown(self):
        self.app.dependency_overrides.clear()

    def client(self, role="admin"):
        self.app.dependency_overrides[get_current_user] = lambda: current(role)
        return TestClient(self.app, raise_server_exceptions=False)

    def test_admin_only(self):
        self.assertEqual(self.client("member").get("/api/v1/agent-admin/exposure-diagnostics").status_code, 403)

    @patch("app.api.v1.agent_admin.list_agent_exposure_diagnostics")
    def test_pagination_and_actor_subject_are_explicit(self, service):
        service.return_value = {"items": [], "page": 2, "page_size": 20, "total": 0, "subject": {"user_id": "admin-1"}}
        response = self.client().get("/api/v1/agent-admin/exposure-diagnostics?page=2&page_size=20")
        self.assertEqual(response.status_code, 200)
        kwargs = service.call_args.kwargs
        self.assertEqual(kwargs["page"], 2)
        self.assertFalse(kwargs["subject"]["simulated"])
        self.assertFalse(kwargs["subject"]["simulation_authorizes_launch"])

    @patch("app.api.v1.agent_admin.fetch_one")
    @patch("app.api.v1.agent_admin.list_agent_exposure_diagnostics")
    def test_subject_simulation_is_labeled_and_non_authorizing(self, service, fetch_one):
        fetch_one.return_value = {"user_id": "member-1", "role": "member", "department": None, "is_department_head": False, "is_clinical_reviewer": False}
        service.side_effect = lambda _conn, **kwargs: {"items": [], "page": 1, "page_size": 50, "total": 0, "subject": kwargs["subject"]}
        response = self.client().get("/api/v1/agent-admin/exposure-diagnostics?subject_user_id=member-1")
        self.assertEqual(response.status_code, 200)
        subject = response.json()["data"]["subject"]
        self.assertTrue(subject["simulated"])
        self.assertFalse(subject["simulation_authorizes_launch"])


if __name__ == "__main__":
    unittest.main()
