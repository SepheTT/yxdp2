from tests.support.document_source_qualification import mock_current_sources
import copy
import time
import unittest
from unittest.mock import patch

from app.retrieval.pg_qdrant_stack import _merge_hybrid_hits, search_kb_hybrid
from app.services.document_retrieval_gateway import _baseline_rank_validated_candidates
from app.services.document_dual_layer_rag_service import retrieve_dual_layer_candidates
from backend.tests.unit.test_document_grounded_dual_layer_rag import AUTH, _bundle


class ChatRankFusionTests(unittest.TestCase):
    def setUp(self):
        mock_current_sources(self)

    def channels(self):
        lexical = [{"chunk_id": f"noise-{i}", "doc_id": "noise", "text": "泛词",
                    "_lexical_score": 0.8-i/1000} for i in range(120)]
        semantic = [{"chunk_id": f"target-{i}", "doc_id": "paper", "text": "RG108 study",
                     "_semantic_score": 0.67-i/1000} for i in range(5)]
        semantic += [{"chunk_id": v["chunk_id"], "doc_id": v["doc_id"], "text": v["text"],
                      "_semantic_score": 0.57-i/1000} for i,v in enumerate(lexical)]
        return lexical, semantic

    def test_channel_head_survives_without_raw_score_scale_dependency(self):
        lexical, semantic = self.channels()
        original = copy.deepcopy((lexical, semantic))
        baseline = _merge_hybrid_hits(lexical, semantic, top_k=36)
        self.assertFalse(any(h["doc_id"] == "paper" for h in baseline))
        fused = _merge_hybrid_hits(lexical, semantic, top_k=36, rank_only_fusion=True)
        self.assertIn("target-0", [h["chunk_id"] for h in fused[:5]])
        scaled = [{**h, "_lexical_score": h["_lexical_score"] * 10000} for h in lexical]
        self.assertEqual([h["chunk_id"] for h in fused], [h["chunk_id"] for h in
            _merge_hybrid_hits(scaled, semantic, top_k=36, rank_only_fusion=True)])
        self.assertEqual(original, (lexical, semantic))

    def test_single_channel_order_and_default_policy_are_preserved(self):
        lexical, semantic = self.channels()
        for left, right in ((lexical, []), ([], semantic), ([], [])):
            self.assertEqual([h["chunk_id"] for h in _merge_hybrid_hits(left, right, top_k=36)],
                [h["chunk_id"] for h in _merge_hybrid_hits(left, right, top_k=36, rank_only_fusion=True)])
        baseline = _merge_hybrid_hits(lexical, semantic, top_k=36)
        for h in baseline:
            self.assertAlmostEqual(h["retrieval_score"], 0.55*h["_lexical_score"] +
                                   0.35*h["_semantic_score"] + 0.10*h["_rrf_score"])

    def test_busy_and_timeout_keep_target_through_gateway_and_reading_entry(self):
        fused = _merge_hybrid_hits(*self.channels(), top_k=36, rank_only_fusion=True)
        gateway = _baseline_rank_validated_candidates("RG108 study", fused, 36)
        for reason in ("busy", "deadline_exhausted"):
            with self.subTest(reason=reason), patch(
                "app.services.document_dual_layer_rag_service.search_documents", return_value=_bundle(gateway)
            ) as search, patch(
                "app.services.document_dual_layer_rag_service.rerank_before_deadline", return_value=(None, reason)
            ):
                hits, meta = retrieve_dual_layer_candidates(object(), query="RG108 study",
                    scope={"ordinary_kb_doc_ids": ["paper", "noise"]}, authorization_context=AUTH,
                    deadline_monotonic=time.monotonic()+8, rank_only_fusion=True)
            self.assertTrue(search.call_args.kwargs["rank_only_fusion"])
            self.assertIn("target-0", [h["chunk_id"] for h in hits[:5]])
            self.assertTrue(meta["ranking_degraded"])
            self.assertEqual(meta["reranker_skipped_reason"], reason)

    def test_provider_applies_rank_fusion_before_36_candidate_truncation(self):
        lexical, semantic = self.channels()
        with patch("app.retrieval.pg_qdrant_stack._grouped_lexical_candidates", return_value=lexical), \
             patch("app.retrieval.pg_qdrant_stack._grouped_semantic_candidates", return_value=semantic):
            hits = search_kb_hybrid(query="RG108 study", doc_ids=["paper", "noise"],
                doc_projection_triples=[("paper", "parse", "projection"), ("noise", "p2", "pr2")],
                top_k=36, rank_only_fusion=True)
        self.assertEqual(len(hits), 36)
        self.assertIn("target-0", [h["chunk_id"] for h in hits[:5]])

    def test_only_composable_existing_kb_query_enables_fusion(self):
        from backend.tests.unit.test_agent_composable_completion_loop import ComposableCompletionLoopFixedTests
        from app.services import agent_controlled_excerpt_tool_service as qfo

        fixture = ComposableCompletionLoopFixedTests()
        fixture.setUp()
        for composable, strategy, expected in ((True, "existing_kb", True),
                                               (False, "existing_kb", False),
                                               (True, "lexical_only", False)):
            invocation = copy.deepcopy(fixture.invocation if composable else fixture.base.invocation)
            invocation['args_json'] = {'action': 'query'}
            with self.subTest(composable=composable, strategy=strategy), \
                 patch.object(qfo, '_prior_results', return_value=[]), \
                 patch.object(qfo, 'get_settings', return_value=fixture.base._settings()), \
                 patch.object(qfo, '_controlled_retrieval_kwargs', return_value=({}, {'strategy': strategy})), \
                 patch('app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates',
                       side_effect=RuntimeError('stop after observing query dispatch')) as retrieve:
                qfo._execute_controlled_excerpt_tool(object(), invocation)
            retrieve.assert_called_once()
            self.assertIs(retrieve.call_args.kwargs['rank_only_fusion'], expected)


if __name__ == "__main__":
    unittest.main()
