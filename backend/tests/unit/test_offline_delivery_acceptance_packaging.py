from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]


def _read(path: str) -> str:
    return (REPO_ROOT / path).read_text(encoding="utf-8")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class OfflineDeliveryAcceptancePackagingTests(unittest.TestCase):
    def test_release_packaging_includes_acceptance_and_business_regression_assets(self) -> None:
        build = _read("scripts/build.sh")

        for script in (
            "init_qdrant.py",
            "run_yibao_appeal_regression.py",
            "check_retrieval_index_integrity.py",
            "report_effective_offline_config.py",
            "report_external_api_readiness.py",
            "external_api_smoke.py",
        ):
            with self.subTest(script=script):
                self.assertIn(script, build)

        self.assertIn("tasks/regression/yibao-appeal", build)
        self.assertIn("backend/app/data/skill_templates/yibao_appeal/scripts", build)
        self.assertIn("backend/tests/skill_templates/yibao_audit", build)

    def test_delivery_prepare_includes_acceptance_harness_entrypoint(self) -> None:
        prepare = _read("scripts/prepare_hospital_offline_delivery.sh")

        self.assertIn("hospital-offline-acceptance-harness.sh", prepare)
        self.assertIn("acceptance-harness.sh", prepare)
        self.assertIn('exec "$DIR/scripts/hospital-offline-acceptance-harness.sh" "$@"', prepare)
        self.assertIn('"scripts/hospital-offline-acceptance-harness.sh"', prepare)

    def test_hospital_env_example_defaults_to_27b_only_legacy_task_routing(self) -> None:
        prepare = _read("scripts/prepare_hospital_offline_delivery.sh")

        self.assertIn("LLM_MODEL_NAME=Qwen3.6-27B", prepare)
        self.assertIn("LLM_FORCE_DEFAULT_MODEL_FOR_TASKS=true", prepare)
        self.assertIn("CHAT_AVAILABLE_MODELS=Qwen3.6-27B", prepare)

    def test_validate_delivery_fails_when_release_payload_is_missing_required_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_minimal_delivery(root, missing_release_payload={"scripts/init_qdrant.py"})

            result = subprocess.run(
                [
                    str(REPO_ROOT / "scripts/validate_offline_delivery_dir.sh"),
                    "--delivery-dir",
                    str(root),
                    "--report-dir",
                    str(root / "reports"),
                    "--allow-unprovable-release",
                ],
                cwd=REPO_ROOT,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )

            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            payload = json.loads(result.stdout[result.stdout.find("{") :])
            self.assertFalse(payload["ok"])
            self.assertIn(
                "release package missing required payload file: scripts/init_qdrant.py",
                payload["blockers"],
            )

    def test_validate_delivery_accepts_complete_release_payload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_minimal_delivery(root, missing_release_payload=set())

            result = subprocess.run(
                [
                    str(REPO_ROOT / "scripts/validate_offline_delivery_dir.sh"),
                    "--delivery-dir",
                    str(root),
                    "--report-dir",
                    str(root / "reports"),
                    "--allow-unprovable-release",
                ],
                cwd=REPO_ROOT,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            payload = json.loads(result.stdout[result.stdout.find("{") :])
            self.assertTrue(payload["ok"], payload)

    def test_acceptance_harness_static_mode_writes_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_minimal_delivery(root, missing_release_payload=set())
            self._install_real_acceptance_harness(root)
            (root / "hospital.env").write_text("STORAGE_HOST_PATH=\n", encoding="utf-8")

            result = subprocess.run(
                [
                    str(root / "scripts/hospital-offline-acceptance-harness.sh"),
                    "--delivery-dir",
                    str(root),
                    "--env",
                    str(root / "hospital.env"),
                    "--report-dir",
                    str(root / "reports"),
                ],
                cwd=REPO_ROOT,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )

            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            reports = sorted((root / "reports").glob("offline-acceptance-report-*.json"))
            self.assertTrue(reports, result.stdout + result.stderr)
            payload = json.loads(reports[-1].read_text(encoding="utf-8"))
            self.assertEqual(payload["schema_version"], "offline-acceptance-report/v1")
            self.assertEqual(payload["mode"], "static")
            self.assertTrue(payload["ok"], payload)
            self.assertEqual(
                [check["id"] for check in payload["checks"]],
                ["validate_delivery_dir", "check_env"],
            )

    def test_autosigned_scope_audit_is_rejected_outside_acceptance_harness_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            audit = Path(tmp) / "scope-audit.json"
            audit.write_text(
                json.dumps(
                    {
                        "schema_version": "runtime-seed-replace-scope-audit/v1",
                        "created_at": "2026-06-17T00:00:00+00:00",
                        "seed_package_sha256": "abc123",
                        "ok": True,
                        "requires_manual_confirmation": True,
                        "manual_confirmation": {
                            "accepted": True,
                            "confirmed_by": "offline-acceptance-harness dedicated validation machine",
                            "autosigned_validation_only": True,
                        },
                    },
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )

            base_cmd = [
                "python3",
                str(REPO_ROOT / "scripts/lib/import_seed_checks.py"),
                "verify-scope-audit",
                "--audit",
                str(audit),
                "--seed-sha",
                "abc123",
                "--require-signoff",
            ]
            blocked = subprocess.run(
                base_cmd,
                cwd=REPO_ROOT,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            self.assertNotEqual(blocked.returncode, 0, blocked.stdout + blocked.stderr)
            blocked_payload = json.loads(blocked.stdout)
            self.assertIn("autosigned_validation_only=true", "\n".join(blocked_payload["errors"]))

            allowed_env = os.environ.copy()
            allowed_env["OFFLINE_ACCEPTANCE_AUTOSIGN_OK"] = "1"
            allowed = subprocess.run(
                base_cmd,
                cwd=REPO_ROOT,
                env=allowed_env,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            self.assertEqual(allowed.returncode, 0, allowed.stdout + allowed.stderr)
            self.assertTrue(json.loads(allowed.stdout)["ok"])

    def _write_minimal_delivery(self, root: Path, *, missing_release_payload: set[str]) -> None:
        release = root / "medai-release-test.tar.gz"
        seed = root / "runtime-seed-test.tar.gz"
        self._write_release_tar(release, missing=missing_release_payload)
        seed.write_bytes(b"seed\n")

        for rel in (
            "check-env.sh",
            "install.sh",
            "import-seed.sh",
            "verify.sh",
            "acceptance-harness.sh",
            "validate_offline_delivery_dir.sh",
            "scripts/hospital-offline-install.sh",
            "scripts/hospital-offline-check-env.sh",
            "scripts/hospital-offline-import-seed.sh",
            "scripts/hospital-offline-verify.sh",
            "scripts/hospital-offline-acceptance-harness.sh",
            "scripts/report_external_api_readiness.py",
            "scripts/external_api_smoke.py",
        ):
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            path.chmod(0o755)
        for rel in (
            "scripts/lib/offline-report.sh",
            "scripts/lib/import_seed_checks.py",
            "scripts/lib/merge_hospital_env.py",
            "scripts/lib/deployment_profile.py",
            "scripts/ops/kb_package.py",
            "scripts/active_kb_snapshot.py",
            "README.md",
            "hospital.env.example",
        ):
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("placeholder\n", encoding="utf-8")

        # The validator loads the same trusted helper shipped by the packager.
        (root / "scripts/lib/deployment_profile.py").write_text(
            (REPO_ROOT / "scripts/lib/deployment_profile.py").read_text(encoding="utf-8"), encoding="utf-8"
        )

        manifest = {
            "schema_version": "hospital-offline-delivery/v1",
            "application": {
                "release_package": release.name,
                "release_sha256": _sha256(release),
                "release_git_sha": None,
            },
            "runtime_seed": {
                "seed_package": seed.name,
                "seed_sha256": _sha256(seed),
            },
            "deployment_profile": {
                "profile_id": "test",
                "skills": [], "external_skills": [],
            },
            "expected_external_skill_ids": [],
            "scripts_included": [
                "check-env.sh",
                "install.sh",
                "import-seed.sh",
                "verify.sh",
                "acceptance-harness.sh",
                "validate_offline_delivery_dir.sh",
            ],
            "docs_included": ["README.md"],
        }
        (root / "DEPLOYMENT_MANIFEST.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def _write_release_tar(self, path: Path, *, missing: set[str]) -> None:
        required = [
            "RELEASE.json",
            "docker-compose.prod.yml",
            ".env.production.template",
            "scripts/deploy.sh",
            "scripts/backup.sh",
            "scripts/restore.sh",
            "scripts/import_seed.py",
            "scripts/reindex_kb.py",
            "scripts/init_qdrant.py",
            "scripts/check_retrieval_index_integrity.py",
            "scripts/report_effective_offline_config.py",
            "scripts/report_external_api_readiness.py",
            "scripts/external_api_smoke.py",
            "scripts/run_yibao_appeal_regression.py",
            "tasks/regression/yibao-appeal/golden-assertions-v1.json",
            "backend/app/data/skill_templates/yibao_appeal/scripts/assemble_external_result.py",
            "backend/app/data/skill_templates/yibao_appeal/scripts/reconcile.py",
            "backend/tests/skill_templates/yibao_audit/fixtures.py",
        ]
        with tempfile.TemporaryDirectory() as tmp:
            staging = Path(tmp) / "medai-release-test"
            for rel in required:
                if rel in missing:
                    continue
                target = staging / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(f"{rel}\n", encoding="utf-8")
            with tarfile.open(path, "w:gz") as tar:
                tar.add(staging, arcname=staging.name)

    def _install_real_acceptance_harness(self, root: Path) -> None:
        harness = root / "scripts/hospital-offline-acceptance-harness.sh"
        harness.write_text(
            (REPO_ROOT / "scripts/hospital-offline-acceptance-harness.sh").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        harness.chmod(0o755)
        offline_report = root / "scripts/lib/offline-report.sh"
        offline_report.write_text(
            (REPO_ROOT / "scripts/lib/offline-report.sh").read_text(encoding="utf-8"),
            encoding="utf-8",
        )


if __name__ == "__main__":
    unittest.main()
