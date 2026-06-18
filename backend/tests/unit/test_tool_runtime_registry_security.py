from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.tool_runtime.registry import Realm, ToolBuilder, ToolDispatchResult, ToolSpec, build_runtime_tool_set
from app.services.tool_runtime.run_tool_context import RunToolContext
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext


def _run_ctx() -> RunToolContext:
    return RunToolContext(run_id="r1", user_id="u1", is_admin=False)


def _dispatch_ctx(version_meta: dict | None = None) -> SandboxDispatchContext:
    return SandboxDispatchContext(
        session=object(),
        warnings=[],
        trace_steps=[],
        emit=lambda *a, **k: None,
        strategy={},
        version_meta=version_meta or {},
    )


class TestToolRuntimeRegistrySecurity(unittest.TestCase):
    def test_b1a_exposes_only_existing_sandbox_tools(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set

        tool_set = _build_tool_runtime_tool_set(run_ctx=_run_ctx(), dispatch_ctx=_dispatch_ctx())

        self.assertEqual(
            [schema["function"]["name"] for schema in tool_set.schemas],
            ["read_file", "write_file", "list_files", "execute_command"],
        )
        self.assertEqual(set(tool_set.executors), {"read_file", "write_file", "list_files", "execute_command"})
        self.assertNotIn("run_script", tool_set.executors)

    def test_version_metadata_allowed_tools_cannot_add_tools_in_b1a(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set

        tool_set = _build_tool_runtime_tool_set(
            run_ctx=_run_ctx(),
            dispatch_ctx=_dispatch_ctx({"allowed_tools": ["run_script"], "tools": ["host_db_query"]}),
        )

        self.assertEqual(set(tool_set.executors), {"read_file", "write_file", "list_files", "execute_command"})

    def test_host_realm_specs_fail_closed(self):
        for realm in (Realm.HOST_DB, Realm.HOST_PROCESS):
            with self.subTest(realm=realm):
                spec = ToolSpec(
                    name="host_tool",
                    realm=realm,
                    access="write",
                    side_effect=True,
                    mints_evidence=False,
                )
                catalog = {
                    "host_tool": ToolBuilder(
                        schema={"type": "function", "function": {"name": "host_tool"}},
                        build_executor=lambda _rctx, _dctx: lambda args: ToolDispatchResult({"ok": True}),
                    )
                }

                with self.assertRaisesRegex(ValueError, "not allowed|realm/access"):
                    build_runtime_tool_set([spec], catalog, run_ctx=_run_ctx(), dispatch_ctx=_dispatch_ctx())

    def test_unknown_tool_is_safe_payload(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set

        tool_set = _build_tool_runtime_tool_set(run_ctx=_run_ctx(), dispatch_ctx=_dispatch_ctx())

        result = tool_set.dispatch("run_script", {"script_name": "x.py"})

        self.assertEqual(result.payload, {"ok": False, "error": "未知工具: run_script"})


if __name__ == "__main__":
    unittest.main()
