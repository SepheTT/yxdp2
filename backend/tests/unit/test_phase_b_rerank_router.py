from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestRerankRouter(unittest.TestCase):
    @patch("app.graph.nodes.retrieve_evidence.llm_rerank_evidence")
    @patch("app.graph.nodes.retrieve_evidence.cross_encoder_rerank")
    @patch("app.graph.nodes.retrieve_evidence.search_kb_hybrid")
    @patch("app.graph.nodes.retrieve_evidence.search_case_hybrid")
    @patch("app.graph.nodes.retrieve_evidence.list_bound_doc_ids_for_skills")
    @patch("app.graph.nodes.retrieve_evidence.check_kb_readiness")
    @patch("app.graph.nodes.retrieve_evidence.index_case_chunks")
    @patch("app.graph.nodes.retrieve_evidence.choose_retrieval_path")
    @patch("app.graph.nodes.retrieve_evidence.get_settings")
    def test_hybrid_prefers_bge_and_skips_llm(
        self,
        mock_get_settings,
        mock_choose_path,
        mock_index_case_chunks,
        mock_check_kb_ready,
        mock_list_bound_doc_ids,
        mock_search_case,
        mock_search_kb,
        mock_cross_encoder,
        mock_llm_rerank,
    ) -> None:
        from app.graph.nodes.retrieve_evidence import retrieve_evidence

        mock_get_settings.return_value = SimpleNamespace(
            vector_backend="qdrant",
            evidence_rerank_strategy="hybrid",
            evidence_rerank_top_k=8,
            evidence_rerank_llm_fallback_enabled=True,
            feature_linearrag=False,
        )
        mock_choose_path.return_value = "pg_qdrant"
        mock_check_kb_ready.return_value = {"ready": True, "reason": "ok", "detail": "ready"}
        mock_list_bound_doc_ids.side_effect = (
            lambda conn, skill_ids, include_all_bound=False, require_searchable=False: ["doc-kb-1"]
        )

        mock_search_case.return_value = [
            {
                "chunk_id": "case-1",
                "source_scope": "case",
                "doc_title": "case-note",
                "page_no": 1,
                "paragraph_id": "p1",
                "text": "病历记录阿司匹林持续使用。",
                "retrieval_score": 0.92,
            }
        ]
        mock_search_kb.return_value = [
            {
                "chunk_id": "kb-1",
                "source_scope": "kb",
                "doc_title": "卒中指南",
                "page_no": 9,
                "paragraph_id": "g9",
                "text": "指南推荐短期双联抗血小板。",
                "retrieval_score": 0.89,
            }
        ]
        mock_cross_encoder.return_value = [
            {
                "chunk_id": "kb-1",
                "source_scope": "kb",
                "_evidence_source": "kb",
                "doc_title": "卒中指南",
                "page_no": 9,
                "paragraph_id": "g9",
                "text": "指南推荐短期双联抗血小板。",
                "retrieval_score": 0.89,
                "_adjusted_score": 1.2,
                "_rerank_score": 0.96,
            },
            {
                "chunk_id": "case-1",
                "source_scope": "case",
                "_evidence_source": "case",
                "doc_title": "case-note",
                "page_no": 1,
                "paragraph_id": "p1",
                "text": "病历记录阿司匹林持续使用。",
                "retrieval_score": 0.92,
                "_adjusted_score": 1.1,
                "_rerank_score": 0.91,
            },
        ]

        state = {
            "run_id": "run-rerank-1",
            "chunks": [],
            "skill_ids_used": ["skill-1"],
            "runtime_options": {
                "strict_mode": True,
                "allow_case_only": False,
                "_accessible_kb_doc_ids": ["doc-kb-1"],
            },
            "findings": [
                {
                    "finding_id": "f-1",
                    "finding_type": "needs_plan",
                    "review_type": "stroke_medication_review",
                    "trigger_conditions": {"target_medications": ["阿司匹林"], "title": "抗栓核查"},
                    "evidence_queries": ["阿司匹林 双联抗血小板"],
                }
            ],
            "warnings": [],
            "errors": [],
            "flags": {"blocked": False, "insufficient_info": False},
        }

        out = retrieve_evidence(state, object())
        trace = (out.get("retrieval_trace") or [{}])[0]
        self.assertEqual(trace.get("rerank_backend"), "bge")
        self.assertFalse(bool(trace.get("rerank_llm_fallback_used")))
        mock_llm_rerank.assert_not_called()

    @patch("app.graph.nodes.retrieve_evidence.llm_rerank_evidence")
    @patch("app.graph.nodes.retrieve_evidence.cross_encoder_rerank")
    @patch("app.graph.nodes.retrieve_evidence.search_kb_hybrid")
    @patch("app.graph.nodes.retrieve_evidence.search_case_hybrid")
    @patch("app.graph.nodes.retrieve_evidence.list_bound_doc_ids_for_skills")
    @patch("app.graph.nodes.retrieve_evidence.check_kb_readiness")
    @patch("app.graph.nodes.retrieve_evidence.index_case_chunks")
    @patch("app.graph.nodes.retrieve_evidence.choose_retrieval_path")
    @patch("app.graph.nodes.retrieve_evidence.get_settings")
    def test_hybrid_falls_back_to_llm_when_bge_has_no_scores(
        self,
        mock_get_settings,
        mock_choose_path,
        mock_index_case_chunks,
        mock_check_kb_ready,
        mock_list_bound_doc_ids,
        mock_search_case,
        mock_search_kb,
        mock_cross_encoder,
        mock_llm_rerank,
    ) -> None:
        from app.graph.nodes.retrieve_evidence import retrieve_evidence

        mock_get_settings.return_value = SimpleNamespace(
            vector_backend="qdrant",
            evidence_rerank_strategy="hybrid",
            evidence_rerank_top_k=8,
            evidence_rerank_llm_fallback_enabled=True,
            feature_linearrag=False,
        )
        mock_choose_path.return_value = "pg_qdrant"
        mock_check_kb_ready.return_value = {"ready": True, "reason": "ok", "detail": "ready"}
        mock_list_bound_doc_ids.side_effect = (
            lambda conn, skill_ids, include_all_bound=False, require_searchable=False: ["doc-kb-1"]
        )

        mock_search_case.return_value = [
            {
                "chunk_id": "case-1",
                "source_scope": "case",
                "doc_title": "case-note",
                "page_no": 1,
                "paragraph_id": "p1",
                "text": "病历记录氯吡格雷75mg。",
                "retrieval_score": 0.88,
            }
        ]
        mock_search_kb.return_value = [
            {
                "chunk_id": "kb-1",
                "source_scope": "kb",
                "doc_title": "卒中指南",
                "page_no": 7,
                "paragraph_id": "g7",
                "text": "指南建议二级预防可用氯吡格雷。",
                "retrieval_score": 0.86,
            }
        ]
        # No _rerank_score => router treats as passthrough and falls back to LLM.
        mock_cross_encoder.return_value = [
            {
                "chunk_id": "case-1",
                "source_scope": "case",
                "_evidence_source": "case",
                "text": "病历记录氯吡格雷75mg。",
                "retrieval_score": 0.88,
                "_adjusted_score": 1.0,
            },
            {
                "chunk_id": "kb-1",
                "source_scope": "kb",
                "_evidence_source": "kb",
                "text": "指南建议二级预防可用氯吡格雷。",
                "retrieval_score": 0.86,
                "_adjusted_score": 0.99,
            },
        ]
        mock_llm_rerank.return_value = (
            {"selected_chunk_ids": ["kb-1", "case-1"], "rationale": "llm picked both"},
            {"task": "rerank"},
        )

        state = {
            "run_id": "run-rerank-2",
            "chunks": [],
            "skill_ids_used": ["skill-1"],
            "runtime_options": {
                "strict_mode": True,
                "allow_case_only": False,
                "_accessible_kb_doc_ids": ["doc-kb-1"],
            },
            "findings": [
                {
                    "finding_id": "f-2",
                    "finding_type": "needs_plan",
                    "review_type": "stroke_medication_review",
                    "trigger_conditions": {"target_medications": ["氯吡格雷"], "title": "抗栓核查"},
                    "evidence_queries": ["氯吡格雷 二级预防"],
                }
            ],
            "warnings": [],
            "errors": [],
            "flags": {"blocked": False, "insufficient_info": False},
        }

        out = retrieve_evidence(state, object())
        trace = (out.get("retrieval_trace") or [{}])[0]
        self.assertEqual(trace.get("rerank_backend"), "llm_fallback")
        self.assertTrue(bool(trace.get("rerank_llm_fallback_used")))
        mock_llm_rerank.assert_called_once()

    @patch("app.graph.nodes.retrieve_evidence.llm_rerank_evidence")
    @patch("app.graph.nodes.retrieve_evidence.cross_encoder_rerank")
    @patch("app.graph.nodes.retrieve_evidence.search_kb_hybrid")
    @patch("app.graph.nodes.retrieve_evidence.search_case_hybrid")
    @patch("app.graph.nodes.retrieve_evidence.list_bound_doc_ids_for_skills")
    @patch("app.graph.nodes.retrieve_evidence.check_kb_readiness")
    @patch("app.graph.nodes.retrieve_evidence.index_case_chunks")
    @patch("app.graph.nodes.retrieve_evidence.choose_retrieval_path")
    @patch("app.graph.nodes.retrieve_evidence.get_settings")
    def test_hybrid_uses_passthrough_when_bge_missing_and_llm_fallback_disabled(
        self,
        mock_get_settings,
        mock_choose_path,
        mock_index_case_chunks,
        mock_check_kb_ready,
        mock_list_bound_doc_ids,
        mock_search_case,
        mock_search_kb,
        mock_cross_encoder,
        mock_llm_rerank,
    ) -> None:
        from app.graph.nodes.retrieve_evidence import retrieve_evidence

        mock_get_settings.return_value = SimpleNamespace(
            vector_backend="qdrant",
            evidence_rerank_strategy="hybrid",
            evidence_rerank_top_k=8,
            evidence_rerank_llm_fallback_enabled=False,
            feature_linearrag=False,
        )
        mock_choose_path.return_value = "pg_qdrant"
        mock_check_kb_ready.return_value = {"ready": True, "reason": "ok", "detail": "ready"}
        mock_list_bound_doc_ids.return_value = ["doc-kb-1"]
        mock_search_case.return_value = []
        mock_search_kb.return_value = [
            {
                "chunk_id": "kb-1",
                "source_scope": "kb",
                "_evidence_source": "kb",
                "doc_title": "PPI 指南",
                "text": "PPI 使用应有明确适应证。",
                "retrieval_score": 0.88,
            }
        ]
        mock_cross_encoder.return_value = [
            {
                "chunk_id": "kb-1",
                "source_scope": "kb",
                "_evidence_source": "kb",
                "doc_title": "PPI 指南",
                "text": "PPI 使用应有明确适应证。",
                "retrieval_score": 0.88,
            }
        ]

        state = {
            "run_id": "run-rerank-3",
            "chunks": [],
            "skill_ids_used": ["skill-ppi"],
            "runtime_options": {
                "strict_mode": True,
                "allow_case_only": False,
                "_accessible_kb_doc_ids": ["doc-kb-1"],
            },
            "findings": [
                {
                    "finding_id": "f-3",
                    "finding_type": "issue",
                    "review_type": "ppi_medication_review",
                    "trigger_conditions": {"target_medications": ["奥美拉唑"], "title": "适应证核查"},
                    "evidence_queries": ["PPI 适应证"],
                }
            ],
            "warnings": [],
            "errors": [],
            "flags": {"blocked": False, "insufficient_info": False},
        }

        out = retrieve_evidence(state, object())
        trace = (out.get("retrieval_trace") or [{}])[0]
        self.assertEqual(trace.get("rerank_backend"), "bge_passthrough")
        self.assertFalse(bool(trace.get("rerank_llm_fallback_used")))
        mock_llm_rerank.assert_not_called()


if __name__ == "__main__":
    unittest.main()
