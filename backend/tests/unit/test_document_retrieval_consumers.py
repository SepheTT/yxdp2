from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch


class _CapturingMcp:
    def __init__(self) -> None:
        self.tools: dict[str, object] = {}

    def tool(self, *, name: str, description: str):
        del description

        def _register(function):
            self.tools[name] = function
            return function

        return _register


class DocumentRetrievalConsumerContractTests(unittest.TestCase):
    def test_mcp_search_returns_exact_typed_evidence_contract(self) -> None:
        from app.mcp import tools as mcp_tools

        mcp = _CapturingMcp()
        with patch.object(
            mcp_tools,
            "mcp_tool_wrapper",
            side_effect=lambda _name: (lambda function: function),
        ):
            mcp_tools.register_tools(mcp)  # type: ignore[arg-type]

        bundle = SimpleNamespace(
            candidates=(
                {
                    "evidence_text": "可信原文",
                    "retrieval_score": 0.875,
                    "child_id": "child-1",
                    "child_identity": {"child_id": "child-1"},
                    "source_identity": {
                        "doc_id": "doc-1",
                        "page_no": 2,
                    },
                    "exact_evidence_scope": {
                        "doc_id": "doc-1",
                        "active_parse_run_id": "parse-1",
                        "active_projection_id": "projection-1",
                        "retrieval_tier": "canonical",
                    },
                },
            ),
            receipt={
                "contract_version": "document_retrieval_receipt/v1",
                "authorization_scope_hash": "sha256:scope",
            },
        )
        identity = SimpleNamespace(platform_user_id="user-1")
        with patch(
            "app.services.document_retrieval_gateway.search",
            return_value=bundle,
        ) as gateway_search:
            result = mcp.tools["search_kb"](
                conn=object(),
                identity=identity,
                query="问题",
                doc_ids=["doc-1"],
                top_k=5,
            )

        self.assertEqual(
            set(result[0]),
            {"evidence_text", "score", "child", "source", "receipt"},
        )
        self.assertEqual(result[0]["evidence_text"], "可信原文")
        self.assertEqual(result[0]["score"], 0.875)
        self.assertEqual(result[0]["child"], {"child_id": "child-1"})
        self.assertEqual(result[0]["source"]["doc_id"], "doc-1")
        self.assertEqual(result[0]["receipt"]["child_id"], "child-1")
        auth = gateway_search.call_args.kwargs["authorization_context"]
        self.assertEqual((auth.kind, auth.actor_user_id), ("mcp_user", "user-1"))


if __name__ == "__main__":
    unittest.main()
