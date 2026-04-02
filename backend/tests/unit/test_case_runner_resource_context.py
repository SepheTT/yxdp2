from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch


class CaseRunnerResourceContextTests(unittest.TestCase):
    @patch("app.graph.nodes.run_skill_reasoning.llm_skill_reasoning")
    def test_run_skill_reasoning_passes_runtime_context(self, mock_llm_skill_reasoning) -> None:
        from app.graph.nodes.run_skill_reasoning import run_skill_reasoning

        mock_llm_skill_reasoning.return_value = (
            {"findings": []},
            {"task": "skill_reasoning"},
        )
        state = {
            "review_types": ["stroke_medication_review"],
            "skill_dsl_bundle": {
                "stroke_medication_review": {
                    "rules": [{"rule_id": "rule-1", "checkpoint": "抗栓核查"}]
                }
            },
            "patient_facts": {"chief_complaint": "头晕"},
            "clinical_decision_facts": {"clinical_typing": {}, "missing_critical_info": []},
            "case_basic": {"case_id": "case-1", "case_version": 2},
            "resolved_rule_assets": [
                {
                    "rule_id": "ra-1",
                    "collection_id": "rc-1",
                    "rule_name": "病历缺项",
                    "rule_card_json": {
                        "required_views": ["patient_facts"],
                        "trigger_hints": ["过敏史"],
                        "judgment_instruction": "检查是否缺少过敏史",
                    },
                }
            ],
            "reference_scope": {"doc_ids": ["doc-1"], "collection_ids": ["kb-col-1"], "source": "skill_binding"},
            "resolved_data_sources": [{"table_id": "table-1", "table_name": "case_support", "column_names": ["drug_name"], "row_count": 3}],
            "derived_views": {},
            "findings": [],
            "llm_events": [],
            "warnings": [],
            "missing_facts": [],
            "missing_facts_raw": {},
            "checked_facts": {},
        }

        run_skill_reasoning(state)

        context = mock_llm_skill_reasoning.call_args.args[0]
        self.assertIn("runtime_context", context)
        self.assertEqual(context["runtime_context"]["case_basic"]["case_id"], "case-1")
        self.assertEqual(context["runtime_context"]["reference_scope"]["doc_ids"], ["doc-1"])
        self.assertEqual(context["runtime_context"]["resolved_data_sources"][0]["table_id"], "table-1")

    @patch("app.graph.nodes.retrieve_evidence.llm_rerank_evidence")
    @patch("app.graph.nodes.retrieve_evidence.search_kb_hybrid")
    @patch("app.graph.nodes.retrieve_evidence.search_case_hybrid")
    @patch("app.graph.nodes.retrieve_evidence.list_bound_doc_ids_for_skills")
    @patch("app.graph.nodes.retrieve_evidence.check_kb_readiness")
    @patch("app.graph.nodes.retrieve_evidence.index_case_chunks")
    @patch("app.graph.nodes.retrieve_evidence.choose_retrieval_path")
    @patch("app.graph.nodes.retrieve_evidence.get_settings")
    def test_retrieve_evidence_prefers_resolved_reference_scope_doc_ids(
        self,
        mock_get_settings,
        mock_choose_path,
        _mock_index_case_chunks,
        mock_check_kb_ready,
        mock_list_bound_doc_ids,
        mock_search_case,
        mock_search_kb,
        mock_rerank,
    ) -> None:
        from app.graph.nodes.retrieve_evidence import retrieve_evidence

        mock_get_settings.return_value = SimpleNamespace(vector_backend="qdrant", feature_linearrag=False)
        mock_choose_path.return_value = "pg_qdrant"
        mock_check_kb_ready.return_value = {"ready": True, "reason": "ok", "detail": "ready"}
        mock_list_bound_doc_ids.return_value = ["doc-bound-fallback"]
        mock_search_case.return_value = []
        mock_search_kb.return_value = [
            {
                "chunk_id": "kb-1",
                "source_scope": "kb",
                "doc_title": "指南A",
                "page_no": 1,
                "paragraph_id": "p1",
                "text": "指南推荐继续规范抗栓。",
                "retrieval_score": 0.9,
            }
        ]
        mock_rerank.return_value = (
            {"selected_chunk_ids": ["kb-1"], "rationale": "ok"},
            {"task": "rerank"},
        )

        state = {
            "run_id": "run-ctx-1",
            "case_id": "case-1",
            "case_version": 1,
            "chunks": [],
            "skill_ids_used": ["skill-1"],
            "user_id": "member-1",
            "reference_scope": {"doc_ids": ["doc-selected"], "collection_ids": [], "source": "skill_binding"},
            "runtime_options": {
                "strict_mode": True,
                "allow_case_only": False,
                "_accessible_kb_doc_ids": ["doc-selected", "doc-bound-fallback"],
            },
            "findings": [
                {
                    "finding_id": "finding-1",
                    "finding_type": "issue",
                    "rule_id": "rule-1",
                    "review_type": "stroke_medication_review",
                    "trigger_conditions": {"target_medications": ["阿司匹林"], "title": "抗栓核查"},
                    "evidence_queries": ["阿司匹林 二级预防"],
                }
            ],
            "warnings": [],
            "errors": [],
            "flags": {"blocked": False, "insufficient_info": False},
        }

        out = retrieve_evidence(state, MagicMock())

        mock_search_kb.assert_called_once()
        self.assertEqual(mock_search_kb.call_args.kwargs["doc_ids"], ["doc-selected"])
        trace = (out.get("retrieval_trace") or [{}])[0]
        self.assertEqual(trace.get("kb_scope"), "resolved_reference_scope")
