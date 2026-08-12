from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.main import app
from app.services.compatibility_scanner import CompatibilityReport
from app.services.github_import_service import RemotePackageBundle, RemoteSkillSource


_SKILL_MD = """---
name: Remote Skill
description: Remote import test
execution_profile: general_flexible
---

# Remote Skill
"""


def _bundle(*, pack_format: str = "skill_md") -> RemotePackageBundle:
    report = CompatibilityReport(status="compatible")
    files = {"SKILL.md": _SKILL_MD.encode()}
    tree = [{"path": "SKILL.md", "type": "blob", "size": len(files["SKILL.md"])}]
    return RemotePackageBundle(
        canonical_source_ref="github:org/repo:skills/demo@" + "a" * 40,
        resolved_ref="a" * 40,
        source_repo="org/repo",
        source_path="skills/demo",
        source_branch="main",
        skill_path="skills/demo",
        content=_SKILL_MD,
        frontmatter={
            "name": "Remote Skill",
            "description": "Remote import test",
            "execution_profile": "general_flexible",
        },
        body="# Remote Skill",
        tree_entries=tree,
        file_map=files,
        bundle_info={"is_bundle": False, "has_scripts": False},
        compatibility_report=report,
        pack_format=pack_format,
    )


class RemoteSourceParsingTests(unittest.TestCase):
    def test_supported_github_urls_normalize_to_repository_source(self):
        from app.services.remote_skill_package_service import parse_supported_remote_source

        directory = parse_supported_remote_source(
            "https://github.com/org/repo/tree/main/skills/demo"
        )
        raw = parse_supported_remote_source(
            "https://raw.githubusercontent.com/org/repo/main/skills/demo/SKILL.md"
        )
        root = parse_supported_remote_source("https://github.com/org/repo")

        self.assertEqual((directory.owner, directory.repo, directory.requested_ref), ("org", "repo", "main"))
        self.assertEqual(directory.skill_path, "skills/demo")
        self.assertEqual(raw.skill_path, "skills/demo")
        self.assertEqual(root.skill_path, ".")
        self.assertEqual(root.requested_ref, "__default__")

    def test_credentials_non_https_query_and_unsupported_hosts_are_rejected(self):
        from app.services.remote_skill_package_service import parse_supported_remote_source

        invalid = [
            "http://github.com/org/repo",
            "https://user:secret@github.com/org/repo",
            "https://github.com/org/repo?token=secret",
            "https://example.com/org/repo",
            "https://github.com/org/repo/tree/main/../secret",
        ]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_supported_remote_source(value)


class PureRemoteFetchTests(unittest.TestCase):
    @patch("app.services.github_import_service._download_remote_file_map")
    @patch("app.services.github_import_service.scan_bundle")
    @patch("app.services.github_import_service._get_skill_dir_tree")
    @patch("app.services.github_import_service._download_skill_md")
    @patch("app.services.github_import_service._resolve_branch_sha")
    def test_admin_fetch_keeps_legacy_format_and_does_not_apply_personal_file_cap(
        self,
        mock_resolve,
        mock_skill_md,
        mock_tree,
        mock_scan,
        mock_personal_download,
    ):
        from app.services.github_import_service import fetch_remote_skill_package

        mock_resolve.return_value = "a" * 40
        mock_skill_md.return_value = _SKILL_MD
        mock_tree.return_value = [
            {"path": "SKILL.md", "full_path": "skills/demo/SKILL.md", "type": "blob", "size": 100},
            {"path": "skill.pkg.json", "full_path": "skills/demo/skill.pkg.json", "type": "blob", "size": 80},
            *[
                {"path": f"references/{index}.md", "full_path": f"skills/demo/references/{index}.md", "type": "blob", "size": 1}
                for index in range(300)
            ],
        ]
        mock_scan.return_value = CompatibilityReport(status="compatible")

        result = fetch_remote_skill_package(
            RemoteSkillSource(owner="org", repo="repo", requested_ref="main", skill_path="skills/demo"),
            personal_import=False,
        )

        self.assertEqual(result.pack_format, "agent_skill_bundle")
        self.assertEqual(result.file_map, {"SKILL.md": _SKILL_MD.encode("utf-8")})
        mock_personal_download.assert_not_called()

    @patch("app.services.github_import_service._download_remote_file_map")
    @patch("app.services.github_import_service.scan_bundle")
    @patch("app.services.github_import_service._get_skill_dir_tree")
    @patch("app.services.github_import_service._download_skill_md")
    @patch("app.services.github_import_service._resolve_branch_sha")
    def test_admin_pinned_tag_preserves_legacy_ref_semantics(
        self,
        mock_resolve,
        mock_skill_md,
        mock_tree,
        mock_scan,
        mock_personal_download,
    ):
        from app.services.github_import_service import fetch_remote_skill_package

        mock_skill_md.return_value = _SKILL_MD
        mock_tree.return_value = [
            {"path": "SKILL.md", "full_path": "skills/demo/SKILL.md", "type": "blob", "size": 100},
        ]
        mock_scan.return_value = CompatibilityReport(status="compatible")

        result = fetch_remote_skill_package(
            RemoteSkillSource(
                owner="org",
                repo="repo",
                requested_ref="v1.0.0",
                skill_path="skills/demo",
                requested_ref_is_pinned=True,
            ),
            personal_import=False,
        )

        self.assertEqual(result.resolved_ref, "v1.0.0")
        mock_resolve.assert_not_called()
        mock_skill_md.assert_called_once_with("org", "repo", "v1.0.0", "skills/demo/SKILL.md")
        mock_personal_download.assert_not_called()

    @patch("app.services.github_import_service.scan_bundle")
    @patch("app.services.github_import_service._download_file_raw")
    @patch("app.services.github_import_service._get_skill_dir_tree")
    @patch("app.services.github_import_service._download_skill_md")
    @patch("app.services.github_import_service._resolve_ref_sha")
    def test_fetch_returns_pinned_files_manifest_and_compatibility_without_db(
        self,
        mock_resolve,
        mock_skill_md,
        mock_tree,
        mock_file,
        mock_scan,
    ):
        from app.services.github_import_service import fetch_remote_skill_package

        mock_resolve.return_value = "a" * 40
        mock_skill_md.return_value = _SKILL_MD
        mock_tree.return_value = [
            {"path": "SKILL.md", "full_path": "skills/demo/SKILL.md", "type": "blob", "size": 100},
            {"path": "references/info.md", "full_path": "skills/demo/references/info.md", "type": "blob", "size": 4},
        ]
        mock_file.return_value = b"info"
        mock_scan.return_value = CompatibilityReport(status="compatible_with_warnings", notes=["review"])

        result = fetch_remote_skill_package(
            RemoteSkillSource(
                owner="org",
                repo="repo",
                requested_ref="main",
                skill_path="skills/demo",
            )
        )

        self.assertEqual(result.resolved_ref, "a" * 40)
        self.assertEqual(result.canonical_source_ref, f"github:org/repo:skills/demo@{'a' * 40}")
        self.assertEqual(result.file_map["references/info.md"], b"info")
        self.assertEqual(result.compatibility_report.status, "compatible_with_warnings")
        self.assertFalse(hasattr(result, "listing_id"))

    @patch("app.services.github_import_service._download_remote_file_map")
    @patch("app.services.github_import_service.scan_bundle")
    @patch("app.services.github_import_service._get_skill_dir_tree")
    @patch("app.services.github_import_service._download_skill_md")
    @patch("app.services.github_import_service._resolve_ref_sha")
    def test_personal_tag_ref_resolves_to_immutable_commit(
        self,
        mock_resolve,
        mock_skill_md,
        mock_tree,
        mock_scan,
        mock_download,
    ):
        from app.services.github_import_service import fetch_remote_skill_package

        resolved_sha = "b" * 40
        mock_resolve.return_value = resolved_sha
        mock_skill_md.return_value = _SKILL_MD
        mock_tree.return_value = [
            {"path": "SKILL.md", "full_path": "skills/demo/SKILL.md", "type": "blob", "size": 100},
        ]
        mock_download.return_value = {"SKILL.md": _SKILL_MD.encode("utf-8")}
        mock_scan.return_value = CompatibilityReport(status="compatible")

        result = fetch_remote_skill_package(
            RemoteSkillSource(
                owner="org",
                repo="repo",
                requested_ref="v1.2.0",
                skill_path="skills/demo",
            )
        )

        self.assertEqual(result.resolved_ref, resolved_sha)
        self.assertEqual(result.source_branch, "v1.2.0")
        mock_resolve.assert_called_once_with("org", "repo", "v1.2.0")
        mock_skill_md.assert_called_once_with("org", "repo", resolved_sha, "skills/demo/SKILL.md")

    @patch("app.services.github_import_service._github_get")
    def test_ref_resolver_uses_commit_endpoint_for_tags(self, mock_get):
        from app.services.github_import_service import _resolve_ref_sha

        mock_get.return_value = {"sha": "c" * 40}

        self.assertEqual(_resolve_ref_sha("org", "repo", "release/v1.2.0"), "c" * 40)
        mock_get.assert_called_once_with(
            "https://api.github.com/repos/org/repo/commits/release%2Fv1.2.0"
        )

    @patch("app.services.github_import_service.socket.getaddrinfo")
    def test_private_loopback_linklocal_reserved_and_multicast_dns_are_rejected(self, mock_dns):
        from app.services.github_import_service import _assert_public_github_api_url

        for address in ("10.0.0.1", "127.0.0.1", "169.254.10.1", "240.0.0.1", "224.0.0.1"):
            mock_dns.return_value = [(2, 1, 6, "", (address, 443))]
            with self.subTest(address=address), self.assertRaises(ValueError):
                _assert_public_github_api_url("https://api.github.com/repos/org/repo")

    @patch("app.services.github_import_service.socket.getaddrinfo")
    @patch("app.services.github_import_service.httpx.stream")
    def test_redirect_is_revalidated_and_cross_domain_is_rejected(self, mock_stream, mock_dns):
        from app.services.github_import_service import _github_get

        response = MagicMock(status_code=302, headers={"location": "https://example.com/private"})
        mock_stream.return_value.__enter__.return_value = response
        mock_dns.return_value = [(2, 1, 6, "", ("140.82.112.6", 443))]
        with self.assertRaisesRegex(ValueError, "unsupported github api host"):
            _github_get("https://api.github.com/repos/org/repo", retries=1)

    @patch("app.services.github_import_service.socket.getaddrinfo")
    @patch("app.services.github_import_service.httpx.stream")
    def test_redirect_hop_limit_is_enforced(self, mock_stream, mock_dns):
        from app.services.github_import_service import _github_get

        contexts = []
        for index in range(6):
            response = MagicMock(
                status_code=302,
                headers={"location": f"/repos/org/repo?hop={index + 1}"},
            )
            context = MagicMock()
            context.__enter__.return_value = response
            contexts.append(context)
        mock_stream.side_effect = contexts
        mock_dns.return_value = [(2, 1, 6, "", ("140.82.112.6", 443))]
        with self.assertRaisesRegex(ValueError, "redirect limit"):
            _github_get("https://api.github.com/repos/org/repo", retries=1)

    def test_remote_file_map_rejects_missing_entrypoint_and_declared_oversize(self):
        from app.services.github_import_service import _download_remote_file_map

        with self.assertRaisesRegex(ValueError, "missing SKILL.md"):
            _download_remote_file_map(
                "org",
                "repo",
                "a" * 40,
                [{"path": "README.md", "type": "blob", "size": 10}],
                skill_md=_SKILL_MD,
            )
        with self.assertRaisesRegex(ValueError, "incompatible"):
            _download_remote_file_map(
                "org",
                "repo",
                "a" * 40,
                [
                    {"path": "SKILL.md", "type": "blob", "size": 10},
                    {
                        "path": "assets/huge.bin",
                        "full_path": "skills/demo/assets/huge.bin",
                        "type": "blob",
                        "size": 11 * 1024 * 1024,
                    },
                ],
                skill_md=_SKILL_MD,
            )


class RemoteStageTests(unittest.TestCase):
    @patch("app.services.remote_skill_package_service.get_skill_package")
    @patch("app.services.remote_skill_package_service.update_skill_package_materialization")
    @patch("app.services.remote_skill_package_service.persist_skill_package_files")
    @patch("app.services.remote_skill_package_service.create_skill_package", return_value="pkg-1")
    @patch("app.services.remote_skill_package_service.find_personal_package_by_canonical_source", return_value=None)
    @patch("app.services.remote_skill_package_service.execute")
    @patch("app.services.remote_skill_package_service.fetch_remote_skill_package")
    @patch("app.services.remote_skill_package_service.parse_supported_remote_source")
    def test_stage_fetches_before_lock_and_creates_only_owner_package(
        self,
        mock_parse,
        mock_fetch,
        mock_execute,
        _mock_find,
        mock_create,
        mock_persist,
        _mock_update,
        mock_get,
    ):
        from app.services.remote_skill_package_service import stage_remote_skill_package

        order: list[str] = []
        mock_parse.return_value = RemoteSkillSource("org", "repo", "main", "skills/demo")
        mock_fetch.side_effect = lambda _source: order.append("fetch") or _bundle()
        mock_execute.side_effect = lambda *_args, **_kwargs: order.append("lock")
        mock_persist.return_value = Path("/safe/package/bundle")
        mock_get.return_value = {
            "package_id": "pkg-1",
            "owner_user_id": "member-1",
            "source_type": "remote_personal",
            "pack_format": "skill_md",
            "compatibility_status": "compatible",
        }

        result = stage_remote_skill_package(
            MagicMock(), owner_user_id="member-1", source_url="https://github.com/org/repo"
        )

        self.assertEqual(order[:2], ["fetch", "lock"])
        self.assertEqual(result["package_id"], "pkg-1")
        self.assertFalse(result["already_staged"])
        self.assertEqual(mock_create.call_args.kwargs["owner_user_id"], "member-1")
        self.assertEqual(mock_create.call_args.kwargs["source_type"], "remote_personal")
        self.assertIsNone(mock_create.call_args.kwargs.get("materialized_skill_id"))

    @patch("app.services.remote_skill_package_service.create_skill_package")
    @patch("app.services.remote_skill_package_service.find_personal_package_by_canonical_source")
    @patch("app.services.remote_skill_package_service.execute")
    @patch("app.services.remote_skill_package_service.fetch_remote_skill_package", return_value=_bundle())
    @patch("app.services.remote_skill_package_service.parse_supported_remote_source")
    def test_duplicate_stage_returns_same_receipt(
        self, mock_parse, _mock_fetch, _mock_execute, mock_find, mock_create
    ):
        from app.services.remote_skill_package_service import stage_remote_skill_package

        mock_parse.return_value = RemoteSkillSource("org", "repo", "main", "skills/demo")
        mock_find.return_value = {
            "package_id": "pkg-existing",
            "pack_format": "skill_md",
            "compatibility_status": "compatible",
        }
        result = stage_remote_skill_package(
            MagicMock(), owner_user_id="member-1", source_url="https://github.com/org/repo"
        )
        self.assertEqual(result["package_id"], "pkg-existing")
        self.assertTrue(result["already_staged"])
        mock_create.assert_not_called()

    @patch("app.services.remote_skill_package_service.execute")
    @patch("app.services.remote_skill_package_service.fetch_remote_skill_package", side_effect=ValueError("network failed"))
    @patch("app.services.remote_skill_package_service.parse_supported_remote_source")
    def test_network_failure_happens_before_database_lock(self, mock_parse, _mock_fetch, mock_execute):
        from app.services.remote_skill_package_service import stage_remote_skill_package

        mock_parse.return_value = RemoteSkillSource("org", "repo", "main", "skills/demo")
        with self.assertRaisesRegex(ValueError, "network failed"):
            stage_remote_skill_package(
                MagicMock(), owner_user_id="member-1", source_url="https://github.com/org/repo"
            )
        mock_execute.assert_not_called()


class RemotePackageApiTests(unittest.TestCase):
    def setUp(self):
        from app.api.deps import get_current_user, get_db
        from app.schemas.auth import CurrentUser

        self.client = TestClient(app, raise_server_exceptions=False)
        app.dependency_overrides[get_db] = lambda: MagicMock()
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            user_id="member-1", role="member", display_name="Member", auth_method="test"
        )

    def tearDown(self):
        app.dependency_overrides.clear()

    @patch("app.api.v1.skills.stage_remote_skill_package")
    def test_member_can_stage_remote_personal_package(self, mock_stage):
        mock_stage.return_value = {"package_id": "pkg-1", "already_staged": False}
        response = self.client.post(
            "/api/v1/skills/packages/import-remote",
            json={"url": "https://github.com/org/repo"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["package_id"], "pkg-1")
        self.assertEqual(mock_stage.call_args.kwargs["owner_user_id"], "member-1")

    def test_viewer_cannot_stage_remote_package(self):
        from app.api.deps import get_current_user
        from app.schemas.auth import CurrentUser

        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            user_id="viewer-1", role="viewer", display_name="Viewer", auth_method="test"
        )
        response = self.client.post(
            "/api/v1/skills/packages/import-remote",
            json={"url": "https://github.com/org/repo"},
        )
        self.assertEqual(response.status_code, 403)


class WorkflowPackageMaterializationTests(unittest.TestCase):
    @patch("app.services.local_skill_package_service.update_skill_package_materialization")
    @patch("app.services.local_skill_package_service.execute")
    @patch("app.services.local_skill_package_service.get_skill_package")
    @patch("app.services.general_authoring_service.create_personal_workflow_v2_draft")
    def test_workflow_v2_package_creates_one_unpublished_personal_workflow(
        self, mock_create_workflow, mock_get, mock_execute, mock_update
    ):
        from app.services.local_skill_package_service import materialize_local_skill_package

        definition = {"format": "general_workflow_v2", "nodes": [], "edges": []}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "workflow").mkdir()
            (root / "SKILL.md").write_text(_SKILL_MD, encoding="utf-8")
            (root / "workflow" / "definition.json").write_text(json.dumps(definition), encoding="utf-8")
            (root / "skill.pkg.json").write_text(
                json.dumps({
                    "pack_format": "general_workflow_v2",
                    "workflow_definition_path": "workflow/definition.json",
                    "skill_name": "Imported Workflow",
                }),
                encoding="utf-8",
            )
            mock_get.side_effect = [
                {
                    "package_id": "pkg-wf",
                    "bundle_root_path": str(root),
                    "pack_format": "general_workflow_v2",
                    "compatibility_status": "compatible",
                    "compatibility_report": {},
                    "manifest": {},
                    "materialized_skill_id": None,
                    "materialized_version_id": None,
                    "source_ref": "canonical-ref",
                },
                {"package_id": "pkg-wf", "materialized_skill_id": "wf-1", "materialized_version_id": "v-1"},
            ]
            mock_create_workflow.return_value = {"skill_id": "wf-1", "version_id": "v-1"}

            result = materialize_local_skill_package(
                MagicMock(), package_id="pkg-wf", owner_user_id="member-1", is_admin=False
            )

        self.assertEqual(result["ability_kind"], "workflow")
        self.assertEqual(mock_create_workflow.call_args.kwargs["user_id"], "member-1")
        self.assertEqual(mock_create_workflow.call_args.kwargs["workflow_definition"], definition)
        self.assertIn("UPDATE skill_versions", mock_execute.call_args.args[1])
        mock_update.assert_called_once_with(
            unittest.mock.ANY,
            "pkg-wf",
            materialized_skill_id="wf-1",
            materialized_version_id="v-1",
            import_status="materialized",
        )


if __name__ == "__main__":
    unittest.main()
