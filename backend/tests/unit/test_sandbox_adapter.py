"""Tests for sandbox_backend_adapter: dual-backend adapter, factory, fallback, path mapping."""
from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _mock_settings(**overrides):
    defaults = {
        "sandbox_backend": "docker",
        "sandbox_nsjail_strict": False,
        "sandbox_image": "skill-runtime:latest",
        "sandbox_host_storage_root": "",
        "storage_root": Path("/data/storage"),
        "sandbox_staged_dir": "/data/storage/sandbox_staged",
        "sandbox_timeout_seconds": 120,
        "nsjail_bin": "/usr/local/bin/nsjail",
        "nsjail_cfg": "/etc/nsjail/skill-sandbox.cfg",
        "nsjail_rootfs": "/opt/skill-runtime",
    }
    defaults.update(overrides)
    s = MagicMock()
    for k, v in defaults.items():
        setattr(s, k, v)
    return s


class TestDockerPathMapping(unittest.TestCase):
    """DockerSandboxSession maps paths internally via _to_host_path."""

    @patch("app.core.config.get_settings")
    def test_docker_maps_paths_with_host_root(self, mock_settings):
        from app.services.sandbox_backend_adapter import DockerSandboxSession

        mock_settings.return_value = _mock_settings(
            sandbox_host_storage_root="/host/storage",
            storage_root=Path("/data/storage"),
        )
        session = DockerSandboxSession(
            image="skill-runtime:latest",
            input_dir="/data/storage/sandbox_staged/run-1/input",
            skill_dir="/data/storage/bundles/sk-1/v-1",
        )
        self.assertEqual(session.input_dir, "/host/storage/sandbox_staged/run-1/input")
        self.assertEqual(session.skill_dir, "/host/storage/bundles/sk-1/v-1")

    @patch("app.core.config.get_settings")
    def test_docker_no_mapping_without_host_root(self, mock_settings):
        from app.services.sandbox_backend_adapter import DockerSandboxSession

        mock_settings.return_value = _mock_settings(sandbox_host_storage_root="")
        session = DockerSandboxSession(
            image="skill-runtime:latest",
            input_dir="/data/storage/sandbox_staged/run-1/input",
        )
        self.assertEqual(session.input_dir, "/data/storage/sandbox_staged/run-1/input")


class TestDockerSandboxLifecycle(unittest.TestCase):
    @patch("app.core.config.get_settings")
    @patch("subprocess.run")
    def test_docker_run_uses_init_and_ownership_labels(self, mock_run, mock_settings):
        from app.services.sandbox_backend_adapter import DockerSandboxSession

        mock_settings.return_value = _mock_settings(sandbox_host_storage_root="")
        mock_run.side_effect = [
            MagicMock(returncode=0, stdout="container-1\n", stderr=""),
            MagicMock(returncode=0, stdout="", stderr=""),
        ]

        session = DockerSandboxSession(
            image="skill-runtime:latest",
            input_dir="/tmp/input",
            run_id="run-1",
            sandbox_session_id="sandbox-1",
        )
        session.__enter__()

        cmd = mock_run.call_args_list[0].args[0]
        self.assertIn("--init", cmd)
        self.assertIn("--label", cmd)
        self.assertIn("yxdp2.purpose=tool_runtime_sandbox", cmd)
        self.assertIn("yxdp2.run_id=run-1", cmd)
        self.assertIn("yxdp2.sandbox_session_id=sandbox-1", cmd)
        self.assertTrue(any(str(arg).startswith("yxdp2.created_at=") for arg in cmd))
        node_path_index = cmd.index("-e")
        self.assertEqual(cmd[node_path_index + 1], "NODE_PATH=/usr/local/lib/node_modules")

    @patch("app.core.config.get_settings")
    @patch("subprocess.run")
    def test_execute_timeout_force_closes_container_and_raises_fatal(self, mock_run, mock_settings):
        from app.services.sandbox_backend_adapter import DockerSandboxSession, SandboxFatalError

        mock_settings.return_value = _mock_settings()
        session = DockerSandboxSession(
            image="skill-runtime:latest",
            input_dir="/tmp/input",
            run_id="run-1",
            sandbox_session_id="sandbox-1",
        )
        session.container_id = "container-1"
        mock_run.side_effect = [
            subprocess.TimeoutExpired(cmd="docker exec", timeout=3),
            MagicMock(returncode=0, stdout="", stderr=""),
        ]

        with self.assertRaises(SandboxFatalError) as ctx:
            session.execute_command("sleep 999", timeout=3)

        self.assertEqual(ctx.exception.container_id, "container-1")
        self.assertEqual(ctx.exception.sandbox_session_id, "sandbox-1")
        self.assertEqual(ctx.exception.reason, "execute_command_timeout")
        self.assertEqual(ctx.exception.command_timeout_seconds, 3)
        self.assertIsNone(session.container_id)
        self.assertTrue(session._poisoned)
        self.assertEqual(mock_run.call_args_list[1].args[0], ["docker", "rm", "-f", "container-1"])

    @patch("app.core.config.get_settings")
    @patch("subprocess.run")
    def test_execute_timeout_keeps_container_id_when_force_close_fails(self, mock_run, mock_settings):
        from app.services.sandbox_backend_adapter import DockerSandboxSession, SandboxFatalError

        mock_settings.return_value = _mock_settings()
        session = DockerSandboxSession(image="skill-runtime:latest", input_dir="/tmp/input")
        session.container_id = "container-1"
        mock_run.side_effect = [
            subprocess.TimeoutExpired(cmd="docker exec", timeout=2),
            MagicMock(returncode=1, stdout="", stderr="daemon busy"),
        ]

        with self.assertRaises(SandboxFatalError):
            session.execute_command("sleep 999", timeout=2)

        self.assertEqual(session.container_id, "container-1")
        self.assertTrue(session._poisoned)

    @patch("app.core.config.get_settings")
    @patch("subprocess.run")
    def test_read_text_file_timeout_propagates_fatal(self, mock_run, mock_settings):
        from app.services.sandbox_backend_adapter import DockerSandboxSession, SandboxFatalError

        mock_settings.return_value = _mock_settings()
        session = DockerSandboxSession(image="skill-runtime:latest", input_dir="/tmp/input")
        session.container_id = "container-1"
        mock_run.side_effect = [
            subprocess.TimeoutExpired(cmd="docker exec", timeout=10),
            MagicMock(returncode=0, stdout="", stderr=""),
        ]

        with self.assertRaises(SandboxFatalError):
            session.read_text_file("/output/result.json")


class TestNsjailNoPathMapping(unittest.TestCase):
    """NsjailSandboxSession uses raw paths — no DinD mapping."""

    @patch("app.core.config.get_settings")
    def test_nsjail_uses_raw_paths(self, mock_settings):
        from app.services.sandbox_backend_adapter import NsjailSandboxSession

        mock_settings.return_value = _mock_settings()
        session = NsjailSandboxSession(
            input_dir="/data/storage/sandbox_staged/run-1/input",
            skill_dir="/data/storage/bundles/sk-1/v-1",
        )
        self.assertEqual(session.input_dir, "/data/storage/sandbox_staged/run-1/input")
        self.assertEqual(session.skill_dir, "/data/storage/bundles/sk-1/v-1")


class TestNsjailMountContract(unittest.TestCase):
    """NsjailSandboxSession builds correct nsjail command with all mounts."""

    @patch("app.core.config.get_settings")
    @patch("subprocess.run")
    def test_execute_command_includes_all_mounts(self, mock_run, mock_settings):
        from app.services.sandbox_backend_adapter import NsjailSandboxSession

        mock_settings.return_value = _mock_settings()
        mock_run.return_value = MagicMock(returncode=0, stdout="ok", stderr="")

        session = NsjailSandboxSession(
            input_dir="/tmp/input",
            skill_dir="/tmp/skill",
        )
        session._work_dir = Path("/tmp/work")
        session._output_dir = Path("/tmp/output")
        session._tmp_dir = Path("/tmp/tmp")

        session.execute_command("python3 -c 'print(1)'", timeout=30)

        cmd = mock_run.call_args[0][0]
        cmd_str = " ".join(cmd)
        # rootfs mount
        self.assertIn("--bindmount_ro /opt/skill-runtime:/", cmd_str)
        # data mounts
        self.assertIn("--bindmount_ro /tmp/input:/input", cmd_str)
        self.assertIn("--bindmount /tmp/work:/work", cmd_str)
        self.assertIn("--bindmount /tmp/output:/output", cmd_str)
        # skill mount
        self.assertIn("--bindmount_ro /tmp/skill:/skill", cmd_str)

    @patch("app.core.config.get_settings")
    @patch("subprocess.run")
    def test_execute_command_no_skill_mount_when_none(self, mock_run, mock_settings):
        from app.services.sandbox_backend_adapter import NsjailSandboxSession

        mock_settings.return_value = _mock_settings()
        mock_run.return_value = MagicMock(returncode=0, stdout="ok", stderr="")

        session = NsjailSandboxSession(input_dir="/tmp/input", skill_dir=None)
        session._work_dir = Path("/tmp/work")
        session._output_dir = Path("/tmp/output")
        session._tmp_dir = Path("/tmp/tmp")

        session.execute_command("echo hi")

        cmd = mock_run.call_args[0][0]
        # Check no --bindmount_ro with :/skill target (rootfs path may contain "skill")
        mount_pairs = [cmd[i+1] for i in range(len(cmd)) if cmd[i] == "--bindmount_ro"]
        self.assertFalse(any(p.endswith(":/skill") for p in mount_pairs))


class TestNsjailCleanup(unittest.TestCase):
    """__exit__ cleans up both work and output tempdirs."""

    @patch("app.core.config.get_settings")
    def test_exit_cleans_work_and_output(self, mock_settings):
        import tempfile
        from app.services.sandbox_backend_adapter import NsjailSandboxSession

        mock_settings.return_value = _mock_settings()
        session = NsjailSandboxSession(input_dir="/tmp/input")

        with session:
            work = session._work_dir
            output = session._output_dir
            self.assertTrue(work.exists())
            self.assertTrue(output.exists())

        self.assertFalse(work.exists())
        self.assertFalse(output.exists())


class TestNsjailFileWriteGuards(unittest.TestCase):

    @patch("app.core.config.get_settings")
    def test_write_text_file_rejects_input_and_skill_paths(self, mock_settings):
        from app.services.sandbox_backend_adapter import NsjailSandboxSession

        mock_settings.return_value = _mock_settings()
        session = NsjailSandboxSession(input_dir="/tmp/input", skill_dir="/tmp/skill")

        with session:
            ok, err = session.write_text_file("/input/nope.txt", "blocked")
            self.assertFalse(ok)
            self.assertIn("/work or /output", err)

            ok, err = session.write_text_file("/skill/nope.txt", "blocked")
            self.assertFalse(ok)
            self.assertIn("/work or /output", err)


class TestClassifyExit(unittest.TestCase):
    def test_success(self):
        from app.services.sandbox_backend_adapter import classify_exit
        self.assertEqual(classify_exit(0), "success")

    def test_oom_without_time_hint(self):
        from app.services.sandbox_backend_adapter import classify_exit
        self.assertEqual(classify_exit(137, "cgroup oom killer"), "oom")

    def test_oom_default_no_stderr(self):
        from app.services.sandbox_backend_adapter import classify_exit
        self.assertEqual(classify_exit(137), "oom")

    def test_nsjail_time_limit_is_timeout(self):
        from app.services.sandbox_backend_adapter import classify_exit
        self.assertEqual(classify_exit(137, "nsjail: time limit reached"), "timeout")

    def test_wrapper_timeout(self):
        from app.services.sandbox_backend_adapter import classify_exit, _WRAPPER_TIMEOUT_CODE
        self.assertEqual(classify_exit(_WRAPPER_TIMEOUT_CODE), "timeout")

    def test_unknown_error(self):
        from app.services.sandbox_backend_adapter import classify_exit
        self.assertEqual(classify_exit(1), "error")


class TestResolveEffectiveBackend(unittest.TestCase):
    def setUp(self):
        # Reset cached result between tests
        import app.services.sandbox_backend_adapter as mod
        mod._effective_backend = None

    @patch("app.services.sandbox_backend_adapter._check_nsjail_runnable", return_value=True)
    @patch("app.core.config.get_settings")
    def test_nsjail_on_linux_when_runnable(self, mock_settings, mock_runnable):
        from app.services.sandbox_backend_adapter import resolve_effective_backend
        mock_settings.return_value = _mock_settings(sandbox_backend="nsjail")

        with patch.object(sys, "platform", "linux"):
            result = resolve_effective_backend()
        self.assertEqual(result, "nsjail")

    @patch("app.services.sandbox_backend_adapter._check_docker_available", return_value=True)
    @patch("app.services.sandbox_backend_adapter._check_nsjail_runnable", return_value=False)
    @patch("app.core.config.get_settings")
    def test_fallback_to_docker_when_not_runnable(self, mock_settings, mock_runnable, mock_docker):
        from app.services.sandbox_backend_adapter import resolve_effective_backend
        mock_settings.return_value = _mock_settings(sandbox_backend="nsjail")

        with patch.object(sys, "platform", "linux"):
            result = resolve_effective_backend()
        self.assertEqual(result, "docker")

    @patch("app.services.sandbox_backend_adapter._check_docker_available", return_value=True)
    @patch("app.core.config.get_settings")
    def test_fallback_on_non_linux(self, mock_settings, mock_docker):
        from app.services.sandbox_backend_adapter import resolve_effective_backend
        mock_settings.return_value = _mock_settings(sandbox_backend="nsjail")

        with patch.object(sys, "platform", "darwin"):
            result = resolve_effective_backend()
        self.assertEqual(result, "docker")

    @patch("app.services.sandbox_backend_adapter._check_docker_available", return_value=True)
    @patch("app.core.config.get_settings")
    def test_docker_default(self, mock_settings, mock_docker):
        from app.services.sandbox_backend_adapter import resolve_effective_backend
        mock_settings.return_value = _mock_settings(sandbox_backend="docker")
        self.assertEqual(resolve_effective_backend(), "docker")


class TestCreateSandboxSession(unittest.TestCase):
    def setUp(self):
        import app.services.sandbox_backend_adapter as mod
        mod._effective_backend = None

    @patch("app.services.sandbox_backend_adapter._check_docker_available", return_value=True)
    @patch("app.services.sandbox_backend_adapter._check_nsjail_runnable", return_value=False)
    @patch("app.core.config.get_settings")
    def test_strict_mode_raises_on_fallback(self, mock_settings, _, __):
        from app.services.sandbox_backend_adapter import create_sandbox_session
        mock_settings.return_value = _mock_settings(
            sandbox_backend="nsjail",
            sandbox_nsjail_strict=True,
        )

        with patch.object(sys, "platform", "linux"):
            with self.assertRaises(RuntimeError) as ctx:
                create_sandbox_session(image="x", input_dir="/tmp/i")
            self.assertIn("SANDBOX_NSJAIL_STRICT", str(ctx.exception))

    @patch("app.services.sandbox_backend_adapter._check_docker_available", return_value=True)
    @patch("app.services.sandbox_backend_adapter._check_nsjail_runnable", return_value=False)
    @patch("app.core.config.get_settings")
    def test_non_strict_fallback_returns_docker(self, mock_settings, _, __):
        from app.services.sandbox_backend_adapter import create_sandbox_session, DockerSandboxSession
        mock_settings.return_value = _mock_settings(
            sandbox_backend="nsjail",
            sandbox_nsjail_strict=False,
        )

        with patch.object(sys, "platform", "linux"):
            session = create_sandbox_session(image="x", input_dir="/tmp/i")
        self.assertIsInstance(session, DockerSandboxSession)


class TestMemoryParsing(unittest.TestCase):
    def test_parse_mb(self):
        from app.services.sandbox_backend_adapter import NsjailSandboxSession
        self.assertEqual(NsjailSandboxSession._parse_memory("512m"), 512 * 1024 * 1024)

    def test_parse_gb(self):
        from app.services.sandbox_backend_adapter import NsjailSandboxSession
        self.assertEqual(NsjailSandboxSession._parse_memory("1g"), 1024 * 1024 * 1024)

    def test_parse_bytes(self):
        from app.services.sandbox_backend_adapter import NsjailSandboxSession
        self.assertEqual(NsjailSandboxSession._parse_memory("1048576"), 1048576)


if __name__ == "__main__":
    unittest.main()
