from __future__ import annotations

from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[3]
LIB = ROOT / "scripts" / "dev" / "lib-local-stack.sh"
RUNTIME_PACKAGE = ROOT / "agent-runtime" / "package.json"
SCRIPTS = [
    LIB,
    ROOT / "scripts" / "dev" / "start-local-stack.sh",
    ROOT / "scripts" / "dev" / "status-local-stack.sh",
    ROOT / "scripts" / "dev" / "doctor-local-stack.sh",
    ROOT / "scripts" / "dev" / "stop-local-stack.sh",
    ROOT / "scripts" / "dev" / "start-backend.sh",
    ROOT / "scripts" / "dev" / "start-frontend.sh",
    ROOT / "scripts" / "dev" / "run-with-local-env.sh",
    ROOT / "scripts" / "dev" / "list-orphan-skill-sandboxes.sh",
]


class AgentRuntimeLocalStackTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="local HOME's ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "project's checkout"
        self.host_home = Path(temporary.name).resolve() / "host home"
        self.host_home.mkdir()
        self.dev = self.root / "scripts" / "dev"
        self.dev.mkdir(parents=True)
        for path in [*SCRIPTS, ROOT / "scripts/dev/with-local-home.py"]:
            shutil.copyfile(path, self.dev / path.name)
        (self.root / "backend").mkdir()
        (self.root / "agent-runtime").mkdir()
        (self.root / "frontend").mkdir()
        (self.root / "ocr-adapter").mkdir()
        (self.root / ".env").write_text("", encoding="utf-8")
        (self.root / "backend/.env").write_text("", encoding="utf-8")
        self.environment = {"PATH": os.defpath + ":/usr/local/bin:/opt/homebrew/bin",
                            "HOME": str(self.host_home)}
        self.lib = self.dev / "lib-local-stack.sh"
        self.app_home = self.root / "storage/dev-local/app-home"
        self.runtime_home = self.root / "storage/agent-runtime-home"

    def shell(self, command: str, **environment: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["/bin/bash", "--noprofile", "--norc", "-c", command],
            cwd=self.root, env={**self.environment, **environment},
            text=True, capture_output=True, check=True,
        )

    def source(self) -> str:
        return f"source {shlex.quote(str(self.lib))}\n"

    def test_shell_contract_is_valid_and_switch_defaults_to_no_start(self) -> None:
        for script in SCRIPTS:
            subprocess.run(["bash", "-n", str(script)], check=True, cwd=ROOT)
        for value, expected in (("false", "disabled"), ("true", "enabled")):
            command = (
                f"source {LIB!s}; "
                "if agent_runtime_enabled; then printf enabled; else printf disabled; fi"
            )
            environment = {**os.environ, "AGENT_RUNTIME_ENABLED": value}
            completed = subprocess.run(
                ["bash", "-c", command],
                check=True,
                cwd=ROOT,
                env=environment,
                text=True,
                capture_output=True,
            )
            self.assertEqual(completed.stdout, expected)

    def test_managed_node_order_stop_status_and_locked_toolchain_are_explicit(self) -> None:
        source = LIB.read_text(encoding="utf-8")
        self.assertIn("agent-runtime\n", source)
        self.assertIn("stop_port_listeners agent-runtime 8091", source)
        self.assertIn("for port in 3000 5432 6379 6333 8000 8090 8091", source)
        self.assertIn("resolve_agent_runtime_toolchain", source)
        self.assertIn('node_version" == "v22.19.0"', source)
        self.assertIn('npm_version" == "10.9.3"', source)
        self.assertNotIn("npx --offline", source)
        scripts = json.loads(RUNTIME_PACKAGE.read_text(encoding="utf-8"))["scripts"]
        self.assertTrue(all("npm " not in command for command in scripts.values()))
        self.assertGreaterEqual(source.count("env -i"), 2)
        runtime_exec = source[source.index("exec env -i"):source.index("dist/server.js")]
        for forbidden in (
            "AGENT_RUNTIME_GRANT_DERIVATION_KEY",
            "SETTINGS_ENCRYPTION_KEY",
            "LLM_API_KEY",
            "OPENAI_API_KEY",
        ):
            self.assertNotIn(forbidden, runtime_exec)
        for allowed in (
            "AGENT_RUNTIME_SERVICE_TOKEN",
            "AGENT_RUNTIME_PYTHON_SERVICE_TOKEN",
            "AGENT_RUNTIME_PG_DSN",
        ):
            self.assertIn(allowed, runtime_exec)
        backend_ready = source.index('wait_http "http://127.0.0.1:8000/health" "Backend" 120')
        node_start = source.index("start_agent_runtime", backend_ready)
        worker_start = source.index("start_daemon review-worker", node_start)
        self.assertLess(backend_ready, node_start)
        self.assertLess(node_start, worker_start)

    def test_toolchain_resolver_uses_a_verified_explicit_offline_bundle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bundle = Path(tmp)
            node = bundle / "bin" / "node"
            npm = bundle / "lib" / "node_modules" / "npm" / "bin" / "npm-cli.js"
            node.parent.mkdir(parents=True)
            npm.parent.mkdir(parents=True)
            node.write_text(
                '#!/bin/bash\nprintf "%s\\n" "$*" >> "$HOME/phases.log"\n'
                '[[ "${1:-}" == "--version" ]] && { echo v22.19.0; exit 0; }\n'
                '[[ "${2:-}" == "--version" ]] && { echo 10.9.3; exit 0; }\n'
                '[[ "${2:-}" == "run" && "${3:-}" == "build" ]] && exit 0\n'
                '[[ "${1:-}" == "dist/server.js" ]] && { /usr/bin/env; exit 0; }\nexit 1\n',
                encoding="utf-8",
            )
            node.chmod(0o755)
            npm.write_text("// offline npm cli fixture\n", encoding="utf-8")
            command = (
                self.source() + 'resolve_agent_runtime_toolchain; '
                'printf "%s\\n%s\\n" "$AGENT_RUNTIME_TOOLCHAIN_NODE" "$AGENT_RUNTIME_TOOLCHAIN_NPM_CLI"'
            )
            completed = subprocess.run(
                ["/bin/bash", "-c", command],
                check=True,
                cwd=self.root,
                env={**self.environment, "AGENT_RUNTIME_TOOLCHAIN_DIR": str(bundle)},
                text=True,
                capture_output=True,
            )
            self.assertEqual(completed.stdout.splitlines(), [str(node), str(npm)])

            clean_environment_command = self.source() + f'''
common_env='export AGENT_RUNTIME_NODE_SERVICE_TOKEN="{'N' * 32}"; export AGENT_RUNTIME_PYTHON_SERVICE_TOKEN="{'P' * 32}"; export AGENT_RUNTIME_GRANT_DERIVATION_KEY="must-not-pass"; export SETTINGS_ENCRYPTION_KEY="must-not-pass"; export OPENAI_API_KEY="must-not-pass"; export QDRANT_URL="must-not-pass"'
start_daemon() {{ /bin/bash -c "$2"; }}
wait_http() {{ :; }}
start_agent_runtime
'''
            started = subprocess.run(
                ["/bin/bash", "-c", clean_environment_command],
                check=True,
                cwd=self.root,
                env={**self.environment, "AGENT_RUNTIME_TOOLCHAIN_DIR": str(bundle),
                     "NPM_CONFIG_CACHE": str(self.host_home / "must-not-write")},
                text=True,
                capture_output=True,
            )
            self.assertIn(f"AGENT_RUNTIME_SERVICE_TOKEN={'N' * 32}", started.stdout)
            self.assertIn(f"AGENT_RUNTIME_PYTHON_SERVICE_TOKEN={'P' * 32}", started.stdout)
            self.assertIn("NODE_ENV=development", started.stdout)
            self.assertIn(f"HOME={self.runtime_home}\n", started.stdout)
            phases = (self.runtime_home / "phases.log").read_text()
            for phase in ("--version", "run build", "dist/server.js"):
                self.assertIn(phase, phases)
            self.assertEqual(list(self.host_home.iterdir()), [])
            for forbidden in (
                "AGENT_RUNTIME_GRANT_DERIVATION_KEY=",
                "SETTINGS_ENCRYPTION_KEY=",
                "OPENAI_API_KEY=",
                "QDRANT_URL=",
                "NPM_CONFIG_CACHE=",
                "AGENT_RUNTIME_HOME=",
            ):
                self.assertNotIn(forbidden, started.stdout)

    def run_app(self, code: str, **environment: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-B", str(self.dev / "with-local-home.py"),
             "--root", str(self.root), "--host-home", str(self.host_home),
             "--", sys.executable, "-c", code],
            env={**self.environment, **environment}, cwd=self.root,
            text=True, capture_output=True, check=True,
        )

    def test_app_writes_and_inherited_caches_are_isolated(self) -> None:
        cache_keys = ("XDG_CACHE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME",
                      "npm_config_cache", "NPM_CONFIG_CACHE", "HF_HOME", "HF_HUB_CACHE",
                      "HUGGINGFACE_HUB_CACHE", "HF_ASSETS_CACHE", "HF_XET_CACHE",
                      "TRANSFORMERS_CACHE", "PYTORCH_TRANSFORMERS_CACHE",
                      "PYTORCH_PRETRAINED_BERT_CACHE", "TORCH_HOME", "SENTENCE_TRANSFORMERS_HOME")
        cache_keys += ("PYTHONPYCACHEPREFIX", "PIP_CACHE_DIR")
        file_keys = ("npm_config_userconfig", "NPM_CONFIG_USERCONFIG",
                     "npm_config_globalconfig", "NPM_CONFIG_GLOBALCONFIG")
        code = f'''import json, os
from pathlib import Path
for key in {cache_keys + ('HOME',)!r}:
    path = Path(os.environ[key]); path.mkdir(parents=True, exist_ok=True)
    (path / 'write-probe').write_text(key)
for key in {file_keys!r}:
    path = Path(os.environ[key]); path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(key)
print(json.dumps(dict(os.environ)))
'''
        environment = {key: str(self.host_home / "bad-cache") for key in cache_keys + file_keys}
        environment.update({"BASH_ENV": "bad-hook", "ENV": "bad-hook", "ZDOTDIR": "bad-hook",
                            "RERANKER_MODEL_NAME": "~/models/reranker", "EMBEDDING_MODEL_NAME": "org/model"})
        result = json.loads(self.run_app(code, **environment).stdout)
        for key in cache_keys + file_keys + ("HOME",):
            self.assertTrue(Path(result[key]).is_relative_to(self.app_home), key)
        self.assertEqual(result["STORAGE_ROOT"], str(self.host_home / ".yxdp2/storage"))
        self.assertEqual(result["RERANKER_MODEL_NAME"], str(self.host_home / "models/reranker"))
        self.assertEqual(result["EMBEDDING_MODEL_NAME"], "org/model")
        for key in ("BASH_ENV", "ENV", "ZDOTDIR"):
            self.assertNotIn(key, result)
        self.assertEqual(list(self.host_home.iterdir()), [])

    def test_storage_paths_and_explicit_jwt_remain_compatible(self) -> None:
        (self.host_home / ".medai_jwt_secret").write_text("old-secret")
        for storage, expected in (("~/uploads", self.host_home / "uploads"),
                                  ("relative-data", self.root / "relative-data"),
                                  (str(self.host_home / "absolute"), self.host_home / "absolute")):
            with self.subTest(storage=storage):
                result = json.loads(self.run_app(
                    'import json, os; print(json.dumps(dict(os.environ)))',
                    STORAGE_ROOT=storage, JWT_SECRET="explicit-secret",
                ).stdout)
                self.assertEqual(result["STORAGE_ROOT"], str(expected))
                self.assertEqual(result["JWT_SECRET"], "explicit-secret")
                self.assertFalse((self.app_home / ".medai_jwt_secret").exists())

    def test_jwt_copy_is_atomic_private_idempotent_and_never_overwrites(self) -> None:
        original = self.host_home / ".medai_jwt_secret"
        original.write_text("old-secret\n")
        with ThreadPoolExecutor(max_workers=2) as executor:
            list(executor.map(lambda _: self.run_app("pass"), range(2)))
        target = self.app_home / ".medai_jwt_secret"
        self.assertEqual(target.read_text(), original.read_text())
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        original.write_text("changed-host-secret")
        self.run_app("pass")
        self.assertEqual(target.read_text(), "old-secret\n")
        self.assertEqual(original.read_text(), "changed-host-secret")
        self.assertEqual(list(self.app_home.glob(".jwt_secret_*")), [])

    def test_jwt_first_generation_uses_only_app_home_and_bad_copy_fails_closed(self) -> None:
        # Execute the production generator without importing the rest of app
        # configuration (which requires dependencies and real service config).
        self.run_app(f'''import ast, logging, os
from pathlib import Path
path = {str(ROOT / 'backend/app/core/config.py')!r}
tree = ast.parse(Path(path).read_text())
function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == '_auto_jwt_secret')
exec(compile(ast.Module(body=[function], type_ignores=[]), path, 'exec'))
assert _auto_jwt_secret() == (Path.home() / '.medai_jwt_secret').read_text()
''')
        self.assertTrue((self.app_home / ".medai_jwt_secret").read_text())
        self.assertEqual(list(self.host_home.iterdir()), [])
        # An unreadable source (a directory on all platforms) must not silently
        # replace the established key with a newly generated backend key.
        (self.app_home / ".medai_jwt_secret").unlink()
        (self.host_home / ".medai_jwt_secret").mkdir()
        with self.assertRaises(subprocess.CalledProcessError) as failed:
            self.run_app("raise AssertionError('must not run')")
        self.assertIn("cannot prepare isolated app HOME", failed.exception.stderr)
        self.assertFalse((self.app_home / ".medai_jwt_secret").exists())

    def test_dotenv_command_entry_overrides_host_cache_after_loading(self) -> None:
        (self.root / ".env").write_text("STORAGE_ROOT='~/uploads'\nHF_HOME='/host-cache'\n")
        (self.root / "backend/.env").write_text("HF_HOME='/another-host-cache'\n")
        code = 'import json, os; print(json.dumps({k: os.environ[k] for k in ("HOME", "HF_HOME", "STORAGE_ROOT")}))'
        result = subprocess.run(
            ["/bin/bash", str(self.dev / "run-with-local-env.sh"), sys.executable, "-B", "-c", code],
            cwd=self.root, env=self.environment, text=True, capture_output=True, check=True,
        )
        environment = json.loads(result.stdout)
        self.assertEqual(environment["HOME"], str(self.app_home))
        self.assertEqual(environment["STORAGE_ROOT"], str(self.host_home / "uploads"))
        self.assertTrue(Path(environment["HF_HOME"]).is_relative_to(self.app_home))

    def test_managed_app_entries_and_backend_only_execute_with_isolated_home(self) -> None:
        (self.root / "backend/.venv/bin").mkdir(parents=True)
        # Replace only the application executable; evaluate the real generated
        # command, including dotenv loading and the HOME wrapper.
        fake_python = self.root / "backend/.venv/bin/python"
        fake_python.write_text('#!/bin/bash\nprintf "%s\\n" "$HOME"\n')
        fake_python.chmod(0o755)
        command = self.source() + f"fake_app={shlex.quote(shlex.quote(str(fake_python)))}\n" + '''
stop_host_apps() { :; }
wait_http() { :; }
agent_runtime_enabled() { return 1; }
start_daemon() {
  local command="$2"
  command="${command/npm run dev/$fake_app}"
  /bin/bash --noprofile --norc -e -c "$command"
}
start_host_apps
'''
        result = self.shell(command)
        self.assertEqual(result.stdout.splitlines().count(str(self.app_home)), 12)
        backend = (self.dev / "start-backend.sh").read_text()
        backend = backend[backend.index("start_backend_only() {"):backend.index("\nmain() {")]
        result = self.shell(self.source() + backend + '''
ensure_dirs() { :; }
stop_pid_file() { :; }
stop_port_listeners() { :; }
wait_http() { :; }
start_daemon() { /bin/bash --noprofile --norc -e -c "$2"; }
start_backend_only
''')
        self.assertEqual(result.stdout.strip(), str(self.app_home))

    def test_sourcing_and_diagnostics_do_not_create_homes(self) -> None:
        self.shell(self.source())
        self.assertFalse(self.runtime_home.exists())
        self.assertFalse(self.app_home.exists())
        # Exercise diagnostic entry points with external reads stubbed; HOME
        # initialization must not be part of any of those paths.
        with self.lib.open("a") as handle:
            for name in ("print_infra_status", "print_port_status", "print_pid_status",
                         "print_document_distillation_status", "check_sentinel_skill",
                         "print_health_status"):
                handle.write(f"\n{name}() {{ :; }}\n")
        orphan_report = self.dev / "list-orphan-skill-sandboxes.sh"
        orphan_report.write_text("#!/bin/bash\nexit 0\n")
        orphan_report.chmod(0o755)
        for name in ("doctor-local-stack.sh", "status-local-stack.sh"):
            self.shell(f"bash {shlex.quote(str(self.dev / name))}")
        self.assertFalse(self.runtime_home.exists())
        self.assertFalse(self.app_home.exists())

    def test_daemon_shell_skips_host_startup_hooks(self) -> None:
        startup = self.host_home / "startup.sh"
        startup.write_text('touch "$HOME/unwanted-write"\n')
        # Keep start_daemon's actual shell arguments, but run its command
        # synchronously through a fake launcher instead of forking a daemon.
        (self.dev / "spawn-daemon.py").write_text(
            'import subprocess, sys\n'
            'subprocess.run(sys.argv[sys.argv.index("--") + 1:], check=True)\n'
        )
        output = self.root / "daemon-result"
        self.shell(self.source() + f"export BASH_ENV={shlex.quote(str(startup))}; export ENV=\"$BASH_ENV\"\n" +
                   f"start_daemon test {shlex.quote('printf ok > ' + shlex.quote(str(output)))}")
        self.assertEqual(output.read_text(), "ok")
        self.assertFalse((self.host_home / "unwanted-write").exists())

    def test_standalone_frontend_uses_the_shared_home_boundary(self) -> None:
        fake_bin = self.root / "fake-bin"
        fake_bin.mkdir()
        npm = fake_bin / "npm"
        npm.write_text('#!/bin/bash\nprintf "%s\\n" "$HOME"\n')
        npm.chmod(0o755)
        with self.lib.open("a") as handle:
            handle.write(f'\nexport PATH={shlex.quote(str(fake_bin))}:"$PATH"\n')
        result = self.shell(f"bash {shlex.quote(str(self.dev / 'start-frontend.sh'))}")
        self.assertEqual(result.stdout.strip(), str(self.app_home))
        package = json.loads((ROOT / "package.json").read_text())
        self.assertIn("start-frontend.sh", package["scripts"]["dev:frontend"])


if __name__ == "__main__":
    unittest.main()
