from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.general_agent_runtime_service import DeepAgentError
from app.services.tool_runtime.registry import ToolBuilder, ToolDispatchResult
from app.services.tool_runtime.run_tool_context import RunToolContext
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext


def _snapshot():
    return {
        "schema_version": "case_context_snapshot_v1",
        "source": "synthetic_eval",
        "case_id": "synthetic-case-1",
        "case_version": 1,
        "patient_context": {"age": 72},
        "patient_facts": {"medication": "omeprazole"},
        "clinical_facts": {"diagnosis": "gerd"},
        "documents": [{"doc_id": "doc-1", "title": "synthetic summary"}],
        "warnings": [],
    }


def _run_ctx(*, snapshot: dict | None = None) -> RunToolContext:
    return RunToolContext(
        run_id="r1",
        user_id="u1",
        is_admin=False,
        case_context_snapshot=snapshot,
    )


def _dispatch_ctx(version_meta: dict | None = None, *, host_conn: object | None = object()) -> SandboxDispatchContext:
    return SandboxDispatchContext(
        session=object(),
        warnings=[],
        trace_steps=[],
        emit=lambda *a, **k: None,
        strategy={},
        version_meta=version_meta or {},
        host_conn=host_conn,
    )


def _canonical(*tools: str) -> str:
    return json.dumps(
        {"schema_version": "tool_runtime_tools_v1", "enabled_tools": list(tools)},
        ensure_ascii=False,
    )


class TestToolRuntimeHostCaseContext(unittest.TestCase):
    def test_undeclared_keeps_four_sandbox_tools(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set

        tool_set = _build_tool_runtime_tool_set(run_ctx=_run_ctx(), dispatch_ctx=_dispatch_ctx())

        self.assertEqual(
            [schema["function"]["name"] for schema in tool_set.schemas],
            ["read_file", "write_file", "list_files", "execute_command"],
        )
        self.assertNotIn("read_case_context", tool_set.executors)

    def test_declared_but_flag_off_fails_before_llm(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set

        with patch(
            "app.services.deep_agent_tool_runtime_service.get_settings",
            return_value=SimpleNamespace(tool_runtime_case_context_enabled=False),
        ):
            with self.assertRaisesRegex(DeepAgentError, "case context tools disabled"):
                _build_tool_runtime_tool_set(
                    run_ctx=_run_ctx(snapshot=_snapshot()),
                    dispatch_ctx=_dispatch_ctx({"tool_runtime_tools_json": _canonical("read_case_context")}),
                )

    def test_flag_on_but_missing_context_fails_before_llm(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set

        with patch(
            "app.services.deep_agent_tool_runtime_service.get_settings",
            return_value=SimpleNamespace(tool_runtime_case_context_enabled=True),
        ):
            with self.assertRaisesRegex(DeepAgentError, "requires case_context_snapshot"):
                _build_tool_runtime_tool_set(
                    run_ctx=_run_ctx(snapshot=None),
                    dispatch_ctx=_dispatch_ctx({"tool_runtime_tools_json": _canonical("read_case_context")}),
                )

    def test_flag_on_valid_context_exposes_and_dispatches_tool_without_host_conn(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set

        with patch(
            "app.services.deep_agent_tool_runtime_service.get_settings",
            return_value=SimpleNamespace(tool_runtime_case_context_enabled=True),
        ):
            tool_set = _build_tool_runtime_tool_set(
                run_ctx=_run_ctx(snapshot=_snapshot()),
                dispatch_ctx=_dispatch_ctx(
                    {"tool_runtime_tools_json": _canonical("read_case_context")},
                    host_conn=None,
                ),
            )

        self.assertIn("read_case_context", tool_set.executors)
        payload = tool_set.dispatch("read_case_context", {"section": "patient_context"}).payload
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["context"], {"age": 72})

    def test_case_context_and_search_can_coexist_without_evidence_ledger_side_effect(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set

        builder = ToolBuilder(
            schema={"type": "function", "function": {"name": "search_skill_kb"}},
            build_executor=lambda _rctx, _dctx: lambda args: ToolDispatchResult({"results": [], "total": 0}),
        )
        ctx = _dispatch_ctx(
            {
                "skill_id": "sk-1",
                "tool_runtime_tools_json": _canonical("search_skill_kb", "read_case_context"),
            },
            host_conn=object(),
        )
        with patch(
            "app.services.deep_agent_tool_runtime_service.get_settings",
            return_value=SimpleNamespace(
                tool_runtime_case_context_enabled=True,
                tool_runtime_evidence_tokens_enabled=False,
            ),
        ), patch(
            "app.services.deep_agent_tool_runtime_service.build_search_skill_kb_runtime_tool",
            return_value=builder,
        ):
            tool_set = _build_tool_runtime_tool_set(run_ctx=_run_ctx(snapshot=_snapshot()), dispatch_ctx=ctx)

        self.assertIn("search_skill_kb", tool_set.executors)
        self.assertIn("read_case_context", tool_set.executors)
        self.assertIsNone(ctx.evidence_ledger)


if __name__ == "__main__":
    unittest.main()
