"""Tests for Skill Market API endpoints (PR4)."""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.main import app
from app.api.deps import get_current_user, get_db
from app.schemas.auth import CurrentUser

_ADMIN_USER = CurrentUser(user_id="admin-1", role="admin", display_name="Admin", auth_method="test")
_MEMBER_USER = CurrentUser(user_id="member-1", role="member", display_name="Member", auth_method="test")
_VIEWER_USER = CurrentUser(user_id="viewer-1", role="viewer", display_name="Viewer", auth_method="test")


class _MarketTestBase(unittest.TestCase):
    """Shared setup: TestClient + mock DB + feature flag on."""

    def setUp(self):
        self.client = TestClient(app, raise_server_exceptions=False)
        self.mock_conn = MagicMock()
        app.dependency_overrides[get_db] = lambda: self.mock_conn

    def tearDown(self):
        app.dependency_overrides.clear()


class TestCreateListing(_MarketTestBase):
    """T-M3: POST /market/listings (admin)"""

    @patch("app.api.v1.market.get_settings")
    @patch("app.api.v1.market.create_listing")
    def test_create_listing_success(self, mock_create, mock_market_settings):
        mock_market_settings.return_value.feature_skill_market = True
        mock_create.return_value = {"listing_id": "lst-1"}
        app.dependency_overrides[get_current_user] = lambda: _ADMIN_USER

        resp = self.client.post(
            "/api/v1/market/listings",
            json={"skill_id": "sk-1", "display_name": "Test Skill"},
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["success"])
        self.assertEqual(data["data"]["listing_id"], "lst-1")
        mock_create.assert_called_once()


class TestUpdateListing(_MarketTestBase):
    """T-M4: PATCH /market/listings/{id} cannot publish directly."""

    @patch("app.api.v1.market.get_settings")
    @patch("app.api.v1.market.update_listing")
    def test_direct_publish_patch_is_rejected(self, mock_update, mock_market_settings):
        mock_market_settings.return_value.feature_skill_market = True
        app.dependency_overrides[get_current_user] = lambda: _ADMIN_USER

        resp = self.client.patch(
            "/api/v1/market/listings/lst-1",
            json={"status": "published"},
        )
        self.assertEqual(resp.status_code, 422)
        self.assertEqual(resp.json()["detail"][0]["type"], "literal_error")
        mock_update.assert_not_called()

    @patch("app.api.v1.market.get_settings")
    @patch("app.api.v1.market.update_listing")
    def test_version_patch_is_rejected_before_service(self, mock_update, mock_market_settings):
        mock_market_settings.return_value.feature_skill_market = True
        app.dependency_overrides[get_current_user] = lambda: _ADMIN_USER

        resp = self.client.patch(
            "/api/v1/market/listings/lst-1",
            json={"version_id": "version-2"},
        )

        self.assertEqual(resp.status_code, 422)
        self.assertEqual(resp.json()["detail"][0]["type"], "extra_forbidden")
        mock_update.assert_not_called()


class TestBrowseListings(_MarketTestBase):
    """T-M5: GET /market/listings"""

    @patch("app.api.v1.market.get_settings")
    @patch("app.api.v1.market.list_listings")
    def test_browse_published_only(self, mock_list, mock_settings):
        mock_settings.return_value.feature_skill_market = True
        mock_list.return_value = [
            {"listing_id": "lst-1", "display_name": "Skill A", "status": "published"},
        ]
        # browse_listings uses get_current_user (not require_role), so any auth works
        app.dependency_overrides[get_current_user] = lambda: _MEMBER_USER

        resp = self.client.get("/api/v1/market/listings")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["success"])
        self.assertEqual(len(data["data"]), 1)
        # Verify include_all=False is passed
        mock_list.assert_called_once()
        _, kwargs = mock_list.call_args
        self.assertFalse(kwargs.get("include_all"))

    @patch("app.api.v1.market.get_settings")
    @patch("app.api.v1.market.list_listings")
    def test_include_all_with_admin(self, mock_list, mock_settings):
        """include_all=true with admin role returns all listings."""
        mock_settings.return_value.feature_skill_market = True
        mock_list.return_value = [
            {"listing_id": "lst-1", "status": "draft"},
            {"listing_id": "lst-2", "status": "published"},
        ]
        app.dependency_overrides[get_current_user] = lambda: _ADMIN_USER

        resp = self.client.get("/api/v1/market/listings?include_all=true")
        self.assertEqual(resp.status_code, 200)
        _, kwargs = mock_list.call_args
        self.assertTrue(kwargs.get("include_all"))

    @patch("app.api.v1.market.get_settings")
    def test_include_all_without_admin_returns_403(self, mock_settings):
        """include_all=true without admin role returns 403."""
        mock_settings.return_value.feature_skill_market = True
        app.dependency_overrides[get_current_user] = lambda: _MEMBER_USER

        resp = self.client.get("/api/v1/market/listings?include_all=true")
        self.assertEqual(resp.status_code, 403)
        self.assertIn("admin", resp.json()["detail"].lower())


class TestInstallSkill(_MarketTestBase):
    """T-M6: POST /market/listings/{listing_id}/install (idempotent + reactivation)"""

    @patch("app.api.v1.market.get_settings")
    @patch("app.api.v1.market.install_skill")
    def test_install_returns_record(self, mock_install, mock_settings):
        mock_settings.return_value.feature_skill_market = True
        install_record = {
            "install_id": "inst-1",
            "user_id": "member-1",
            "listing_id": "lst-1",
            "status": "active",
        }
        mock_install.return_value = install_record
        app.dependency_overrides[get_current_user] = lambda: _MEMBER_USER

        resp = self.client.post(
            "/api/v1/market/listings/lst-1/install",
            json={},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["data"]["install_id"], "inst-1")
        mock_install.assert_called_once()

    @patch("app.api.v1.market.get_settings")
    @patch("app.api.v1.market.install_skill")
    def test_install_idempotent(self, mock_install, mock_settings):
        """Two installs return the same record."""
        mock_settings.return_value.feature_skill_market = True
        record = {"install_id": "inst-1", "user_id": "member-1", "listing_id": "lst-1", "status": "active"}
        mock_install.return_value = record
        app.dependency_overrides[get_current_user] = lambda: _MEMBER_USER

        resp1 = self.client.post("/api/v1/market/listings/lst-1/install", json={})
        resp2 = self.client.post("/api/v1/market/listings/lst-1/install", json={})
        self.assertEqual(resp1.json()["data"]["install_id"], resp2.json()["data"]["install_id"])


class TestUninstall(_MarketTestBase):
    """T-M11: DELETE /market/installs/{id}"""

    @patch("app.api.v1.market.get_settings")
    @patch("app.api.v1.market.uninstall_skill")
    def test_uninstall_archives(self, mock_uninstall, mock_settings):
        mock_settings.return_value.feature_skill_market = True
        mock_uninstall.return_value = {"install_id": "inst-1", "status": "archived"}
        app.dependency_overrides[get_current_user] = lambda: _MEMBER_USER

        resp = self.client.delete("/api/v1/market/installs/inst-1")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["success"])
        self.assertEqual(data["data"]["status"], "archived")


class TestFeatureFlagOff(_MarketTestBase):
    """T-FF: All market endpoints return 404 when feature flag is off."""

    @patch("app.api.v1.market.get_settings")
    def test_listings_returns_404_when_disabled(self, mock_settings):
        mock_settings.return_value.feature_skill_market = False
        app.dependency_overrides[get_current_user] = lambda: _MEMBER_USER

        resp = self.client.get("/api/v1/market/listings")
        self.assertEqual(resp.status_code, 404)
        self.assertIn("disabled", resp.json()["detail"])

    @patch("app.api.v1.market.get_settings")
    def test_install_returns_404_when_disabled(self, mock_settings):
        mock_settings.return_value.feature_skill_market = False
        app.dependency_overrides[get_current_user] = lambda: _MEMBER_USER

        resp = self.client.post("/api/v1/market/listings/lst-1/install", json={})
        self.assertEqual(resp.status_code, 404)

    @patch("app.api.v1.market.get_settings")
    def test_admin_create_returns_404_not_403_when_disabled(self, mock_settings):
        """Flag off + no admin → should be 404 (not 403)."""
        mock_settings.return_value.feature_skill_market = False
        app.dependency_overrides[get_current_user] = lambda: _ADMIN_USER

        resp = self.client.post(
            "/api/v1/market/listings",
            json={"skill_id": "sk-1"},
        )
        self.assertEqual(resp.status_code, 404)
        self.assertIn("disabled", resp.json()["detail"])


class TestCreateListingSourceFields(unittest.TestCase):
    """PR6: Verify create_listing persists source_repo/source_path/source_ref."""

    @patch("app.services.market_service.fetch_one")
    def test_direct_github_create_is_rejected(self, mock_fetch):
        from app.services.market_service import create_listing

        mock_fetch.return_value = {"skill_id": "sk-1", "skill_name": "Test"}
        conn = MagicMock()
        with self.assertRaises(ValueError) as ctx:
            create_listing(conn, {
                "skill_id": "sk-1",
                "source_type": "github",
                "source_repo": "org/repo",
                "source_path": "skills/foo",
                "source_ref": "sha123",
                "trust_level": "untrusted",
            })
        self.assertIn("import-from-github", str(ctx.exception))

    @patch("app.services.market_service.execute")
    @patch("app.services.market_service.fetch_one")
    def test_source_fields_in_insert(self, mock_fetch, mock_execute):
        from app.services.market_service import create_listing
        mock_fetch.return_value = {"skill_id": "sk-1", "skill_name": "Test"}
        conn = MagicMock()
        create_listing(conn, {
            "skill_id": "sk-1",
            "source_type": "local",
            "source_repo": "org/repo",
            "source_path": "skills/foo",
            "source_ref": "sha123",
            "trust_level": "untrusted",
        })
        # Verify the INSERT SQL includes source fields
        insert_sql = mock_execute.call_args[0][1]
        self.assertIn("source_repo", insert_sql)
        self.assertIn("source_path", insert_sql)
        self.assertIn("source_ref", insert_sql)
        # Verify the values tuple contains the source values
        values = mock_execute.call_args[0][2]
        self.assertIn("org/repo", values)
        self.assertIn("skills/foo", values)
        self.assertIn("sha123", values)

    @patch("app.services.market_service.execute")
    @patch("app.services.market_service.fetch_one")
    def test_source_fields_default_none_for_local(self, mock_fetch, mock_execute):
        """Local listings have None source fields."""
        from app.services.market_service import create_listing
        mock_fetch.return_value = {"skill_id": "sk-1", "skill_name": "Test"}
        conn = MagicMock()
        create_listing(conn, {"skill_id": "sk-1"})
        values = mock_execute.call_args[0][2]
        # source_repo, source_path, source_ref should be None for local
        # They are at indices 5, 6, 7 in the values tuple
        self.assertIsNone(values[5])  # source_repo
        self.assertIsNone(values[6])  # source_path
        self.assertIsNone(values[7])  # source_ref


class TestInstallServiceLogic(unittest.TestCase):
    """Service-level tests for install/uninstall core logic (no mock service)."""

    def _make_conn(self):
        return MagicMock()

    @patch("app.services.market_service.uuid.uuid4")
    @patch("app.services.market_service.utc_now_iso")
    @patch("app.services.market_service.fetch_one")
    @patch("app.services.market_service.execute")
    def test_new_install_increments_count(self, mock_execute, mock_fetch_one, mock_now, mock_uuid4):
        """Brand new install: upsert returns row, then install_count increments once."""
        from app.services.market_service import install_skill

        mock_now.return_value = "2026-02-28T00:00:00Z"
        mock_uuid4.return_value = "new-inst"
        listing = {"listing_id": "lst-1", "skill_id": "sk-1", "version_id": "v1", "status": "published"}
        skill = {"status": "published"}
        version = {
            "skill_id": "sk-1",
            "is_published": True,
            "compatibility_status": "compatible",
            "bundle_status": None,
            "runtime_mode": "default",
            "runtime_status": "ready",
            "origin_listing_id": None,
        }
        upserted = {
            "install_id": "new-inst",
            "user_id": "system",
            "listing_id": "lst-1",
            "status": "active",
            "updated_at": "2026-02-28T00:00:00Z",
        }
        # listing -> skill -> version -> existing_install -> upsert RETURNING row
        mock_fetch_one.side_effect = [listing, skill, version, None, upserted]

        conn = self._make_conn()
        result = install_skill(conn, "lst-1")

        self.assertEqual(result["install_id"], "new-inst")
        self.assertEqual(mock_execute.call_count, 1)
        self.assertIn("install_count + 1", mock_execute.call_args_list[0][0][1])
        # Assert upsert query includes active-row guard.
        upsert_query = mock_fetch_one.call_args_list[4][0][1]
        self.assertIn("ON CONFLICT ON CONSTRAINT uq_installs_user_listing", upsert_query)
        self.assertIn("WHERE skill_installs.status <> 'active'", upsert_query)

    @patch("app.services.market_service.utc_now_iso")
    @patch("app.services.market_service.fetch_one")
    @patch("app.services.market_service.execute")
    def test_reinstall_reactivates_and_increments(self, mock_execute, mock_fetch_one, mock_now):
        """Archived install: upsert updates, updated_at matches now → increment count."""
        from app.services.market_service import install_skill

        now = "2026-02-28T12:00:00Z"
        mock_now.return_value = now
        listing = {"listing_id": "lst-1", "skill_id": "sk-1", "version_id": "v1", "status": "published"}
        skill = {"status": "published"}
        version = {
            "skill_id": "sk-1",
            "is_published": True,
            "compatibility_status": "compatible",
            "bundle_status": None,
            "runtime_mode": "default",
            "runtime_status": "ready",
            "origin_listing_id": None,
        }
        # After upsert, the record has a different install_id (existing) but updated_at == now
        reactivated = {"install_id": "old-inst", "user_id": "system", "listing_id": "lst-1",
                       "status": "active", "updated_at": now}

        mock_fetch_one.side_effect = [listing, skill, version, None, reactivated]

        conn = self._make_conn()
        result = install_skill(conn, "lst-1")

        self.assertEqual(result["status"], "active")
        # Only install_count increment is executed; upsert is via fetch_one.
        self.assertEqual(mock_execute.call_count, 1)
        count_call = mock_execute.call_args_list[0]
        self.assertIn("install_count + 1", count_call[0][1])

    @patch("app.services.market_service.utc_now_iso")
    @patch("app.services.market_service.fetch_one")
    @patch("app.services.market_service.execute")
    def test_install_already_active_no_increment(self, mock_execute, mock_fetch_one, mock_now):
        """Already-active install: upsert returns no row, no count increment."""
        from app.services.market_service import install_skill

        now = "2026-02-28T12:00:00Z"
        mock_now.return_value = now
        listing = {"listing_id": "lst-1", "skill_id": "sk-1", "version_id": "v1", "status": "published"}
        skill = {"status": "published"}
        version = {
            "skill_id": "sk-1",
            "is_published": True,
            "compatibility_status": "compatible",
            "bundle_status": None,
            "runtime_mode": "default",
            "runtime_status": "ready",
            "origin_listing_id": None,
        }
        # Record exists with different install_id and updated_at from a previous time
        existing_active = {"install_id": "old-inst", "user_id": "system", "listing_id": "lst-1",
                           "status": "active", "updated_at": "2026-02-27T00:00:00Z"}

        # listing -> skill -> version -> existing_install(same listing) -> upsert no-op -> fetch actual
        mock_fetch_one.side_effect = [
            listing,
            skill,
            version,
            {"install_id": "old-inst", "listing_id": "lst-1"},
            None,
            existing_active,
        ]

        conn = self._make_conn()
        result = install_skill(conn, "lst-1")

        self.assertEqual(result["install_id"], "old-inst")
        self.assertEqual(mock_execute.call_count, 0)

    @patch("app.services.market_service.fetch_one")
    @patch("app.services.market_service.execute")
    def test_install_rejects_unpublished_skill(self, mock_execute, mock_fetch_one):
        """Published listing but draft skill should be rejected."""
        from app.services.market_service import install_skill

        listing = {"listing_id": "lst-1", "skill_id": "sk-1", "version_id": "v1", "status": "published"}
        skill = {"status": "draft"}
        mock_fetch_one.side_effect = [listing, skill]

        conn = self._make_conn()
        with self.assertRaises(ValueError) as ctx:
            install_skill(conn, "lst-1")

        self.assertIn("published skills", str(ctx.exception))
        mock_execute.assert_not_called()

    @patch("app.services.market_service.fetch_one")
    @patch("app.services.market_service.execute")
    def test_uninstall_decrements_count(self, mock_execute, mock_fetch_one):
        """Uninstalling decrements install_count."""
        from app.services.market_service import uninstall_skill

        existing = {"install_id": "inst-1", "listing_id": "lst-1", "status": "active"}
        mock_fetch_one.return_value = existing

        conn = self._make_conn()
        result = uninstall_skill(conn, "inst-1")

        self.assertEqual(result["status"], "archived")
        self.assertEqual(mock_execute.call_count, 2)
        count_call = mock_execute.call_args_list[1]
        self.assertIn("GREATEST(install_count - 1, 0)", count_call[0][1])

    @patch("app.services.market_service.fetch_one")
    @patch("app.services.market_service.execute")
    def test_uninstall_already_archived_is_noop(self, mock_execute, mock_fetch_one):
        """Uninstalling an already-archived install is a no-op."""
        from app.services.market_service import uninstall_skill

        existing = {"install_id": "inst-1", "listing_id": "lst-1", "status": "archived"}
        mock_fetch_one.return_value = existing

        conn = self._make_conn()
        result = uninstall_skill(conn, "inst-1")

        self.assertEqual(result["status"], "archived")
        mock_execute.assert_not_called()


class TestListingPackageSummary(unittest.TestCase):
    @patch("app.services.market_service.resolve_latest_published")
    @patch("app.services.market_service.fetch_all")
    def test_list_listings_includes_package_summary(self, mock_fetch_all, mock_resolve_latest):
        from app.services.market_service import list_listings

        mock_fetch_all.side_effect = [
            [
                {
                    "listing_id": "lst-1",
                    "skill_id": "sk-1",
                    "status": "published",
                    "source_type": "github",
                    "source_repo": "acme/repo",
                    "source_path": "skills/demo",
                    "display_name": "Demo Listing",
                    "display_description": None,
                    "tags": "[]",
                    "extra_meta_json": "{}",
                    "install_count": 1,
                    "created_at": "2026-04-12T00:00:00Z",
                    "updated_at": "2026-04-12T00:00:00Z",
                    "skill_name": "Demo Skill",
                    "skill_code": "demo_skill",
                    "skill_category": "general",
                    "execution_profile": "general_flexible",
                    "skill_scope": "general",
                    "capability_type": "directory_query",
                    "skill_kind": "package",
                    "domain_engine": "general",
                    "capability_family": "utility",
                    "domain_profile_json": None,
                    "default_launch_contract_json": None,
                }
            ],
            [
                {
                    "package_id": "pkg-1",
                    "source_type": "github",
                    "source_ref": "https://github.com/acme/repo/tree/main/skills/demo",
                    "source_repo": "acme/repo",
                    "source_path": "skills/demo",
                    "source_branch": "main",
                    "import_status": "ready",
                    "pack_format": "skill_md",
                }
            ],
        ]
        mock_resolve_latest.return_value = {
            "skill_id": "sk-1",
            "runtime_mode": "default",
            "runtime_adapter": "prompt",
            "output_object_types_json": '["consult_answer"]',
            "launch_contract_json": '{"mode":"chat","entry_label":"开始","result_surface":"chat_session","supports_inline_edit":false,"export_formats":[],"history_mode":"session"}',
            "reasoning_schema_json": None,
            "is_published": 1,
            "package_id": "pkg-1",
        }

        result = list_listings(MagicMock(), include_all=True)

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["package_id"], "pkg-1")
        self.assertEqual(result[0]["package_source_repo"], "acme/repo")
        self.assertEqual(result[0]["package_source_path"], "skills/demo")
        self.assertEqual(result[0]["package_pack_format"], "skill_md")

    @patch("app.services.market_service.fetch_all")
    def test_list_installs_includes_package_summary(self, mock_fetch_all):
        from app.services.market_service import list_installs

        mock_fetch_all.return_value = [
            {
                "install_id": "inst-1",
                "user_id": "member-1",
                "listing_id": "lst-1",
                "installed_skill_id": "sk-1",
                "installed_version_id": "v-1",
                "pin_version": True,
                "status": "active",
                "installed_at": "2026-04-12T00:00:00Z",
                "updated_at": "2026-04-12T00:00:00Z",
                "display_name": "Demo Listing",
                "display_description": "desc",
                "trust_level": "community",
                "tags": '["demo"]',
                "skill_name": "Demo Skill",
                "skill_code": "demo_skill",
                "skill_category": "general",
                "execution_profile": "general_flexible",
                "skill_scope": "general",
                "capability_type": "directory_query",
                "skill_kind": "package",
                "domain_engine": "general",
                "capability_family": "utility",
                "domain_profile_json": None,
                "default_launch_contract_json": None,
                "version_source_ref": "https://github.com/acme/repo/tree/main/skills/demo",
                "version_package_id": "pkg-1",
                "version_runtime_mode": "default",
                "version_runtime_adapter": "prompt",
                "version_runtime_status": "ready",
                "version_compatibility_status": "compatible",
                "version_pack_format": "skill_md",
                "version_entry_shell_policy": "chat",
                "version_output_object_types_json": '["consult_answer"]',
                "version_launch_contract_json": '{"mode":"chat","entry_label":"开始","result_surface":"chat_session","supports_inline_edit":false,"export_formats":[],"history_mode":"session"}',
                "version_reasoning_schema_json": None,
                "package_source_type": "github",
                "package_source_ref": "https://github.com/acme/repo/tree/main/skills/demo",
                "package_source_repo": "acme/repo",
                "package_source_path": "skills/demo",
                "package_source_branch": "main",
                "package_import_status": "ready",
                "package_pack_format": "skill_md",
                "skill_status": "published",
            }
        ]

        result = list_installs(MagicMock(), "member-1")

        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["package_id"], "pkg-1")
        self.assertEqual(result[0]["package_source_repo"], "acme/repo")
        self.assertEqual(result[0]["package_source_path"], "skills/demo")
        self.assertEqual(result[0]["package_pack_format"], "skill_md")
        # plan v2 B: ordinary manual launch falls back to the run page.
        self.assertIsNone(result[0]["preferred_entry_shell"])


class TestListInstallsUserId(_MarketTestBase):
    """Verify installs endpoint uses current user's user_id."""

    @patch("app.api.v1.market.get_settings")
    @patch("app.api.v1.market.list_installs")
    def test_installs_uses_current_user_id(self, mock_list, mock_settings):
        mock_settings.return_value.feature_skill_market = True
        mock_list.return_value = []
        app.dependency_overrides[get_current_user] = lambda: _MEMBER_USER

        self.client.get("/api/v1/market/installs")
        mock_list.assert_called_once_with(self.mock_conn, "member-1", status=None)


if __name__ == "__main__":
    unittest.main()
