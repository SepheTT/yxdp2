from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.tool_runtime.run_tool_context import RunToolContext
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext


class FakeSandboxSession:
    def __init__(self):
        self.files: dict[str, str] = {}
        self.last_stdout_was_truncated = False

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


class TestHarnessB1aSmoke(unittest.TestCase):
    def test_registry_tool_set_dispatches_existing_sandbox_tools(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set

        session = FakeSandboxSession()
        tool_set = _build_tool_runtime_tool_set(
            run_ctx=RunToolContext(run_id="r-smoke", user_id="u1", is_admin=False),
            dispatch_ctx=SandboxDispatchContext(
                session=session,
                warnings=[],
                trace_steps=[],
                emit=lambda *a, **k: None,
                strategy={},
                version_meta={},
            ),
        )

        write_result = tool_set.dispatch(
            "write_file",
            {"path": "/work/smoke.txt", "content": "ok", "overwrite": True},
        )
        read_result = tool_set.dispatch(
            "read_file",
            {"path": "/work/smoke.txt"},
        )
        run_script_result = tool_set.dispatch("run_script", {"script_name": "x.py"})

        self.assertTrue(write_result.payload["ok"])
        self.assertTrue(read_result.payload["ok"])
        self.assertEqual(read_result.payload["content"], "ok")
        self.assertFalse(run_script_result.payload["ok"])
        self.assertEqual(set(tool_set.executors), {"read_file", "write_file", "list_files", "execute_command"})


if __name__ == "__main__":
    unittest.main()
