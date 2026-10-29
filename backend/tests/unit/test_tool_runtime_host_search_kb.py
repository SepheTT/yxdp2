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


def _run_ctx(kb_scope: dict | None = None) -> RunToolContext:
    return RunToolContext(run_id="r1", user_id="u1", is_admin=False, kb_scope=kb_scope)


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


def _canonical() -> str:
    return json.dumps(
        {"schema_version": "tool_runtime_tools_v1", "enabled_tools": ["search_skill_kb"]},
        ensure_ascii=False,
    )


class TestToolRuntimeHostSearchKb(unittest.TestCase):
    def test_undeclared_keeps_four_sandbox_tools(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set

        tool_set = _build_tool_runtime_tool_set(run_ctx=_run_ctx(), dispatch_ctx=_dispatch_ctx())

        self.assertEqual(
            [schema["function"]["name"] for schema in tool_set.schemas],
            ["read_file", "write_file", "list_files", "execute_command"],
        )

    def test_raw_allowed_tools_cannot_add_search(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set

        tool_set = _build_tool_runtime_tool_set(
            run_ctx=_run_ctx(),
            dispatch_ctx=_dispatch_ctx({"allowed_tools": ["search_skill_kb"]}),
        )

        self.assertNotIn("search_skill_kb", tool_set.executors)

    def test_canonical_declaration_exposes_search_skill_kb(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set

        builder = ToolBuilder(
            schema={"type": "function", "function": {"name": "search_skill_kb"}},
            build_executor=lambda _rctx, _dctx: lambda args: ToolDispatchResult(
                {"results": [{"content": "hit"}], "total": 1}
            ),
        )
        with patch(
            "app.services.deep_agent_tool_runtime_service.build_search_skill_kb_runtime_tool",
            return_value=builder,
        ) as mock_build:
            tool_set = _build_tool_runtime_tool_set(
                run_ctx=_run_ctx(kb_scope=None),
                dispatch_ctx=_dispatch_ctx({"skill_id": "sk-1", "tool_runtime_tools_json": _canonical()}),
            )

        self.assertIn("search_skill_kb", tool_set.executors)
        self.assertIn("read_skill_kb_section", tool_set.executors)
        self.assertIn("read_skill_kb_section", {s['function']['name'] for s in tool_set.schemas})
        self.assertEqual(tool_set.dispatch("search_skill_kb", {"query": "ppi"}).payload["total"], 1)
        self.assertIsNone(mock_build.call_args.kwargs["kb_scope"])

    def test_declared_search_initializes_evidence_ledger_only_when_flag_is_on(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set
        from app.services.tool_runtime.evidence_tokens import EvidenceTokenLedger

        builder = ToolBuilder(
            schema={"type": "function", "function": {"name": "search_skill_kb"}},
            build_executor=lambda _rctx, _dctx: lambda args: ToolDispatchResult({"results": [], "total": 0}),
        )
        ctx = _dispatch_ctx({"skill_id": "sk-1", "tool_runtime_tools_json": _canonical()})
        with patch(
            "app.services.deep_agent_tool_runtime_service.build_search_skill_kb_runtime_tool",
            return_value=builder,
        ), patch(
            "app.services.deep_agent_tool_runtime_service.get_settings",
            return_value=SimpleNamespace(tool_runtime_evidence_tokens_enabled=True),
        ):
            tool_set = _build_tool_runtime_tool_set(run_ctx=_run_ctx(), dispatch_ctx=ctx)

        self.assertIn("search_skill_kb", tool_set.executors)
        self.assertIsInstance(ctx.evidence_ledger, EvidenceTokenLedger)

    def test_declared_host_tool_without_host_conn_fails_before_llm(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set

        with self.assertRaisesRegex(DeepAgentError, "host_conn"):
            _build_tool_runtime_tool_set(
                run_ctx=_run_ctx(),
                dispatch_ctx=_dispatch_ctx(
                    {"skill_id": "sk-1", "tool_runtime_tools_json": _canonical()},
                    host_conn=None,
                ),
            )

    def test_declared_search_with_no_readable_docs_warns_and_hides_tool(self):
        from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_tool_set

        ctx = _dispatch_ctx({"skill_id": "sk-1", "tool_runtime_tools_json": _canonical()})
        with patch(
            "app.services.deep_agent_tool_runtime_service.build_search_skill_kb_runtime_tool",
            return_value=None,
        ):
            tool_set = _build_tool_runtime_tool_set(run_ctx=_run_ctx(), dispatch_ctx=ctx)

        self.assertNotIn("search_skill_kb", tool_set.executors)
        self.assertIn("tool_runtime_search_skill_kb_no_readable_docs", ctx.warnings)

    def test_search_skill_kb_records_audit_success_empty_and_error(self):
        from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_runtime_tool

        payloads = iter(
            [
                {"results": [{"doc_title": "PPI指南", "page_no": 3, "content": "hit"}], "total": 1},
                {"results": [], "total": 0},
                {"error": "检索失败: boom"},
            ]
        )
        ctx = _dispatch_ctx({"skill_id": "sk-1"})
        with patch(
            "app.services.tool_runtime.search_skill_kb_tool.build_search_skill_kb_payload_executor",
            return_value=lambda _args: next(payloads),
        ):
            builder = build_search_skill_kb_runtime_tool(
                object(),
                skill_id="sk-1",
                user_id="u1",
                is_admin=False,
                kb_scope=None,
                linearrag_trace=[],
                bound_doc_ids=["doc-1"],
            )
            executor = builder.build_executor(_run_ctx(), ctx)

        self.assertTrue(executor({"query": "PPI"}).payload["ok"])
        self.assertTrue(executor({"query": "missing"}).payload["ok"])
        self.assertFalse(executor({"query": "boom"}).payload["ok"])
        self.assertEqual(
            ctx.kb_search_audit,
            [
                {
                    "query": "PPI",
                    "status": "success",
                    "results": [{"doc_title": "PPI指南", "page_no": 3}],
                },
                {"query": "missing", "status": "empty", "total": 0},
                {"query": "boom", "status": "error", "error": "检索失败: boom"},
            ],
        )

    def test_retrieval_failure_reason_and_code_survive_audit_and_access_projection(self):
        from app.services.tool_runtime.search_skill_kb_tool import _record_kb_search_audit
        from app.services.tool_runtime.kb_citation_audit import record_kb_search_accesses, audit_kb_citations
        from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
        for code, message in (('retrieval_deadline_exceeded', '知识库检索超时'),
                              ('retrieval_exception', '检索失败: ValueError: invalid vector'),
                              ('search_limit_reached', '本轮知识库检索已达到 1 次上限')):
            with self.subTest(code=code):
                ctx = SimpleNamespace(kb_search_audit=[])
                _record_kb_search_audit({'query': 'q'}, {'ok': False, 'error': message,
                                       'error_code': code}, ctx)
                self.assertEqual(ctx.kb_search_audit[0]['error'], message)
                self.assertEqual(ctx.kb_search_audit[0]['error_code'], code)
                registry = HostReceiptRegistry(request_id='request', run_id='run', scope=SCOPE_SKILL_KB)
                record_kb_search_accesses(registry, ctx.kb_search_audit)
                self.assertEqual(registry.accesses[0]['detail'], message)
                trace = audit_kb_citations('', ctx.kb_search_audit).trace_step
                self.assertEqual(trace['search_errors'][0]['error'], message)
                self.assertEqual(trace['search_errors'][0]['error_code'], code)


if __name__ == "__main__":
    unittest.main()
