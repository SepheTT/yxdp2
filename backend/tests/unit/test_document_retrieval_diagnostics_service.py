from __future__ import annotations

import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services.document_retrieval_diagnostics_service import (
    DocumentRetrievalDiagnosticsError,
    get_retrieval_diagnostics,
    preview_retrieval,
)
from app.core.config import get_settings


def _snapshot() -> dict:
    return {
        "row": {
            "source_document_id": "doc-1",
            "doc_title": "Current title.pdf",
            "parse_run_id": "parse-1",
            "annotation_id": "ann-1",
            "annotation_hash": "sha256:ann",
            "projection_id": "proj-1",
            "projection_hash": "sha256:proj",
            "document_ir_hash": "sha256:ir",
        },
        "document_ir": {"schema_version": "document_ir/v3"},
        "annotation": {
            "schema_version": "document_structure_annotation/v3",
            "ruleset_version": "document_structure_rules/v5",
            "metrics": {"resolved_unit_ratio": 0.95},
            "unit_annotations": [{
                "source_unit_id": "block:block-1",
                "unit_kind": "block",
                "unit_id": "block-1",
                "unit_order": 0,
                "section_node_id": "node-1",
            }],
        },
        "projection": {
            "schema_version": "document_retrieval_projection/v3",
            "stats": {"child_count": 1, "parent_count": 1},
            "chunks": [{
                "chunk_id": "chunk-1",
                "chunk_kind": "text",
                "chunk_order": 0,
                "source_unit_id": "block:block-1",
                "section_path_json": ["1", "1.1"],
                "evidence_text": "evidence",
                "search_text": "1 > 1.1 evidence",
                "search_context": "1 > 1.1",
                "source_ref": {"block_id": "block-1", "page_no": 1},
            }],
            "semantic_parents": [{
                "semantic_parent_id": "parent-1",
                "child_chunk_ids": ["chunk-1"],
                "token_count": 10,
            }],
            "excluded_units": [{
                "unit_kind": "block",
                "unit_id": "block-2",
                "source_unit_id": "block:block-2",
                "reason": "source_boundary_unresolved",
            }],
        },
        "parity": {
            "local_count": 1,
            "pg_count": 1,
            "qdrant_count": 1,
            "qdrant_enabled": True,
        },
    }


class DocumentRetrievalDiagnosticsServiceTests(unittest.TestCase):
    def test_views_return_safe_paginated_projection_data(self) -> None:
        with patch(
            "app.services.document_retrieval_diagnostics_service.load_active_structural_snapshot",
            return_value=_snapshot(),
        ):
            summary = get_retrieval_diagnostics(MagicMock(), "doc-1")
            children = get_retrieval_diagnostics(
                MagicMock(), "doc-1", view="children", limit=10
            )
            parents = get_retrieval_diagnostics(
                MagicMock(), "doc-1", view="parents", limit=10
            )
            excluded = get_retrieval_diagnostics(
                MagicMock(), "doc-1", view="excluded", limit=10
            )

        self.assertEqual("matched", summary["parity"]["status"])
        self.assertEqual("chunk-1", children["items"][0]["chunk_id"])
        self.assertNotIn("embedding", children["items"][0])
        self.assertFalse(parents["items"][0]["context_is_evidence"])
        self.assertEqual("source_boundary_unresolved", excluded["items"][0]["reason"])

    def test_empty_preview_rejects_before_embedding_or_gateway(self) -> None:
        with patch(
            "app.services.document_retrieval_diagnostics_service.embed_texts_with_status"
        ) as embed, patch(
            "app.services.document_retrieval_diagnostics_service.search_documents"
        ) as search:
            with self.assertRaisesRegex(
                DocumentRetrievalDiagnosticsError,
                "retrieval_diagnostics_query_required",
            ):
                preview_retrieval(
                    MagicMock(), "doc-1", actor_user_id="admin-1", query="  "
                )
        embed.assert_not_called()
        search.assert_not_called()

    def test_preview_uses_one_authoritative_embedding_and_exact_scope(self) -> None:
        snapshot = _snapshot()
        scope = SimpleNamespace(doc_ids=("doc-1",))
        bundle = SimpleNamespace(
            resolved_scope=scope,
            candidates=({
                "chunk_id": "chunk-1",
                "evidence_text": "evidence",
                "section_path_json": '["1 总则","1.1 适应证"]',
            },),
            parent_contexts=(),
            trace={"provider": "linearrag"},
            limitations=(),
        )
        with patch(
            "app.services.document_retrieval_diagnostics_service.load_active_structural_snapshot",
            return_value=snapshot,
        ), patch(
            "app.services.document_retrieval_diagnostics_service.embed_texts_with_status",
            return_value=([[0.0] * int(get_settings().embedding_dim)], "remote_ok"),
        ) as embed, patch(
            "app.services.document_retrieval_diagnostics_service.search_documents",
            return_value=bundle,
        ) as search, patch(
            "app.services.document_retrieval_diagnostics_service._active_row",
            return_value=snapshot["row"],
        ):
            result = preview_retrieval(
                MagicMock(),
                "doc-1",
                actor_user_id="admin-1",
                query="what is 1.1",
            )

        embed.assert_called_once()
        kwargs = search.call_args.kwargs
        self.assertEqual(("doc-1",), kwargs["requested_scope"].requested_doc_ids)
        self.assertEqual("admin_diagnostic", kwargs["authorization_context"].kind)
        self.assertEqual(36, kwargs["candidate_budget"])
        self.assertEqual(3200, kwargs["context_token_budget"])
        self.assertLess(kwargs["deadline_monotonic"] - time.monotonic(), 3.6)
        self.assertEqual("remote_ok", result["query_embedding_status"])
        self.assertEqual(
            ["1 总则", "1.1 适应证"],
            result["candidates"][0]["section_path"],
        )

    def test_preview_embedding_timeout_switches_gateway_to_lexical_only(self) -> None:
        snapshot = _snapshot()
        bundle = SimpleNamespace(
            resolved_scope=SimpleNamespace(doc_ids=("doc-1",)),
            candidates=(),
            parent_contexts=(),
            trace={"retrieval_status": "complete"},
            limitations=(),
        )
        with patch(
            "app.services.document_retrieval_diagnostics_service.load_active_structural_snapshot",
            return_value=snapshot,
        ), patch(
            "app.services.document_retrieval_diagnostics_service.embed_texts_with_status",
            return_value=([], "timeout"),
        ), patch(
            "app.services.document_retrieval_diagnostics_service.search_documents",
            return_value=bundle,
        ) as search, patch(
            "app.services.document_retrieval_diagnostics_service._active_row",
            return_value=snapshot["row"],
        ):
            result = preview_retrieval(
                MagicMock(), "doc-1", actor_user_id="admin-1", query="玛巴洛沙韦"
            )

        self.assertFalse(search.call_args.kwargs["semantic_enabled"])
        self.assertIsNone(search.call_args.kwargs["query_vector"])
        self.assertEqual(search.call_args.kwargs["query_embedding_status"], "timeout")
        self.assertFalse(result["semantic_enabled"])


if __name__ == "__main__":
    unittest.main()
