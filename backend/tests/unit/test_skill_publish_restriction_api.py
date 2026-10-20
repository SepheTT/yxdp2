from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _member_user():
    from app.schemas.auth import CurrentUser

    return CurrentUser(
        user_id="member-1",
        role="member",
        display_name="Member",
        auth_method="test",
        department="pharmacy",
        is_department_head=False,
    )


def _head_user():
    from app.schemas.auth import CurrentUser

    return CurrentUser(
        user_id="head-1",
        role="member",
        display_name="Head",
        auth_method="test",
        department="pharmacy",
        is_department_head=True,
    )



class _FakeConn:
    """Routes now commit the publication before generating a record batch draft."""
    def commit(self):
        pass

    def rollback(self):
        pass

    def transaction(self):
        import contextlib
        return contextlib.nullcontext()

class TestSkillPublishRestrictionApi(unittest.TestCase):
    def setUp(self) -> None:
        from app.api.v1.skills import router
        from app.api.deps import get_current_user, get_db

        self.app = FastAPI()
        self.app.include_router(router, prefix="/api/v1")
        self.client = TestClient(self.app, raise_server_exceptions=False)
        self.mock_conn = _FakeConn()
        self.app.dependency_overrides[get_db] = lambda: self.mock_conn
        self.app.dependency_overrides[get_current_user] = _member_user

    def tearDown(self) -> None:
        self.app.dependency_overrides.clear()

    @patch("app.api.v1.skills.fetch_one")
    @patch("app.api.v1.skills.publish_version")
    def test_publish_endpoint_passes_approval_token(self, mock_publish_version, mock_fetch_one) -> None:
        mock_fetch_one.return_value = {
            "skill_id": "skill-1",
            "owner_user_id": "member-1",
            "updated_by": "member-1",
        }
        mock_publish_version.return_value = []

        resp = self.client.post(
            "/api/v1/skills/skill-1/publish",
            json={"version_id": "v1", "release_note": "release", "approval_token_id": "token-1"},
        )

        self.assertEqual(resp.status_code, 200)
        kwargs = mock_publish_version.call_args.kwargs
        self.assertEqual(kwargs["user_id"], "member-1")
        self.assertEqual(kwargs["approval_token_id"], "token-1")
        self.assertEqual(kwargs["caller"], "skills_publish")

    def test_approve_next_publish_requires_department_head_or_admin(self) -> None:
        resp = self.client.post("/api/v1/skills/skill-1/approve-next-publish", json={})
        self.assertEqual(resp.status_code, 403)

    @patch("app.api.v1.skills.grant_approval_token")
    def test_department_head_can_approve_next_publish(self, mock_grant) -> None:
        from app.api.deps import get_current_user

        self.app.dependency_overrides[get_current_user] = _head_user
        mock_grant.return_value = {
            "skill_id": "skill-1",
            "skill_name": "Skill 1",
            "token_id": "token-1",
            "granted_by": "head-1",
            "granted_at": "2026-04-19T10:00:00Z",
            "expires_at": None,
        }

        resp = self.client.post("/api/v1/skills/skill-1/approve-next-publish", json={})
        self.assertEqual(resp.status_code, 200)
        kwargs = mock_grant.call_args.kwargs
        self.assertEqual(kwargs["granted_by"], "head-1")

    def test_lift_restriction_requires_department_head_or_admin(self) -> None:
        resp = self.client.post("/api/v1/skills/skill-1/lift-restriction", json={"note": "ok"})
        self.assertEqual(resp.status_code, 403)

    @patch("app.api.v1.skills.lift_restriction")
    def test_department_head_can_lift_restriction(self, mock_lift) -> None:
        from app.api.deps import get_current_user

        self.app.dependency_overrides[get_current_user] = _head_user
        mock_lift.return_value = {
            "skill_id": "skill-1",
            "publish_restricted": False,
            "lifted_at": "2026-04-19T10:00:00Z",
            "approver_user_id": "head-1",
            "approver_note": "ok",
        }

        resp = self.client.post("/api/v1/skills/skill-1/lift-restriction", json={"note": "ok"})
        self.assertEqual(resp.status_code, 200)
        kwargs = mock_lift.call_args.kwargs
        self.assertEqual(kwargs["approver_user_id"], "head-1")
        self.assertEqual(kwargs["approver_note"], "ok")


if __name__ == "__main__":
    unittest.main()
