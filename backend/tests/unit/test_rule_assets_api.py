from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient


_TEST_USER_ID = "member-1"


def _mock_member(*, clinical: bool = True, role: str = "member"):
    from app.schemas.auth import CurrentUser

    return CurrentUser(
        user_id=_TEST_USER_ID,
        role=role,
        is_clinical_reviewer=clinical,
        display_name="Member",
        auth_method="test",
    )


class TestRuleAssetsApi(unittest.TestCase):
    def setUp(self):
        from app.api.deps import get_current_user, get_db
        from app.api.v1.rule_assets import router as rule_assets_router

        self.app = FastAPI()
        self.app.include_router(rule_assets_router, prefix="/api/v1")
        self.client = TestClient(self.app, raise_server_exceptions=False)
        self.mock_conn = MagicMock()
        self.app.dependency_overrides[get_db] = lambda: self.mock_conn
        self.app.dependency_overrides[get_current_user] = _mock_member

    def tearDown(self):
        self.app.dependency_overrides.clear()

    @patch("app.api.v1.rule_assets.create_rule_collection")
    def test_create_collection(self, mock_create_rule_collection):
        mock_create_rule_collection.return_value = {
            "collection_id": "col-1",
            "collection_name": "出院文书规则",
            "scope": "case",
            "status": "draft",
        }

        resp = self.client.post(
            "/api/v1/rule-assets/collections",
            json={
                "collection_name": "出院文书规则",
                "capability_type": "chart_qc",
                "scope": "case",
            },
        )

        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual(data["collection_id"], "col-1")
        self.assertEqual(mock_create_rule_collection.call_args.kwargs["user_id"], _TEST_USER_ID)

    @patch("app.api.v1.rule_assets.import_rule_candidate_file")
    def test_import_candidate_file(self, mock_import_rule_candidate_file):
        mock_import_rule_candidate_file.return_value = {
            "collection_id": "col-1",
            "file_id": "file-1",
            "imported_count": 2,
            "candidate_rows": [],
        }

        resp = self.client.post(
            "/api/v1/rule-assets/collections/col-1/candidate-rows/import-file",
            json={
                "file_id": "file-1",
                "column_mapping": {"rule_name": "规则名称"},
                "defaults": {"scope": "case", "capability_type": "chart_qc"},
            },
        )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["data"]["imported_count"], 2)
        self.assertEqual(mock_import_rule_candidate_file.call_args.kwargs["user_id"], _TEST_USER_ID)

    @patch("app.api.v1.rule_assets.publish_rule_candidates")
    def test_publish_candidates(self, mock_publish_rule_candidates):
        mock_publish_rule_candidates.return_value = {
            "collection_id": "col-1",
            "published_count": 1,
            "rules": [{"rule_id": "rule-1", "rule_name": "出院文书规则"}],
        }

        resp = self.client.post(
            "/api/v1/rule-assets/collections/col-1/publish",
            json={"candidate_row_ids": ["cand-1"]},
        )

        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual(data["published_count"], 1)
        self.assertEqual(mock_publish_rule_candidates.call_args.kwargs["candidate_row_ids"], ["cand-1"])


    def test_plain_member_cannot_access_any_governance_operation(self):
        from app.api.deps import get_current_user

        self.app.dependency_overrides[get_current_user] = lambda: _mock_member(clinical=False)
        prefix = "/api/v1/rule-assets/collections"
        requests = (
            ("GET", "", None),
            ("POST", "", {"collection_name": "测试集合"}),
            ("GET", "/col-1", None),
            ("GET", "/col-1/candidate-rows", None),
            ("GET", "/col-1/rules", None),
            ("POST", "/col-1/candidate-rows/import-file", {"file_id": "file"}),
            ("PATCH", "/col-1/candidate-rows/review", {"review_status": "approved"}),
            ("POST", "/col-1/sign", {"clinical_reviewer_confirmed": True}),
            ("POST", "/col-1/publish", {}),
        )
        for method, path, body in requests:
            with self.subTest(method=method, path=path):
                response = self.client.request(method, prefix + path, json=body)
                self.assertEqual(response.status_code, 403)
        self.mock_conn.execute.assert_not_called()

    def test_admin_without_clinical_role_can_manage_but_cannot_sign(self):
        from app.api.deps import get_current_user

        self.app.dependency_overrides[get_current_user] = lambda: _mock_member(clinical=False, role="admin")
        prefix = "/api/v1/rule-assets/collections"
        with patch("app.api.v1.rule_assets.list_rule_collections", return_value=[]) as listing:
            self.assertEqual(self.client.get(prefix).status_code, 200)
            self.assertTrue(listing.call_args.kwargs["is_admin"])
        with patch("app.services.rule_asset_service.fetch_one", return_value={"collection_id": "col-1"}):
            response = self.client.post(prefix + "/col-1/sign", json={"clinical_reviewer_confirmed": True})
        self.assertEqual(response.status_code, 403)

    def test_runtime_directory_uses_published_exact_version_and_remains_member_readable(self):
        from app.api.deps import get_current_user
        from app.api.v1.skill_run import router

        self.app.include_router(router, prefix="/api/v1")
        self.app.dependency_overrides[get_current_user] = lambda: _mock_member(clinical=False)
        request = "/api/v1/skills/skill-1/run-rule-collections?version_id=v1"
        config = {"skill_scope": "case", "launch_contract": {"needs_rule_assets": True},
                  "capability_type": "test", "can_run": True, "selected_version_id": "v1"}

        with (
            patch("app.api.v1.skill_run.get_run_config_v2", return_value=config) as resolve,
            patch("app.services.rule_asset_service.fetch_all", return_value=[{"collection_id": "visible"}]) as listing,
        ):
            response = self.client.get(request)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["data"], {"skill_version_id": "v1", "items": [{"collection_id": "visible"}]})
            self.assertEqual(resolve.call_args.kwargs["version_id"], "v1")
            self.assertTrue(resolve.call_args.kwargs["published_request_only"])
            self.assertIn("owner_user_id = %s", listing.call_args.args[1])
            self.assertIn("status = 'published'", listing.call_args.args[1])
            self.assertNotIn("candidate_rows", listing.call_args.args[1])
            listing.reset_mock()

            resolve.return_value = None
            self.assertEqual(self.client.get(request).status_code, 404)
            resolve.return_value = {**config, "can_run": False, "selected_version_id": None}
            self.assertEqual(self.client.get(request).status_code, 403)
            resolve.return_value = {**config, "skill_scope": "general", "preferred_entry_shell": "chat"}
            self.assertEqual(self.client.get(request).status_code, 404)
            self.app.dependency_overrides[get_current_user] = lambda: _mock_member(clinical=False, role="viewer")
            self.assertEqual(self.client.get(request).status_code, 403)
            listing.assert_not_called()


if __name__ == "__main__":
    unittest.main()
