"""Tests for GitHub Skill Import (PR6) — 21 tests."""
from __future__ import annotations

import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.main import app
from app.schemas.github_import import GitHubSourceConfig


# ─── Helpers ────────────────────────────────────────────────────────

_VALID_SKILL_MD = """\
---
name: Test Skill
description: A test skill for unit tests
category: drug
review_type: stroke_medication_review
execution_profile: medical_strict
tags:
  - test
  - demo
---

# Test Skill

This is the body of the skill.
"""

_GENERAL_SKILL_MD = """\
---
name: General Task Skill
description: A general purpose skill
execution_profile: general_flexible
review_type: custom_review
tags: []
---

# General Task

Body content here.
"""

_SOURCES_JSON = json.dumps([{
    "source_id": "official",
    "owner": "test-org",
    "repo": "skills-repo",
    "branch": "main",
    "path": "skills",
    "label": "Official Skills",
}])

_TREE_RESPONSE = {
    "sha": "abc123",
    "tree": [
        {"path": "skills/stroke/SKILL.md", "type": "blob"},
        {"path": "skills/context/foo/SKILL.md", "type": "blob"},
        {"path": "skills/context/bar/SKILL.md", "type": "blob"},
        {"path": "README.md", "type": "blob"},
    ],
}

_REF_RESPONSE = {"object": {"sha": "abc123def456"}}


def _b64(text: str) -> str:
    return base64.b64encode(text.encode()).decode()


def _contents_response(text: str) -> dict:
    return {"content": _b64(text), "size": len(text)}


def _mock_admin():
    from app.schemas.auth import CurrentUser
    return CurrentUser(user_id="admin", role="admin", display_name="Admin", auth_method="test")


def _mock_viewer():
    from app.schemas.auth import CurrentUser
    return CurrentUser(user_id="viewer", role="viewer", display_name="Viewer", auth_method="test")


class _GitHubTestBase(unittest.TestCase):
    """Shared setup: TestClient + mock DB + feature flag on + admin auth override."""

    def setUp(self):
        from app.api.deps import get_db, get_current_user
        self.client = TestClient(app, raise_server_exceptions=False)
        self.mock_conn = MagicMock()
        app.dependency_overrides[get_db] = lambda: self.mock_conn
        app.dependency_overrides[get_current_user] = _mock_admin

    def tearDown(self):
        app.dependency_overrides.clear()


# ─── T-FM: Frontmatter Tests ───────────────────────────────────────


class TestFrontmatter(unittest.TestCase):
    """T-FM1 through T-FM5: frontmatter parsing and validation."""

    def test_fm1_valid_frontmatter(self):
        """T-FM1: Normal frontmatter parses correctly."""
        from app.services.github_import_service import _parse_frontmatter
        meta, body = _parse_frontmatter(_VALID_SKILL_MD)
        self.assertEqual(meta["name"], "Test Skill")
        self.assertEqual(meta["description"], "A test skill for unit tests")
        self.assertEqual(meta["execution_profile"], "medical_strict")
        self.assertIn("Test Skill", body)

    def test_fm2_missing_required_field(self):
        """T-FM2: Missing name raises ValueError."""
        from app.services.github_import_service import _parse_frontmatter, _validate_frontmatter
        raw = "---\ndescription: only desc\n---\nbody"
        meta, _ = _parse_frontmatter(raw)
        with self.assertRaises(ValueError) as ctx:
            _validate_frontmatter(meta)
        self.assertIn("name", str(ctx.exception))

    def test_fm2_missing_description(self):
        """T-FM2b: Missing description raises ValueError."""
        from app.services.github_import_service import _parse_frontmatter, _validate_frontmatter
        raw = "---\nname: Only Name\n---\nbody"
        meta, _ = _parse_frontmatter(raw)
        with self.assertRaises(ValueError) as ctx:
            _validate_frontmatter(meta)
        self.assertIn("description", str(ctx.exception))

    def test_fm3_invalid_yaml(self):
        """T-FM3: Malformed YAML raises ValueError."""
        from app.services.github_import_service import _parse_frontmatter
        raw = "---\n: [invalid yaml\n---\nbody"
        with self.assertRaises(ValueError) as ctx:
            _parse_frontmatter(raw)
        self.assertIn("YAML", str(ctx.exception))

    def test_fm4_general_flexible_allows_custom_review_type(self):
        """T-FM4: execution_profile=general_flexible allows non-medical review_type."""
        from app.services.github_import_service import _parse_frontmatter, _validate_frontmatter
        meta, _ = _parse_frontmatter(_GENERAL_SKILL_MD)
        # Should NOT raise
        _validate_frontmatter(meta)
        self.assertEqual(meta["execution_profile"], "general_flexible")

    def test_fm5_medical_strict_requires_review_type(self):
        """T-FM5: medical_strict without review_type raises."""
        from app.services.github_import_service import _parse_frontmatter, _validate_frontmatter
        raw = "---\nname: Med Skill\ndescription: desc\nexecution_profile: medical_strict\n---\nbody"
        meta, _ = _parse_frontmatter(raw)
        with self.assertRaises(ValueError) as ctx:
            _validate_frontmatter(meta)
        self.assertIn("review_type", str(ctx.exception))

    def test_fm6_invalid_execution_profile(self):
        """T-FM6: invalid execution_profile raises."""
        from app.services.github_import_service import _parse_frontmatter, _validate_frontmatter
        raw = "---\nname: Bad Skill\ndescription: desc\nexecution_profile: invalid_profile\n---\nbody"
        meta, _ = _parse_frontmatter(raw)
        with self.assertRaises(ValueError) as ctx:
            _validate_frontmatter(meta)
        self.assertIn("execution_profile", str(ctx.exception))

    def test_fm7_no_execution_profile_passes(self):
        """T-FM7: No execution_profile field → _validate_frontmatter does NOT raise."""
        from app.services.github_import_service import _parse_frontmatter, _validate_frontmatter
        raw = "---\nname: Standard Skill\ndescription: A standard skill\n---\nbody"
        meta, _ = _parse_frontmatter(raw)
        # Should NOT raise — profile inference handled by skillmd_parser
        _validate_frontmatter(meta)

    def test_fm8_standard_skillmd_inferred_general(self):
        """T-FM8: Standard SKILL.md (name+description only) → parser infers general_flexible."""
        from app.skills_runtime.skillmd_parser import parse_skill_md
        raw = "---\nname: File Organizer\ndescription: Organize files\n---\nYou are a file organizer."
        result = parse_skill_md(raw)
        self.assertEqual(result.overrides["execution_profile"], "general_flexible")
        self.assertFalse(result.is_pharma_skill)

    def test_fm9_pharma_field_inferred_medical(self):
        """T-FM9: Containing pharma-profile → parser infers medical_strict."""
        from app.skills_runtime.skillmd_parser import parse_skill_md
        raw = "---\nname: Med Skill\ndescription: desc\npharma-profile: medical_strict\npharma-review-type: stroke_medication_review\n---\nbody"
        result = parse_skill_md(raw)
        self.assertEqual(result.overrides["execution_profile"], "medical_strict")
        self.assertTrue(result.is_pharma_skill)

    def test_fm10_pharma_profile_without_review_type_raises(self):
        """T-FM10: pharma-profile=medical_strict without review_type raises."""
        from app.services.github_import_service import _parse_frontmatter, _validate_frontmatter
        raw = "---\nname: Med Skill\ndescription: desc\npharma-profile: medical_strict\n---\nbody"
        meta, _ = _parse_frontmatter(raw)
        with self.assertRaises(ValueError) as ctx:
            _validate_frontmatter(meta)
        self.assertIn("review_type", str(ctx.exception))

    def test_fm11_implicit_pharma_category_without_review_type_raises(self):
        """T-FM11: pharma-category (implicit medical) without review_type raises."""
        from app.services.github_import_service import _parse_frontmatter, _validate_frontmatter
        raw = "---\nname: Pharma Skill\ndescription: desc\npharma-category: drug\n---\nbody"
        meta, _ = _parse_frontmatter(raw)
        with self.assertRaises(ValueError) as ctx:
            _validate_frontmatter(meta)
        self.assertIn("review_type", str(ctx.exception))

    def test_fm12_implicit_pharma_with_review_type_passes(self):
        """T-FM12: pharma-category + pharma-review-type → passes validation."""
        from app.services.github_import_service import _parse_frontmatter, _validate_frontmatter
        raw = "---\nname: Pharma Skill\ndescription: desc\npharma-category: drug\npharma-review-type: ppi_medication_review\n---\nbody"
        meta, _ = _parse_frontmatter(raw)
        _validate_frontmatter(meta)  # Should NOT raise


# ─── T-GH: GitHub API / Path Tests ─────────────────────────────────


class TestGitHubAPI(unittest.TestCase):
    """T-GH1 through T-GH4, T-SEC1."""

    @patch("app.services.github_import_service.get_settings")
    @patch("app.services.github_import_service._github_get")
    def test_gh1_list_skills_nested_paths(self, mock_get, mock_settings):
        """T-GH1: list_skills_in_source returns nested skill_path."""
        mock_settings.return_value.skill_market_github_sources = _SOURCES_JSON
        mock_settings.return_value.github_token = ""
        mock_get.side_effect = [_REF_RESPONSE, _TREE_RESPONSE]

        from app.services.github_import_service import list_skills_in_source
        entries = list_skills_in_source("official")

        paths = [e["skill_path"] for e in entries]
        self.assertIn("stroke", paths)
        self.assertIn("context/foo", paths)
        self.assertIn("context/bar", paths)

    @patch("app.services.github_import_service.get_settings")
    @patch("app.services.github_import_service._github_get")
    def test_gh2_preview_returns_resolved_ref(self, mock_get, mock_settings):
        """T-GH2: preview returns resolved_ref (commit SHA)."""
        mock_settings.return_value.skill_market_github_sources = _SOURCES_JSON
        mock_settings.return_value.github_token = ""
        mock_get.side_effect = [
            _REF_RESPONSE,  # resolve branch SHA
            _contents_response(_VALID_SKILL_MD),  # download SKILL.md
            _TREE_RESPONSE,  # preview bundle/tree scan
        ]

        from app.services.github_import_service import preview_skill
        result = preview_skill("official", "stroke")

        self.assertEqual(result["resolved_ref"], "abc123def456")
        self.assertEqual(result["frontmatter"]["name"], "Test Skill")

    @patch("app.services.github_import_service.socket.getaddrinfo")
    @patch("app.services.github_import_service.httpx.stream")
    @patch("app.services.github_import_service.get_settings")
    def test_gh3_404_error(self, mock_settings, mock_stream, mock_dns):
        """T-GH3: 404 from GitHub maps to ValueError."""
        mock_settings.return_value.github_token = ""
        mock_resp = MagicMock()
        mock_resp.status_code = 404
        mock_dns.return_value = [(2, 1, 6, "", ("140.82.112.6", 443))]
        mock_stream.return_value.__enter__.return_value = mock_resp

        from app.services.github_import_service import _github_get
        with self.assertRaises(ValueError) as ctx:
            _github_get("https://api.github.com/repos/x/y/contents/z")
        self.assertIn("404", str(ctx.exception))

    @patch("app.services.github_import_service.socket.getaddrinfo")
    @patch("app.services.github_import_service.httpx.stream")
    @patch("app.services.github_import_service.get_settings")
    def test_gh4_auth_header_with_token(self, mock_settings, mock_stream, mock_dns):
        """T-GH4: When token configured, Authorization header is set."""
        mock_settings.return_value.github_token = "ghp_test123"
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.iter_bytes.return_value = [json.dumps({"object": {"sha": "abc"}}).encode()]
        mock_dns.return_value = [(2, 1, 6, "", ("140.82.112.6", 443))]
        mock_stream.return_value.__enter__.return_value = mock_resp

        from app.services.github_import_service import _github_get
        _github_get("https://api.github.com/repos/x/y")

        call_kwargs = mock_stream.call_args
        headers = call_kwargs.kwargs.get("headers") or call_kwargs[1].get("headers", {})
        self.assertIn("Authorization", headers)
        self.assertEqual(headers["Authorization"], "Bearer ghp_test123")

    def test_gh5_reject_non_github_host(self):
        """T-GH5: _github_get only allows api.github.com host."""
        from app.services.github_import_service import _github_get
        with self.assertRaises(ValueError) as ctx:
            _github_get("https://example.com/repos/x/y")
        self.assertIn("unsupported github api host", str(ctx.exception))

    def test_sec1_path_traversal_rejected(self):
        """T-SEC1: skill_path with '..' is rejected."""
        from app.services.github_import_service import _validate_skill_path
        with self.assertRaises(ValueError):
            _validate_skill_path("../etc/passwd")
        with self.assertRaises(ValueError):
            _validate_skill_path("skills/../secret")

    def test_sec1_empty_path_rejected(self):
        """T-SEC1b: empty skill_path is rejected."""
        from app.services.github_import_service import _validate_skill_path
        with self.assertRaises(ValueError):
            _validate_skill_path("")
        with self.assertRaises(ValueError):
            _validate_skill_path("   ")

    def test_sec1_absolute_path_rejected(self):
        """T-SEC1c: absolute skill_path is rejected."""
        from app.services.github_import_service import _validate_skill_path
        with self.assertRaises(ValueError):
            _validate_skill_path("/skills/foo")

    @patch("app.services.github_import_service.get_settings")
    def test_src_legacy_id_alias_supported(self, mock_settings):
        """T-SRC: source config with legacy `id` field is still accepted."""
        legacy = json.dumps([{
            "id": "official",
            "owner": "test-org",
            "repo": "skills-repo",
            "branch": "main",
            "path": "skills",
        }])
        mock_settings.return_value.skill_market_github_sources = legacy
        mock_settings.return_value.github_token = ""

        from app.services.github_import_service import get_sources, BUILTIN_SOURCES
        sources = get_sources()
        # 1 env source + builtin sources
        self.assertEqual(len(sources), 1 + len(BUILTIN_SOURCES))
        source_ids = {s["source_id"] for s in sources}
        self.assertIn("official", source_ids)


# ─── T-IMP / T-DUP / T-TRC: Import & Dedup Tests ──────────────────


class TestImportService(unittest.TestCase):
    """T-IMP1, T-IMP2, T-DUP1, T-DUP2, T-TRC1."""

    @patch("app.services.github_import_service.fetch_remote_skill_package", side_effect=RuntimeError("stop after fetch boundary"))
    @patch("app.services.github_import_service.fetch_one", return_value=None)
    @patch("app.services.github_import_service.get_settings")
    def test_explicit_pin_ref_is_marked_as_already_pinned(
        self,
        mock_settings,
        _mock_fetch_one,
        mock_remote_fetch,
    ):
        settings = MagicMock()
        settings.skill_market_github_sources = _SOURCES_JSON
        settings.github_token = ""
        mock_settings.return_value = settings

        from app.services.github_import_service import import_skill_from_github

        with self.assertRaisesRegex(RuntimeError, "stop after fetch boundary"):
            import_skill_from_github(
                MagicMock(),
                source_id="official",
                skill_path="stroke",
                pin_ref="v1.0.0",
            )

        source = mock_remote_fetch.call_args.args[0]
        self.assertEqual(source.requested_ref, "v1.0.0")
        self.assertTrue(source.requested_ref_is_pinned)

    @patch("app.services.github_import_service.execute")
    @patch("app.services.github_import_service.fetch_one")
    @patch("app.services.github_import_service._get_skill_dir_tree")
    @patch("app.services.github_import_service._download_skill_md")
    @patch("app.services.github_import_service._resolve_branch_sha")
    @patch("app.core.storage.get_storage")
    @patch("app.services.github_import_service.get_settings")
    def test_imp1_full_import(
        self,
        mock_settings,
        mock_get_storage,
        mock_resolve,
        mock_download,
        mock_tree,
        mock_fetch,
        mock_execute,
    ):
        """T-IMP1: Full pipeline mock import succeeds."""
        settings = MagicMock()
        settings.skill_market_github_sources = _SOURCES_JSON
        settings.github_token = ""
        mock_resolve.return_value = "sha_abc123"
        mock_download.return_value = _GENERAL_SKILL_MD
        mock_tree.return_value = [{"path": "SKILL.md", "type": "blob", "size": 100}]
        mock_fetch.return_value = None
        mock_get_storage.return_value = MagicMock()

        from app.services.github_import_service import import_skill_from_github
        with tempfile.TemporaryDirectory() as tmpdir:
            settings.uploads_dir = Path(tmpdir)
            settings.storage_root = Path(tmpdir)
            mock_settings.return_value = settings
            conn = MagicMock()
            result = import_skill_from_github(
                conn,
                source_id="official",
                skill_path="stroke",
                auto_publish=False,
            )

        self.assertEqual(result["source_ref"], "sha_abc123")
        self.assertEqual(result["source_repo"], "test-org/skills-repo")
        self.assertEqual(result["source_path"], "skills/stroke")
        self.assertEqual(result["runtime_mode"], "default")
        self.assertTrue(result["package_id"])
        self.assertFalse(result["auto_publish_failed"])

    @patch("app.services.github_import_service.update_skill_package_materialization")
    @patch("app.services.github_import_service.create_skill_package", return_value="pkg-1")
    @patch("app.services.github_import_service.execute")
    @patch("app.services.github_import_service.fetch_one")
    @patch("app.services.github_import_service._get_skill_dir_tree")
    @patch("app.services.github_import_service._download_skill_md")
    @patch("app.services.github_import_service._resolve_branch_sha")
    @patch("app.core.storage.get_storage")
    @patch("app.services.github_import_service.get_settings")
    def test_imp1_links_package_to_imported_version(
        self,
        mock_settings,
        mock_get_storage,
        mock_resolve,
        mock_download,
        mock_tree,
        mock_fetch,
        mock_execute,
        mock_create_package,
        mock_update_package,
    ):
        """Imported GitHub skills should create a package row and link package_id on skill_versions."""
        settings = MagicMock()
        settings.skill_market_github_sources = _SOURCES_JSON
        settings.github_token = ""
        mock_resolve.return_value = "sha_abc123"
        mock_download.return_value = _GENERAL_SKILL_MD
        mock_tree.return_value = [{"path": "SKILL.md", "type": "blob", "size": 100}]
        mock_fetch.return_value = None
        mock_get_storage.return_value = MagicMock()

        from app.services.github_import_service import import_skill_from_github

        with tempfile.TemporaryDirectory() as tmpdir:
            settings.uploads_dir = Path(tmpdir)
            settings.storage_root = Path(tmpdir)
            mock_settings.return_value = settings
            conn = MagicMock()
            import_skill_from_github(
                conn,
                source_id="official",
                skill_path="stroke",
                auto_publish=False,
            )

        mock_create_package.assert_called_once()
        self.assertIsNotNone(mock_create_package.call_args.kwargs["materialized_version_id"])
        version_insert = next(
            call
            for call in mock_execute.call_args_list
            if "INSERT INTO skill_versions" in call.args[1]
        )
        self.assertIn("package_id", version_insert.args[1])
        self.assertIn("pkg-1", version_insert.args[2])
        mock_update_package.assert_not_called()

    @patch("app.services.github_import_service._get_skill_dir_tree")
    @patch("app.services.github_import_service._download_skill_md")
    @patch("app.services.github_import_service._resolve_branch_sha")
    @patch("app.services.github_import_service.get_settings")
    def test_imp2_incompatible_scan_failure_propagates(
        self,
        mock_settings,
        mock_resolve,
        mock_download,
        mock_tree,
    ):
        """T-IMP2: incompatible bundle scan should stop the import."""
        mock_settings.return_value.skill_market_github_sources = _SOURCES_JSON
        mock_settings.return_value.github_token = ""
        mock_resolve.return_value = "sha_abc"
        mock_download.return_value = _GENERAL_SKILL_MD
        mock_tree.return_value = [
            {"path": "SKILL.md", "type": "blob", "size": 100},
            {"path": "big.bin", "type": "blob", "size": 11 * 1024 * 1024},
        ]

        from app.services.github_import_service import import_skill_from_github
        conn = MagicMock()
        with self.assertRaises(ValueError) as ctx:
            import_skill_from_github(conn, source_id="official", skill_path="stroke", auto_publish=False)
        self.assertIn("incompatible", str(ctx.exception).lower())

    @patch("app.services.github_import_service.fetch_one")
    @patch("app.services.github_import_service._parse_sources")
    def test_dup1_duplicate_import_raises(self, mock_parse_sources, mock_fetch):
        """T-DUP1: Same repo/path but different source_id should be rejected."""
        mock_parse_sources.return_value = {
            "official": GitHubSourceConfig(
                source_id="official",
                owner="test-org",
                repo="skills-repo",
                branch="main",
                path="skills",
                label="Official Skills",
            ),
            "beta": GitHubSourceConfig(
                source_id="beta",
                owner="test-org",
                repo="skills-repo",
                branch="dev",
                path="skills",
                label="Beta Skills",
            ),
        }
        mock_fetch.return_value = {
            "listing_id": "lst-1",
            "source_path": "skills/stroke",
            "extra_meta_json": json.dumps({"github_source_id": "official"}),
        }

        from app.services.github_import_service import import_skill_from_github
        conn = MagicMock()
        with self.assertRaises(ValueError) as ctx:
            import_skill_from_github(conn, source_id="beta", skill_path="stroke")
        self.assertIn("different source configuration", str(ctx.exception))

    def test_dup2_direct_github_listing_creation_blocked(self):
        """T-DUP2: direct github listing creation is no longer allowed."""
        from app.services.market_service import create_listing

        conn = MagicMock()
        with self.assertRaises(ValueError) as ctx:
            create_listing(conn, {
                "skill_id": "sk-1",
                "source_type": "github",
                "source_repo": "org/repo",
                "source_path": "skills/test",
                "source_ref": "abc123",
            })
        self.assertIn("import-from-github", str(ctx.exception))

    @patch("app.services.github_import_service.execute")
    @patch("app.services.github_import_service.fetch_one")
    @patch("app.services.github_import_service._get_skill_dir_tree")
    @patch("app.services.github_import_service._download_skill_md")
    @patch("app.services.github_import_service._resolve_branch_sha")
    @patch("app.core.storage.get_storage")
    @patch("app.services.github_import_service.get_settings")
    def test_trc1_listing_has_source_ref(
        self,
        mock_settings,
        mock_get_storage,
        mock_resolve,
        mock_download,
        mock_tree,
        mock_fetch,
        mock_execute,
    ):
        """T-TRC1: import result and listing insert preserve source traceability."""
        mock_settings.return_value.skill_market_github_sources = _SOURCES_JSON
        mock_settings.return_value.github_token = ""
        mock_resolve.return_value = "commit_sha_xyz"
        mock_download.return_value = _GENERAL_SKILL_MD
        mock_tree.return_value = [{"path": "SKILL.md", "type": "blob", "size": 100}]
        mock_fetch.return_value = None
        mock_get_storage.return_value = MagicMock()

        from app.services.github_import_service import import_skill_from_github
        with tempfile.TemporaryDirectory() as tmpdir:
            mock_settings.return_value.uploads_dir = Path(tmpdir)
            mock_settings.return_value.storage_root = Path(tmpdir)
            conn = MagicMock()
            result = import_skill_from_github(
                conn,
                source_id="official",
                skill_path="stroke",
                auto_publish=False,
            )

        self.assertEqual(result["source_ref"], "commit_sha_xyz")
        self.assertTrue(result["package_id"])
        listing_call = next(
            call for call in mock_execute.call_args_list
            if "INSERT INTO skill_market_listings" in call[0][1]
        )
        listing_sql = listing_call[0][1]
        listing_args = listing_call[0][2]
        self.assertIn("source_ref", listing_sql)
        self.assertEqual(listing_args[5], "test-org/skills-repo")

    @patch("app.services.github_import_service.fetch_one")
    @patch("app.services.github_import_service.execute")
    @patch("app.core.storage.get_storage")
    def test_persist_skill_md_file_reuses_existing_managed_file_by_sha(
        self,
        mock_get_storage,
        mock_execute,
        mock_fetch_one,
    ):
        from app.services.github_import_service import _persist_skill_md_file

        with tempfile.TemporaryDirectory() as tmpdir:
            existing_path = Path(tmpdir) / "skill-imports" / "existing.md"
            existing_path.parent.mkdir(parents=True, exist_ok=True)
            existing_path.write_text(_GENERAL_SKILL_MD, encoding="utf-8")

            storage = MagicMock()
            storage.local_path.return_value = existing_path
            mock_get_storage.return_value = storage
            mock_fetch_one.return_value = {
                "file_id": "f-existing",
                "storage_key": "skill-imports/f-existing.md",
                "stored_path": str(existing_path),
            }

            result = _persist_skill_md_file(MagicMock(), content=_GENERAL_SKILL_MD, uploaded_by="admin")

        self.assertEqual(result, str(existing_path))
        storage.save.assert_not_called()
        mock_execute.assert_not_called()

    @patch("app.services.github_import_service.fetch_one")
    @patch("app.services.github_import_service.execute")
    @patch("app.core.storage.get_storage")
    def test_persist_skill_md_file_reactivates_archived_managed_file_by_sha(
        self,
        mock_get_storage,
        mock_execute,
        mock_fetch_one,
    ):
        from app.services.github_import_service import _persist_skill_md_file

        with tempfile.TemporaryDirectory() as tmpdir:
            existing_path = Path(tmpdir) / "skill-imports" / "existing.md"
            existing_path.parent.mkdir(parents=True, exist_ok=True)
            existing_path.write_text(_GENERAL_SKILL_MD, encoding="utf-8")

            storage = MagicMock()
            storage.local_path.return_value = existing_path
            storage.save.return_value = "skill-imports/f-archived.md"
            mock_get_storage.return_value = storage
            mock_fetch_one.return_value = {
                "file_id": "f-archived",
                "storage_key": None,
                "stored_path": str(existing_path),
                "lifecycle_status": "archived",
            }

            result = _persist_skill_md_file(MagicMock(), content=_GENERAL_SKILL_MD, uploaded_by="admin")

        self.assertEqual(result, str(existing_path))
        storage.save.assert_called_once()
        self.assertEqual(mock_execute.call_count, 1)
        self.assertIn("UPDATE files", mock_execute.call_args[0][1])
        update_params = mock_execute.call_args[0][2]
        self.assertEqual(update_params[1], "skill-imports/f-archived.md")



# ─── T-API: Endpoint Tests ─────────────────────────────────────────


class TestGitHubAPIEndpoints(_GitHubTestBase):
    """T-API1 through T-API6."""

    @patch("app.api.v1.market.get_settings")
    def test_api1_flag_off_returns_404(self, mock_settings):
        """T-API1: Feature flag off → 404."""
        mock_settings.return_value.feature_skill_market = False

        resp = self.client.get("/api/v1/market/github-sources")
        self.assertEqual(resp.status_code, 404)

    @patch("app.api.v1.market.get_settings")
    def test_api2_non_admin_returns_403(self, mock_settings):
        """T-API2: Viewer role → 403 (require_role('admin'))."""
        mock_settings.return_value.feature_skill_market = True

        from app.api.deps import get_current_user
        app.dependency_overrides[get_current_user] = _mock_viewer
        resp = self.client.get("/api/v1/market/github-sources")
        self.assertEqual(resp.status_code, 403)

    @patch("app.api.v1.market.get_sources")
    @patch("app.api.v1.market.get_settings")
    def test_api3_github_sources_success(self, mock_settings, mock_get_sources):
        """T-API3: /github-sources returns list."""
        mock_settings.return_value.feature_skill_market = True
        mock_get_sources.return_value = [
            {"source_id": "official", "owner": "org", "repo": "repo", "branch": "main", "path": "skills", "label": "org/repo"},
        ]

        resp = self.client.get("/api/v1/market/github-sources")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["success"])
        self.assertEqual(len(data["data"]), 1)
        self.assertEqual(data["data"][0]["source_id"], "official")

    @patch("app.api.v1.market.list_skills_in_source")
    @patch("app.api.v1.market.get_settings")
    def test_api4_list_skills_nested_paths(self, mock_settings, mock_list):
        """T-API4: /github-sources/{id}/skills lists nested paths."""
        mock_settings.return_value.feature_skill_market = True
        mock_list.return_value = [
            {"skill_path": "stroke", "name": "stroke"},
            {"skill_path": "context/foo", "name": "foo"},
        ]

        resp = self.client.get("/api/v1/market/github-sources/official/skills")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        paths = [e["skill_path"] for e in data["data"]]
        self.assertIn("context/foo", paths)

    @patch("app.api.v1.market.preview_skill")
    @patch("app.api.v1.market.get_settings")
    def test_api5_preview_success(self, mock_settings, mock_preview):
        """T-API5: /preview with query skill_path returns preview."""
        mock_settings.return_value.feature_skill_market = True
        mock_preview.return_value = {
            "skill_path": "context/foo",
            "resolved_ref": "abc123",
            "frontmatter": {"name": "Foo"},
            "body_preview": "body...",
            "raw_size": 200,
        }

        resp = self.client.get(
            "/api/v1/market/github-sources/official/preview?skill_path=context/foo",
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["data"]["resolved_ref"], "abc123")
        self.assertEqual(data["data"]["skill_path"], "context/foo")

    @patch("app.api.v1.market.import_skill_from_github")
    @patch("app.api.v1.market.get_settings")
    def test_api6_import_success(self, mock_settings, mock_import):
        """T-API6: /import-from-github succeeds."""
        mock_settings.return_value.feature_skill_market = True
        mock_import.return_value = {
            "skill_id": "sk-1",
            "version_id": "v-1",
            "listing_id": "lst-1",
            "source_repo": "org/repo",
            "source_path": "stroke",
            "source_ref": "abc123",
        }

        resp = self.client.post(
            "/api/v1/market/import-from-github",
            json={"source_id": "official", "skill_path": "stroke"},
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["success"])
        self.assertEqual(data["data"]["skill_id"], "sk-1")
        self.assertEqual(data["data"]["source_ref"], "abc123")

    @patch("app.api.v1.market.preview_skill")
    @patch("app.api.v1.market.get_settings")
    def test_api7_preview_github_404_maps_404(self, mock_settings, mock_preview):
        """T-API7: GitHub not found message should map to HTTP 404."""
        mock_settings.return_value.feature_skill_market = True
        mock_preview.side_effect = ValueError("github resource not found (404): https://api.github.com/repos/x/y")

        resp = self.client.get(
            "/api/v1/market/github-sources/official/preview?skill_path=missing/skill",
        )
        self.assertEqual(resp.status_code, 404)


if __name__ == "__main__":
    unittest.main()
