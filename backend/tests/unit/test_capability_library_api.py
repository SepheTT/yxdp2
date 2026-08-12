from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user, get_db
from app.api.v1.capability_library import router
from app.schemas.auth import CurrentUser


def current(role: str = "member") -> CurrentUser:
    return CurrentUser(user_id=f"{role}-1", role=role, display_name=role, auth_method="test")


class CapabilityLibraryApiTests(unittest.TestCase):
    def setUp(self):
        self.app = FastAPI()
        self.app.include_router(router, prefix="/api/v1")
        self.app.dependency_overrides[get_db] = lambda: MagicMock()
        self.app.dependency_overrides[get_current_user] = lambda: current()

    def tearDown(self):
        self.app.dependency_overrides.clear()

    @patch("app.api.v1.capability_library.list_capability_library")
    def test_passes_actor_filters_and_pagination(self, service):
        service.return_value = {"items": [], "facets": {}, "page": 2, "page_size": 12, "total": 0}
        response = TestClient(self.app).get(
            "/api/v1/capability-library?presentation=agent&kind=workflow&relation=shared&lifecycle=draft&sort=updated_at&q=PPI&category=medication_review&page=2&page_size=12"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(service.call_args.kwargs["subject"]["user_id"], "member-1")
        self.assertEqual(service.call_args.kwargs["presentation"], "agent")
        self.assertEqual(service.call_args.kwargs["kind"], "workflow")
        self.assertEqual(service.call_args.kwargs["relation"], "shared")
        self.assertEqual(service.call_args.kwargs["lifecycle"], "draft")
        self.assertEqual(service.call_args.kwargs["page"], 2)

    def test_unknown_presentation_and_relation_return_422(self):
        client = TestClient(self.app)
        self.assertEqual(client.get("/api/v1/capability-library?presentation=department").status_code, 422)
        self.assertEqual(client.get("/api/v1/capability-library?relation=department").status_code, 422)
        self.assertEqual(client.get("/api/v1/capability-library?kind=agent").status_code, 422)
        self.assertEqual(client.get("/api/v1/capability-library?lifecycle=deleted").status_code, 422)

    def test_page_size_is_capped_at_48(self):
        self.assertEqual(TestClient(self.app).get("/api/v1/capability-library?page_size=49").status_code, 422)

    @patch("app.api.v1.capability_library.list_capability_library")
    def test_viewer_subject_reaches_read_only_service(self, service):
        self.app.dependency_overrides[get_current_user] = lambda: current("viewer")
        service.return_value = {"items": [], "facets": {}, "page": 1, "page_size": 24, "total": 0}
        response = TestClient(self.app).get("/api/v1/capability-library")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(service.call_args.kwargs["subject"]["role"], "viewer")


if __name__ == "__main__":
    unittest.main()
