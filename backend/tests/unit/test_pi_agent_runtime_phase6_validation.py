from __future__ import annotations

import importlib.util
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "scripts" / "pi_agent_runtime_phase6_validation.py"
SPEC = importlib.util.spec_from_file_location("pi_agent_runtime_phase6_validation", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
VALIDATION = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(VALIDATION)


def _result(returncode: int, *, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


class PiAgentRuntimePhase6ValidationTests(unittest.TestCase):
    def test_docker_container_absence_fails_closed_when_inspect_is_unknown(self) -> None:
        name = "yxdp2-phase6-capacity-0123456789ab"
        for detail in (
            "Cannot connect to the Docker daemon",
            "permission denied while trying to connect to the Docker daemon socket",
            "Error response from daemon: No such container: a-different-container",
        ):
            with self.subTest(detail=detail):
                with (
                    patch.object(VALIDATION.shutil, "which", return_value="/usr/local/bin/docker"),
                    patch.object(
                        VALIDATION.subprocess,
                        "run",
                        side_effect=[_result(1, stderr=detail), _result(1, stderr=detail)],
                    ),
                ):
                    absent, cleanup_detail = VALIDATION._cleanup_capacity_container(
                        name,
                        "docker:node:22.19.0",
                    )
                self.assertFalse(absent)
                self.assertIn("container_inspect_failed", cleanup_detail)

                with (
                    patch.object(
                        VALIDATION,
                        "_cleanup_capacity_container",
                        return_value=(absent, cleanup_detail),
                    ),
                    patch.object(
                        VALIDATION,
                        "_cleanup_capacity_schemas",
                        return_value=(True, [], ""),
                    ),
                ):
                    cleanup = VALIDATION._finalize_capacity_resources(
                        gateway_process=None,
                        environment={},
                        owned_schemas=[
                            "agent_phase6_capacity_runs_0123456789abcdef0123456789abcdef",
                            "agent_phase6_capacity_load_0123456789abcdef0123456789abcdef",
                            "agent_phase6_capacity_py_0123456789abcdef0123456789abcdef",
                        ],
                        runtime="docker:node:22.19.0",
                        container_name=name,
                    )
                self.assertFalse(cleanup["verified"])

    def test_docker_container_absence_accepts_only_exact_no_such(self) -> None:
        name = "yxdp2-phase6-capacity-0123456789ab"
        no_such = f"Error response from daemon: No such container: {name}\n"
        with (
            patch.object(VALIDATION.shutil, "which", return_value="/usr/local/bin/docker"),
            patch.object(
                VALIDATION.subprocess,
                "run",
                side_effect=[_result(1, stderr=no_such), _result(1, stderr=no_such)],
            ),
        ):
            absent, _ = VALIDATION._cleanup_capacity_container(name, "docker:node:22.19.0")
        self.assertTrue(absent)

    def test_docker_container_inspect_success_means_container_still_exists(self) -> None:
        name = "yxdp2-phase6-capacity-0123456789ab"
        with (
            patch.object(VALIDATION.shutil, "which", return_value="/usr/local/bin/docker"),
            patch.object(
                VALIDATION.subprocess,
                "run",
                side_effect=[_result(0), _result(0, stdout='[{"Id":"still-running"}]')],
            ),
        ):
            absent, detail = VALIDATION._cleanup_capacity_container(name, "docker:node:22.19.0")
        self.assertFalse(absent)
        self.assertIn("container_still_present", detail)


if __name__ == "__main__":
    unittest.main()
