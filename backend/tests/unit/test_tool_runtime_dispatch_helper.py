from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext


class FakeSandboxSession:
    def __init__(self):
        self.files: dict[str, str] = {
            "/skill/template.html": "<html>",
            "/work/input.txt": "hello world",
        }
        self.last_stdout_was_truncated = False
        self.offloaded: list[str] = []

    def read_text_file(self, path: str, max_chars: int = 12000, offset: int = 0):
        if path not in self.files:
            return False, "not found"
        content = self.files[path]
        return True, content[offset:offset + max_chars]

    def write_text_file(self, path: str, content: str, append: bool = False):
        if append:
            self.files[path] = self.files.get(path, "") + content
        else:
            self.files[path] = content
        return True, ""

    def list_directory(self, path: str, *, recursive: bool = False, max_entries: int = 200):
        prefix = path.rstrip("/") + "/"
        entries = []
        for file_path in sorted(self.files):
            if not file_path.startswith(prefix):
                continue
            rel = file_path[len(prefix):]
            if not recursive and "/" in rel:
                continue
            entries.append({"type": "file", "name": Path(file_path).name, "path": rel})
            if len(entries) >= max_entries:
                break
        return True, entries, ""

    def execute_command(self, command: str, timeout: int = 30):
        return 0, "command stdout", ""

    def offload_last_stdout(self, path: str) -> bool:
        self.offloaded.append(path)
        self.files[path] = "command stdout"
        return True


def _dispatch_ctx(
    *,
    session: FakeSandboxSession | None = None,
    strategy: dict | None = None,
    version_meta: dict | None = None,
    yibao_runtime_active: bool = False,
) -> SandboxDispatchContext:
    return SandboxDispatchContext(
        session=session or FakeSandboxSession(),
        warnings=[],
        trace_steps=[],
        emit=lambda *a, **k: None,
        strategy=strategy or {},
        version_meta=version_meta or {},
        yibao_runtime_active=yibao_runtime_active,
    )


class TestToolRuntimeDispatchHelper(unittest.TestCase):
    def test_read_file_success(self):
        from app.services.deep_agent_tool_runtime_service import _dispatch_sandbox_tool

        ctx = _dispatch_ctx()
        result = _dispatch_sandbox_tool(
            "read_file",
            {"path": "/work/input.txt", "offset": 6, "max_chars": 5},
            dispatch_ctx=ctx,
        )

        self.assertTrue(result.payload["ok"])
        self.assertEqual(result.payload["content"], "world")
        self.assertFalse(result.blocked_after_bootstrap)

    def test_constrained_html_blocks_skill_reads_after_bootstrap(self):
        from app.services.deep_agent_tool_runtime_service import _dispatch_sandbox_tool

        ctx = _dispatch_ctx(
            strategy={"constrained_html_mode": True, "minimum_output_writes": 2},
        )
        ctx.counters.auto_bootstrap_written = True
        ctx.counters.html_output_write_count = 1

        result = _dispatch_sandbox_tool(
            "read_file",
            {"path": "/skill/template.html"},
            dispatch_ctx=ctx,
        )

        self.assertFalse(result.payload["ok"])
        self.assertTrue(result.blocked_after_bootstrap)
        self.assertIn("tool_runtime_constrained_html_blocked_skill_read_after_bootstrap", ctx.warnings)

    def test_yibao_final_artifact_write_is_blocked(self):
        from app.services.deep_agent_tool_runtime_service import _dispatch_sandbox_tool

        ctx = _dispatch_ctx(yibao_runtime_active=True)

        result = _dispatch_sandbox_tool(
            "write_file",
            {"path": "/output/yibao_appeal_result.json", "content": "{}"},
            dispatch_ctx=ctx,
        )

        self.assertFalse(result.payload["ok"])
        self.assertTrue(result.payload["blocked"])
        self.assertIn("tool_runtime_yibao_final_artifact_write_blocked", ctx.warnings)

    def test_execute_command_stdout_offload_uses_shared_counter_step(self):
        from app.services.deep_agent_tool_runtime_service import _dispatch_sandbox_tool

        session = FakeSandboxSession()
        session.last_stdout_was_truncated = True
        ctx = _dispatch_ctx(session=session)
        ctx.counters.tool_calls_executed = 7

        result = _dispatch_sandbox_tool(
            "execute_command",
            {"command": "echo hi", "cwd": "/work", "timeout_seconds": 60},
            dispatch_ctx=ctx,
        )

        self.assertTrue(result.payload["ok"])
        self.assertEqual(result.payload["stdout_offload_path"], "/work/tool_runtime_step_7_stdout.txt")
        self.assertEqual(session.offloaded, ["/work/tool_runtime_step_7_stdout.txt"])


if __name__ == "__main__":
    unittest.main()
