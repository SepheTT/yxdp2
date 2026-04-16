from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient


_TEST_USER_ID = "member-1"


def _mock_member():
    from app.schemas.auth import CurrentUser

    return CurrentUser(
        user_id=_TEST_USER_ID,
        role="member",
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


if __name__ == "__main__":
    unittest.main()
