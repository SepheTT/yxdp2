from __future__ import annotations

from contextlib import ExitStack
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.api.v1 import skills as skills_api
from app.api.deps import get_current_user, get_db
from app.schemas.auth import CurrentUser
from app.services.skill_run_router_service import SkillRunRouteError, set_case_skill_run_visibility
from app.services.skill_service import publish_version


def _user(user_id: str, role: str = "member") -> CurrentUser:
    return CurrentUser(
        user_id=user_id,
        role=role,
        display_name=user_id,
        auth_method="test",
    )


class SkillLifecyclePr1AAuthTests(unittest.TestCase):
    @patch("app.api.v1.skills.fetch_one")
    def test_authoring_guard_rejects_non_owner_member(self, mock_fetch_one):
        mock_fetch_one.return_value = {
            "skill_id": "skill-1",
            "owner_user_id": "owner-1",
            "updated_by": "owner-1",
        }

        with self.assertRaises(HTTPException) as raised:
            skills_api._require_skill_authoring_access(object(), "skill-1", _user("member-1"))

        self.assertEqual(raised.exception.status_code, 403)

    @patch("app.api.v1.skills.fetch_one")
    def test_authoring_guard_allows_owner_and_admin(self, mock_fetch_one):
        mock_fetch_one.return_value = {
            "skill_id": "skill-1",
            "owner_user_id": "owner-1",
            "updated_by": "owner-1",
        }

        owner_result = skills_api._require_skill_authoring_access(object(), "skill-1", _user("owner-1"))
        admin_result = skills_api._require_skill_authoring_access(object(), "skill-1", _user("admin-1", "admin"))

        self.assertEqual(owner_result["skill_id"], "skill-1")
        self.assertEqual(admin_result["skill_id"], "skill-1")

    @patch("app.api.v1.skills.execute")
    @patch("app.api.v1.skills.fetch_one")
    def test_owner_cannot_set_skill_visibility_system(self, mock_fetch_one, mock_execute):
        mock_fetch_one.return_value = {
            "skill_id": "skill-1",
            "owner_user_id": "owner-1",
            "updated_by": "owner-1",
        }
        payload = skills_api._SetSkillVisibilityRequest(visibility_scope="system")

        with self.assertRaises(HTTPException) as raised:
            skills_api.set_skill_visibility(
                "skill-1",
                payload,
                conn=object(),
                current_user=_user("owner-1"),
            )

        self.assertEqual(raised.exception.status_code, 403)
        self.assertEqual(raised.exception.detail, "system_visibility_admin_only")
        mock_execute.assert_not_called()

    @patch("app.api.v1.skills.execute")
    @patch("app.api.v1.skills.fetch_one")
    def test_admin_can_set_skill_visibility_system(self, mock_fetch_one, mock_execute):
        mock_fetch_one.return_value = {
            "skill_id": "skill-1",
            "owner_user_id": "owner-1",
            "updated_by": "owner-1",
        }
        payload = skills_api._SetSkillVisibilityRequest(visibility_scope="system")

        response = skills_api.set_skill_visibility(
            "skill-1",
            payload,
            conn=object(),
            current_user=_user("admin-1", "admin"),
        )

        self.assertEqual(response["data"]["visibility_scope"], "system")
        mock_execute.assert_called_once()

    @patch("app.services.skill_run_router_service.fetch_one")
    def test_review_run_system_visibility_requires_admin(self, mock_fetch_one):
        mock_fetch_one.return_value = {"run_id": "run-1", "owner_user_id": "owner-1"}

        with self.assertRaises(SkillRunRouteError) as raised:
            set_case_skill_run_visibility(
                object(),
                "run-1",
                visibility_scope="system",
                user_id="owner-1",
                role="member",
            )

        self.assertEqual(raised.exception.status_code, 403)
        self.assertEqual(raised.exception.detail, "system_visibility_admin_only")

    @patch("app.services.skill_run_router_service.execute")
    @patch("app.services.skill_run_router_service.fetch_one")
    def test_admin_can_set_review_run_visibility_system(self, mock_fetch_one, mock_execute):
        mock_fetch_one.return_value = {"run_id": "run-1", "owner_user_id": "owner-1"}

        result = set_case_skill_run_visibility(
            MagicMock(),
            "run-1",
            visibility_scope="system",
            user_id="admin-1",
            role="admin",
        )

        self.assertEqual(result["visibility_scope"], "system")
        mock_execute.assert_called_once()


class SkillLifecyclePr1ARouteAuthTests(unittest.TestCase):
    def setUp(self) -> None:
        self.app = FastAPI()
        self.app.include_router(skills_api.router, prefix="/api/v1")
        self.client = TestClient(self.app, raise_server_exceptions=False)
        self.mock_conn = object()
        self.app.dependency_overrides[get_db] = lambda: self.mock_conn
        self.app.dependency_overrides[get_current_user] = lambda: _user("member-1")

    def tearDown(self) -> None:
        self.app.dependency_overrides.clear()

    def test_non_owner_authoring_routes_return_403_before_mutation_service(self):
        cases = [
            (
                "post",
                "/api/v1/skills/skill-1/versions",
                {},
                ["app.api.v1.skills.create_skill_version"],
            ),
            (
                "post",
                "/api/v1/skills/skill-1/versions/save-and-publish",
                {},
                ["app.api.v1.skills.create_skill_version", "app.api.v1.skills.publish_version"],
            ),
            (
                "post",
                "/api/v1/skills/skill-1/compile",
                {"version_id": "version-1"},
                ["app.api.v1.skills.compile_version"],
            ),
            (
                "post",
                "/api/v1/skills/skill-1/validate",
                {"version_id": "version-1", "compiled_dsl": {}},
                ["app.api.v1.skills.validate_version"],
            ),
            (
                "post",
                "/api/v1/skills/skill-1/publish",
                {"version_id": "version-1", "release_note": "release"},
                ["app.api.v1.skills.publish_version"],
            ),
            (
                "put",
                "/api/v1/skills/skill-1/versions/version-1/revalidate",
                None,
                ["app.api.v1.skills.revalidate_version"],
            ),
            (
                "post",
                "/api/v1/skills/skill-1/rollback",
                {"target_version": "version-1"},
                ["app.api.v1.skills.rollback_skill"],
            ),
        ]

        owner_row = {
            "skill_id": "skill-1",
            "owner_user_id": "owner-1",
            "updated_by": "owner-1",
        }
        for method, path, payload, service_targets in cases:
            with self.subTest(path=path), patch("app.api.v1.skills.fetch_one", return_value=owner_row), ExitStack() as stack:
                service_mocks = [stack.enter_context(patch(target)) for target in service_targets]
                response = getattr(self.client, method)(path, json=payload) if payload is not None else getattr(self.client, method)(path)

                self.assertEqual(response.status_code, 403)
                for service_mock in service_mocks:
                    service_mock.assert_not_called()

    @patch("app.api.v1.skills.create_skill_version", return_value="version-1")
    @patch("app.api.v1.skills.fetch_one")
    def test_owner_create_version_route_reaches_service(self, mock_fetch_one, mock_create_version):
        mock_fetch_one.return_value = {
            "skill_id": "skill-1",
            "owner_user_id": "member-1",
            "updated_by": "member-1",
        }

        response = self.client.post("/api/v1/skills/skill-1/versions", json={})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["version_id"], "version-1")
        mock_create_version.assert_called_once()

    @patch("app.api.v1.skills.publish_version", return_value=["warning"])
    @patch("app.api.v1.skills.create_skill_version", return_value="version-1")
    @patch("app.api.v1.skills.fetch_one")
    def test_owner_save_and_publish_passes_actor_to_publish(
        self,
        mock_fetch_one,
        mock_create_version,
        mock_publish_version,
    ):
        mock_fetch_one.return_value = {
            "skill_id": "skill-1",
            "owner_user_id": "member-1",
            "updated_by": "member-1",
        }

        response = self.client.post("/api/v1/skills/skill-1/versions/save-and-publish", json={})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["version_id"], "version-1")
        mock_create_version.assert_called_once()
        mock_publish_version.assert_called_once()
        call = mock_publish_version.call_args
        self.assertEqual(call.args[:3], (self.mock_conn, "skill-1", "version-1"))
        self.assertEqual(call.kwargs["user_id"], "member-1")
        self.assertFalse(call.kwargs["is_admin"])
        self.assertEqual(call.kwargs["caller"], "skills_save_and_publish")

    @patch("app.api.v1.skills.publish_version", return_value=[])
    @patch("app.api.v1.skills.fetch_one")
    def test_admin_publish_route_reaches_service(self, mock_fetch_one, mock_publish_version):
        self.app.dependency_overrides[get_current_user] = lambda: _user("admin-1", "admin")
        mock_fetch_one.return_value = {
            "skill_id": "skill-1",
            "owner_user_id": "owner-1",
            "updated_by": "owner-1",
        }

        response = self.client.post(
            "/api/v1/skills/skill-1/publish",
            json={"version_id": "version-1", "release_note": "release"},
        )

        self.assertEqual(response.status_code, 200)
        mock_publish_version.assert_called_once()

    @patch("app.api.v1.skills.execute")
    @patch("app.api.v1.skills.fetch_one")
    def test_owner_can_set_skill_visibility_shared(self, mock_fetch_one, mock_execute):
        mock_fetch_one.return_value = {
            "skill_id": "skill-1",
            "owner_user_id": "member-1",
            "updated_by": "member-1",
        }

        response = self.client.patch(
            "/api/v1/skills/skill-1/visibility",
            json={"visibility_scope": "shared"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["visibility_scope"], "shared")
        mock_execute.assert_called_once()


class PublishVersionActorHardeningTests(unittest.TestCase):
    def test_user_facing_publish_requires_actor(self):
        with self.assertRaisesRegex(ValueError, "publish_actor_required"):
            publish_version(
                MagicMock(),
                "skill-1",
                "version-1",
                "release",
                caller="skill_studio_ai_create",
            )

    def test_internal_actor_requires_explicit_allowlist_not_caller_string_only(self):
        with self.assertRaisesRegex(ValueError, "publish_internal_caller_not_allowed"):
            publish_version(
                MagicMock(),
                "skill-1",
                "version-1",
                "release",
                caller="skill_studio_ai_create",
                internal_actor=True,
            )


class ReviewRunVisibilityApiAuthTests(unittest.TestCase):
    def setUp(self) -> None:
        from app.api.v1.reviews import router as reviews_router
        from app.api.v1.skill_runs import router as skill_runs_router

        self.app = FastAPI()
        self.app.include_router(reviews_router, prefix="/api/v1")
        self.app.include_router(skill_runs_router, prefix="/api/v1")
        self.client = TestClient(self.app, raise_server_exceptions=False)
        self.mock_conn = object()
        self.app.dependency_overrides[get_db] = lambda: self.mock_conn
        self.app.dependency_overrides[get_current_user] = lambda: _user("member-1")

    def tearDown(self) -> None:
        self.app.dependency_overrides.clear()

    @patch("app.services.skill_run_router_service.execute")
    @patch("app.services.skill_run_router_service.fetch_one")
    def test_reviews_visibility_system_rejects_owner_member(self, mock_fetch_one, mock_execute):
        mock_fetch_one.return_value = {"run_id": "run-1", "owner_user_id": "member-1"}

        response = self.client.patch(
            "/api/v1/reviews/run-1/visibility",
            json={"visibility_scope": "system"},
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], "system_visibility_admin_only")
        mock_execute.assert_not_called()

    @patch("app.services.skill_run_router_service.execute")
    @patch("app.services.skill_run_router_service.fetch_one")
    def test_skill_runs_visibility_system_rejects_owner_member(self, mock_fetch_one, mock_execute):
        mock_fetch_one.return_value = {"run_id": "run-1", "owner_user_id": "member-1"}

        response = self.client.patch(
            "/api/v1/skill-runs/run-1/visibility",
            json={"visibility_scope": "system"},
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], "system_visibility_admin_only")
        mock_execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
