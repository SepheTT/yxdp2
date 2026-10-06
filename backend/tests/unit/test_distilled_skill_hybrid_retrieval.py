from __future__ import annotations

import math
import json
import re
from tests.support.document_source_qualification import mock_current_sources
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


def _settings(*, revision: str = "weights-sha256", dimension: int = 3) -> SimpleNamespace:
    return SimpleNamespace(
        embedding_model_name="bge-m3",
        embedding_model_revision=revision,
        embedding_dim=dimension,
        vector_backend="qdrant",
        qdrant_url="http://qdrant.invalid",
        qdrant_collection="retrieval_chunks",
        qdrant_api_key="",
        qdrant_timeout_seconds=1.0,
        pg_schema="public",
    )


def _chunk(chunk_id: str = "chunk-1", doc_id: str = "doc-1") -> dict:
    return {
        "chunk_id": chunk_id,
        "doc_id": doc_id,
        "doc_title": "Guideline",
        "doc_version": "v1",
        "page_no": 5,
        "paragraph_id": "p-5",
        "text": "Monitor phenytoin cardiac adverse reactions.",
        "item_id": "item-1",
        "source_chunk_id": "source-1",
        "quote_hash": "sha256:quote",
        "lifecycle_status": "active",
        "is_searchable": True,
    }


class DistilledVectorContractTest(unittest.TestCase):
    def test_embedding_identity_requires_revision_and_changes_with_revision(self) -> None:
        from app.retrieval.vector_qdrant import distilled_embedding_identity

        with patch("app.retrieval.vector_qdrant.get_settings", return_value=_settings(revision="")):
            self.assertIsNone(distilled_embedding_identity())
        with patch("app.retrieval.vector_qdrant.get_settings", return_value=_settings(revision="r1")):
            first = distilled_embedding_identity()
        with patch("app.retrieval.vector_qdrant.get_settings", return_value=_settings(revision="r2")):
            second = distilled_embedding_identity()
        self.assertTrue(str(first).startswith("sha256:"))
        self.assertNotEqual(first, second)

    def test_strict_upsert_rejects_non_remote_embedding_statuses(self) -> None:
        from app.retrieval.vector_qdrant import upsert_distilled_semantic_chunks

        for status in ("placeholder", "timeout", "error"):
            with self.subTest(status=status), patch(
                "app.retrieval.vector_qdrant.get_settings", return_value=_settings()
            ), patch(
                "app.retrieval.vector_qdrant._ensure_qdrant_collection", return_value=True
            ), patch(
                "app.retrieval.vector_qdrant.embed_texts_with_status",
                return_value=([[0.1, 0.2, 0.3]], status),
            ), patch("app.retrieval.vector_qdrant._qdrant_request") as request:
                result = upsert_distilled_semantic_chunks([_chunk()])
            self.assertFalse(result["semantic_ready"])
            self.assertEqual(status, result["embedding_status"])
            request.assert_not_called()

    def test_strict_upsert_rejects_bad_vector_shapes_and_non_finite_values(self) -> None:
        from app.retrieval.vector_qdrant import upsert_distilled_semantic_chunks

        invalid = (
            [],
            [[0.1, 0.2]],
            [[0.1, math.nan, 0.3]],
            [[0.1, math.inf, 0.3]],
        )
        for vectors in invalid:
            with self.subTest(vectors=vectors), patch(
                "app.retrieval.vector_qdrant.get_settings", return_value=_settings()
            ), patch(
                "app.retrieval.vector_qdrant._ensure_qdrant_collection", return_value=True
            ), patch(
                "app.retrieval.vector_qdrant.embed_texts_with_status",
                return_value=(vectors, "remote_ok"),
            ), patch("app.retrieval.vector_qdrant._qdrant_request") as request:
                result = upsert_distilled_semantic_chunks([_chunk()])
            self.assertEqual("invalid_vectors", result["embedding_status"])
            request.assert_not_called()

    def test_strict_upsert_writes_identity_bound_deterministic_point(self) -> None:
        from app.retrieval.vector_qdrant import (
            DISTILLED_PROJECTION_KIND,
            _point_id,
            distilled_embedding_identity,
            upsert_distilled_semantic_chunks,
        )

        with patch(
            "app.retrieval.vector_qdrant.get_settings", return_value=_settings()
        ), patch(
            "app.retrieval.vector_qdrant._ensure_qdrant_collection", return_value=True
        ), patch(
            "app.retrieval.vector_qdrant.embed_texts_with_status",
            return_value=([[0.1, 0.2, 0.3]], "remote_ok"),
        ), patch(
            "app.retrieval.vector_qdrant._qdrant_request", return_value=(200, {})
        ) as request:
            identity = distilled_embedding_identity()
            result = upsert_distilled_semantic_chunks([_chunk()])

        self.assertTrue(result["semantic_ready"])
        payload = request.call_args.args[2]["points"][0]
        self.assertEqual(_point_id("chunk-1"), payload["id"])
        self.assertEqual(DISTILLED_PROJECTION_KIND, payload["payload"]["projection_kind"])
        self.assertEqual(identity, payload["payload"]["embedding_identity"])

    def test_health_counts_only_current_identity(self) -> None:
        from app.retrieval.vector_qdrant import distilled_vector_health

        with patch(
            "app.retrieval.vector_qdrant.distilled_embedding_identity",
            return_value="sha256:current",
        ), patch(
            "app.retrieval.vector_qdrant.count_distilled_qdrant_points", return_value=0
        ) as count:
            result = distilled_vector_health("doc-1", expected_count=2)

        self.assertEqual("lexical_only", result["retrieval_mode"])
        self.assertFalse(result["semantic_ready"])
        count.assert_called_once_with("doc-1", embedding_identity="sha256:current")

    def test_identity_aware_count_filters_projection_kind_and_identity(self) -> None:
        from app.retrieval.vector_qdrant import (
            DISTILLED_PROJECTION_KIND,
            count_distilled_qdrant_points,
        )

        with patch(
            "app.retrieval.vector_qdrant.get_settings", return_value=_settings()
        ), patch(
            "app.retrieval.vector_qdrant._qdrant_request",
            return_value=(200, {"result": {"count": 2}}),
        ) as request:
            count = count_distilled_qdrant_points(
                "doc-1", embedding_identity="sha256:current"
            )

        self.assertEqual(2, count)
        must = request.call_args.args[2]["filter"]["must"]
        self.assertIn(
            {"key": "projection_kind", "match": {"value": DISTILLED_PROJECTION_KIND}},
            must,
        )
        self.assertIn(
            {"key": "embedding_identity", "match": {"value": "sha256:current"}},
            must,
        )


class DistilledSemanticSearchTest(unittest.TestCase):
    def test_generic_kb_semantic_search_excludes_distilled_projection_points(self) -> None:
        from app.retrieval.vector_qdrant import (
            DISTILLED_PROJECTION_KIND,
            search_semantic_remote,
        )

        with patch(
            "app.retrieval.vector_qdrant.get_settings", return_value=_settings()
        ), patch(
            "app.retrieval.vector_qdrant._ensure_qdrant_collection", return_value=True
        ), patch(
            "app.retrieval.vector_qdrant._embed", return_value=[0.1, 0.2, 0.3]
        ), patch(
            "app.retrieval.vector_qdrant._qdrant_request",
            return_value=(200, {"result": []}),
        ) as request:
            search_semantic_remote(
                query="monitoring",
                source_scope="kb",
                doc_ids=["doc-1"],
            )

        self.assertIn(
            {
                "key": "projection_kind",
                "match": {"value": DISTILLED_PROJECTION_KIND},
            },
            request.call_args.args[2]["filter"]["must_not"],
        )

    def test_superseded_doc_ids_are_rejected_before_qdrant(self) -> None:
        from app.retrieval.vector_qdrant import search_distilled_semantic_remote

        with patch(
            "app.retrieval.vector_qdrant.distilled_embedding_identity",
            return_value="sha256:current",
        ), patch(
            "app.core.database.fetch_all", return_value=[]
        ), patch("app.retrieval.vector_qdrant._qdrant_request") as request:
            hits, meta = search_distilled_semantic_remote(
                object(), query="cardiac monitoring", doc_ids=["superseded-doc"]
            )

        self.assertEqual([], hits)
        self.assertEqual("no_searchable_distilled_docs", meta["embedding_status"])
        request.assert_not_called()

    def test_qdrant_is_only_a_locator_and_hits_are_hydrated_from_pg(self) -> None:
        from app.retrieval.vector_qdrant import search_distilled_semantic_remote
        from app.services.document_distillation_lifecycle_service import projected_kb_doc_id

        doc_id = projected_kb_doc_id("version-1")
        pg_rows = [
            [{"doc_id": doc_id}],
            [{"version_id": "version-1"}],
            [{"doc_id": doc_id, "n": 1}],
            [{
                "chunk_id": "chunk-1",
                "source_scope": "kb",
                "doc_id": doc_id,
                "doc_title": "PG title",
                "doc_version": "v1",
                "page_no": 5,
                "paragraph_id": "p-5",
                "text": "PG evidence truth",
            }],
        ]
        with patch(
            "app.retrieval.vector_qdrant.distilled_embedding_identity",
            return_value="sha256:current",
        ), patch(
            "app.retrieval.vector_qdrant.get_settings", return_value=_settings()
        ), patch(
            "app.core.database.fetch_all", side_effect=pg_rows
        ), patch(
            "app.retrieval.vector_qdrant.count_distilled_qdrant_points", return_value=1
        ), patch(
            "app.retrieval.vector_qdrant.embed_texts_with_status",
            return_value=([[0.1, 0.2, 0.3]], "remote_ok"),
        ), patch(
            "app.retrieval.vector_qdrant._qdrant_request",
            return_value=(200, {"result": [{
                "score": 0.9,
                "payload": {"chunk_id": "chunk-1", "text": "untrusted Qdrant text"},
            }]}),
        ):
            hits, meta = search_distilled_semantic_remote(
                object(), query="cardiac monitoring", doc_ids=[doc_id]
            )

        self.assertEqual("PG evidence truth", hits[0]["text"])
        self.assertEqual("hybrid", meta["retrieval_mode"])
        self.assertTrue(meta["semantic_ready"])


class DistilledHybridRoutingTest(unittest.TestCase):
    def setUp(self):
        mock_current_sources(self)

    @patch("app.core.database.fetch_all")
    def test_linearrag_enrichment_drops_non_searchable_distilled_doc(self, fetch_all) -> None:
        from app.retrieval.pg_qdrant_stack import enrich_kb_search_hits
        from app.services.document_distillation_lifecycle_service import projected_kb_doc_id

        doc_id = projected_kb_doc_id("superseded-version")
        fetch_all.return_value = [
            {"doc_id": doc_id, "index_status": "success", "is_searchable": False}
        ]
        hits = enrich_kb_search_hits(
            object(),
            [{"chunk_id": "old-chunk", "doc_id": doc_id, "text": "old evidence"}],
        )

        self.assertEqual([], hits)
        fetch_all.assert_called_once()

    def test_linearrag_graph_hits_pass_through_shared_strict_filter(self) -> None:
        from app.retrieval.pg_qdrant_stack import search_kb_linearrag_with_meta
        from app.services.document_version_scope_service import DocumentVersionScope

        fallback = [{"chunk_id": "current", "doc_id": "current-doc", "text": "current evidence"}]
        with patch(
            "app.retrieval.linearrag.query_router.should_use_linearrag",
            return_value=SimpleNamespace(use_linearrag=True, reason="medical_entities"),
        ), patch(
            "app.retrieval.linearrag.entity_activation.activate_entities",
            return_value=({"entity": 1.0}, "remote_ok"),
        ), patch(
            "app.retrieval.linearrag.passage_retrieval.retrieve_passages",
            return_value=[{"chunk_id": "old", "doc_id": "superseded-doc", "text": "old evidence"}],
        ), patch(
            "app.retrieval.pg_qdrant_stack.enrich_kb_search_hits",
            return_value=[],
        ) as enrich, patch(
            "app.retrieval.pg_qdrant_stack.search_kb_hybrid",
            return_value=fallback,
        ) as hybrid:
            hits, meta = search_kb_linearrag_with_meta(
                query="cardiac monitoring",
                doc_ids=["superseded-doc", "current-doc"],
                conn=object(),
                resolved_scope=DocumentVersionScope(
                    legacy_doc_ids=("superseded-doc", "current-doc")
                ),
            )

        self.assertEqual(fallback, hits)
        self.assertEqual("strict_filter_empty", meta["fallback_reason"])
        enrich.assert_called_once()
        self.assertEqual([False, True], [call.kwargs["semantic_enabled"] for call in hybrid.call_args_list])

    @patch("app.core.database.fetch_all", return_value=[])
    def test_v2_hit_without_projection_asset_fails_closed_but_legacy_survives(self, _fetch_all) -> None:
        from app.retrieval.pg_qdrant_stack import enrich_kb_search_hits

        hit = {"chunk_id": "chunk-1", "doc_id": "distilled", "text": "evidence"}
        v2 = enrich_kb_search_hits(
            object(),
            [hit],
            version_by_doc={"distilled": {"version_id": "v2", "parse_run_id": "parse-1"}},
            distilled_doc_ids={"distilled"},
        )
        legacy = enrich_kb_search_hits(
            object(),
            [hit],
            version_by_doc={"distilled": {"version_id": "v1", "parse_run_id": None}},
            distilled_doc_ids={"distilled"},
        )
        self.assertEqual([], v2)
        self.assertEqual("v1", legacy[0]["version_id"])
        self.assertIsNone(legacy[0]["ref_id"])

    @patch("app.retrieval.pg_qdrant_stack.search_distilled_semantic_remote")
    @patch("app.retrieval.pg_qdrant_stack.search_semantic_remote")
    @patch("app.retrieval.pg_qdrant_stack.search_retrieval_chunks_fts")
    @patch("app.core.database.fetch_all")
    def test_distilled_and_ordinary_docs_use_separate_semantic_paths(
        self, fetch_all, lexical, ordinary_semantic, distilled_semantic
    ) -> None:
        from app.retrieval.pg_qdrant_stack import search_kb_hybrid
        from app.services.document_distillation_lifecycle_service import projected_kb_doc_id

        distilled = projected_kb_doc_id("version-routing")
        # Dispatch on SQL rather than call order: search_kb_hybrid now also
        # resolves each document's active parse run (Document IR convergence),
        # and a derived distilled projection stays `run_id IS NULL`.
        def _fetch_all(_conn, sql, params=()):
            text = " ".join(str(sql).split())
            if "active_parse_run_id" in text:
                requested = list(params[0]) if params else []
                return [{"doc_id": item, "active_parse_run_id": None} for item in requested]
            if "distilled_document_versions" in text:
                return [{"version_id": "version-routing", "parse_run_id": None}]
            return [{"doc_id": distilled, "index_status": "success", "is_searchable": True}]

        fetch_all.side_effect = _fetch_all
        lexical.return_value = []
        ordinary_semantic.return_value = []
        distilled_semantic.return_value = ([], {"retrieval_mode": "hybrid", "embedding_status": "remote_ok"})

        search_kb_hybrid(
            query="monitoring",
            doc_ids=[distilled, "ordinary"],
            top_k=5,
            conn=object(),
        )

        # The ordinary document has no canonical parse run yet, so it is queried
        # as `doc_id + run_id IS NULL` instead of doc-only (D9).
        ordinary_semantic.assert_called_once_with(
            query="monitoring",
            source_scope="kb",
            limit=40,
            require_searchable=True,
            deadline_monotonic=None,
            legacy_doc_ids=["ordinary"],
        )
        distilled_semantic.assert_called_once()
        self.assertEqual([distilled], distilled_semantic.call_args.kwargs["doc_ids"])

    @patch("app.retrieval.pg_qdrant_stack.hard_context_allows", return_value=(False, {}))
    @patch("app.retrieval.pg_qdrant_stack.search_distilled_semantic_remote")
    @patch("app.retrieval.pg_qdrant_stack.search_retrieval_chunks_fts")
    @patch("app.core.database.fetch_all")
    def test_cross_context_semantic_hit_is_filtered_but_lexical_survives(
        self, fetch_all, lexical, distilled_semantic, _context
    ) -> None:
        from app.retrieval.pg_qdrant_stack import search_kb_hybrid
        from app.services.document_distillation_lifecycle_service import projected_kb_doc_id

        distilled = projected_kb_doc_id("version-context")
        # Dispatch on SQL rather than call order: search_kb_hybrid now also
        # resolves each document's active parse run (Document IR convergence),
        # and a derived distilled projection stays `run_id IS NULL`.
        def _fetch_all(_conn, sql, params=()):
            text = " ".join(str(sql).split())
            if "active_parse_run_id" in text:
                return [{"doc_id": distilled, "active_parse_run_id": None}]
            if "distilled_document_versions" in text:
                return [{"version_id": "version-context", "parse_run_id": None}]
            return [{"doc_id": distilled, "index_status": "success", "is_searchable": True}]

        fetch_all.side_effect = _fetch_all
        lexical.return_value = [{
            "chunk_id": "lexical",
            "doc_id": distilled,
            "text": "exact lexical evidence",
            "_lexical_score": 1.0,
        }]
        distilled_semantic.return_value = ([{
            "chunk_id": "semantic",
            "doc_id": distilled,
            "text": "wrong disease context",
            "_semantic_score": 0.9,
        }], {"retrieval_mode": "hybrid", "embedding_status": "remote_ok"})

        hits = search_kb_hybrid(
            query="breast cancer cardiac monitoring",
            doc_ids=[distilled],
            top_k=5,
            conn=object(),
        )

        self.assertEqual(["lexical"], [hit["chunk_id"] for hit in hits])
        self.assertEqual("hybrid", hits[0]["_retrieval_mode"])

    @patch("app.retrieval.pg_qdrant_stack.search_distilled_semantic_remote")
    @patch("app.retrieval.pg_qdrant_stack.search_retrieval_chunks_fts")
    @patch("app.core.database.fetch_all")
    def test_semantic_failure_degrades_to_lexical_results(
        self, fetch_all, lexical, distilled_semantic
    ) -> None:
        from app.retrieval.pg_qdrant_stack import search_kb_hybrid
        from app.services.document_distillation_lifecycle_service import projected_kb_doc_id

        distilled = projected_kb_doc_id("version-timeout")
        # Dispatch on SQL rather than call order: search_kb_hybrid now also
        # resolves each document's active parse run (Document IR convergence),
        # and a derived distilled projection stays `run_id IS NULL`.
        def _fetch_all(_conn, sql, params=()):
            text = " ".join(str(sql).split())
            if "active_parse_run_id" in text:
                return [{"doc_id": distilled, "active_parse_run_id": None}]
            if "distilled_document_versions" in text:
                return [{"version_id": "version-timeout", "parse_run_id": None}]
            return [{"doc_id": distilled, "index_status": "success", "is_searchable": True}]

        fetch_all.side_effect = _fetch_all
        lexical.return_value = [{
            "chunk_id": "lexical",
            "doc_id": distilled,
            "text": "exact lexical evidence",
            "_lexical_score": 1.0,
        }]
        distilled_semantic.return_value = ([], {
            "retrieval_mode": "lexical_only",
            "embedding_status": "timeout",
        })

        hits = search_kb_hybrid(
            query="cardiac monitoring",
            doc_ids=[distilled],
            top_k=5,
            conn=object(),
        )

        self.assertEqual(["lexical"], [hit["chunk_id"] for hit in hits])
        self.assertEqual("lexical_only", hits[0]["_retrieval_mode"])
        self.assertEqual("timeout", hits[0]["_embedding_status"])


class DistilledHybridCloseoutTest(unittest.TestCase):
    def setUp(self):
        mock_current_sources(self)

    def test_committed_closeout_is_source_safe_and_does_not_overclaim(self) -> None:
        root = Path(__file__).resolve().parents[3]
        path = root / "tasks" / "document-distillation-skill-hybrid-retrieval-closeout-2026-07-14.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        encoded = json.dumps(payload, ensure_ascii=False)

        for forbidden in (
            "quote_text",
            "quote_excerpt",
            "claim_text",
            "claim_excerpt",
            "source_packet_text",
            "reviewer_note",
        ):
            self.assertNotIn(forbidden, encoded)
        self.assertIsNone(re.search(r"/(?:Users|Volumes|private|tmp)/", encoded))
        self.assertNotRegex(encoded, r"https?://")
        self.assertNotRegex(encoded, r"(?:sk-|Bearer\s+)[A-Za-z0-9_-]{8,}")
        self.assertTrue(payload["readiness"]["hybrid_skill_retrieval_ready"])
        self.assertFalse(payload["readiness"]["hospital_embedding_ready"])
        self.assertFalse(payload["readiness"]["production_accuracy_proven"])


if __name__ == "__main__":
    unittest.main()
