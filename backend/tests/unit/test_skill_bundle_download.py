"""Exact directory download: original bytes, historical version and closed ACL."""
from tests.support import test_env  # noqa: F401
from dataclasses import replace
import io
import json
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.deps import get_current_user, get_db
from app.api.v1 import skills as routes
from app.core.config import get_settings
from app.core.database import get_conn
from app.schemas.auth import CurrentUser
from app.services import content_release_service as service, skill_snapshot_service
from app.services.content_release_contract import ContentReleaseError, sha256_uri
from tests.unit import test_content_release_general_export as fixtures
import zipfile


BUNDLE = {"SKILL.md": b"---\r\nname: original\r\n---\r\n",
          "references/nested/guide.md": "原文\r\n".encode(),
          "assets/fixture.bin": b"\x00\xff\x80\r\n", "scripts/run.py": b"print('original')\n",
          "manifest.json": b"original user manifest"}


class BundleDownloadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        settings = replace(get_settings(), storage_root=Path(self.temp.name))
        for owner in (service, skill_snapshot_service):
            p = patch.object(owner, "get_settings", return_value=settings)
            p.start(); self.addCleanup(p.stop)
        self.skill, self.version = fixtures.rows("deep_agent")
        self.skill.update(owner_user_id="owner", execution_profile="general_flexible")
        self.directory = fixtures.snapshot(settings.storage_root, self.skill, self.version, BUNDLE)
        self.conn = MagicMock()
        p = patch.object(service, "fetch_one", return_value={"skill": self.skill, "version": self.version})
        self.fetch = p.start(); self.addCleanup(p.stop)
        self.app = FastAPI(); self.app.include_router(routes.router, prefix="/api/v1")
        self.app.dependency_overrides[get_db] = lambda: self.conn
        self.user = CurrentUser(user_id="owner", role="member", display_name="Owner", auth_method="test")
        self.app.dependency_overrides[get_current_user] = lambda: self.user
        self.client = TestClient(self.app)
        p = patch.object(routes, "get_skill_detail", return_value=self.skill)
        p.start(); self.addCleanup(p.stop)
        self.url = f'/api/v1/skills/{self.skill["skill_id"]}/versions/{self.version["skill_version_id"]}/bundle-download'

    def download(self):
        return service.download_general_skill_bundle(self.conn, self.skill["skill_id"], self.version["skill_version_id"])

    def test_binary_and_all_original_paths_roundtrip_manifest_and_hash(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200, response.text if response.status_code != 200 else "")
        self.assertEqual(response.headers["x-skill-bundle-hash"], sha256_uri(response.content))
        self.assertEqual(response.headers["content-type"], "application/zip")
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            self.assertEqual(set(archive.namelist()), {"bundle/" + p for p in BUNDLE} | {"manifest.json", "manifest.sha256"})
            for path, data in BUNDLE.items(): self.assertEqual(archive.read("bundle/" + path), data)
            manifest = json.loads(archive.read("manifest.json"))
            self.assertEqual(manifest["skill_version_id"], self.version["skill_version_id"])
            for entry in manifest["files"]:
                self.assertEqual(entry["size_bytes"], len(archive.read(entry["path"])))
                self.assertEqual(entry["sha256"], sha256_uri(archive.read(entry["path"])))
            self.assertEqual(archive.read("manifest.sha256").decode().split()[0], sha256_uri(archive.read("manifest.json"))[7:])
        self.assertEqual(self.download()[0], response.content)
        self.conn.execute.assert_not_called()

    def test_historical_publish_not_current_pointer_and_no_live_bundle_fallback(self):
        self.version.update(is_published=0, bundle_root_path="/nonexistent/latest")
        data, _ = self.download()
        self.assertEqual(self.fetch.call_args.args[2], (self.skill["skill_id"], self.version["skill_version_id"]))
        self.assertNotIn("is_published", self.fetch.call_args.args[1])
        with zipfile.ZipFile(io.BytesIO(data)) as archive: self.assertEqual(archive.read("bundle/SKILL.md"), BUNDLE["SKILL.md"])

    def test_shared_viewer_and_other_owner_rejected_before_snapshot_read(self):
        self.skill["visibility_scope"] = "shared"
        for role in ("viewer", "member"):
            self.user = CurrentUser(user_id="other", role=role, display_name="Other", auth_method="test")
            with patch.object(service, "_read_general_snapshot") as reader:
                self.assertEqual(self.client.get(self.url).status_code, 403)
                reader.assert_not_called()

    def test_admin_keeps_existing_export_permission(self):
        self.user = CurrentUser(user_id="admin", role="admin", display_name="Admin", auth_method="test")
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_missing_and_tampered_files_rejected_without_partial_zip(self):
        target = self.directory / "bundle/assets/fixture.bin"
        for broken in (None, b"\x00\xfe\x80\r\n", b"short"):
            if broken is None: target.unlink()
            else: target.write_bytes(broken)
            self.assertEqual(self.client.get(self.url).status_code, 409)
        target.write_bytes(BUNDLE["assets/fixture.bin"])
        (self.directory / "bundle/assets/undeclared.bin").write_bytes(b"extra")
        self.assertEqual(self.client.get(self.url).status_code, 409)

    def test_missing_snapshot_no_bundle_and_wrong_version_rejected(self):
        self.fetch.return_value = None
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.fetch.return_value = {"skill": self.skill, "version": self.version}
        manifest = self.directory / "manifest.json"
        original = manifest.read_bytes(); manifest.unlink()
        self.assertEqual(self.client.get(self.url).status_code, 409)
        manifest.write_bytes(original)
        self.version["snapshot_digest"] = "sha256:" + "0" * 64
        self.assertEqual(self.client.get(self.url).status_code, 409)
        fixtures.snapshot(Path(self.temp.name), self.skill, self.version, {})
        # Remove the original bundle to match the new empty inventory.
        import shutil
        shutil.rmtree(self.directory / "bundle")
        with self.assertRaises(ContentReleaseError) as exc: self.download()
        self.assertEqual(exc.exception.code, "general_skill_bundle_required")

    def test_workflow_and_clinical_families_are_outside_directory_download(self):
        for key, value in (("execution_profile", "medical_strict"), ("runtime_mode", "workflow")):
            row = self.skill if key == "execution_profile" else self.version
            old = row[key]; row[key] = value
            self.assertEqual(self.client.get(self.url).status_code, 409)
            row[key] = old


class BundleDownloadPGTests(unittest.TestCase):
    def test_exact_version_survives_new_publish_with_original_binary(self):
        from psycopg import sql
        with get_conn() as conn:
            conn.execute("SAVEPOINT bundle_download_fixture")
            try:
                skill, version = fixtures.rows("deep_agent")
                uid = uuid.uuid4().hex
                skill.update(skill_id=uid, skill_code="bundle_" + uid, execution_profile="general_flexible", status="published", created_at="now", updated_at="now")
                version.update(skill_id=uid, skill_version_id=uid + "old", is_published=0, created_at="old")
                fixtures.snapshot(get_settings().storage_root, skill, version, BUNDLE)
                latest = dict(version, skill_version_id=uid + "new", is_published=1, created_at="new")
                fixtures.snapshot(get_settings().storage_root, skill, latest, {"SKILL.md": b"newest"})
                for table, row in (("skills", skill), ("skill_versions", version), ("skill_versions", latest)):
                    conn.execute(sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(sql.Identifier(table),
                        sql.SQL(",").join(map(sql.Identifier, row)), sql.SQL(",").join(sql.Placeholder() for _ in row)), tuple(row.values()))
                data, _ = service.download_general_skill_bundle(conn, uid, version["skill_version_id"])
                with zipfile.ZipFile(io.BytesIO(data)) as archive:
                    self.assertEqual(archive.read("bundle/SKILL.md"), BUNDLE["SKILL.md"])
                    self.assertEqual(archive.read("bundle/assets/fixture.bin"), BUNDLE["assets/fixture.bin"])
                    self.assertEqual(json.loads(archive.read("manifest.json"))["skill_version_id"], version["skill_version_id"])
                with self.assertRaises(ContentReleaseError): service.download_general_skill_bundle(conn, uid + "wrong", version["skill_version_id"])
            finally:
                conn.execute("ROLLBACK TO SAVEPOINT bundle_download_fixture")
