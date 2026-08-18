from __future__ import annotations

from pathlib import Path
import json
import os
import subprocess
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
]


class AgentRuntimeLocalStackTests(unittest.TestCase):
    def test_shell_contract_is_valid_and_switch_defaults_to_no_start(self) -> None:
        subprocess.run(["bash", "-n", *map(str, SCRIPTS)], check=True, cwd=ROOT)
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
                '#!/usr/bin/env bash\n[[ "${1:-}" == "--version" ]] && { echo v22.19.0; exit 0; }\n'
                '[[ "${2:-}" == "--version" ]] && { echo 10.9.3; exit 0; }\n'
                '[[ "${2:-}" == "run" && "${3:-}" == "build" ]] && exit 0\n'
                '[[ "${1:-}" == "dist/server.js" ]] && { /usr/bin/env; exit 0; }\nexit 1\n',
                encoding="utf-8",
            )
            node.chmod(0o755)
            npm.write_text("// offline npm cli fixture\n", encoding="utf-8")
            command = (
                f'source "{LIB}"; resolve_agent_runtime_toolchain; '
                'printf "%s\\n%s\\n" "$AGENT_RUNTIME_TOOLCHAIN_NODE" "$AGENT_RUNTIME_TOOLCHAIN_NPM_CLI"'
            )
            completed = subprocess.run(
                ["/bin/bash", "-c", command],
                check=True,
                cwd=ROOT,
                env={**os.environ, "AGENT_RUNTIME_TOOLCHAIN_DIR": str(bundle)},
                text=True,
                capture_output=True,
            )
            self.assertEqual(completed.stdout.splitlines(), [str(node), str(npm)])

            clean_environment_command = f'''source "{LIB}"
common_env='export AGENT_RUNTIME_NODE_SERVICE_TOKEN="{'N' * 32}"; export AGENT_RUNTIME_PYTHON_SERVICE_TOKEN="{'P' * 32}"; export AGENT_RUNTIME_GRANT_DERIVATION_KEY="must-not-pass"; export SETTINGS_ENCRYPTION_KEY="must-not-pass"; export OPENAI_API_KEY="must-not-pass"; export QDRANT_URL="must-not-pass"'
start_daemon() {{ /bin/bash -c "$2"; }}
wait_http() {{ :; }}
start_agent_runtime
'''
            started = subprocess.run(
                ["/bin/bash", "-c", clean_environment_command],
                check=True,
                cwd=ROOT,
                env={**os.environ, "AGENT_RUNTIME_TOOLCHAIN_DIR": str(bundle)},
                text=True,
                capture_output=True,
            )
            self.assertIn(f"AGENT_RUNTIME_SERVICE_TOKEN={'N' * 32}", started.stdout)
            self.assertIn(f"AGENT_RUNTIME_PYTHON_SERVICE_TOKEN={'P' * 32}", started.stdout)
            self.assertIn("NODE_ENV=development", started.stdout)
            for forbidden in (
                "AGENT_RUNTIME_GRANT_DERIVATION_KEY=",
                "SETTINGS_ENCRYPTION_KEY=",
                "OPENAI_API_KEY=",
                "QDRANT_URL=",
            ):
                self.assertNotIn(forbidden, started.stdout)


if __name__ == "__main__":
    unittest.main()
