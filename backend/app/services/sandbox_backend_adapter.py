"""Pluggable sandbox backend adapter for deep agent execution.

Supports two backends:
  - docker (default): Full container lifecycle, supports gVisor runtime.
  - nsjail: Lightweight process-level isolation, multi-tenant friendly.

Selected via SANDBOX_BACKEND env var. Non-Linux or missing nsjail
auto-falls-back to Docker (unless SANDBOX_NSJAIL_STRICT=true).
"""
from __future__ import annotations

import logging
import os
import shutil
import shlex
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)
_FILE_CHARS_PREFIX = 'YXDP2_FILE_CHARS='

def _model_skill_view(skill_dir):
    """Private disposable view: no rules or symlink aliases can reach the model."""
    if not skill_dir:
        return None, None
    root = Path(skill_dir)
    if not root.is_dir() or not (root / 'rules').exists():
        # Only rule-table skills need a filtered copy; others keep the direct read-only mount.
        return skill_dir, None
    from app.core.config import get_settings
    view_root = Path(get_settings().sandbox_staged_dir) / 'skill-views'
    view_root.mkdir(parents=True, exist_ok=True)
    view = tempfile.TemporaryDirectory(prefix='skill-', dir=view_root)
    target_root = Path(view.name)
    for source in root.rglob('*'):
        rel = source.relative_to(root)
        if rel.parts[0] == 'rules' or source.is_symlink() or any((root / Path(*rel.parts[:i])).is_symlink() for i in range(1, len(rel.parts))):
            continue
        if source.is_file():
            target = target_root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
    return view.name, view


_WRITABLE_RUNTIME_PREFIXES = ("/work", "/output")


class SandboxFatalError(RuntimeError):
    """Fatal sandbox backend failure that makes the current session unusable."""

    def __init__(
        self,
        message: str,
        *,
        container_id: str | None = None,
        container_name: str | None = None,
        sandbox_session_id: str | None = None,
        reason: str = "",
        command_timeout_seconds: int | None = None,
    ) -> None:
        super().__init__(message)
        self.container_id = container_id
        self.container_name = container_name
        self.sandbox_session_id = sandbox_session_id
        self.reason = reason
        self.command_timeout_seconds = command_timeout_seconds


def _is_writable_runtime_path(runtime_path: str) -> bool:
    raw = str(runtime_path or "").strip()
    return any(raw == prefix or raw.startswith(prefix + "/") for prefix in _WRITABLE_RUNTIME_PREFIXES)


# ─── Path mapping (DinD support) ──────────────────────────────────

def _to_host_path(container_path: str) -> str:
    """Translate container-internal path to host path for Docker volume mounts.

    When the backend runs inside a Docker container, paths like
    /data/storage/sandbox_staged/... need to be mapped to the host.
    No-op when SANDBOX_HOST_STORAGE_ROOT is empty (native deployment).
    """
    from app.core.config import get_settings
    settings = get_settings()
    host_root = settings.sandbox_host_storage_root
    if not host_root:
        return container_path
    storage_root = str(settings.storage_root)
    if container_path.startswith(storage_root):
        return host_root.rstrip("/") + "/" + container_path[len(storage_root):].lstrip("/")
    return container_path


# ─── Base class ───────────────────────────────────────────────────

class SandboxSession:
    """Sandbox session interface."""

    # Set by subclass for trace reporting
    backend_name: str = "unknown"
    start_ms: int = 0  # adapter-level startup time (ms)

    # Stdout buffer for offload (Phase 3 context compression)
    _last_raw_stdout: str = ""
    _last_raw_stderr: str = ""
    _last_stdout_truncated: bool = False
    _PREVIEW_SUFFIX: str = "\n...[预览截断]"

    def __enter__(self) -> "SandboxSession":
        raise NotImplementedError

    def __exit__(self, *args) -> None:
        raise NotImplementedError

    def execute_command(self, command: str, timeout: int = 30) -> tuple[int, str, str]:
        raise NotImplementedError

    def collect_output_artifacts(self, host_output_dir: str) -> list[dict]:
        raise NotImplementedError

    def copy_from_runtime(self, container_path: str, host_path: str) -> bool:
        raise NotImplementedError

    def read_text_file(
        self,
        runtime_path: str,
        max_chars: int = 12000,
        offset: int = 0,
    ) -> tuple[bool, str]:
        raise NotImplementedError

    def read_text_file_window(self, runtime_path: str, max_chars: int = 12000,
                              offset: int = 0) -> tuple[bool, str, dict]:
        """Preserve the exact read contract; real adapters also report length.

        Older adapters without a receipt cannot prove EOF at an exact window.
        Never widen their read, or claim that a full window is the whole file.
        """
        start = max(0, int(offset))
        limit = min(12000, max(1, int(max_chars)))
        self._last_text_file_read = None
        ok, content = self.read_text_file(runtime_path, max_chars=limit, offset=start)
        if not ok:
            return ok, content, {}
        delivered = content[:limit]
        receipt = getattr(self, '_last_text_file_read', None)
        total = (receipt.get('total_chars') if isinstance(receipt, dict)
            and (receipt.get('path'), receipt.get('offset'), receipt.get('max_chars')) ==
                (runtime_path, start, limit) else None)
        has_more = (start + len(delivered) < total if type(total) is int and total >= 0
            else False if len(delivered) < limit else None)
        return True, delivered, dict(delivered_chars=len(delivered), has_more=has_more,
            eof=not has_more if has_more is not None else None,
            next_offset=start + len(delivered) if has_more is not False else None,
            delivered_start=start, delivered_end=start + len(delivered))

    def write_text_file(
        self,
        runtime_path: str,
        content: str,
        *,
        append: bool = False,
    ) -> tuple[bool, str]:
        raise NotImplementedError

    def delete_runtime_file(self, runtime_path: str) -> tuple[bool, str]:
        raise NotImplementedError

    def list_directory(self, runtime_path: str, *, recursive: bool = False, max_entries: int = 200) -> tuple[bool, list[dict], str]:
        raise NotImplementedError

    # ─── Stdout offload (Phase 3) ─────────────────────────────────

    @property
    def last_stdout_was_truncated(self) -> bool:
        """Whether the most recent execute_command() truncated stdout."""
        return self._last_stdout_truncated

    def offload_last_stdout(self, sandbox_path: str) -> bool:
        """Write full stdout from last execute_command() to sandbox-internal path.

        sandbox_path must start with /work/. Returns success.
        Must be called before next execute_command() (which resets the buffer).
        """
        if not self._last_stdout_truncated or not self._last_raw_stdout:
            return False
        if not sandbox_path.startswith("/work/"):
            return False
        return self._do_offload(self._last_raw_stdout, sandbox_path)

    def get_last_stdout_preview(self, lines: int = 10, max_chars: int = 1000) -> tuple[str, int]:
        """Return (first N lines capped at max_chars, total line count)."""
        if not self._last_raw_stdout:
            return "", 0
        all_lines = self._last_raw_stdout.split("\n")
        preview = "\n".join(all_lines[:lines])
        budget = max(0, max_chars - len(self._PREVIEW_SUFFIX))
        if len(preview) > max_chars:
            if budget <= 0:
                preview = ""
            else:
                preview = preview[:budget] + self._PREVIEW_SUFFIX
        return preview, len(all_lines)

    def _do_offload(self, content: str, sandbox_path: str) -> bool:
        """Write content to sandbox-internal path. Subclass must implement."""
        raise NotImplementedError

    def _reset_stdout_buffer(self) -> None:
        """Must be called at the start of every execute_command()."""
        self._last_raw_stdout = ""
        self._last_raw_stderr = ""
        self._last_stdout_truncated = False


def read_file_window(session, runtime_path: str, *, max_chars=12000, offset=0):
    # Also accepts existing duck-typed sessions used by runtime adapters/tests.
    return SandboxSession.read_text_file_window(session, runtime_path, max_chars=max_chars, offset=offset)


def command_output_payload(session, stdout: str, stderr: str, *, step: int) -> dict:
    """The delivery threshold belongs to this envelope, not the adapter's cap."""
    from app.services.runtime_limit_visibility import safe_hit as hit
    payload = {'limit_hits': []}
    for name, returned, limit in (('stdout', stdout, 4000), ('stderr', stderr, 2000)):
        raw = getattr(session, '_last_raw_' + name, None)
        full = raw if isinstance(raw, str) and len(raw) >= len(returned) else returned
        truncated = len(full) > limit
        delivered = full[:limit]
        payload.update({name: delivered, name + '_truncated': truncated,
            name + '_original_chars': len(full), name + '_delivered_chars': len(delivered)})
        if not truncated:
            continue
        path = f'/work/tool_runtime_step_{step}_{name}.txt'
        saved = session._do_offload(full, path)
        readable = saved is True
        if readable:
            payload[name + '_offload_path'] = path
        payload['limit_hits'].append(hit('tool_result_cap',
            limit_key=f'sandbox.{name}.max_chars', phase='read',
            effective_value=limit, used=len(delivered), attempted=len(full),
            measurement='actual', source='platform_default',
            owner=dict(tool_step=step, stream=name), unfinished=[dict(kind='truncated',
                scope_ref=dict(path=path) if readable else dict(tool_step=step, stream=name),
                range=dict(start=len(delivered), end=len(full)), expected=len(full),
                delivered=len(delivered), remaining=len(full) - len(delivered), known=True,
                tail_readable=readable, unknown_reason=None if readable else 'full_output_offload_failed')]))
    return payload


# ─── Docker backend ──────────────────────────────────────────────

class DockerSandboxSession(SandboxSession):
    """Docker-based sandbox. Path mapping (DinD) handled internally."""

    backend_name = "docker"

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
        run_id: str | None = None,
        sandbox_session_id: str | None = None,
        workspace_dir: str | None = None,
    ):
        self.image = image
        # Path mapping inside adapter — caller passes raw paths
        self.input_dir = _to_host_path(input_dir)
        visible_skill, self._skill_view = _model_skill_view(skill_dir)
        self.skill_dir = _to_host_path(visible_skill) if visible_skill else None
        self.timeout = timeout
        self.network_disabled = network_disabled
        self.memory_limit = memory_limit
        self.cpu_limit = cpu_limit
        self.run_id = str(run_id or "").strip() or None
        self.sandbox_session_id = str(sandbox_session_id or "").strip() or None
        self.workspace_dir = _to_host_path(workspace_dir) if workspace_dir else None
        self.container_name = f"skill-sandbox-{os.getpid()}-{id(self)}"
        self.container_id: Optional[str] = None
        self._poisoned = False

    def _docker_labels(self) -> list[str]:
        labels = {
            "yxdp2.purpose": "tool_runtime_sandbox",
            "yxdp2.created_at": datetime.now(timezone.utc).isoformat(),
        }
        if self.run_id:
            labels["yxdp2.run_id"] = self.run_id
        if self.sandbox_session_id:
            labels["yxdp2.sandbox_session_id"] = self.sandbox_session_id
        args: list[str] = []
        for key, value in labels.items():
            args.extend(["--label", f"{key}={value}"])
        return args

    def __enter__(self) -> "DockerSandboxSession":
        t0 = time.monotonic()
        cmd = [
            "docker", "run", "-d",
            "--init",
            "--name", self.container_name,
            "-v", f"{self.input_dir}:/input:ro",
            "-w", "/work",
            # The runtime image installs pinned npm packages globally under the
            # official Node image prefix.  Keep this aligned with
            # backend/Dockerfile.sandbox so `require("pptxgenjs")` works on the
            # first execution attempt instead of forcing the model to discover
            # npm's global root dynamically.
            "-e", "NODE_PATH=/usr/local/lib/node_modules",
            "--memory", self.memory_limit,
            f"--cpus={self.cpu_limit}",
        ]
        if self.workspace_dir:
            workspace = Path(self.workspace_dir)
            work_dir = workspace / "work"
            output_dir = workspace / "output"
            work_dir.mkdir(parents=True, exist_ok=True)
            output_dir.mkdir(parents=True, exist_ok=True)
            cmd.extend(["-v", f"{work_dir}:/work", "-v", f"{output_dir}:/output"])
        cmd.extend(self._docker_labels())
        if self.skill_dir:
            cmd.extend(["-v", f"{self.skill_dir}:/skill:ro"])
        if self.network_disabled:
            cmd.extend(["--network", "none"])
        gvisor_runtime = os.getenv("SANDBOX_RUNTIME", "")
        if gvisor_runtime:
            cmd.extend(["--runtime", gvisor_runtime])
        cmd.extend([self.image, "tail", "-f", "/dev/null"])

        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if result.returncode != 0:
            raise RuntimeError(f"Failed to create sandbox container: {result.stderr}")
        self.container_id = result.stdout.strip()
        self._exec_raw("mkdir -p /work /output")
        self.start_ms = int((time.monotonic() - t0) * 1000)
        return self

    def __exit__(self, *args) -> None:
        self._remove_container("session_exit", timeout=15, poison=False)
        if self._skill_view:
            self._skill_view.cleanup()

    def _remove_container(self, reason: str, *, timeout: int, poison: bool) -> bool:
        if poison:
            self._poisoned = True
        if not self.container_id:
            return True
        container_id = self.container_id
        try:
            result = subprocess.run(
                ["docker", "rm", "-f", container_id],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except Exception:
            logger.warning(
                "Failed to cleanup container %s (reason=%s)",
                container_id,
                reason,
                exc_info=True,
            )
            return False
        if result.returncode != 0:
            logger.warning(
                "docker rm -f failed for container %s (reason=%s): %s",
                container_id,
                reason,
                (result.stderr or "").strip(),
            )
            return False
        self.container_id = None
        return True

    def force_close(self, reason: str) -> bool:
        return self._remove_container(reason or "force_close", timeout=10, poison=True)

    def _fatal(self, message: str, *, reason: str, timeout_seconds: int | None = None) -> SandboxFatalError:
        return SandboxFatalError(
            message,
            container_id=self.container_id,
            container_name=self.container_name,
            sandbox_session_id=self.sandbox_session_id,
            reason=reason,
            command_timeout_seconds=timeout_seconds,
        )

    def _ensure_usable(self) -> None:
        if self._poisoned:
            raise self._fatal("Sandbox session is no longer usable", reason="sandbox_poisoned")
        if not self.container_id:
            raise RuntimeError("Sandbox session not started")

    def _run_exec_command(self, command: str, *, timeout: int) -> subprocess.CompletedProcess[str]:
        self._ensure_usable()
        effective_timeout = min(timeout, self.timeout)
        try:
            return subprocess.run(
                ["docker", "exec", self.container_id, "sh", "-c", command],
                capture_output=True,
                text=True,
                timeout=effective_timeout,
            )
        except subprocess.TimeoutExpired as exc:
            fatal = self._fatal(
                f"Sandbox command timed out after {effective_timeout}s",
                reason="execute_command_timeout",
                timeout_seconds=effective_timeout,
            )
            self.force_close("execute_command_timeout")
            raise fatal from exc

    def execute_command(self, command: str, timeout: int = 30) -> tuple[int, str, str]:
        self._reset_stdout_buffer()
        result = self._run_exec_command(command, timeout=timeout)
        self._last_raw_stdout = result.stdout
        self._last_raw_stderr = result.stderr
        self._last_stdout_truncated = len(result.stdout) > 16000
        return result.returncode, result.stdout[:16000], result.stderr[:4000]

    def _do_offload(self, content: str, sandbox_path: str) -> bool:
        """Write content into the running container via docker cp."""
        import tempfile as _tf
        tmp = None
        try:
            self._ensure_usable()
            with _tf.NamedTemporaryFile(mode="w", suffix=".txt",
                                         encoding="utf-8", delete=False) as f:
                f.write(content)
                tmp = f.name
            r = subprocess.run(
                ["docker", "cp", tmp, f"{self.container_id}:{sandbox_path}"],
                capture_output=True, timeout=15,
            )
            return r.returncode == 0
        except SandboxFatalError:
            raise
        except Exception:
            logger.warning("offload failed for container %s", self.container_id)
            return False
        finally:
            if tmp:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

    def _exec_raw(self, command: str) -> None:
        if not self.container_id:
            return
        self._run_exec_command(command, timeout=10)

    def collect_output_artifacts(self, host_output_dir: str) -> list[dict]:
        if not self.container_id:
            return []
        output_path = Path(host_output_dir)
        output_path.mkdir(parents=True, exist_ok=True)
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

    def read_text_file(
        self,
        runtime_path: str,
        max_chars: int = 12000,
        offset: int = 0,
    ) -> tuple[bool, str]:
        import json as _json
        script = (
            "import sys\n"
            "from pathlib import Path\n"
            f"path = Path({_json.dumps(runtime_path)})\n"
            f"limit = {int(max_chars)}\n"
            f"offset = {max(0, int(offset))}\n"
            "if not path.exists():\n"
            "    print('ERR:NOT_FOUND', end='', file=sys.stderr)\n"
            "    sys.exit(2)\n"
            "if path.is_dir():\n"
            "    print('ERR:IS_A_DIR', end='', file=sys.stderr)\n"
            "    sys.exit(3)\n"
            "data = path.read_text(encoding='utf-8', errors='replace')\n"
            f"print({_json.dumps(_FILE_CHARS_PREFIX)} + str(len(data)), file=sys.stderr)\n"
            "print(data[offset:offset + limit], end='')\n"
        )
        code, out, err = self.execute_command(
            f"python3 - <<'PY'\n{script}\nPY",
            timeout=10,
        )
        if code == 0:
            length = next((line[len(_FILE_CHARS_PREFIX):] for line in err.splitlines()
                if line.startswith(_FILE_CHARS_PREFIX)), '')
            self._last_text_file_read = (dict(path=runtime_path, offset=max(0, int(offset)),
                max_chars=int(max_chars), total_chars=int(length)) if length.isdecimal() else None)
            return True, out
        if "ERR:NOT_FOUND" in err:
            return False, f"file not found: {runtime_path}"
        if "ERR:IS_A_DIR" in err:
            return False, f"is a directory: {runtime_path}"
        return False, err[:500]

    def write_text_file(
        self,
        runtime_path: str,
        content: str,
        *,
        append: bool = False,
    ) -> tuple[bool, str]:
        if not _is_writable_runtime_path(runtime_path):
            return False, "write path must stay under /work or /output"
        import tempfile as _tf
        import os as _os
        import subprocess as _sp
        import json as _json
        import uuid as _uuid
        if not self.container_id:
            return False, "Sandbox session not started"
        tmp_name = ""
        try:
            with _tf.NamedTemporaryFile(mode="w", suffix=".txt", encoding="utf-8", delete=False) as f:
                f.write(content)
                tmp_name = f.name
            parent = str(Path(runtime_path).parent)
            mkdir = self.execute_command(
                f"python3 - <<'PY'\nfrom pathlib import Path\nPath({_json.dumps(parent)}).mkdir(parents=True, exist_ok=True)\nPY",
                timeout=10,
            )
            if mkdir[0] != 0:
                return False, mkdir[2][:500]
            sandbox_tmp_path = f"/tmp/tool-runtime-write-{_uuid.uuid4().hex}.txt"
            result = _sp.run(
                ["docker", "cp", tmp_name, f"{self.container_id}:{sandbox_tmp_path}"],
                capture_output=True, text=True, timeout=15,
            )
            if result.returncode != 0:
                return False, result.stderr[:500]
            script = (
                "from pathlib import Path\n"
                f"target = Path({_json.dumps(runtime_path)})\n"
                f"source = Path({_json.dumps(sandbox_tmp_path)})\n"
                f"append = {bool(append)!r}\n"
                "target.parent.mkdir(parents=True, exist_ok=True)\n"
                "data = source.read_text(encoding='utf-8', errors='replace')\n"
                "with target.open('a' if append else 'w', encoding='utf-8') as fh:\n"
                "    fh.write(data)\n"
                "source.unlink(missing_ok=True)\n"
            )
            code, _, err = self.execute_command(
                f"python3 - <<'PY'\n{script}\nPY",
                timeout=10,
            )
            if code != 0:
                return False, err[:500]
            return True, ""
        except SandboxFatalError:
            raise
        except Exception as exc:
            return False, str(exc)[:500]
        finally:
            if tmp_name:
                try:
                    _os.unlink(tmp_name)
                except OSError:
                    pass

    def delete_runtime_file(self, runtime_path: str) -> tuple[bool, str]:
        if not _is_writable_runtime_path(runtime_path):
            return False, "delete path must stay under /work or /output"
        if not self.container_id:
            return False, "Sandbox session not started"
        code, _, err = self.execute_command(
            f"rm -f -- {shlex.quote(runtime_path)}",
            timeout=10,
        )
        if code != 0:
            return False, err[:500]
        return True, ""

    def list_directory(self, runtime_path: str, *, recursive: bool = False, max_entries: int = 200) -> tuple[bool, list[dict], str]:
        import json as _json
        script = (
            "import sys, json\n"
            "from pathlib import Path\n"
            f"path = Path({_json.dumps(runtime_path)})\n"
            f"recursive = {bool(recursive)!r}\n"
            f"max_entries = {int(max_entries)}\n"
            "if not path.exists():\n"
            "    print('ERR:NOT_FOUND', end='', file=sys.stderr)\n"
            "    sys.exit(2)\n"
            "if not path.is_dir():\n"
            "    print('ERR:NOT_A_DIR', end='', file=sys.stderr)\n"
            "    sys.exit(3)\n"
            "items = []\n"
            "iterator = path.rglob('*') if recursive else path.iterdir()\n"
            "for item in iterator:\n"
            "    rel = item.relative_to(path)\n"
            "    items.append({'path': str(rel) if str(rel) else '.', 'type': 'dir' if item.is_dir() else 'file'})\n"
            "    if len(items) >= max_entries:\n"
            "        break\n"
            "print(json.dumps(items, ensure_ascii=False), end='')\n"
        )
        code, out, err = self.execute_command(
            f"python3 - <<'PY'\n{script}\nPY",
            timeout=10,
        )
        if code != 0:
            if "ERR:NOT_FOUND" in err:
                return False, [], f"path not found: {runtime_path}"
            if "ERR:NOT_A_DIR" in err:
                return False, [], f"not a directory: {runtime_path}"
            return False, [], err[:500]
        try:
            import json as _json2
            return True, _json2.loads(out or "[]"), ""
        except Exception as exc:
            return False, [], str(exc)[:500]

# ─── nsjail backend ──────────────────────────────────────────────


class NsjailSandboxSession(SandboxSession):
    """nsjail-based sandbox — lightweight, multi-tenant friendly.

    Each execute_command spawns a new nsjail process sharing the same
    _work_dir and _output_dir (host tempdirs bind-mounted into sandbox).
    """

    backend_name = "nsjail"

    def __init__(
        self,
        *,
        image: str = "",  # ignored, compat with Docker interface
        input_dir: str,
        skill_dir: Optional[str] = None,
        timeout: int = 120,
        network_disabled: bool = True,
        memory_limit: str = "512m",
        cpu_limit: float = 1.0,
        run_id: str | None = None,  # ignored, compat with Docker labels
        sandbox_session_id: str | None = None,  # ignored, compat with Docker labels
        workspace_dir: str | None = None,
    ):
        from app.core.config import get_settings
        settings = get_settings()
        self.nsjail_bin = settings.nsjail_bin
        self.nsjail_cfg = settings.nsjail_cfg
        self.rootfs = settings.nsjail_rootfs
        # Raw paths — nsjail runs natively, no DinD mapping needed
        self.input_dir = input_dir
        self.skill_dir, self._skill_view = _model_skill_view(skill_dir)
        self.timeout = timeout
        self.network_disabled = network_disabled
        self.memory_limit = memory_limit
        self.cpu_limit = cpu_limit
        self.workspace_dir = Path(workspace_dir) if workspace_dir else None
        self._owns_workspace = self.workspace_dir is None
        self._work_dir: Optional[Path] = None
        self._output_dir: Optional[Path] = None

    def __enter__(self) -> "NsjailSandboxSession":
        t0 = time.monotonic()
        if self.workspace_dir is None:
            self._work_dir = Path(tempfile.mkdtemp(prefix="sandbox-work-"))
            self._output_dir = Path(tempfile.mkdtemp(prefix="sandbox-output-"))
        else:
            self._work_dir = self.workspace_dir / "work"
            self._output_dir = self.workspace_dir / "output"
            self._work_dir.mkdir(parents=True, exist_ok=True)
            self._output_dir.mkdir(parents=True, exist_ok=True)
        self._tmp_dir = Path(tempfile.mkdtemp(prefix="sandbox-tmp-"))
        self.start_ms = int((time.monotonic() - t0) * 1000)
        return self

    def __exit__(self, *args) -> None:
        if self._skill_view:
            self._skill_view.cleanup()
        disposable = [self._tmp_dir]
        if self._owns_workspace:
            disposable.extend([self._work_dir, self._output_dir])
        for d in disposable:
            if d and d.exists():
                shutil.rmtree(str(d), ignore_errors=True)

    def execute_command(self, command: str, timeout: int = 30) -> tuple[int, str, str]:
        self._reset_stdout_buffer()
        effective_timeout = min(timeout, self.timeout)
        cmd = [
            self.nsjail_bin,
            "--config", self.nsjail_cfg,
            "--time_limit", str(effective_timeout),
            # rootfs — injected at runtime, not hardcoded in cfg
            "--bindmount_ro", f"{self.rootfs}:/",
            # Writable /tmp — rootfs is read-only, so /tmp needs its own mount.
            # Using bind mount (not tmpfs) to avoid nsjail mount conflicts.
            "--bindmount", f"{str(self._tmp_dir)}:/tmp",
            # data mounts
            "--bindmount_ro", f"{self.input_dir}:/input",
            "--bindmount", f"{str(self._work_dir)}:/work",
            "--bindmount", f"{str(self._output_dir)}:/output",
        ]
        if self.skill_dir:
            cmd.extend(["--bindmount_ro", f"{self.skill_dir}:/skill"])
        if not self.network_disabled:
            cmd.extend(["--disable_clone_newnet"])
        mem_bytes = self._parse_memory(self.memory_limit)
        if mem_bytes:
            cmd.extend(["--cgroup_mem_max", str(mem_bytes)])
        cpu_ms = int(self.cpu_limit * 1000)
        cmd.extend(["--cgroup_cpu_ms_per_sec", str(cpu_ms)])
        # Must use absolute path — nsjail execve() does not search PATH
        cmd.extend(["--", "/bin/sh", "-c", command])

        try:
            result = subprocess.run(
                cmd, capture_output=True, text=True,
                timeout=effective_timeout + 5,
            )
            self._last_raw_stdout = result.stdout
            self._last_raw_stderr = result.stderr
            self._last_stdout_truncated = len(result.stdout) > 16000
            # Keep both head and tail of stderr so nsjail's trailing
            # "time limit" message is not truncated away by the 4KB cap.
            raw_stderr = result.stderr
            if len(raw_stderr) > 4000:
                stderr_out = raw_stderr[:2000] + "\n...(truncated)...\n" + raw_stderr[-2000:]
            else:
                stderr_out = raw_stderr
            return result.returncode, result.stdout[:16000], stderr_out
        except subprocess.TimeoutExpired:
            # buffer already reset at top
            return _WRAPPER_TIMEOUT_CODE, "", "nsjail: wrapper timeout (subprocess.TimeoutExpired)"
        except FileNotFoundError:
            raise RuntimeError(
                f"nsjail not found at {self.nsjail_bin}. "
                f"Install: apt install nsjail"
            )

    def _do_offload(self, content: str, sandbox_path: str) -> bool:
        """Write content to sandbox via bind-mounted _work_dir."""
        if not sandbox_path.startswith("/work/") or not self._work_dir:
            return False
        rel = sandbox_path[len("/work/"):]
        host_path = self._work_dir / rel
        try:
            host_path.write_text(content, encoding="utf-8")
            return True  # bind-mount makes it visible inside sandbox
        except OSError:
            logger.warning("offload failed: %s", host_path)
            return False

    def collect_output_artifacts(self, host_output_dir: str) -> list[dict]:
        if not self._output_dir:
            return []
        output_path = Path(host_output_dir)
        output_path.mkdir(parents=True, exist_ok=True)
        artifacts = []
        for f in self._output_dir.rglob("*"):
            if f.is_file():
                rel = f.relative_to(self._output_dir)
                dest = output_path / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(f), str(dest))
                artifacts.append({
                    "name": dest.name,
                    "path": str(rel),
                    "size_bytes": dest.stat().st_size,
                })
        return artifacts

    def copy_from_runtime(self, container_path: str, host_path: str) -> bool:
        if not container_path.startswith("/output"):
            return False
        rel = container_path[len("/output"):].lstrip("/")
        src = self._output_dir / rel if self._output_dir else None
        if src and src.is_file():
            shutil.copy2(str(src), host_path)
            return True
        return False

    def _resolve_runtime_path(self, runtime_path: str) -> Optional[Path]:
        if not runtime_path.startswith("/"):
            return None
        mapping = [
            ("/input", Path(self.input_dir)),
            ("/work", self._work_dir),
            ("/output", self._output_dir),
            ("/skill", Path(self.skill_dir) if self.skill_dir else None),
        ]
        for prefix, root in mapping:
            if root is None:
                continue
            if runtime_path == prefix or runtime_path.startswith(prefix + "/"):
                rel = runtime_path[len(prefix):].lstrip("/")
                candidate = (root / rel).resolve()
                root_resolved = root.resolve()
                if candidate == root_resolved or str(candidate).startswith(str(root_resolved) + os.sep):
                    return candidate
        return None

    def read_text_file(
        self,
        runtime_path: str,
        max_chars: int = 12000,
        offset: int = 0,
    ) -> tuple[bool, str]:
        target = self._resolve_runtime_path(runtime_path)
        if target is None:
            return False, "invalid runtime path"
        if not target.exists():
            return False, f"file not found: {runtime_path}"
        if target.is_dir():
            return False, f"is a directory: {runtime_path}"
        try:
            data = target.read_text(encoding="utf-8", errors="replace")
            start = max(0, int(offset))
            self._last_text_file_read = dict(path=runtime_path, offset=start,
                max_chars=int(max_chars), total_chars=len(data))
            return True, data[start:start + max_chars]
        except Exception as exc:
            return False, str(exc)[:500]

    def write_text_file(
        self,
        runtime_path: str,
        content: str,
        *,
        append: bool = False,
    ) -> tuple[bool, str]:
        if not _is_writable_runtime_path(runtime_path):
            return False, "write path must stay under /work or /output"
        target = self._resolve_runtime_path(runtime_path)
        if target is None:
            return False, "invalid runtime path"
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            mode = "a" if append else "w"
            with target.open(mode, encoding="utf-8") as fh:
                fh.write(content)
            return True, ""
        except Exception as exc:
            return False, str(exc)[:500]

    def delete_runtime_file(self, runtime_path: str) -> tuple[bool, str]:
        if not _is_writable_runtime_path(runtime_path):
            return False, "delete path must stay under /work or /output"
        target = self._resolve_runtime_path(runtime_path)
        if target is None:
            return False, "invalid runtime path"
        try:
            if target.is_file():
                target.unlink()
            return True, ""
        except Exception as exc:
            return False, str(exc)[:500]

    def list_directory(self, runtime_path: str, *, recursive: bool = False, max_entries: int = 200) -> tuple[bool, list[dict], str]:
        target = self._resolve_runtime_path(runtime_path)
        if target is None:
            return False, [], "invalid runtime path"
        if not target.exists():
            return False, [], f"path not found: {runtime_path}"
        if not target.is_dir():
            return False, [], f"not a directory: {runtime_path}"
        try:
            items = []
            iterator = target.rglob("*") if recursive else target.iterdir()
            for item in iterator:
                rel = item.relative_to(target)
                items.append({
                    "path": str(rel) if str(rel) else ".",
                    "type": "dir" if item.is_dir() else "file",
                })
                if len(items) >= max_entries:
                    break
            return True, items, ""
        except Exception as exc:
            return False, [], str(exc)[:500]

    @staticmethod
    def _parse_memory(mem_str: str) -> Optional[int]:
        mem_str = mem_str.strip().lower()
        if mem_str.endswith("g"):
            return int(float(mem_str[:-1]) * 1024 * 1024 * 1024)
        if mem_str.endswith("m"):
            return int(float(mem_str[:-1]) * 1024 * 1024)
        if mem_str.isdigit():
            return int(mem_str)
        return None


# ─── Exit classification ─────────────────────────────────────────

# Distinct code for Python-level wrapper timeout (subprocess.TimeoutExpired).
_WRAPPER_TIMEOUT_CODE = 124


def classify_exit(returncode: int, stderr: str = "") -> str:
    """Map sandbox exit code to structured reason.

    nsjail enforces time_limit by sending SIGKILL (exit 137), same as
    cgroup OOM. We disambiguate using stderr: nsjail logs "time limit"
    when the timer fires.
    """
    if returncode == 0:
        return "success"
    if returncode == _WRAPPER_TIMEOUT_CODE:
        return "timeout"  # Python subprocess.TimeoutExpired
    if returncode == 137:
        # SIGKILL — could be OOM or nsjail time_limit
        if "time limit" in stderr.lower() or "timed out" in stderr.lower():
            return "timeout"
        return "oom"
    return "error"


# ─── Backend resolution ──────────────────────────────────────────

_effective_backend: Optional[str] = None


def _check_nsjail_runnable() -> bool:
    """Actually run nsjail with the full runtime contract to verify it works.

    Exercises: rootfs, /input (ro), /work (rw), /output (rw), sh -c,
    AND cgroup resource limits (same flags as execute_command()).
    """
    from app.core.config import get_settings
    settings = get_settings()
    try:
        # Create real tempdirs to exercise writable bind mounts
        work = Path(tempfile.mkdtemp(prefix="nsjail-probe-work-"))
        output = Path(tempfile.mkdtemp(prefix="nsjail-probe-output-"))
        inp = Path(tempfile.mkdtemp(prefix="nsjail-probe-input-"))
        tmp = Path(tempfile.mkdtemp(prefix="nsjail-probe-tmp-"))
        try:
            r = subprocess.run(
                [
                    settings.nsjail_bin,
                    "--config", settings.nsjail_cfg,
                    "--bindmount_ro", f"{settings.nsjail_rootfs}:/",
                    "--bindmount", f"{str(tmp)}:/tmp",
                    "--bindmount_ro", f"{str(inp)}:/input",
                    "--bindmount", f"{str(work)}:/work",
                    "--bindmount", f"{str(output)}:/output",
                    "--time_limit", "5",
                    # Include cgroup flags — same as execute_command() uses
                    "--cgroup_mem_max", "536870912",   # 512MB
                    "--cgroup_cpu_ms_per_sec", "1000",  # 1 core
                    "--", "/bin/sh", "-c",
                    "touch /work/probe && echo ok > /output/probe",
                ],
                capture_output=True, timeout=10,
            )
            if r.returncode != 0:
                logger.warning("nsjail probe failed: rc=%d stderr=%s", r.returncode, r.stderr[:200])
                return False
            # Verify writable mounts actually worked
            if not (work / "probe").exists() or not (output / "probe").exists():
                logger.warning("nsjail probe: mount writes not visible on host")
                return False
            return True
        finally:
            shutil.rmtree(str(work), ignore_errors=True)
            shutil.rmtree(str(output), ignore_errors=True)
            shutil.rmtree(str(inp), ignore_errors=True)
            shutil.rmtree(str(tmp), ignore_errors=True)
    except Exception as exc:
        logger.warning("nsjail probe exception: %s", exc)
        return False


def _check_docker_available() -> bool:
    """Check if Docker daemon is reachable."""
    try:
        r = subprocess.run(
            ["docker", "info"],
            capture_output=True, timeout=10,
        )
        return r.returncode == 0
    except Exception:
        return False


def resolve_effective_backend() -> str:
    """Resolve actual sandbox backend.

    Successful results ("nsjail" or "docker") are cached per process.
    "none" is NOT cached — transient failures (e.g. Docker not ready
    at boot) will be re-probed on the next call.
    """
    global _effective_backend
    if _effective_backend is not None:
        return _effective_backend

    from app.core.config import get_settings
    settings = get_settings()

    if settings.sandbox_backend == "nsjail":
        if sys.platform == "linux" and _check_nsjail_runnable():
            _effective_backend = "nsjail"
            return "nsjail"
        # nsjail unavailable — verify Docker works before caching it as fallback
        if _check_docker_available():
            logger.warning(
                "nsjail unavailable (platform=%s), falling back to Docker",
                sys.platform,
            )
            _effective_backend = "docker"
            return "docker"
        # Neither backend works — do NOT cache, allow re-probe
        logger.error("Neither nsjail nor Docker is available")
        return "none"

    # Configured as docker — verify it's available
    if not _check_docker_available():
        logger.error("Docker configured but not available")
        return "none"  # do NOT cache, allow re-probe
    _effective_backend = "docker"
    return "docker"


def create_sandbox_session(**kwargs) -> SandboxSession:
    """Create sandbox session using resolved backend.

    Raises RuntimeError if configured=nsjail, effective=docker, and strict=true.
    """
    from app.core.config import get_settings
    settings = get_settings()
    backend = resolve_effective_backend()

    # No usable backend
    if backend == "none":
        raise RuntimeError("No sandbox backend available (neither nsjail nor Docker)")

    # Configured nsjail but fell back to docker
    if (
        settings.sandbox_backend == "nsjail"
        and backend == "docker"
        and settings.sandbox_nsjail_strict
    ):
        raise RuntimeError(
            "nsjail unavailable and SANDBOX_NSJAIL_STRICT=true prevents Docker fallback"
        )

    if backend == "nsjail":
        requested_image = kwargs.get("image", "skill-runtime:latest")
        if requested_image and requested_image != "skill-runtime:latest":
            # Non-default image can't run on shared rootfs — need Docker
            if settings.sandbox_nsjail_strict:
                raise RuntimeError(
                    f"Non-default sandbox_image '{requested_image}' requires Docker, "
                    f"but SANDBOX_NSJAIL_STRICT=true prevents Docker fallback"
                )
            if not _check_docker_available():
                raise RuntimeError(
                    f"Non-default sandbox_image '{requested_image}' requires Docker, "
                    f"but Docker is not available on this host"
                )
            logger.info(
                "Non-default sandbox_image '%s' requested, routing to Docker for this run",
                requested_image,
            )
            return DockerSandboxSession(**kwargs)
        return NsjailSandboxSession(**kwargs)
    return DockerSandboxSession(**kwargs)
