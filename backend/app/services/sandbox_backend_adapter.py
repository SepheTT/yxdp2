"""Docker sandbox backend adapter for deep agent execution.

Provides isolated container execution with:
- /input bind mount (read-only)
- /work writable workspace
- /output writable results directory
- No network access
- Resource limits (CPU, memory, wall-clock timeout)

v1: Docker backend only. Kubernetes planned for v2.
Production: use gVisor runtime (--runtime=runsc).
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


class DockerSandboxSession:
    """Context manager for a Docker sandbox session.

    Usage:
        with DockerSandboxSession(image="skill-runtime:latest", input_dir="/tmp/run123/input") as s:
            exit_code, stdout, stderr = s.execute_command("python3 /work/script.py")
            artifacts = s.collect_output_artifacts("/tmp/run123/output")
    """

    def __init__(
        self,
        *,
        image: str,
        input_dir: str,
        skill_dir: Optional[str] = None,
        timeout: int = 120,
        network_disabled: bool = True,
        memory_limit: str = "512m",
        cpu_limit: float = 1.0,
    ):
        self.image = image
        self.input_dir = input_dir
        self.skill_dir = skill_dir
        self.timeout = timeout
        self.network_disabled = network_disabled
        self.memory_limit = memory_limit
        self.cpu_limit = cpu_limit
        self.container_id: Optional[str] = None

    def __enter__(self) -> "DockerSandboxSession":
        """Create and start the Docker container."""
        cmd = [
            "docker", "run", "-d",
            "--name", f"skill-sandbox-{os.getpid()}-{id(self)}",
            "-v", f"{self.input_dir}:/input:ro",
            "-w", "/work",
            "--memory", self.memory_limit,
            f"--cpus={self.cpu_limit}",
        ]

        # Mount bundle directory as /skill (read-only)
        if self.skill_dir:
            cmd.extend(["-v", f"{self.skill_dir}:/skill:ro"])

        if self.network_disabled:
            cmd.extend(["--network", "none"])

        # Use gVisor if available
        gvisor_runtime = os.getenv("SANDBOX_RUNTIME", "")
        if gvisor_runtime:
            cmd.extend(["--runtime", gvisor_runtime])

        cmd.extend([
            self.image,
            "sleep", str(self.timeout + 30),  # Keep container alive
        ])

        result = subprocess.run(
            cmd,
            capture_output=True, text=True, timeout=30,
        )
        if result.returncode != 0:
            raise RuntimeError(f"Failed to create sandbox container: {result.stderr}")

        self.container_id = result.stdout.strip()

        # Create /work and /output inside container
        self._exec_raw("mkdir -p /work /output")

        return self

    def __exit__(self, *args) -> None:
        """Stop and remove the container."""
        if self.container_id:
            try:
                subprocess.run(
                    ["docker", "rm", "-f", self.container_id],
                    capture_output=True, timeout=15,
                )
            except Exception:
                logger.warning("Failed to cleanup container %s", self.container_id)

    def execute_command(self, command: str, timeout: int = 30) -> tuple[int, str, str]:
        """Execute a command inside the sandbox container.

        Returns (exit_code, stdout, stderr).
        """
        if not self.container_id:
            raise RuntimeError("Sandbox session not started")

        result = subprocess.run(
            ["docker", "exec", self.container_id, "sh", "-c", command],
            capture_output=True, text=True,
            timeout=min(timeout, self.timeout),
        )

        return result.returncode, result.stdout[:16000], result.stderr[:4000]

    def _exec_raw(self, command: str) -> None:
        """Execute a command inside the container (no output capture)."""
        if not self.container_id:
            return
        subprocess.run(
            ["docker", "exec", self.container_id, "sh", "-c", command],
            capture_output=True, timeout=10,
        )

    def collect_output_artifacts(self, host_output_dir: str) -> list[dict]:
        """Copy files from /output in container to host and return artifact list."""
        if not self.container_id:
            return []

        output_path = Path(host_output_dir)
        output_path.mkdir(parents=True, exist_ok=True)

        # Use docker cp to copy /output contents
        try:
            result = subprocess.run(
                ["docker", "cp", f"{self.container_id}:/output/.", str(output_path)],
                capture_output=True, text=True, timeout=30,
            )
            if result.returncode != 0:
                logger.warning("docker cp failed: %s", result.stderr)
                return []
        except Exception:
            logger.warning("Failed to collect output artifacts", exc_info=True)
            return []

        # List collected files
        artifacts = []
        for f in output_path.rglob("*"):
            if f.is_file():
                artifacts.append({
                    "name": f.name,
                    "path": str(f.relative_to(output_path)),
                    "size_bytes": f.stat().st_size,
                })

        return artifacts

    def copy_from_runtime(self, container_path: str, host_path: str) -> bool:
        """Copy a file from the container to the host. Only for /output."""
        if not self.container_id:
            return False
        if not container_path.startswith("/output"):
            logger.warning("copy_from_runtime only allowed for /output, got: %s", container_path)
            return False
        try:
            result = subprocess.run(
                ["docker", "cp", f"{self.container_id}:{container_path}", host_path],
                capture_output=True, text=True, timeout=15,
            )
            return result.returncode == 0
        except Exception:
            return False
