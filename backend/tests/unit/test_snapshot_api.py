"""Route-level tests for Phase B snapshot API endpoints.

Covers:
  GET /chart-studio/{skill_id}/snapshots
  GET /chart-studio/{skill_id}/snapshots/{version_id}
  GET /chart-studio/{skill_id}/snapshots/diff?a=...&b=...

Tests owner vs non-owner access for the detail endpoint.
"""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.main import app
from app.api.deps import get_current_user, get_db
from app.schemas.auth import CurrentUser

_SKILL_ROW = {
    "skill_id": "s-001",
    "skill_name": "Test Skill",
    "owner_user_id": "owner-1",
    "updated_by": "owner-1",
    "visibility_scope": "system",
    "department_id": None,
    "execution_profile": "standard",
}

_ADMIN = CurrentUser(user_id="admin-1", role="admin", display_name="Admin", auth_method="test")
_OWNER = CurrentUser(user_id="owner-1", role="member", display_name="Owner", auth_method="test")
_OTHER = CurrentUser(user_id="other-1", role="member", display_name="Other", auth_method="test")


def _mock_fetch_one_with_skill(conn, sql, params=None):
    if "FROM skills" in sql:
        return _SKILL_ROW
    return None


class _SnapshotApiBase(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app, raise_server_exceptions=False)
        self.mock_conn = MagicMock()
        app.dependency_overrides[get_db] = lambda: self.mock_conn

    def tearDown(self):
        app.dependency_overrides.clear()

    def _set_user(self, user: CurrentUser):
        app.dependency_overrides[get_current_user] = lambda: user


# ---------------------------------------------------------------------------
# GET /chart-studio/{skill_id}/snapshots
# ---------------------------------------------------------------------------

class TestListSnapshots(_SnapshotApiBase):
    @patch("app.api.v1.chart_studio.fetch_one", side_effect=_mock_fetch_one_with_skill)
    @patch("app.services.skill_snapshot_service.list_version_snapshots", return_value=[])
    def test_returns_empty_list(self, _list_fn, _fetch_one):
        self._set_user(_ADMIN)
        resp = self.client.get("/api/v1/chart-studio/s-001/snapshots")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual(data["items"], [])

    @patch("app.api.v1.chart_studio.fetch_one", return_value=None)
    def test_404_when_skill_not_found(self, _fetch_one):
        self._set_user(_ADMIN)
        resp = self.client.get("/api/v1/chart-studio/missing/snapshots")
        self.assertEqual(resp.status_code, 404)


# ---------------------------------------------------------------------------
# GET /chart-studio/{skill_id}/snapshots/{version_id}
# ---------------------------------------------------------------------------

class TestGetSnapshotDetail(_SnapshotApiBase):
    _MOCK_DETAIL_FULL = {
        "access_level": "full",
        "manifest": {"content_digest": "sha256:abc", "source_files": [], "compiled_files": []},
        "source": {"reasoning_schema.json": {}},
        "compiled": {},
    }
    _MOCK_DETAIL_SUMMARY = {
        "access_level": "summary_only",
        "manifest": {"content_digest": "sha256:abc", "source_files": [], "compiled_files": []},
        "source": None,
        "compiled": None,
    }

    @patch("app.api.v1.chart_studio.fetch_one", side_effect=_mock_fetch_one_with_skill)
    @patch("app.services.skill_snapshot_service.get_version_snapshot_detail")
    def test_admin_gets_full_content(self, mock_detail, _fetch_one):
        mock_detail.return_value = self._MOCK_DETAIL_FULL
        self._set_user(_ADMIN)
        resp = self.client.get("/api/v1/chart-studio/s-001/snapshots/v-001")
        self.assertEqual(resp.status_code, 200)
        mock_detail.assert_called_once_with("s-001", "v-001", include_content=True)

    @patch("app.api.v1.chart_studio.fetch_one", side_effect=_mock_fetch_one_with_skill)
    @patch("app.services.skill_snapshot_service.get_version_snapshot_detail")
    def test_owner_gets_full_content(self, mock_detail, _fetch_one):
        mock_detail.return_value = self._MOCK_DETAIL_FULL
        self._set_user(_OWNER)
        resp = self.client.get("/api/v1/chart-studio/s-001/snapshots/v-001")
        self.assertEqual(resp.status_code, 200)
        mock_detail.assert_called_once_with("s-001", "v-001", include_content=True)

    @patch("app.api.v1.chart_studio.fetch_one", side_effect=_mock_fetch_one_with_skill)
    @patch("app.services.skill_snapshot_service.get_version_snapshot_detail")
    def test_non_owner_gets_summary_only(self, mock_detail, _fetch_one):
        mock_detail.return_value = self._MOCK_DETAIL_SUMMARY
        self._set_user(_OTHER)
        resp = self.client.get("/api/v1/chart-studio/s-001/snapshots/v-001")
        self.assertEqual(resp.status_code, 200)
        mock_detail.assert_called_once_with("s-001", "v-001", include_content=False)

    @patch("app.api.v1.chart_studio.fetch_one", side_effect=_mock_fetch_one_with_skill)
    @patch("app.services.skill_snapshot_service.get_version_snapshot_detail", return_value=None)
    def test_404_when_snapshot_not_found(self, _mock_detail, _fetch_one):
        self._set_user(_ADMIN)
        resp = self.client.get("/api/v1/chart-studio/s-001/snapshots/v-missing")
        self.assertEqual(resp.status_code, 404)


# ---------------------------------------------------------------------------
# GET /chart-studio/{skill_id}/snapshots/diff
# ---------------------------------------------------------------------------

class TestDiffSnapshots(_SnapshotApiBase):
    _MOCK_DIFF = {
        "version_a": "v-001",
        "version_b": "v-002",
        "digest_a": "sha256:aaa",
        "digest_b": "sha256:bbb",
        "added_files": ["logic_notes.txt"],
        "removed_files": [],
        "changed_files": [],
        "reasoning_schema_diff": None,
    }

    @patch("app.api.v1.chart_studio.fetch_one", side_effect=_mock_fetch_one_with_skill)
    @patch("app.services.skill_snapshot_service.diff_version_snapshots")
    def test_diff_returns_result(self, mock_diff, _fetch_one):
        mock_diff.return_value = self._MOCK_DIFF
        self._set_user(_ADMIN)
        resp = self.client.get("/api/v1/chart-studio/s-001/snapshots/diff?a=v-001&b=v-002")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual(data["version_a"], "v-001")
        self.assertEqual(data["added_files"], ["logic_notes.txt"])

    @patch("app.api.v1.chart_studio.fetch_one", side_effect=_mock_fetch_one_with_skill)
    @patch("app.services.skill_snapshot_service.diff_version_snapshots")
    def test_diff_404_when_snapshot_missing(self, mock_diff, _fetch_one):
        mock_diff.return_value = {"error": "Snapshot not found for: v-missing"}
        self._set_user(_ADMIN)
        resp = self.client.get("/api/v1/chart-studio/s-001/snapshots/diff?a=v-missing&b=v-002")
        self.assertEqual(resp.status_code, 404)


if __name__ == "__main__":
    unittest.main()
