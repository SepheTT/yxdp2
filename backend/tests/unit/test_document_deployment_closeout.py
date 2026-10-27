"""Local deployment wiring checks; no Docker daemon, DB, service or model calls.

Execute the repository's individual shell functions with command boundaries
stubbed. Compose tests resolve real configuration with a clean synthetic env;
they do not claim a built image or a deployed worker has been verified.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[3]
WORKER = "document-distillation-worker"
PUBLIC_FLAGS = (
    "NEXT_PUBLIC_DEFAULT_AGENT_COMPOSABLE_QFO_ENABLED",
    "NEXT_PUBLIC_DOCUMENT_SOURCE_QUOTE_EXPERIMENT_ENABLED",
    "NEXT_PUBLIC_MEDICAL_KB_DOCTOR_TEST_ENABLED",
)
BACKEND_DEFAULTS = {
    "DEFAULT_AGENT_COMPOSABLE_QFO_ENABLED": "false",
    "DOCUMENT_SOURCE_QUOTE_EXPERIMENT_ENABLED": "false",
    "DOCUMENT_SOURCE_QUOTE_RESOURCE_POLICY": "bounded",
    "DOCUMENT_SOURCE_QUOTE_RETRIEVAL_STRATEGY": "lexical_only",
    "DOCUMENT_SOURCE_QUOTE_SEMANTIC_EXTERNAL_AUTHORIZED": "false",
    "KNOWLEDGE_DOCUMENT_VISUAL_POLICY": "disabled",
    "KNOWLEDGE_DOCUMENT_VISUAL_MODE": "off",
    "KNOWLEDGE_DOCUMENT_TABLE_CANDIDATE_ISOLATION_MODE": "shadow",
    "DOCUMENT_DISTILLATION_RUNTIME_ID": "",
    "DOCUMENT_DISTILLATION_PROCESS_IDENTITY_DIR": "/data/storage/dev-processes/document-distillation",
    "DOCUMENT_DISTILLATION_WORKER_TIMEOUT_SECONDS": "3600",
}


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def shell_function(path: str, name: str) -> str:
    match = re.search(rf"(?ms)^{name}\(\) \{{\n.*?^\}}", read(path))
    if match is None:
        raise AssertionError(f"Missing shell function {path}:{name}")
    return match.group(0)


def run_shell(script: str, **env: str) -> subprocess.CompletedProcess:
    helpers = '''
env_true() { [[ "${1:-false}" == "true" ]]; }
agent_runtime_enabled() { return 1; }
log() { :; }
warn() { :; }
die() { printf '%s\\n' "$*" >&2; exit 1; }
'''
    return subprocess.run(
        ["bash", "-c", "set -eu\n" + helpers + script], cwd=ROOT,
        env={"PATH": os.environ["PATH"], **env}, capture_output=True,
        text=True, timeout=10, check=False,
    )


class DocumentDeploymentCloseoutTests(unittest.TestCase):
    def test_prod_postgres_carries_memory_settings(self) -> None:
        compose = read("docker-compose.prod.yml")
        postgres = compose.split("  postgres:\n", 1)[1].split("\n  redis:\n", 1)[0]
        self.assertIn(
            'command: ["postgres", "-c", "shared_buffers=4GB", "-c", "effective_cache_size=4GB"]',
            postgres,
        )

    def test_postgres_memory_gates_reject_mismatch_pending_restart_and_query_failure(self) -> None:
        valid = "effective_cache_size|524288|8kB|f|t\nshared_buffers|524288|8kB|f|t"
        cases = [
            (valid, 0, True),
            (valid.replace("shared_buffers|524288|8kB|f|t", "shared_buffers|16384|8kB|f|f"), 0, False),
            (valid.replace("effective_cache_size|524288|8kB|f|t", "effective_cache_size|16384|8kB|f|f"), 0, False),
            (valid.replace("|f|t", "|t|t"), 0, False),
            (valid.splitlines()[0], 0, False),
            ("", 0, False),
            (valid, 1, False),
        ]
        for path in ("scripts/deploy.sh", "scripts/post-deploy-check.sh"):
            for output, status, success in cases:
                with self.subTest(path=path, output=output, status=status):
                    # Execute only the check function; never load environment or start services.
                    stub = 'compose() { printf "%s\\n" "$*" >&2; printf "%s\\n" "$PG_SETTINGS_FIXTURE"; return "$PG_QUERY_STATUS"; }\n'
                    result = run_shell(stub + shell_function(path, "check_postgres_memory_settings")
                                       + "\ncheck_postgres_memory_settings",
                                       PG_SETTINGS_FIXTURE=output, PG_QUERY_STATUS=str(status))
                    self.assertEqual(success, result.returncode == 0, result.stderr)
                    self.assertIn("exec -T postgres psql -X", result.stderr)
                    self.assertIn("SELECT name, setting, unit, pending_restart", result.stderr)
                    self.assertIn("setting::bigint * pg_size_bytes(unit) = pg_size_bytes('4GB')", result.stderr)
                    if not success:
                        self.assertIn("PostgreSQL", result.stderr)

    def test_each_changed_shell_script_parses(self) -> None:
        for name in ("build", "deploy-main-fast", "deploy", "backup", "restore",
                     "healthcheck", "post-deploy-check", "smoke-test"):
            with self.subTest(script=name):
                result = subprocess.run(
                    ["bash", "-n", str(ROOT / f"scripts/{name}.sh")],
                    capture_output=True, text=True, timeout=10, check=False,
                )
                self.assertEqual(0, result.returncode, result.stderr)

    def test_lifecycle_service_lists_include_existing_document_worker(self) -> None:
        functions = {
            "scripts/deploy.sh": ("runtime_services", "application_layer_services", "expected_services"),
            "scripts/backup.sh": ("runtime_services", "application_layer_services"),
            "scripts/restore.sh": ("runtime_services", "buildable_services"),
            "scripts/healthcheck.sh": ("expected_services",),
            "scripts/post-deploy-check.sh": ("expected_services",),
            "scripts/smoke-test.sh": ("expected_services",),
        }
        for path, names in functions.items():
            for name in names:
                with self.subTest(path=path, function=name):
                    result = run_shell(shell_function(path, name) + f"\n{name}")
                    self.assertEqual(0, result.returncode, result.stderr)
                    services = result.stdout.splitlines()
                    self.assertEqual(1, services.count(WORKER))
                    self.assertIn("kb-worker", services)
                    self.assertIn("external-worker", services)
                    self.assertNotIn("agent-runtime", services)

    def test_worker_uses_existing_image_alias_in_deploy_and_restore(self) -> None:
        for path in ("scripts/deploy.sh", "scripts/restore.sh"):
            with self.subTest(path=path):
                result = run_shell(shell_function(path, "image_ref_for_service")
                                   + f"\nimage_ref_for_service {WORKER} fixture-sha")
                self.assertEqual(0, result.returncode, result.stderr)
                self.assertEqual("medai-worker:fixture-sha", result.stdout.strip())

    def test_fast_deploy_restart_sets_and_actual_dispatch_include_worker(self) -> None:
        path = "scripts/deploy-main-fast.sh"
        for name in ("add_backend_restart_set", "add_worker_restart_set", "add_all_application_services"):
            with self.subTest(function=name):
                script = """
RESTART_SERVICES=()
add_restart_service() { RESTART_SERVICES+=("$1"); }
service_enabled() { return 0; }
compose() { printf 'compose %s\\n' "$*"; }
wait_for_service() { :; }
agent_runtime_bootstrap_schema() { :; }
verify_agent_runtime_container_contract() { :; }
verify_agent_runtime_topology() { :; }
""" + shell_function(path, name) + "\n" + shell_function(path, "restart_services")
                result = run_shell(script + f"\n{name}\nrestart_services")
                self.assertEqual(0, result.returncode, result.stderr)
                self.assertEqual(1, result.stdout.splitlines().count(
                    f"compose up -d --force-recreate {WORKER}"))

    def test_post_deploy_check_rejects_nonrunning_document_worker(self) -> None:
        function = shell_function("scripts/post-deploy-check.sh", "assert_service_ready")
        for state in ("running", "healthy", "exited", "not_created"):
            with self.subTest(state=state):
                result = run_shell(f"service_state() {{ echo {state}; }}\n" + function
                                   + f"\nassert_service_ready {WORKER}")
                self.assertEqual(state in {"running", "healthy"}, result.returncode == 0)

    def test_frontend_flags_reach_both_actual_docker_build_commands(self) -> None:
        for path in ("scripts/build.sh", "scripts/deploy-main-fast.sh"):
            # Run the actual frontend build command only, never the build script's
            # main function (which would build images and invoke runtime tests).
            command = re.search(
                r'(?m)^  docker build[^\n]*"medai-frontend:[^\n]*\\\n'
                r'(?:[^\n]*\\\n)*[^\n]*frontend/Dockerfile[^\n]*', read(path),
            )
            self.assertIsNotNone(command, path)
            for enabled in (None, "true", "false"):
                with self.subTest(path=path, enabled=enabled):
                    env = {} if enabled is None else {name: enabled for name in PUBLIC_FLAGS}
                    result = run_shell('docker() { printf "<%s>\\n" "$@"; }\n'
                                       + command.group(0), ROOT_DIR=str(ROOT), SOURCE_DIR=str(ROOT),
                                       SHA_SHORT="fixture", tag="fixture", OFFLINE_IMAGE_PLATFORM="linux/amd64", **env)
                    self.assertEqual(0, result.returncode, result.stderr)
                    for flag in PUBLIC_FLAGS:
                        self.assertIn(f"<{flag}={enabled or 'false'}>", result.stdout)

    def test_frontend_dockerfile_freezes_flags_before_build_without_enabling_them(self) -> None:
        dockerfile = read("frontend/Dockerfile")
        before_build = dockerfile.split("RUN npm run build", 1)[0]
        for flag in PUBLIC_FLAGS:
            self.assertIn(f"ARG {flag}=false", before_build)
            self.assertIn(f"{flag}=${flag}", before_build)
            self.assertIn(f"{flag}=false", read(".env.production.template"))

    def test_backend_image_keeps_process_tools_and_build_identity(self) -> None:
        runtime = read("backend/Dockerfile").split("# Stage 2:", 1)[1]
        self.assertIn("apt-get install -y --no-install-recommends procps lsof", runtime)
        self.assertIn("YXDP2_GIT_COMMIT=${YXDP2_GIT_COMMIT}", runtime)
        result = run_shell(shell_function("scripts/deploy-main-fast.sh", "reranker_build_args")
                           + "\nreranker_build_args", SHA_FULL="fixture-full-sha",
                           RERANKER_MODEL_REPO="fixture", RERANKER_MODEL_LOCAL_PATH="/fixture",
                           PREFETCH_RERANKER_MODEL="0")
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn("YXDP2_GIT_COMMIT=fixture-full-sha", result.stdout.splitlines())
        self.assertIn('--build-arg "YXDP2_GIT_COMMIT=$SHA_FULL"', read("scripts/build.sh"))

    def test_backup_retention_uses_mtime_and_preserves_literal_paths(self) -> None:
        function = shell_function("scripts/backup.sh", "cleanup_old_backups")
        with tempfile.TemporaryDirectory(prefix="yxdp2-backup-retention-") as tmp:
            root = Path(tmp)
            backups = root / "backups"
            backups.mkdir()
            oldest = backups / "zzz-legacy"
            middle = backups / "2025-09-01"
            newest = backups / "000 new\nbackup"
            for stamp, path in enumerate((oldest, middle, newest), start=1):
                path.mkdir()
                (path / "manifest.json").write_text("{}", encoding="utf-8")
                os.utime(path, (stamp, stamp))
            unrelated = backups / "README"
            unrelated.write_text("keep", encoding="utf-8")
            outside = root / "outside"
            outside.mkdir()
            (backups / "link").symlink_to(outside, target_is_directory=True)
            for retention in (0, 2):
                result = run_shell(function + "\ncleanup_old_backups", ROOT_DIR=tmp,
                                   RETENTION=str(retention))
                self.assertEqual(0, result.returncode, result.stderr)
                self.assertEqual(retention == 0, oldest.exists())
                self.assertTrue(middle.exists())
                self.assertTrue(newest.exists())
                self.assertTrue(outside.exists())
                self.assertTrue(unrelated.exists())

    @unittest.skipUnless(shutil.which("docker"), "Docker Compose CLI unavailable")
    def test_real_compose_resolution_defaults_and_explicit_overrides(self) -> None:
        for overrides in ({}, {
            "DOCUMENT_DISTILLATION_RUNTIME_ID": "fixture-deployment",
            "DEFAULT_AGENT_COMPOSABLE_QFO_ENABLED": "true",
            "DOCUMENT_SOURCE_QUOTE_EXPERIMENT_ENABLED": "true",
            "DOCUMENT_SOURCE_QUOTE_RETRIEVAL_STRATEGY": "existing_kb",
            "KNOWLEDGE_DOCUMENT_TABLE_CANDIDATE_ISOLATION_MODE": "active",
        }):
            with self.subTest(overrides=bool(overrides)):
                result = subprocess.run(
                    ["docker", "compose", "--env-file", "/dev/null", "-f",
                     str(ROOT / "docker-compose.prod.yml"), "--profile", "*", "config", "--format", "json"],
                    env={"PATH": os.environ["PATH"], "POSTGRES_PASSWORD": "fixture-only",
                         "REDIS_PASSWORD": "fixture-only", **overrides}, cwd=ROOT,
                    capture_output=True, text=True, timeout=20, check=False,
                )
                self.assertEqual(0, result.returncode, result.stderr)
                services = json.loads(result.stdout)["services"]
                worker = services[WORKER]
                self.assertEqual("medai-worker:latest", worker["image"])
                self.assertEqual(["python", "-m", "arq", "app.document_distillation_worker.DocumentDistillationWorkerSettings"],
                                 worker["command"])
                self.assertEqual("false", worker["environment"]["AGENT_RUNTIME_ENABLED"])
                self.assertEqual({"postgres", "redis", "qdrant", "ocr-adapter"}, set(worker["depends_on"]))
                self.assertEqual({"/data/storage", "/storage"}, {v["target"] for v in worker["volumes"]})
                for key, default in BACKEND_DEFAULTS.items():
                    self.assertEqual(overrides.get(key, default), worker["environment"][key])
                    self.assertEqual(worker["environment"][key], services["backend"]["environment"][key])
                self.assertEqual(17, len(services))


if __name__ == "__main__":
    unittest.main()
