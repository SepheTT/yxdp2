from __future__ import annotations

import unittest
from unittest.mock import patch

from app.services.agent_runtime_contracts import canonical_sha256
from app.services.tool_runtime.evidence_tokens import EvidenceTokenLedger
from app.services.tool_runtime.run_tool_context import RunToolContext
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext
from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_runtime_tool


def _run_ctx() -> RunToolContext:
    return RunToolContext(
        run_id="run-1",
        user_id="user-1",
        is_admin=False,
        audit_source_context={"current_user_message": "药物甲应如何使用？"},
    )


def _dispatch_ctx() -> SandboxDispatchContext:
    return SandboxDispatchContext(
        session=object(),
        warnings=[],
        trace_steps=[],
        emit=lambda *args, **kwargs: None,
        strategy={},
        version_meta={},
        host_conn=object(),
        evidence_ledger=EvidenceTokenLedger(run_id="run-1"),
    )


def _builder(payloads: list[dict]):
    values = iter(payloads)
    with patch(
        "app.services.tool_runtime.search_skill_kb_tool.build_search_skill_kb_payload_executor",
        return_value=lambda _args: next(values),
    ):
        return build_search_skill_kb_runtime_tool(
            object(),
            skill_id="default-agent",
            user_id="user-1",
            is_admin=False,
            kb_scope=None,
            linearrag_trace=[],
            bound_doc_ids=["doc-1"],
            dual_layer_scope={
                "ordinary_kb_doc_ids": ["doc-1"],
                "distilled_kb_doc_ids": [],
                "document_source_run_ids": [],
            },
        )


class DefaultAgentKbV2RoutingTests(unittest.TestCase):
    def test_success_and_degraded_results_continue_with_tokens(self) -> None:
        for retrieval_status in ("success", "degraded"):
            with self.subTest(retrieval_status=retrieval_status):
                builder = _builder([{
                    "retrieval_status": retrieval_status,
                    "results": [{
                        "content": "药物甲推荐30 mg。",
                        "doc_title": "药物甲指南",
                        "page_no": 2,
                        "source_chunk_id": "chunk-1",
                    }],
                    "total": 1,
                }])
                context = _dispatch_ctx()
                payload = builder.build_executor(_run_ctx(), context)({"query": "药物甲30 mg"}).payload
                self.assertTrue(payload["ok"])
                self.assertNotIn("terminal_reason", payload)
                self.assertEqual(payload["results"][0]["candidate_id"], "chunk-1")
                self.assertTrue(payload["results"][0]["evidence_token_id"].startswith("evtk_"))
                self.assertEqual(len(context.evidence_ledger), 1)

    def test_empty_result_is_host_v2_none(self) -> None:
        builder = _builder([{"results": [], "total": 0}])
        payload = builder.build_executor(_run_ctx(), _dispatch_ctx())({"query": "missing"}).payload
        self.assertEqual(payload["terminal_reason"], "default_agent_kb_v2")
        self.assertEqual(payload["terminal_origin"], "host_search_empty")
        self.assertEqual(payload["answerability"], "none")

    def test_error_is_stable_host_v2_failure_result(self) -> None:
        builder = _builder([{"error": "检索失败", "error_code": "retrieval_deadline"}])
        payload = builder.build_executor(_run_ctx(), _dispatch_ctx())({"query": "timeout"}).payload
        self.assertEqual(payload["terminal_reason"], "default_agent_kb_v2")
        self.assertEqual(payload["terminal_origin"], "host_search_error")
        self.assertEqual(payload["trace_step"]["retrieval_error_code"], "retrieval_deadline")

    def test_second_search_terminates_v2_and_preserves_first_search_ledger(self) -> None:
        builder = _builder([{
            "results": [{
                "content": "药物甲推荐30 mg。",
                "source_chunk_id": "chunk-1",
            }],
            "total": 1,
        }])
        context = _dispatch_ctx()
        executor = builder.build_executor(_run_ctx(), context)
        first = executor({"query": "first"}).payload
        second = executor({"query": "second"}).payload
        self.assertTrue(first["ok"])
        self.assertEqual(len(context.evidence_ledger), 1)
        self.assertEqual(second["terminal_reason"], "default_agent_kb_v2")
        self.assertEqual(second["terminal_origin"], "host_search_error")
        self.assertEqual(second["trace_step"]["retrieval_error_code"], "search_limit_reached")
        self.assertEqual(
            second["model_visible_token_set_hash"],
            canonical_sha256([first["results"][0]["evidence_token_id"]]),
        )

    def test_non_default_empty_search_keeps_existing_nonterminal_behavior(self) -> None:
        with patch(
            "app.services.tool_runtime.search_skill_kb_tool.build_search_skill_kb_payload_executor",
            return_value=lambda _args: {"results": [], "total": 0},
        ):
            builder = build_search_skill_kb_runtime_tool(
                object(),
                skill_id="normal-skill",
                user_id="user-1",
                is_admin=False,
                kb_scope=None,
                linearrag_trace=[],
                bound_doc_ids=["doc-1"],
                dual_layer_scope=None,
            )
        payload = builder.build_executor(_run_ctx(), _dispatch_ctx())({"query": "missing"}).payload
        self.assertEqual(payload, {"ok": True, "results": [], "total": 0})


if __name__ == "__main__":
    unittest.main()
