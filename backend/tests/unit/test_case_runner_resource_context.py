from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch


class CaseRunnerResourceContextTests(unittest.TestCase):
    @patch("app.graph.nodes.run_skill_reasoning.llm_skill_reasoning")
    def test_run_skill_reasoning_passes_review_scoped_runtime_context(self, mock_llm_skill_reasoning) -> None:
        from app.graph.nodes.run_skill_reasoning import run_skill_reasoning

        mock_llm_skill_reasoning.return_value = (
            {"findings": []},
            {"task": "skill_reasoning"},
        )
        state = {
            "review_types": ["stroke_medication_review", "chart_qc_case_review"],
            "skill_dsl_bundle": {
                "stroke_medication_review": {
                    "rules": [{"rule_id": "rule-1", "checkpoint": "抗栓核查"}]
                },
                "chart_qc_case_review": {
                    "rules": [{"rule_id": "rule-2", "checkpoint": "病历缺项"}]
                },
            },
            "patient_facts": {"chief_complaint": "头晕"},
            "clinical_decision_facts": {"clinical_typing": {}, "missing_critical_info": []},
            "case_basic": {"case_id": "case-1", "case_version": 2},
            "facts_contract_id": "chart_qc_inpatient_v2",
            "catalog_id": "chart_qc_shandong_inpatient_v1",
            "catalog_hash": "catalog-hash",
            "report_template_id": "chart_qc_inpatient_v1",
            "method_compile_hash": "method-hash",
            "skill_authoring_bundle": {
                "chart_qc_case_review": {
                    "facts_contract": {"contract_id": "chart_qc_inpatient_v2"},
                }
            },
            "resolved_rule_assets": [],
            "resolved_rule_assets_bundle": {
                "stroke_medication_review": [
                    {
                        "rule_id": "ra-1",
                        "collection_id": "rc-1",
                        "rule_name": "抗栓核查",
                        "rule_card_json": {
                            "required_views": ["patient_facts"],
                            "trigger_hints": ["阿司匹林"],
                            "judgment_instruction": "检查是否规范抗栓",
                        },
                    }
                ],
                "chart_qc_case_review": [
                    {
                        "rule_id": "ra-2",
                        "collection_id": "rc-2",
                        "rule_name": "病历缺项",
                        "rule_card_json": {
                            "required_views": ["patient_facts"],
                            "trigger_hints": ["过敏史"],
                            "judgment_instruction": "检查是否缺少过敏史",
                        },
                    }
                ],
            },
            "reference_scope": {"doc_ids": ["doc-1"], "collection_ids": ["kb-col-1"], "source": "skill_binding"},
            "reference_scope_bundle": {
                "stroke_medication_review": {"doc_ids": ["doc-1"], "collection_ids": ["kb-col-1"], "source": "skill_binding"},
                "chart_qc_case_review": {"doc_ids": ["doc-2"], "collection_ids": ["kb-col-2"], "source": "skill_binding"},
            },
            "resolved_data_sources": [{"table_id": "table-1", "table_name": "case_support", "column_names": ["drug_name"], "row_count": 3}],
            "resolved_data_sources_bundle": {
                "stroke_medication_review": [{"table_id": "table-1", "table_name": "case_support", "column_names": ["drug_name"], "row_count": 3}],
                "chart_qc_case_review": [{"table_id": "table-2", "table_name": "chart_support", "column_names": ["field_name"], "row_count": 5}],
            },
            "rule_citation_registry_bundle": {
                "stroke_medication_review": {
                    "规则0001": [{"source_type": "rule_asset_source", "doc_title": "抗栓规则.xlsx", "quote_text": "规范抗栓"}]
                },
                "chart_qc_case_review": {
                    "规则0038": [{"source_type": "rule_asset_source", "doc_title": "病历质控规则.xlsx", "quote_text": "出院时间不能早于入院时间"}]
                },
            },
            "skill_meta_bundle": {
                "stroke_medication_review": {
                    "resolved_rule_scope": {
                        "requested_collection_ids": ["rc-1"],
                        "resolved_collection_ids": ["rc-1"],
                        "resolved_rule_ids": ["ra-1"],
                        "source": "selected_collections",
                    }
                },
                "chart_qc_case_review": {
                    "resolved_rule_scope": {
                        "requested_collection_ids": ["rc-2"],
                        "resolved_collection_ids": ["rc-2"],
                        "resolved_rule_ids": ["ra-2"],
                        "source": "selected_collections",
                    }
                },
            },
            "derived_views": {},
            "findings": [],
            "llm_events": [],
            "warnings": [],
            "missing_facts": [],
            "missing_facts_raw": {},
            "checked_facts": {},
        }

        run_skill_reasoning(state)

        first_context = mock_llm_skill_reasoning.call_args_list[0].args[0]
        second_context = mock_llm_skill_reasoning.call_args_list[1].args[0]
        self.assertEqual(first_context["runtime_context"]["case_basic"]["case_id"], "case-1")
        self.assertEqual(first_context["runtime_context"]["resolved_rule_assets"][0]["rule_id"], "ra-1")
        self.assertEqual(first_context["runtime_context"]["reference_scope"]["doc_ids"], ["doc-1"])
        self.assertEqual(first_context["runtime_context"]["resolved_data_sources"][0]["table_id"], "table-1")
        self.assertIn("规则0001", first_context["runtime_context"]["rule_citation_registry"])
        self.assertEqual(second_context["runtime_context"]["resolved_rule_assets"][0]["rule_id"], "ra-2")
        self.assertEqual(second_context["runtime_context"]["reference_scope"]["doc_ids"], ["doc-2"])
        self.assertEqual(second_context["runtime_context"]["resolved_data_sources"][0]["table_id"], "table-2")
        self.assertIn("规则0038", second_context["runtime_context"]["rule_citation_registry"])
        self.assertEqual(second_context["runtime_context"]["facts_contract_id"], "chart_qc_inpatient_v2")
        self.assertEqual(second_context["runtime_context"]["catalog_hash"], "catalog-hash")
        self.assertEqual(
            second_context["runtime_context"]["authoring_bundle"]["facts_contract"]["contract_id"],
            "chart_qc_inpatient_v2",
        )

    @patch("app.graph.nodes.retrieve_evidence.llm_rerank_evidence")
    @patch("app.graph.nodes.retrieve_evidence.search_documents")
    @patch("app.graph.nodes.retrieve_evidence.search_case_hybrid")
    @patch("app.graph.nodes.retrieve_evidence.list_bound_doc_ids_for_skills")
    @patch("app.graph.nodes.retrieve_evidence.check_kb_readiness")
    @patch("app.graph.nodes.retrieve_evidence.index_case_chunks")
    @patch("app.graph.nodes.retrieve_evidence.get_settings")
    def test_retrieve_evidence_prefers_resolved_reference_scope_doc_ids(
        self,
        mock_get_settings,
        _mock_index_case_chunks,
        mock_check_kb_ready,
        mock_list_bound_doc_ids,
        mock_search_case,
        mock_search_documents,
        mock_rerank,
    ) -> None:
        from app.graph.nodes.retrieve_evidence import retrieve_evidence
        from app.services.document_retrieval_gateway import RetrievedContextBundle

        mock_get_settings.return_value = SimpleNamespace(vector_backend="qdrant", feature_linearrag=False)
        mock_check_kb_ready.return_value = {"ready": True, "reason": "ok", "detail": "ready"}
        mock_list_bound_doc_ids.return_value = ["doc-bound-fallback"]
        mock_search_case.return_value = []
        mock_search_documents.return_value = RetrievedContextBundle(
            candidates=(
                {
                    "chunk_id": "kb-1",
                    "source_scope": "kb",
                    "doc_title": "指南A",
                    "page_no": 1,
                    "paragraph_id": "p1",
                    "text": "指南推荐继续规范抗栓。",
                    "retrieval_score": 0.9,
                },
            ),
            parent_contexts=(),
            resolved_scope=None,
            trace={"provider": {"provider": "pg_qdrant"}},
            receipt={"contract_version": "document_retrieval_receipt/v1"},
        )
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

        mock_search_documents.assert_called_once()
        requested_scope = mock_search_documents.call_args.kwargs["requested_scope"]
        self.assertEqual(requested_scope.requested_doc_ids, ("doc-selected",))
        trace = (out.get("retrieval_trace") or [{}])[0]
        self.assertEqual(trace.get("kb_scope"), "resolved_reference_scope")

    @patch("app.graph.nodes.retrieve_evidence.search_documents")
    @patch("app.graph.nodes.retrieve_evidence.search_case_hybrid")
    @patch("app.graph.nodes.retrieve_evidence.list_bound_doc_ids_for_skills")
    @patch("app.graph.nodes.retrieve_evidence.check_kb_readiness")
    @patch("app.graph.nodes.retrieve_evidence.index_case_chunks")
    @patch("app.graph.nodes.retrieve_evidence.get_settings")
    def test_retrieve_evidence_uses_case_only_fast_path_for_skill_run_mock_mode(
        self,
        mock_get_settings,
        mock_index_case_chunks,
        mock_check_kb_ready,
        mock_list_bound_doc_ids,
        mock_search_case,
        mock_search_documents,
    ) -> None:
        from app.graph.nodes.retrieve_evidence import retrieve_evidence

        mock_get_settings.return_value = SimpleNamespace(
            vector_backend="qdrant",
            feature_linearrag=False,
            llm_mock_mode=True,
        )
        mock_check_kb_ready.return_value = {"ready": True, "reason": "ok", "detail": "ready"}
        mock_list_bound_doc_ids.return_value = ["doc-selected"]

        state = {
            "run_id": "run-mock-fast-1",
            "case_id": "case-1",
            "case_version": 1,
            "chunks": [
                {
                    "chunk_id": "case-1",
                    "page_no": 1,
                    "paragraph_id": "p1",
                    "text": "入院记录：患者既往有高血压，病历中未见完整过敏史描述。",
                },
                {
                    "chunk_id": "case-2",
                    "page_no": 2,
                    "paragraph_id": "p2",
                    "text": "病程记录：今日继续观察，建议完善过敏史。",
                },
            ],
            "files": [{"original_name": "chart-qc-case.txt"}],
            "skill_ids_used": ["skill-1"],
            "user_id": "member-1",
            "reference_scope": {"doc_ids": ["doc-selected"], "collection_ids": [], "source": "skill_binding"},
            "runtime_options": {
                "strict_mode": True,
                "allow_case_only": False,
                "_accessible_kb_doc_ids": ["doc-selected"],
                "skill_run_context": {"source": "skill_runs"},
            },
            "findings": [
                {
                    "finding_id": "finding-1",
                    "finding_type": "issue",
                    "review_type": "chart_qc_case_review",
                    "trigger_conditions": {"title": "过敏史缺失", "keywords": ["过敏史"]},
                    "evidence_queries": ["过敏史 缺失"],
                }
            ],
            "warnings": [],
            "errors": [],
            "flags": {"blocked": False, "insufficient_info": False},
        }

        out = retrieve_evidence(state, MagicMock())

        mock_index_case_chunks.assert_not_called()
        mock_search_case.assert_not_called()
        mock_search_documents.assert_not_called()
        trace = (out.get("retrieval_trace") or [{}])[0]
        self.assertEqual(trace.get("retrieval_path"), "mock_case_fast_path")
        self.assertGreaterEqual(len(out["findings"][0].get("_evidence_candidates") or []), 1)

    @patch("app.graph.nodes.retrieve_evidence.search_documents")
    @patch("app.graph.nodes.retrieve_evidence.search_case_hybrid")
    @patch("app.graph.nodes.retrieve_evidence.list_bound_doc_ids_for_skills")
    @patch("app.graph.nodes.retrieve_evidence.check_kb_readiness")
    @patch("app.graph.nodes.retrieve_evidence.index_case_chunks")
    @patch("app.graph.nodes.retrieve_evidence.get_settings")
    def test_retrieve_evidence_uses_case_only_fast_path_for_sandbox_mock_mode(
        self,
        mock_get_settings,
        mock_index_case_chunks,
        mock_check_kb_ready,
        mock_list_bound_doc_ids,
        mock_search_case,
        mock_search_documents,
    ) -> None:
        from app.graph.nodes.retrieve_evidence import retrieve_evidence

        mock_get_settings.return_value = SimpleNamespace(
            vector_backend="qdrant",
            feature_linearrag=False,
            llm_mock_mode=True,
        )
        mock_check_kb_ready.return_value = {"ready": True, "reason": "ok", "detail": "ready"}
        mock_list_bound_doc_ids.return_value = ["doc-selected"]

        state = {
            "run_id": "run-sandbox-fast-1",
            "case_id": "case-1",
            "case_version": 1,
            "chunks": [
                {
                    "chunk_id": "case-1",
                    "page_no": 1,
                    "paragraph_id": "p1",
                    "text": "入院记录：患者既往有高血压，病历中未见完整过敏史描述。",
                }
            ],
            "files": [{"original_name": "chart-qc-case.txt"}],
            "skill_ids_used": ["skill-1"],
            "user_id": "member-1",
            "reference_scope": {"doc_ids": ["doc-selected"], "collection_ids": [], "source": "skill_binding"},
            "runtime_options": {
                "strict_mode": True,
                "allow_case_only": False,
                "_accessible_kb_doc_ids": ["doc-selected"],
                "skill_run_context": {"source": "sandbox"},
            },
            "findings": [
                {
                    "finding_id": "finding-1",
                    "finding_type": "issue",
                    "review_type": "chart_qc_case_review",
                    "trigger_conditions": {"title": "过敏史缺失", "keywords": ["过敏史"]},
                    "evidence_queries": ["过敏史 缺失"],
                }
            ],
            "warnings": [],
            "errors": [],
            "flags": {"blocked": False, "insufficient_info": False},
        }

        out = retrieve_evidence(state, MagicMock())

        mock_index_case_chunks.assert_not_called()
        mock_search_case.assert_not_called()
        mock_search_documents.assert_not_called()
        trace = (out.get("retrieval_trace") or [{}])[0]
        self.assertEqual(trace.get("retrieval_path"), "mock_case_fast_path")
        self.assertGreaterEqual(len(out["findings"][0].get("_evidence_candidates") or []), 1)
