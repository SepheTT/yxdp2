from __future__ import annotations

import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.tool_runtime.registry import (
    Realm,
    ToolBuilder,
    ToolDispatchResult,
    ToolSpec,
    build_runtime_tool_set,
)
from app.services.tool_runtime.run_tool_context import RunToolContext
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext


def _run_ctx() -> RunToolContext:
    return RunToolContext(run_id="r1", user_id="u1", is_admin=False)


def _run_ctx_with_case_context() -> RunToolContext:
    return RunToolContext(
        run_id="r1",
        user_id="u1",
        is_admin=False,
        case_context_snapshot={"schema_version": "case_context_snapshot_v1", "source": "synthetic_eval"},
    )


def _dispatch_ctx() -> SandboxDispatchContext:
    return SandboxDispatchContext(
        session=object(),
        warnings=[],
        trace_steps=[],
        emit=lambda *a, **k: None,
        strategy={},
        version_meta={},
    )


def _builder(name: str) -> ToolBuilder:
    return ToolBuilder(
        schema={"type": "function", "function": {"name": name, "parameters": {"type": "object"}}},
        build_executor=lambda _rctx, _dctx: lambda args: ToolDispatchResult({"ok": True, "name": name, "args": args}),
    )


class TestToolRegistry(unittest.TestCase):
    def test_sandbox_spec_builds_schema_and_executor(self):
        spec = ToolSpec(
            name="read_file",
            realm=Realm.SANDBOX,
            access="read",
            side_effect=False,
            mints_evidence=False,
        )

        rts = build_runtime_tool_set(
            [spec],
            {"read_file": _builder("read_file")},
            run_ctx=_run_ctx(),
            dispatch_ctx=_dispatch_ctx(),
        )

        self.assertEqual(rts.schemas[0]["function"]["name"], "read_file")
        self.assertEqual(rts.dispatch("read_file", {"path": "/work/a.txt"}).payload["ok"], True)

    def test_declared_search_skill_kb_host_read_is_allowed(self):
        spec = ToolSpec(
            name="search_skill_kb",
            realm=Realm.HOST_DB,
            access="read",
            side_effect=False,
            mints_evidence=True,
            required_context=("user_id", "is_admin"),
        )

        rts = build_runtime_tool_set(
            [spec],
            {"search_skill_kb": _builder("search_skill_kb")},
            run_ctx=_run_ctx(),
            dispatch_ctx=_dispatch_ctx(),
        )

        self.assertEqual(rts.schemas[0]["function"]["name"], "search_skill_kb")
        self.assertEqual(rts.dispatch("search_skill_kb", {"query": "ppi"}).payload["ok"], True)

    def test_kb_v2_finalize_is_allowed_only_on_default_agent_substrate(self):
        from app.services.default_agent_constants import (
            DEFAULT_AGENT_RUNTIME_ADAPTER,
            DEFAULT_AGENT_SKILL_ID,
        )

        spec = ToolSpec(
            name="finalize_kb_answer_v2",
            realm=Realm.HOST_DB,
            access="read",
            side_effect=False,
            mints_evidence=False,
            required_context=("user_id",),
        )
        context = _dispatch_ctx()
        context.host_conn = object()
        context.version_meta = {
            "skill_id": DEFAULT_AGENT_SKILL_ID,
            "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
        }
        tool_set = build_runtime_tool_set(
            [spec],
            {spec.name: _builder(spec.name)},
            run_ctx=_run_ctx(),
            dispatch_ctx=context,
        )
        self.assertIn(spec.name, tool_set.executors)

        context.version_meta = {"skill_id": "normal-skill"}
        with self.assertRaisesRegex(ValueError, "realm/access not allowed"):
            build_runtime_tool_set(
                [spec],
                {spec.name: _builder(spec.name)},
                run_ctx=_run_ctx(),
                dispatch_ctx=context,
            )

    def test_other_host_db_and_host_process_are_rejected(self):
        cases = [
            ToolSpec("query_data_table", Realm.HOST_DB, "read", False, False),
            ToolSpec("search_skill_kb", Realm.HOST_DB, "write", True, True),
            ToolSpec("read_case_context", Realm.HOST_DB, "read", False, False),
            ToolSpec("read_case_context", Realm.HOST_CONTEXT, "write", True, False),
            ToolSpec("run_script", Realm.HOST_PROCESS, "write", True, False),
        ]
        for spec in cases:
            with self.subTest(spec=spec):
                with self.assertRaises(ValueError):
                    build_runtime_tool_set(
                        [spec],
                        {spec.name: _builder(spec.name)},
                        run_ctx=_run_ctx_with_case_context(),
                        dispatch_ctx=_dispatch_ctx(),
                    )

    def test_declared_read_case_context_host_context_read_is_allowed(self):
        spec = ToolSpec(
            name="read_case_context",
            realm=Realm.HOST_CONTEXT,
            access="read",
            side_effect=False,
            mints_evidence=False,
            required_context=("case_context_snapshot",),
        )

        rts = build_runtime_tool_set(
            [spec],
            {"read_case_context": _builder("read_case_context")},
            run_ctx=_run_ctx_with_case_context(),
            dispatch_ctx=_dispatch_ctx(),
        )

        self.assertEqual(rts.schemas[0]["function"]["name"], "read_case_context")
        self.assertTrue(rts.dispatch("read_case_context", {"section": "all"}).payload["ok"])

    def test_run_state_task_tools_are_allowed_and_fail_closed(self):
        allowed = [
            ToolSpec("task_list", Realm.RUN_STATE, "read", False, False),
            ToolSpec("task_get", Realm.RUN_STATE, "read", False, False),
            ToolSpec("task_create", Realm.RUN_STATE, "write", True, False),
            ToolSpec("task_update", Realm.RUN_STATE, "write", True, False),
        ]
        tool_set = build_runtime_tool_set(
            allowed,
            {spec.name: _builder(spec.name) for spec in allowed},
            run_ctx=_run_ctx(),
            dispatch_ctx=_dispatch_ctx(),
        )

        self.assertEqual(set(tool_set.executors), {"task_list", "task_get", "task_create", "task_update"})

        rejected = [
            ToolSpec("run_script", Realm.RUN_STATE, "write", True, False),
            ToolSpec("task_create", Realm.RUN_STATE, "read", False, False),
            ToolSpec("task_update", Realm.RUN_STATE, "write", False, False),
            ToolSpec("task_list", Realm.RUN_STATE, "read", False, True),
        ]
        for spec in rejected:
            with self.subTest(spec=spec):
                with self.assertRaisesRegex(ValueError, "realm/access not allowed"):
                    build_runtime_tool_set(
                        [spec],
                        {spec.name: _builder(spec.name)},
                        run_ctx=_run_ctx(),
                        dispatch_ctx=_dispatch_ctx(),
                    )

    def test_required_context_is_enforced_but_kb_scope_is_not_required(self):
        spec = ToolSpec(
            name="search_skill_kb",
            realm=Realm.HOST_DB,
            access="read",
            side_effect=False,
            mints_evidence=True,
            required_context=("user_id", "is_admin"),
        )

        build_runtime_tool_set(
            [spec],
            {"search_skill_kb": _builder("search_skill_kb")},
            run_ctx=RunToolContext(run_id="r1", user_id="u1", is_admin=False, kb_scope=None),
            dispatch_ctx=_dispatch_ctx(),
        )

        missing = ToolSpec(
            name="search_skill_kb",
            realm=Realm.HOST_DB,
            access="read",
            side_effect=False,
            mints_evidence=True,
            required_context=("case_id",),
        )
        with self.assertRaisesRegex(ValueError, "missing required context"):
            build_runtime_tool_set(
                [missing],
                {"search_skill_kb": _builder("search_skill_kb")},
                run_ctx=_run_ctx(),
                dispatch_ctx=_dispatch_ctx(),
            )

    def test_required_role_is_enforced(self):
        spec = ToolSpec(
            name="read_file",
            realm=Realm.SANDBOX,
            access="read",
            side_effect=False,
            mints_evidence=False,
            required_role="admin",
        )

        with self.assertRaisesRegex(ValueError, "required role"):
            build_runtime_tool_set(
                [spec],
                {"read_file": _builder("read_file")},
                run_ctx=_run_ctx(),
                dispatch_ctx=_dispatch_ctx(),
            )

    def test_viewer_catalog_excludes_side_effect_tools_before_context_checks(self):
        specs = [
            ToolSpec("read_file", Realm.SANDBOX, "read", False, False),
            ToolSpec(
                "write_file",
                Realm.SANDBOX,
                "write",
                True,
                False,
                required_context=("case_id",),
                required_role="member",
            ),
        ]
        viewer = RunToolContext.from_run(run_id="r1", user_id="viewer-1", role="viewer")

        tool_set = build_runtime_tool_set(
            specs,
            {spec.name: _builder(spec.name) for spec in specs},
            run_ctx=viewer,
            dispatch_ctx=_dispatch_ctx(),
        )

        self.assertEqual([schema["function"]["name"] for schema in tool_set.schemas], ["read_file"])
        self.assertNotIn("write_file", tool_set.executors)

    def test_unknown_tool_returns_safe_payload_not_keyerror(self):
        spec = ToolSpec(
            name="read_file",
            realm=Realm.SANDBOX,
            access="read",
            side_effect=False,
            mints_evidence=False,
        )
        rts = build_runtime_tool_set(
            [spec],
            {"read_file": _builder("read_file")},
            run_ctx=_run_ctx(),
            dispatch_ctx=_dispatch_ctx(),
        )

        result = rts.dispatch("run_script", {"script_name": "x.py"})

        self.assertEqual(result, ToolDispatchResult({"ok": False, "error": "未知工具: run_script"}))

    def test_default_hook_fields_are_noops(self):
        spec = ToolSpec(
            name="read_file",
            realm=Realm.SANDBOX,
            access="read",
            side_effect=False,
            mints_evidence=False,
        )
        rts = build_runtime_tool_set(
            [spec],
            {"read_file": _builder("read_file")},
            run_ctx=_run_ctx(),
            dispatch_ctx=_dispatch_ctx(),
        )
        args = {"path": "/work/a.txt"}

        self.assertIs(rts.observability_args("read_file", args), args)
        self.assertIsNone(rts.result_trace_preview("read_file", {"ok": True}))
        self.assertIsNone(rts.display("read_file", args))
        self.assertEqual(rts.dispatch("read_file", args).payload["ok"], True)

    def test_optional_hooks_are_collected_and_dispatched_by_tool_name(self):
        spec = ToolSpec(
            name="read_file",
            realm=Realm.SANDBOX,
            access="read",
            side_effect=False,
            mints_evidence=False,
        )
        builder = ToolBuilder(
            schema={"type": "function", "function": {"name": "read_file", "parameters": {"type": "object"}}},
            build_executor=lambda _rctx, _dctx: lambda args: ToolDispatchResult({"ok": True, "args": args}),
            redact_args=lambda args: {**args, "redacted_args": True},
            redact_result=lambda payload: {**payload, "redacted_result": True},
            display_projection=lambda args, payload=None: {
                "display_title": "hooked",
                "display_summary": str(bool(payload)),
            },
        )

        rts = build_runtime_tool_set(
            [spec],
            {"read_file": builder},
            run_ctx=_run_ctx(),
            dispatch_ctx=_dispatch_ctx(),
        )

        self.assertEqual(rts.observability_args("read_file", {"path": "/x"}), {"path": "/x", "redacted_args": True})
        self.assertEqual(rts.result_trace_preview("read_file", {"ok": True}), {"ok": True, "redacted_result": True})
        self.assertEqual(
            rts.display("read_file", {"path": "/x"}, {"ok": True}),
            {"display_title": "hooked", "display_summary": "True"},
        )
        self.assertEqual(rts.observability_args("missing", {"x": 1}), {"x": 1})
        self.assertIsNone(rts.result_trace_preview("missing", {"ok": True}))
        self.assertIsNone(rts.display("missing", {}))

    def test_missing_catalog_entry_is_explicit_error(self):
        spec = ToolSpec(
            name="read_file",
            realm=Realm.SANDBOX,
            access="read",
            side_effect=False,
            mints_evidence=False,
        )

        with self.assertRaisesRegex(ValueError, "missing tool builder"):
            build_runtime_tool_set([spec], {}, run_ctx=_run_ctx(), dispatch_ctx=_dispatch_ctx())

    def test_dispatch_result_default(self):
        result = ToolDispatchResult({"ok": True})

        self.assertFalse(result.blocked_after_bootstrap)


if __name__ == "__main__":
    unittest.main()
