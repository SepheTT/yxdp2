from __future__ import annotations

import hashlib
import contextlib
import io
from collections import defaultdict
from types import SimpleNamespace
from unittest.mock import MagicMock
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/lib"))
from deployment_profile import DeploymentProfileError, load_profile_from_manifest, normalize_deployment_profile


class DeploymentProfileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "DEPLOYMENT_MANIFEST.json"

    def package(self, assets=None, declarations=None):
        assets = assets if assets is not None else [
            {"asset_type": "skill", "asset_key": "skill:generic_check", "required": True},
            {"asset_type": "workflow", "asset_key": "skill:generic_batch", "required": False},
            {"asset_type": "knowledge", "asset_key": "knowledge:guide"},
        ]
        archive = self.root / "content.zip"
        with zipfile.ZipFile(archive, "w") as output:
            output.writestr("manifest.json", json.dumps({"schema_version": "yxdp2_content_release/v1", "assets": assets}))
        outer = {"content_release": {"package": archive.name, "package_sha256": hashlib.sha256(archive.read_bytes()).hexdigest()}}
        if declarations is not None:
            outer["deployment_profile"] = {"external_skills": declarations}
        self.path.write_text(json.dumps(outer))
        return outer

    def test_missing_content_does_not_restore_business_defaults(self):
        self.path.write_text(json.dumps({"deployment_profile": {"external_skills": [{"skill_code": "retired"}]}}))
        result = load_profile_from_manifest(self.path)
        self.assertEqual(result["skills"], [])
        self.assertEqual(result["external_skills"], [])
        self.assertTrue("未找到内容发布清单" in result["warnings"][0])

    def test_missing_outer_manifest_is_explicit(self):
        self.assertTrue(load_profile_from_manifest(self.path)["warnings"])

    def test_content_selects_skills_and_workflows_only(self):
        self.package()
        result = load_profile_from_manifest(self.path)
        self.assertEqual([x["skill_code"] for x in result["skills"]], ["generic_check", "generic_batch"])
        self.assertEqual([x["requiredness"] for x in result["skills"]], ["required", "optional"])
        self.assertEqual(result["external_skills"], [])
        self.assertFalse(result["warnings"])

    def test_external_ids_are_explicit_and_selected_by_content(self):
        self.package(declarations=[
            dict(skill_code="generic_check", external_skill_id="custom.api.v3", display_name="通用检查", requiredness="required"),
            dict(skill_code="removed", external_skill_id="removed.api", display_name="已删除", requiredness="required"),
        ])
        result = load_profile_from_manifest(self.path)
        self.assertEqual(result["expected_external_skill_ids"], ["custom.api.v3"])
        self.assertEqual(len(result["external_skills"]), 1)

    def test_knowledge_only_is_valid_and_explicit(self):
        self.package([dict(asset_type="knowledge", asset_key="knowledge:guide")])
        result = load_profile_from_manifest(self.path)
        self.assertEqual(result["skills"], [])
        self.assertTrue(result["warnings"])

    def test_duplicate_skill_is_rejected(self):
        self.package([dict(asset_type="skill", asset_key="skill:a")] * 2)
        with self.assertRaises(DeploymentProfileError):
            load_profile_from_manifest(self.path)

    def test_bad_asset_identity_is_rejected(self):
        self.package([dict(asset_type="skill", asset_key="other:a")])
        with self.assertRaises(DeploymentProfileError):
            load_profile_from_manifest(self.path)

    def test_required_must_be_boolean(self):
        self.package([dict(asset_type="skill", asset_key="skill:a", required="false")])
        with self.assertRaises(DeploymentProfileError):
            load_profile_from_manifest(self.path)

    def test_empty_assets_are_rejected(self):
        self.package([])
        with self.assertRaises(DeploymentProfileError):
            load_profile_from_manifest(self.path)

    def test_path_outside_delivery_is_rejected(self):
        self.path.write_text(json.dumps({"content_release": {"package": "../content.zip"}}))
        with self.assertRaises(DeploymentProfileError):
            load_profile_from_manifest(self.path)

    def test_bad_archive_is_rejected(self):
        self.package()
        (self.root / "content.zip").write_bytes(b"invalid")
        with self.assertRaises(DeploymentProfileError):
            load_profile_from_manifest(self.path)

    def test_duplicate_manifest_is_rejected(self):
        self.package()
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with zipfile.ZipFile(self.root / "content.zip", "a") as output:
                output.writestr("manifest.json", "{}")
        outer = json.loads(self.path.read_text())
        outer["content_release"].pop("package_sha256")
        self.path.write_text(json.dumps(outer))
        with self.assertRaises(DeploymentProfileError):
            load_profile_from_manifest(self.path)

    def test_empty_profile_is_valid(self):
        result = normalize_deployment_profile({"deployment_profile": {"skills": [], "external_skills": []}})
        self.assertEqual(result["expected_external_skill_ids"], [])

    def test_malformed_external_declaration_is_rejected(self):
        self.package(declarations=[dict(skill_code="generic_check")])
        with self.assertRaises(DeploymentProfileError):
            load_profile_from_manifest(self.path)

    def test_shell_content_dry_run_needs_no_environment_or_services(self):
        self.package()
        (self.root / "scripts/lib").mkdir(parents=True)
        shutil.copy(ROOT / "scripts/lib/deployment_profile.py", self.root / "scripts/lib")
        result = subprocess.run(["bash", str(ROOT / "scripts/hospital-offline-acceptance-harness.sh"),
                                 "--delivery-dir", str(self.root), "--content-manifest-only"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(len(json.loads(result.stdout)["skills"]), 2)

    def test_shell_content_dry_run_missing_manifest(self):
        (self.root / "scripts/lib").mkdir(parents=True)
        shutil.copy(ROOT / "scripts/lib/deployment_profile.py", self.root / "scripts/lib")
        result = subprocess.run(["bash", str(ROOT / "scripts/hospital-offline-acceptance-harness.sh"),
                                 "--delivery-dir", str(self.root), "--content-manifest-only"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0)
        self.assertTrue("未找到内容发布清单" in result.stdout)

    def test_regression_optional_smoke_uses_content_declarations(self):
        self.package(declarations=[dict(skill_code="generic_check", external_skill_id="custom.api.v3", display_name="通用检查", requiredness="required")])
        spec = importlib.util.spec_from_file_location("s9_regression", ROOT / "scripts/run_yibao_appeal_regression.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        args = module.parse_args(["--manifest", str(self.path), "--external-smoke"])
        # Credentials and the HTTP operation are synthetic; no environment reads.
        with patch.object(module, "_read_token", return_value="fixture"), patch.object(module, "_run_one_external_smoke", return_value={"ok": True}) as smoke:
            result = module.run_external_smoke_layer(args)
        called = [call.kwargs["external_skill_id"] for call in smoke.call_args_list]
        self.assertEqual(called, ["custom.api.v3"])
        self.assertEqual(len(result[1]["content_skills"]["skills"]), 1)
        with patch.object(module, "_read_token", return_value="fixture"), patch.object(module, "_run_one_external_smoke", return_value={"ok": False}):
            failed = module.run_external_smoke_layer(args)
        self.assertEqual(failed[0], "failed")
        self.assertTrue(failed[3])
        self.package(declarations=[dict(skill_code="generic_check", external_skill_id="custom.api.v3", display_name="通用检查", requiredness="optional")])
        with patch.object(module, "_read_token", return_value="fixture"), patch.object(module, "_run_one_external_smoke", return_value={"ok": False}):
            optional = module.run_external_smoke_layer(args)
        self.assertEqual(optional[0], "pass")
        self.assertFalse(optional[3])
        self.assertTrue(optional[2])
        with patch.object(module, "_read_token", return_value=""), patch.object(module, "_run_one_external_smoke") as smoke:
            missing = module.run_external_smoke_layer(args)
        self.assertEqual(missing[0], "skipped")
        self.assertFalse(smoke.called)

    def run_verify_skills(self, profile, rows):
        source = (ROOT / "scripts/hospital-offline-verify.sh").read_text()
        start = source.index('profile = json.loads(os.environ.get("DEPLOYMENT_PROFILE_JSON")')
        code = source[start:source.index("\nPY\n", start)]
        conn = MagicMock()
        conn.__enter__.return_value = conn
        conn.execute.return_value.fetchall.return_value = rows
        environment = defaultdict(str, DEPLOYMENT_PROFILE_JSON=json.dumps(profile))
        namespace = dict(json=json, os=SimpleNamespace(environ=environment), sys=sys,
                         psycopg=SimpleNamespace(connect=lambda *a, **k: conn), dict_row=object())
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
            try:
                exec(compile(code, "hospital-offline-verify.sh:db_skills_runtime", "exec"), namespace)
            except SystemExit as error:
                return error.code
        return 0

    def test_verify_generic_published_skill_needs_no_external_interface(self):
        self.package()
        profile = load_profile_from_manifest(self.path)
        row = dict(skill_code="generic_check", skill_status="published", skill_version_id="version",
                   is_published=1, runtime_status="ready", bundle_status="ready", external_interface_materialized=False)
        self.assertEqual(self.run_verify_skills(profile, [row]), 0)

    def test_verify_missing_required_content_skill_fails(self):
        self.package()
        self.assertEqual(self.run_verify_skills(load_profile_from_manifest(self.path), []), 1)

    def test_verify_missing_optional_content_skill_is_allowed(self):
        self.package([dict(asset_type="skill", asset_key="skill:generic_batch", required=False)])
        self.assertEqual(self.run_verify_skills(load_profile_from_manifest(self.path), []), 0)

    def test_verify_explicit_api_still_requires_interface(self):
        self.package(declarations=[dict(skill_code="generic_check", external_skill_id="custom.api.v3", display_name="通用检查", requiredness="required")])
        row = dict(skill_code="generic_check", skill_status="published", skill_version_id="version", is_published=1,
                   runtime_status="ready", bundle_status="ready", external_interface_materialized=False)
        self.assertEqual(self.run_verify_skills(load_profile_from_manifest(self.path), [row]), 1)

    def test_packager_derives_profile_from_the_shipped_content(self):
        self.package()
        (self.root / "content-release").mkdir()
        shutil.copy(self.root / "content.zip", self.root / "content-release/content.zip")
        source = (ROOT / "scripts/prepare_hospital_offline_delivery.sh").read_text()
        start = source.index("import json\n", source.index('PM_ROOT_DIR="$ROOT_DIR"'))
        code = source[start:source.index("\nPY\n", start)]
        args = ["prepare-profile", str(self.path), "release.tar.gz", "hash", "seed.tar.gz", "hash",
                "release.tar.gz", "seed.tar.gz", "content.zip", hashlib.sha256((self.root / "content.zip").read_bytes()).hexdigest(), "content.zip.sha256", "hash"]
        with patch.object(sys, "argv", args), patch.dict(__import__("os").environ, {"PM_ROOT_DIR": str(ROOT)}):
            exec(compile(code, "prepare_hospital_offline_delivery.sh:manifest", "exec"), {})
        profile = json.loads(self.path.read_text())["deployment_profile"]
        self.assertEqual([item["skill_code"] for item in profile["skills"]], ["generic_check", "generic_batch"])
        self.assertEqual(profile["external_skills"], [])
