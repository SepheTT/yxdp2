"""Host receipt registration inside `execute_search_kb`.

The tool result is model/user-facing and must stay exactly as it was. Host
identity (doc ids, chunk locators, excerpts) goes only into the host receipt
registry, and only when the caller created one for this turn.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.knowledge_source_projection_service import (  # noqa: E402
    LOCATOR_KIND_CHUNK,
    LOCATOR_KIND_PAGE,
    RUNTIME_OWNER_CHAT,
    USAGE_CITATION,
    HostReceiptRegistry,
)


def _registry() -> HostReceiptRegistry:
    return HostReceiptRegistry(request_id="req-1", run_id="run-1")


def _conn_mock() -> MagicMock:
    conn = MagicMock()
    conn.__enter__ = MagicMock(return_value=conn)
    conn.__exit__ = MagicMock(return_value=False)
    holder = MagicMock()
    holder.return_value = conn
    return holder


class KbReceiptRegistrationTest(unittest.TestCase):
    def setUp(self) -> None:
        for target in (patch("app.core.database.get_conn", new=_conn_mock()),):
            target.start()
            self.addCleanup(target.stop)

    def _search(self, hits, *, registry=None, args=None):
        from app.llm.chat_tools import execute_search_kb

        context = {"user_id": "u1"}
        if registry is not None:
            context["knowledge_receipt_registry"] = registry
        with patch("app.services.document_retrieval_gateway.search") as mock_search:
            if isinstance(hits, Exception):
                mock_search.side_effect = hits
            else:
                candidates = []
                for raw_hit in hits:
                    hit = dict(raw_hit)
                    # Production candidates receive this only after the gateway
                    # validates the typed evidence scope. Tests that explicitly
                    # provide raw pair fields exercise the fail-closed no-scope path.
                    if (
                        "exact_evidence_scope" not in hit
                        and "parse_run_id" not in hit
                        and "projection_id" not in hit
                    ):
                        hit["exact_evidence_scope"] = {
                            "doc_id": str(hit.get("doc_id") or ""),
                            "active_parse_run_id": "parse-1",
                            "active_projection_id": "projection-1",
                            "retrieval_tier": "canonical",
                        }
                    candidates.append(hit)
                mock_search.return_value = SimpleNamespace(
                    candidates=tuple(candidates),
                    trace={"retrieval_contract_version": "document_retrieval_gateway/v3"},
                    receipt={"receipt_version": "document_retrieval_receipt/v1"},
                    limitations=(),
                )
            return execute_search_kb(args or {"query": "PPI", "top_k": 2}, context=context)

    # -- access recording --------------------------------------------------

    def test_success_records_access_and_mints_receipts(self):
        registry = _registry()
        hits = [
            {
                "doc_id": "doc-1",
                "doc_title": "质子泵抑制剂指南",
                "chunk_id": "c-1",
                "page_no": 12,
                "text": "PPI 用法用量",
                "retrieval_score": 0.9,
            },
            {
                "doc_id": "doc-2",
                "doc_title": "说明书",
                "source_chunk_id": "c-2",
                "text": "适应症",
                "retrieval_score": 0.7,
            },
        ]
        self._search(hits, registry=registry)

        self.assertEqual(registry.access_counts()["success"], 1)
        self.assertEqual(registry.access_counts()["attempts"], 1)
        receipts = registry.receipts
        self.assertEqual(len(receipts), 2)
        first, second = receipts
        self.assertEqual(first.document_id, "doc-1")
        self.assertEqual(first.document_name, "质子泵抑制剂指南")
        self.assertEqual(first.chunk_id, "c-1")
        self.assertEqual(first.page_no, 12)
        self.assertEqual(first.locator_kind, LOCATOR_KIND_CHUNK)
        self.assertEqual(first.usage, USAGE_CITATION)
        self.assertEqual(first.runtime_owner, RUNTIME_OWNER_CHAT)
        self.assertEqual(first.parse_run_id, "parse-1")
        self.assertEqual(first.projection_id, "projection-1")
        self.assertEqual(first.excerpt, "PPI 用法用量")
        self.assertEqual(second.chunk_id, "c-2")

    def test_seed_and_approved_derived_hits_mint_typed_receipts_without_a_pair(self):
        registry = _registry()
        hits = []
        for tier, identity, digest in (
            ("approved_derived", "version-1", "sha256:approved"),
            ("seed", "revision-1", "sha256:seed"),
        ):
            hits.append(
                {
                    "doc_id": f"doc-{tier}",
                    "doc_title": tier,
                    "chunk_id": f"chunk-{tier}",
                    "text": f"{tier} evidence",
                    "exact_evidence_scope": {
                        "doc_id": f"doc-{tier}",
                        "lifecycle_identity": identity,
                        "lifecycle_hash": digest,
                        "retrieval_tier": tier,
                    },
                }
            )

        self._search(hits, registry=registry)

        self.assertEqual(len(registry.receipts), 2)
        for receipt, hit in zip(registry.receipts, hits):
            scope = hit["exact_evidence_scope"]
            self.assertEqual(receipt.retrieval_tier, scope["retrieval_tier"])
            self.assertEqual(receipt.lifecycle_identity, scope["lifecycle_identity"])
            self.assertEqual(receipt.lifecycle_hash, scope["lifecycle_hash"])
            self.assertIsNone(receipt.parse_run_id)
            self.assertIsNone(receipt.projection_id)

    def test_empty_hits_record_empty_access_without_receipts(self):
        registry = _registry()
        result = json.loads(self._search([], registry=registry))

        self.assertEqual(result["results"], [])
        self.assertEqual(registry.access_counts()["empty"], 1)
        self.assertEqual(registry.receipts, ())

    def test_no_readable_documents_records_empty_access(self):
        registry = _registry()
        result = json.loads(self._search([], registry=registry))

        self.assertEqual(result["results"], [])
        self.assertEqual(registry.access_counts()["empty"], 1)
        self.assertEqual(registry.receipts, ())

    def test_search_exception_records_error_access(self):
        registry = _registry()
        result = json.loads(self._search(RuntimeError("boom"), registry=registry))

        self.assertIn("error", result)
        self.assertEqual(registry.access_counts()["error"], 1)
        self.assertEqual(registry.receipts, ())

    # -- minting eligibility -----------------------------------------------

    def test_page_only_hit_mints_page_locator(self):
        registry = _registry()
        self._search(
            [{"doc_id": "doc-1", "doc_title": "指南", "page_no": 5, "text": "正文"}],
            registry=registry,
        )

        (receipt,) = registry.receipts
        self.assertEqual(receipt.locator_kind, LOCATOR_KIND_PAGE)
        self.assertEqual(receipt.page_no, 5)
        self.assertIsNone(receipt.chunk_id)

    def test_hits_without_stable_identity_or_locator_are_skipped(self):
        registry = _registry()
        self._search(
            [
                {"doc_title": "无 doc_id", "chunk_id": "c-1", "text": "x"},
                {"doc_id": "doc-1", "chunk_id": "c-2", "text": "无标题"},
                {"doc_id": "doc-2", "doc_title": "无定位", "text": "x"},
                {"doc_id": "doc-3", "doc_title": "坏页码", "page_no": "第五页", "text": "x"},
            ],
            registry=registry,
            args={"query": "PPI", "top_k": 10},
        )

        self.assertEqual(registry.receipts, ())
        self.assertEqual(registry.access_counts()["success"], 1)

    def test_hits_without_exact_version_identity_are_skipped(self):
        registry = _registry()
        self._search(
            [
                {
                    "doc_id": "doc-1",
                    "doc_title": "缺 parse",
                    "chunk_id": "c-1",
                    "parse_run_id": "",
                    "text": "x",
                },
                {
                    "doc_id": "doc-2",
                    "doc_title": "缺 projection",
                    "chunk_id": "c-2",
                    "projection_id": "",
                    "text": "y",
                },
            ],
            registry=registry,
        )

        self.assertEqual(registry.receipts, ())
        self.assertEqual(registry.access_counts()["success"], 1)

    def test_excerpt_capped_at_4000_chars(self):
        registry = _registry()
        self._search(
            [{"doc_id": "doc-1", "doc_title": "指南", "chunk_id": "c-1", "text": "a" * 4500}],
            registry=registry,
        )

        (receipt,) = registry.receipts
        self.assertEqual(len(receipt.excerpt), 4000)

    # -- result shape ------------------------------------------------------

    def test_result_is_byte_for_byte_identical_with_and_without_registry(self):
        hits = [
            {
                "doc_id": "doc-1",
                "doc_title": "指南",
                "chunk_id": "c-1",
                "page_no": 3,
                "text": "内容",
                "retrieval_score": 0.8123456,
            }
        ]
        baseline = self._search([dict(hit) for hit in hits])
        with_registry = self._search([dict(hit) for hit in hits], registry=_registry())

        self.assertEqual(baseline, with_registry)
        self.assertEqual(
            json.loads(baseline),
            {
                "query": "PPI",
                "results": [
                    {"doc_title": "指南", "page_no": 3, "content": "内容", "score": 0.8123}
                ],
                "total": 1,
                "retrieval_trace": {
                    "retrieval_contract_version": "document_retrieval_gateway/v3"
                },
                "retrieval_receipt": {
                    "receipt_version": "document_retrieval_receipt/v1"
                },
                "limitations": [],
            },
        )

    def test_result_never_leaks_host_identity_while_registry_holds_it(self):
        registry = _registry()
        raw = self._search(
            [
                {
                    "doc_id": "doc-secret",
                    "doc_title": "指南",
                    "chunk_id": "chunk-secret",
                    "source_chunk_id": "chunk-secret",
                    "page_no": 3,
                    "text": "内容",
                }
            ],
            registry=registry,
        )

        self.assertNotIn("doc-secret", raw)
        self.assertNotIn("chunk-secret", raw)
        self.assertNotIn("source_ref", raw)
        self.assertNotIn("registry", raw)
        self.assertEqual(
            set(json.loads(raw)["results"][0]), {"doc_title", "page_no", "content", "score"}
        )
        (receipt,) = registry.receipts
        self.assertEqual(receipt.document_id, "doc-secret")
        self.assertEqual(receipt.chunk_id, "chunk-secret")
        self.assertTrue(receipt.source_ref)

    # -- compatibility -----------------------------------------------------

    def test_missing_registry_key_leaves_behaviour_untouched(self):
        result = json.loads(
            self._search([{"doc_id": "doc-1", "doc_title": "指南", "chunk_id": "c-1", "text": "内容"}])
        )
        self.assertEqual(result["total"], 1)

    def test_non_registry_context_value_is_ignored(self):
        from app.llm.chat_tools import execute_search_kb

        with patch("app.services.document_retrieval_gateway.search") as mock_search:
            mock_search.return_value = SimpleNamespace(
                candidates=(
                    {
                        "doc_id": "doc-1",
                        "doc_title": "指南",
                        "chunk_id": "c-1",
                        "parse_run_id": "parse-1",
                        "projection_id": "projection-1",
                        "text": "内容",
                    },
                ),
                trace={"retrieval_contract_version": "document_retrieval_gateway/v3"},
                receipt={"receipt_version": "document_retrieval_receipt/v1"},
                limitations=(),
            )
            result = json.loads(
                execute_search_kb(
                    {"query": "PPI", "top_k": 2},
                    context={"user_id": "u1", "knowledge_receipt_registry": {"fake": True}},
                )
            )
        self.assertEqual(result["total"], 1)

    def test_empty_query_short_circuits_without_touching_registry(self):
        from app.llm.chat_tools import execute_search_kb

        registry = _registry()
        result = json.loads(
            execute_search_kb(
                {"query": "  "},
                context={"user_id": "u1", "knowledge_receipt_registry": registry},
            )
        )
        self.assertEqual(result["results"], [])
        self.assertEqual(registry.access_counts()["attempts"], 0)


if __name__ == "__main__":
    unittest.main()
