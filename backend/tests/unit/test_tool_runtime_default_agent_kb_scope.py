"""Wiring tests: the Default Agent substrate resolves its own readable KB scope
and passes it to search_skill_kb as explicit bound_doc_ids, while a normal skill
keeps the binding-table path untouched.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.default_agent_constants import (  # noqa: E402
    DEFAULT_AGENT_RUNTIME_ADAPTER,
    DEFAULT_AGENT_SKILL_ID,
)
from app.services.tool_runtime.registry import ToolBuilder, ToolDispatchResult  # noqa: E402
from app.services.tool_runtime.run_tool_context import RunToolContext  # noqa: E402
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext  # noqa: E402


def _canonical() -> str:
    return json.dumps(
        {"schema_version": "tool_runtime_tools_v1", "enabled_tools": ["search_skill_kb"]},
        ensure_ascii=False,
    )


def _default_agent_version_meta() -> dict:
    return {
        "skill_id": DEFAULT_AGENT_SKILL_ID,
        "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
        "tool_runtime_tools_json": _canonical(),
    }


def _normal_version_meta() -> dict:
    return {"skill_id": "sk-normal", "tool_runtime_tools_json": _canonical()}


def _dispatch_ctx(version_meta: dict) -> SandboxDispatchContext:
    return SandboxDispatchContext(
        session=object(),
        warnings=[],
        trace_steps=[],
        emit=lambda *a, **k: None,
        strategy={},
        version_meta=version_meta,
        host_conn=object(),
    )


def _run_ctx(**kwargs) -> RunToolContext:
    return RunToolContext(run_id="r1", user_id="u1", is_admin=False, **kwargs)


def _stub_builder() -> ToolBuilder:
    return ToolBuilder(
        schema={"type": "function", "function": {"name": "search_skill_kb"}},
        build_executor=lambda _rctx, _dctx: lambda args: ToolDispatchResult({"results": [], "total": 0}),
    )


class TestDefaultAgentKbScopeWiring(unittest.TestCase):
    def test_default_agent_resolves_scope_and_passes_bound_doc_ids(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set

        scope_summary = {"mode": "all_readable_formal_kb", "doc_count": 2,
                         "sample_doc_titles": ["旧药典"], "excluded_reason_counts": {}}
        ctx = _dispatch_ctx(_default_agent_version_meta())
        with patch(
            "app.services.deep_agent_tool_runtime_service.resolve_default_agent_kb_doc_ids",
            return_value=(["doc-1", "doc-2"], scope_summary),
        ) as mock_resolve, patch(
            "app.services.deep_agent_tool_runtime_service.build_search_skill_kb_runtime_tool",
            return_value=_stub_builder(),
        ) as mock_build:
            tool_set = _build_tool_runtime_tool_set(run_ctx=_run_ctx(), dispatch_ctx=ctx)

        self.assertIn("search_skill_kb", tool_set.executors)
        mock_resolve.assert_called_once()
        # runtime_file_ids intentionally NOT forwarded (inherited files must not narrow)
        self.assertIsNone(mock_resolve.call_args.kwargs["runtime_file_ids"])
        # resolved doc ids passed as explicit bound_doc_ids
        self.assertEqual(mock_build.call_args.kwargs["bound_doc_ids"], ["doc-1", "doc-2"])
        # scope summary stored for the trace
        self.assertEqual(ctx.default_agent_kb_scope, scope_summary)

    def test_default_agent_chat_session_id_forwarded_from_audit_context(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set

        ctx = _dispatch_ctx(_default_agent_version_meta())
        run_ctx = _run_ctx(audit_source_context={"chat_session_id": "sess-9", "runtime_file_ids": ["f-x"]})
        with patch(
            "app.services.deep_agent_tool_runtime_service.resolve_default_agent_kb_doc_ids",
            return_value=(["doc-1"], {"mode": "all_readable_formal_kb"}),
        ) as mock_resolve, patch(
            "app.services.deep_agent_tool_runtime_service.build_search_skill_kb_runtime_tool",
            return_value=_stub_builder(),
        ):
            _build_tool_runtime_tool_set(run_ctx=run_ctx, dispatch_ctx=ctx)

        self.assertEqual(mock_resolve.call_args.kwargs["chat_session_id"], "sess-9")

    def test_default_agent_empty_scope_hides_tool_and_keeps_warning(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set

        empty_summary = {"mode": "no_readable_kb", "doc_count": 0,
                         "sample_doc_titles": [], "excluded_reason_counts": {}}
        ctx = _dispatch_ctx(_default_agent_version_meta())
        with patch(
            "app.services.deep_agent_tool_runtime_service.resolve_default_agent_kb_doc_ids",
            return_value=([], empty_summary),
        ), patch(
            "app.services.deep_agent_tool_runtime_service.build_search_skill_kb_runtime_tool",
            wraps=__import__(
                "app.services.tool_runtime.search_skill_kb_tool",
                fromlist=["build_search_skill_kb_runtime_tool"],
            ).build_search_skill_kb_runtime_tool,
        ) as mock_build:
            tool_set = _build_tool_runtime_tool_set(run_ctx=_run_ctx(), dispatch_ctx=ctx)

        # Empty list forces the builder to return None → tool hidden, no binding fallback.
        self.assertEqual(mock_build.call_args.kwargs["bound_doc_ids"], [])
        self.assertNotIn("search_skill_kb", tool_set.executors)
        self.assertIn("tool_runtime_search_skill_kb_no_readable_docs", ctx.warnings)
        self.assertEqual(ctx.default_agent_kb_scope, empty_summary)

    def test_default_agent_document_context_unmapped_uses_specific_warning(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set

        empty_summary = {"mode": "document_context_session", "doc_count": 0,
                         "sample_doc_titles": [], "excluded_reason_counts": {"document_context_unmapped": 1}}
        ctx = _dispatch_ctx(_default_agent_version_meta())
        with patch(
            "app.services.deep_agent_tool_runtime_service.resolve_default_agent_kb_doc_ids",
            return_value=([], empty_summary),
        ), patch(
            "app.services.deep_agent_tool_runtime_service.build_search_skill_kb_runtime_tool",
            wraps=__import__(
                "app.services.tool_runtime.search_skill_kb_tool",
                fromlist=["build_search_skill_kb_runtime_tool"],
            ).build_search_skill_kb_runtime_tool,
        ):
            tool_set = _build_tool_runtime_tool_set(run_ctx=_run_ctx(), dispatch_ctx=ctx)

        self.assertNotIn("search_skill_kb", tool_set.executors)
        self.assertIn("tool_runtime_search_skill_kb_document_context_unmapped", ctx.warnings)
        self.assertNotIn("tool_runtime_search_skill_kb_no_readable_docs", ctx.warnings)

    def test_normal_skill_does_not_call_default_agent_resolver(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set

        ctx = _dispatch_ctx(_normal_version_meta())
        with patch(
            "app.services.deep_agent_tool_runtime_service.resolve_default_agent_kb_doc_ids",
        ) as mock_resolve, patch(
            "app.services.deep_agent_tool_runtime_service.build_search_skill_kb_runtime_tool",
            return_value=_stub_builder(),
        ) as mock_build:
            tool_set = _build_tool_runtime_tool_set(run_ctx=_run_ctx(kb_scope={"doc_ids": ["x"]}), dispatch_ctx=ctx)

        mock_resolve.assert_not_called()
        # normal skill path: no explicit bound_doc_ids override (binding table resolves it)
        self.assertNotIn("bound_doc_ids", mock_build.call_args.kwargs)
        self.assertIn("search_skill_kb", tool_set.executors)
        self.assertIsNone(ctx.default_agent_kb_scope)


if __name__ == "__main__":
    unittest.main()
