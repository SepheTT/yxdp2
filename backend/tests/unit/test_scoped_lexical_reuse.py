"""Reuse raw lexical candidates within one LinearRAG call, never across requests."""
from contextlib import ExitStack
from types import SimpleNamespace
import time
import unittest
from unittest.mock import patch

from app.retrieval import pg_qdrant_stack as stack
from app.retrieval.deadline import RetrievalDeadlineExceeded
from app.services.document_version_scope_service import CanonicalDocumentScope, DocumentVersionScope
from tests.support.document_source_qualification import mock_current_sources


class ScopedLexicalReuseTests(unittest.TestCase):
    def setUp(self):
        mock_current_sources(self)
        self.scope = DocumentVersionScope(canonical_pairs=(("d", "r"),),
                                         canonical_scopes=(CanonicalDocumentScope("d", "r", "p"),))
        self.hits = [dict(chunk_id="c", doc_id="d", _lexical_score=0.125, text="原文", nested={"x": [1]})]
        self.context = ExitStack()
        self.addCleanup(self.context.close)
        self.lexical = self.context.enter_context(patch.object(stack, "_grouped_lexical_candidates", return_value=self.hits))
        self.semantic = self.context.enter_context(patch.object(stack, "_grouped_semantic_candidates", return_value=[
            dict(chunk_id="s", doc_id="d", _semantic_score=0.5, text="另一原文")]))
        self.context.enter_context(patch.object(stack, "enrich_kb_search_hits", side_effect=lambda conn, hits, **kw: hits))
        self.router = self.context.enter_context(patch("app.retrieval.linearrag.query_router.should_use_linearrag",
            return_value=SimpleNamespace(use_linearrag=False, reason="test")))
        self.context.enter_context(patch("app.retrieval.linearrag.medical_ner.extract_entities", return_value=[]))
        self.activate = self.context.enter_context(patch("app.retrieval.linearrag.entity_activation.activate_entities",
                                                       return_value=({}, "ok")))
        self.passages = self.context.enter_context(patch("app.retrieval.linearrag.passage_retrieval.retrieve_passages",
                                                       return_value=[]))

    def run_wrapper(self):
        return stack.search_kb_linearrag_with_meta(query="资料信息", doc_ids=["d"], conn=object(),
            resolved_scope=self.scope, deadline_monotonic=time.monotonic() + 30, top_k=20)

    def test_router_rejection_graph_miss_and_errors_equal_uncached_hybrid(self):
        hybrid = stack.search_kb_hybrid
        def uncached(**kwargs):
            kwargs.pop("_lexical_cache", None)
            return hybrid(**kwargs)
        for scenario in ("router", "no_entities", "empty_passages", "error"):
            with self.subTest(scenario=scenario):
                self.router.return_value = SimpleNamespace(use_linearrag=scenario != "router", reason="test")
                self.activate.side_effect = RuntimeError("test") if scenario == "error" else None
                self.activate.return_value = ({"entity": 1}, "ok") if scenario == "empty_passages" else ({}, "ok")
                self.lexical.reset_mock()
                actual = self.run_wrapper()
                self.assertTrue(self.lexical.call_count == 1, "same lexical inputs read twice")
                with patch.object(stack, "search_kb_hybrid", side_effect=uncached):
                    expected = self.run_wrapper()
                self.assertTrue(actual == expected, "result ordering, scores or metadata changed")
                self.assertTrue(self.lexical.call_count == 3, "old-path control did not read twice")

    def test_empty_success_is_cached_but_partial_failure_is_not(self):
        self.lexical.return_value = []
        self.run_wrapper()
        self.assertTrue(self.lexical.call_count == 1, "successful empty result recomputed")
        self.lexical.reset_mock()
        error = RetrievalDeadlineExceeded("lexical_sql")
        error.lexical_candidates = self.hits
        self.lexical.side_effect = [error, self.hits]
        self.run_wrapper()
        self.assertTrue(self.lexical.call_count == 2, "partial failure incorrectly cached")

    def test_cache_does_not_cross_requests(self):
        self.run_wrapper()
        self.run_wrapper()
        self.assertTrue(self.lexical.call_count == 2, "cache escaped its wrapper request")

    def test_cache_keys_include_scoring_limit_scope_and_copies_are_isolated(self):
        cache = {}
        kw = dict(query="资料信息", doc_ids=["d"], doc_projection_triples=[("d", "r", "p")],
                  conn=object(), semantic_enabled=False, _lexical_cache=cache, top_k=20)
        first = stack.search_kb_hybrid(**kw)
        first[0]["nested"]["x"].append(2)
        second = stack.search_kb_hybrid(**kw)
        self.assertTrue(second[0]["nested"] == {"x": [1]}, "cached payload mutated by consumer")
        self.assertTrue(self.lexical.call_count == 1, "identical lexical call recomputed")
        for change in [dict(query="另一问题"), dict(top_k=21), dict(require_searchable=False),
                       dict(prioritize_query_terms=True), dict(query_facet_ranking=True),
                       dict(query_title_context=True), dict(query_facet_doc_ids=["d"]),
                       dict(doc_projection_triples=[("d", "r", "p2")])]:
            stack.search_kb_hybrid(**{**kw, **change})
        self.assertTrue(self.lexical.call_count == 9, "different lexical inputs incorrectly reused")

    def test_one_gateway_search_calls_grouped_lexical_once_on_linearrag_rescue(self):
        from app.services import document_retrieval_gateway as gateway
        scope = gateway.ResolvedRetrievalScope(
            authorization_scope_hash="scope", authorization_kind="admin_diagnostic", actor_user_id="admin",
            canonical_scopes=self.scope.canonical_scopes, approved_derived_scopes=(), seed_scopes=(),
            document_source_scopes=(), denied_requested_ids=(), denied_source_run_ids=(),
            _display_metadata=(gateway._DocumentDisplayMetadata("d", "Document"),),
            _version_scope=self.scope, _seal=gateway._RESOLVED_SCOPE_SEAL)
        with patch.object(gateway, "resolve_retrieval_scope", return_value=scope), \
             patch.object(gateway, "_explicit_clause_anchor_hits", return_value=([], ())), \
             patch.object(gateway, "_validated_candidates", return_value=[]), \
             patch("app.core.config.get_settings", return_value=SimpleNamespace(feature_linearrag=True)):
            bundle = gateway.search(object(), query="资料信息",
                authorization_context=gateway.AuthorizationContext(kind="admin_diagnostic", actor_user_id="admin"),
                requested_scope=gateway.RequestedScope(requested_doc_ids=("d",)), candidate_budget=20)
        self.assertTrue(self.lexical.call_count == 1, "gateway repeated grouped lexical search")
        self.assertTrue(bundle.trace["provider"]["fallback_reason"].startswith("router_rejected:"),
                        "test did not enter LinearRAG rescue")

    def test_parallel_and_serial_hybrid_each_read_once(self):
        for parallel in (False, True):
            self.lexical.reset_mock()
            stack.search_kb_hybrid(query="资料信息", doc_ids=["d"], doc_projection_triples=[("d", "r", "p")],
                conn=object(), deadline_monotonic=time.monotonic() + 30,
                query_vector_is_authoritative=True, query_vector=[0.1], parallel_retrieval=parallel)
            self.assertTrue(self.lexical.call_count == 1, "exclusive hybrid branches both executed")
