from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestEvidenceCoverageWarning(unittest.TestCase):
    @patch("app.graph.nodes.retrieve_evidence.llm_rerank_evidence")
    @patch("app.graph.nodes.retrieve_evidence.search_kb_hybrid")
    @patch("app.graph.nodes.retrieve_evidence.search_case_hybrid")
    @patch("app.graph.nodes.retrieve_evidence.list_bound_doc_ids_for_skills")
    @patch("app.graph.nodes.retrieve_evidence.check_kb_readiness")
    @patch("app.graph.nodes.retrieve_evidence.index_case_chunks")
    @patch("app.graph.nodes.retrieve_evidence.choose_retrieval_path")
    @patch("app.graph.nodes.retrieve_evidence.get_settings")
    def test_warns_when_bindings_exist_but_no_kb_hits(
        self,
        mock_get_settings,
        mock_choose_path,
        mock_index_case_chunks,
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
        mock_list_bound_doc_ids.side_effect = lambda conn, skill_ids, include_all_bound=False, require_searchable=False: ["doc-kb-1"]
        mock_search_case.return_value = [
            {
                "chunk_id": "case-1",
                "source_scope": "case",
                "doc_title": "case-note",
                "page_no": 1,
                "paragraph_id": "p1_1",
                "text": "病历记录阿司匹林 100mg qd，伴黑便风险提示。",
                "retrieval_score": 0.91,
            }
        ]
        mock_search_kb.return_value = []
        mock_rerank.return_value = ({"selected_chunk_ids": ["case-1"], "rationale": "use case"}, {"task": "rerank"})

        state = {
            "run_id": "run-1",
            "chunks": [],
            "skill_ids_used": ["skill-1"],
            "runtime_options": {"strict_mode": True, "allow_case_only": False, "_accessible_kb_doc_ids": ["doc-kb-1"]},
            "findings": [
                {
                    "finding_id": "f-1",
                    "finding_type": "needs_plan",
                    "review_type": "stroke_medication_review",
                    "trigger_conditions": {"target_medications": ["阿司匹林"], "title": "抗栓核查"},
                    "evidence_queries": ["阿司匹林 出血风险"],
                }
            ],
            "warnings": [],
            "errors": [],
            "flags": {"blocked": False, "insufficient_info": False},
        }

        out = retrieve_evidence(state, object())
        warning = next((w for w in (out.get("warnings") or []) if w.get("type") == "evidence_coverage_low"), None)
        self.assertIsNotNone(warning)
        self.assertEqual(int(warning.get("finding_count") or 0), 1)
        self.assertIn("f-1", warning.get("finding_ids") or [])

        trace = (out.get("retrieval_trace") or [{}])[0]
        self.assertEqual(int(trace.get("skill_kb_binding_count") or 0), 1)
        self.assertEqual(int(trace.get("skill_kb_hit_count") or 0), 0)
        mock_index_case_chunks.assert_called_once()

    @patch("app.graph.nodes.retrieve_evidence.llm_rerank_evidence")
    @patch("app.graph.nodes.retrieve_evidence.search_kb_hybrid")
    @patch("app.graph.nodes.retrieve_evidence.search_case_hybrid")
    @patch("app.graph.nodes.retrieve_evidence.list_bound_doc_ids_for_skills")
    @patch("app.graph.nodes.retrieve_evidence.check_kb_readiness")
    @patch("app.graph.nodes.retrieve_evidence.index_case_chunks")
    @patch("app.graph.nodes.retrieve_evidence.choose_retrieval_path")
    @patch("app.graph.nodes.retrieve_evidence.get_settings")
    def test_no_warning_when_kb_hits_exist(
        self,
        mock_get_settings,
        mock_choose_path,
        mock_index_case_chunks,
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
        mock_list_bound_doc_ids.side_effect = lambda conn, skill_ids, include_all_bound=False, require_searchable=False: ["doc-kb-1"]
        mock_search_case.return_value = [
            {
                "chunk_id": "case-1",
                "source_scope": "case",
                "doc_title": "case-note",
                "page_no": 1,
                "paragraph_id": "p1_1",
                "text": "病历记录氯吡格雷 75mg qd。",
                "retrieval_score": 0.85,
            }
        ]
        mock_search_kb.return_value = [
            {
                "chunk_id": "kb-1",
                "source_scope": "kb",
                "doc_title": "脑卒中指南2023",
                "page_no": 12,
                "paragraph_id": "g12_3",
                "text": "指南推荐缺血性卒中患者可使用氯吡格雷进行二级预防，并结合出血风险评估疗程。",
                "retrieval_score": 0.89,
            }
        ]
        mock_rerank.return_value = (
            {"selected_chunk_ids": ["case-1", "kb-1"], "rationale": "keep both"},
            {"task": "rerank"},
        )

        state = {
            "run_id": "run-2",
            "chunks": [],
            "skill_ids_used": ["skill-1"],
            "runtime_options": {"strict_mode": True, "allow_case_only": False, "_accessible_kb_doc_ids": ["doc-kb-1"]},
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
        warning = next((w for w in (out.get("warnings") or []) if w.get("type") == "evidence_coverage_low"), None)
        self.assertIsNone(warning)
        trace = (out.get("retrieval_trace") or [{}])[0]
        self.assertEqual(int(trace.get("skill_kb_binding_count") or 0), 1)
        self.assertGreater(int(trace.get("skill_kb_hit_count") or 0), 0)

    @patch("app.graph.nodes.retrieve_evidence.llm_rerank_evidence")
    @patch("app.graph.nodes.retrieve_evidence.search_kb_hybrid")
    @patch("app.graph.nodes.retrieve_evidence.search_case_hybrid")
    @patch("app.graph.nodes.retrieve_evidence.list_bound_doc_ids_for_skills")
    @patch("app.graph.nodes.retrieve_evidence.check_kb_readiness")
    @patch("app.graph.nodes.retrieve_evidence.index_case_chunks")
    @patch("app.graph.nodes.retrieve_evidence.choose_retrieval_path")
    @patch("app.graph.nodes.retrieve_evidence.get_settings")
    def test_case_fallback_search_used_when_primary_case_query_misses(
        self,
        mock_get_settings,
        mock_choose_path,
        mock_index_case_chunks,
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
        mock_list_bound_doc_ids.side_effect = lambda conn, skill_ids, include_all_bound=False, require_searchable=False: ["doc-kb-1"]

        # First case query misses; fallback query hits.
        mock_search_case.side_effect = [
            [],
            [
                {
                    "chunk_id": "case-fallback-1",
                    "source_scope": "case",
                    "doc_title": "case-note",
                    "page_no": 1,
                    "paragraph_id": "p1_9",
                    "text": "病程记录：阿司匹林100mg 与氯吡格雷联合。",
                    "retrieval_score": 0.82,
                }
            ],
        ]
        mock_search_kb.return_value = [
            {
                "chunk_id": "kb-1",
                "source_scope": "kb",
                "doc_title": "脑卒中指南2023",
                "page_no": 12,
                "paragraph_id": "g12_1",
                "text": "指南建议短期双联抗血小板后降阶。",
                "retrieval_score": 0.87,
            }
        ]
        mock_rerank.return_value = (
            {"selected_chunk_ids": ["case-fallback-1", "kb-1"], "rationale": "fallback case kept"},
            {"task": "rerank"},
        )

        state = {
            "run_id": "run-2b",
            "chunks": [],
            "skill_ids_used": ["skill-1"],
            "runtime_options": {"strict_mode": True, "allow_case_only": False, "_accessible_kb_doc_ids": ["doc-kb-1"]},
            "findings": [
                {
                    "finding_id": "f-2b",
                    "finding_type": "needs_plan",
                    "rule_id": "rule_dapt",
                    "review_type": "stroke_medication_review",
                    "trigger_conditions": {"target_medications": ["阿司匹林", "氯吡格雷"], "title": "抗栓核查"},
                    "evidence_queries": ["双联抗血小板 疗程"],
                }
            ],
            "warnings": [],
            "errors": [],
            "flags": {"blocked": False, "insufficient_info": False},
        }

        out = retrieve_evidence(state, object())
        trace = (out.get("retrieval_trace") or [{}])[0]
        self.assertTrue(bool(trace.get("case_fallback_used")))
        self.assertTrue(str(trace.get("case_fallback_query") or ""))
        self.assertGreaterEqual(int(trace.get("case_candidate_count") or 0), 1)


class TestCitationMixStats(unittest.TestCase):
    def test_compute_citation_mix_counts_and_ratio(self) -> None:
        from app.services.review_service import _compute_citation_mix

        findings = [
            {"evidence": [{"source_scope": "kb"}, {"source_scope": "case"}, {"source_scope": "kb"}]},
            {"evidence": [{"source_scope": "case"}]},
        ]
        stats = _compute_citation_mix(findings)
        self.assertEqual(stats["skill_kb_citation_count"], 2)
        self.assertEqual(stats["case_record_citation_count"], 2)
        self.assertEqual(stats["citation_mix_ratio"], 0.5)

    def test_compute_citation_mix_zero_total(self) -> None:
        from app.services.review_service import _compute_citation_mix

        stats = _compute_citation_mix([{"evidence": []}, {}])
        self.assertEqual(stats["skill_kb_citation_count"], 0)
        self.assertEqual(stats["case_record_citation_count"], 0)
        self.assertEqual(stats["citation_mix_ratio"], 0.0)


class TestFindingIdResilience(unittest.TestCase):
    @patch("app.graph.nodes.run_skill_reasoning.llm_skill_reasoning")
    def test_run_skill_reasoning_backfills_missing_finding_id(self, mock_llm_skill_reasoning) -> None:
        from app.graph.nodes.run_skill_reasoning import run_skill_reasoning

        mock_llm_skill_reasoning.return_value = (
            {
                "findings": [
                    {
                        "rule_id": "rule_antiplatelet",
                        "finding_type": "issue",
                        "risk_level": "high",
                        "checkpoint": "抗血小板核查",
                        "reasoning_path": "存在冲突",
                    }
                ]
            },
            {"task": "skill_reasoning"},
        )

        state = {
            "review_types": ["stroke_medication_review"],
            "skill_dsl_bundle": {
                "stroke_medication_review": {
                    "rules": [
                        {
                            "rule_id": "rule_antiplatelet",
                            "checkpoint": "抗血小板核查",
                            "target_med_group": None,
                        }
                    ]
                }
            },
            "patient_facts": {},
            "findings": [],
            "llm_events": [],
            "warnings": [],
            "missing_facts": [],
            "missing_facts_raw": {},
            "checked_facts": {},
        }

        out = run_skill_reasoning(state)
        findings = out.get("findings") or []
        self.assertEqual(len(findings), 1)
        finding_id = str(findings[0].get("finding_id") or "")
        self.assertTrue(finding_id.startswith("stroke_medication_review::rule_antiplatelet::"))

    @patch("app.graph.nodes.retrieve_evidence.llm_rerank_evidence")
    @patch("app.graph.nodes.retrieve_evidence.search_kb_hybrid")
    @patch("app.graph.nodes.retrieve_evidence.search_case_hybrid")
    @patch("app.graph.nodes.retrieve_evidence.list_bound_doc_ids_for_skills")
    @patch("app.graph.nodes.retrieve_evidence.check_kb_readiness")
    @patch("app.graph.nodes.retrieve_evidence.index_case_chunks")
    @patch("app.graph.nodes.retrieve_evidence.choose_retrieval_path")
    @patch("app.graph.nodes.retrieve_evidence.get_settings")
    def test_retrieve_evidence_backfills_missing_finding_id(
        self,
        mock_get_settings,
        mock_choose_path,
        mock_index_case_chunks,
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
        mock_list_bound_doc_ids.side_effect = lambda conn, skill_ids, include_all_bound=False, require_searchable=False: ["doc-kb-1"]
        mock_search_case.return_value = [
            {
                "chunk_id": "case-1",
                "source_scope": "case",
                "doc_title": "case-note",
                "page_no": 1,
                "paragraph_id": "p1_1",
                "text": "病历记录阿司匹林 100mg qd。",
                "retrieval_score": 0.9,
            }
        ]
        mock_search_kb.return_value = [
            {
                "chunk_id": "kb-1",
                "source_scope": "kb",
                "doc_title": "脑卒中指南2023",
                "page_no": 8,
                "paragraph_id": "g8_1",
                "text": "指南推荐抗血小板用于缺血性卒中。",
                "retrieval_score": 0.88,
            }
        ]
        mock_rerank.return_value = ({"selected_chunk_ids": ["case-1", "kb-1"], "rationale": "ok"}, {"task": "rerank"})

        state = {
            "run_id": "run-3",
            "chunks": [],
            "skill_ids_used": ["skill-1"],
            "runtime_options": {"strict_mode": True, "allow_case_only": False, "_accessible_kb_doc_ids": ["doc-kb-1"]},
            "findings": [
                {
                    # finding_id intentionally missing
                    "finding_type": "issue",
                    "rule_id": "rule_antiplatelet",
                    "review_type": "stroke_medication_review",
                    "trigger_conditions": {"target_medications": ["阿司匹林"], "title": "抗栓核查"},
                    "evidence_queries": ["阿司匹林 二级预防"],
                }
            ],
            "warnings": [],
            "errors": [],
            "flags": {"blocked": False, "insufficient_info": False},
        }

        out = retrieve_evidence(state, object())
        finding = (out.get("findings") or [{}])[0]
        self.assertTrue(
            str(finding.get("finding_id") or "").startswith("stroke_medication_review::rule_antiplatelet::")
        )
        trace = (out.get("retrieval_trace") or [{}])[0]
        self.assertTrue(
            str(trace.get("finding_id") or "").startswith("stroke_medication_review::rule_antiplatelet::")
        )


class TestCoverageRecovery(unittest.TestCase):
    @patch("app.skills_runtime.rule_engine.run_rules")
    @patch("app.graph.nodes.run_skill_reasoning.llm_skill_reasoning")
    def test_recovery_adds_findings_when_llm_coverage_too_low(
        self,
        mock_llm_skill_reasoning,
        mock_run_rules,
    ) -> None:
        from app.graph.nodes.run_skill_reasoning import run_skill_reasoning

        decision_rules = [
            {
                "rule_id": f"rule_{idx}",
                "checkpoint": f"检查点{idx}",
                "condition": f"条件{idx}",
                "action": f"动作{idx}",
                "rule_type": "decision",
                "emits_finding": True,
            }
            for idx in range(12)
        ]

        # LLM only returns one finding (coverage too low for 12 decision rules)
        mock_llm_skill_reasoning.return_value = (
            {
                "findings": [
                    {
                        "rule_id": "rule_0",
                        "finding_type": "needs_plan",
                        "risk_level": "medium",
                        "target_medication": "阿司匹林",
                        "reasoning_path": "LLM 仅命中一条。",
                    }
                ]
            },
            {"task": "skill_reasoning"},
        )

        # Deterministic fallback can补齐更多规则命中
        mock_run_rules.return_value = [
            {
                "finding_id": "r1",
                "rule_id": "rule_1",
                "finding_type": "issue",
                "risk_level": "high",
                "target_medication": "氯吡格雷",
                "review_type": "stroke_medication_review",
                "trigger_conditions": ["fallback"],
                "reasoning_path": "fallback 规则命中 1",
                "recommendation": "建议1",
            },
            {
                "finding_id": "r2",
                "rule_id": "rule_2",
                "finding_type": "needs_plan",
                "risk_level": "medium",
                "target_medication": "阿托伐他汀",
                "review_type": "stroke_medication_review",
                "trigger_conditions": ["fallback"],
                "reasoning_path": "fallback 规则命中 2",
                "recommendation": "建议2",
            },
        ]

        state = {
            "review_types": ["stroke_medication_review"],
            "skill_dsl_bundle": {"stroke_medication_review": {"rules": decision_rules}},
            "patient_facts": {"document_profile": {"medication_names": ["阿司匹林", "氯吡格雷", "阿托伐他汀"]}},
            "runtime_options": {"strict_mode": True},
            "findings": [],
            "llm_events": [],
            "warnings": [],
            "missing_facts": [],
            "missing_facts_raw": {},
            "checked_facts": {},
        }

        out = run_skill_reasoning(state)
        findings = out.get("findings") or []

        self.assertGreaterEqual(len(findings), 2)
        warning = next((w for w in (out.get("warnings") or []) if w.get("type") == "coverage_recovery_applied"), None)
        self.assertIsNotNone(warning)
        self.assertEqual(warning.get("review_type"), "stroke_medication_review")
        self.assertGreaterEqual(int(warning.get("expected_min_findings") or 0), 2)
        self.assertGreaterEqual(int(warning.get("recovered_count") or 0), 1)


class TestFallbackDiagnostics(unittest.TestCase):
    @patch("app.skills_runtime.rule_engine.run_rules")
    @patch("app.graph.nodes.run_skill_reasoning.llm_skill_reasoning")
    def test_legacy_fallback_warning_contains_diagnostics(
        self,
        mock_llm_skill_reasoning,
        mock_run_rules,
    ) -> None:
        from app.graph.nodes.run_skill_reasoning import run_skill_reasoning

        mock_llm_skill_reasoning.return_value = (
            {"findings": []},
            {
                "task": "skill_reasoning",
                "validation_error": "schema mismatch",
                "remote_error": "timeout",
            },
        )
        mock_run_rules.return_value = [
            {
                "finding_id": "fb1",
                "rule_id": "rule_1",
                "finding_type": "needs_plan",
                "risk_level": "medium",
                "review_type": "stroke_medication_review",
                "trigger_conditions": {"target_medications": ["阿司匹林"]},
                "reasoning_path": "fallback finding",
                "recommendation": "fallback recommendation",
            }
        ]

        state = {
            "review_types": ["stroke_medication_review"],
            "skill_dsl_bundle": {
                "stroke_medication_review": {
                    "rules": [{"rule_id": "rule_1", "checkpoint": "核查1", "rule_type": "decision"}]
                }
            },
            "patient_facts": {"document_profile": {"medication_names": ["阿司匹林"]}},
            "runtime_options": {"strict_mode": True},
            "findings": [],
            "llm_events": [],
            "warnings": [],
            "missing_facts": [],
            "missing_facts_raw": {},
            "checked_facts": {},
        }

        out = run_skill_reasoning(state)
        warning = next((w for w in (out.get("warnings") or []) if w.get("type") == "legacy_fallback_used"), None)
        self.assertIsNotNone(warning)
        self.assertEqual(int(warning.get("llm_group_count") or 0), 1)
        self.assertEqual(int(warning.get("llm_event_count") or 0), 1)
        self.assertEqual(int(warning.get("llm_empty_result_groups") or 0), 1)
        self.assertEqual(int(warning.get("llm_validation_error_count") or 0), 1)
        self.assertEqual(int(warning.get("llm_remote_error_count") or 0), 1)


class TestMergeKeyFallback(unittest.TestCase):
    def test_merge_key_no_empty_degenerate_key(self) -> None:
        from app.graph.nodes.run_skill_reasoning import _finding_merge_key

        finding = {
            "review_type": "stroke_medication_review",
            "rule_id": "",
            "finding_id": "",
            "reasoning_path": "需要核验",
            "recommendation": "补充病历证据",
        }
        key = _finding_merge_key(finding)
        self.assertTrue(key.startswith("stroke_medication_review::__auto_"))
        self.assertNotEqual(key, "stroke_medication_review::")


class TestWorkflowEvidenceIdPersistence(unittest.TestCase):
    @patch(
        "app.graph.workflow.fetch_one",
        return_value={
            "case_skill_run_id": "run-x::qc",
            "qc_run_id": "run-x::qc",
            "skill_id": "chart-qc",
            "capability_type": "chart_qc",
        },
    )
    @patch("app.graph.workflow.execute")
    def test_persist_findings_namespaces_evidence_ids_per_run(self, mock_execute, _mock_fetch_one) -> None:
        from app.graph.workflow import ReviewWorkflow

        state = {
            "run_id": "run-x",
            "findings": [
                {
                    "finding_id": "fid-1",
                    "finding_type": "issue",
                    "risk_level": "high",
                    "trigger_conditions": {},
                    "reasoning_path": "test",
                    "recommendation": "test",
                    "confidence_score": 0.9,
                    "blocked": False,
                    "evidence": [
                        {
                            "evidence_id": "ev_stroke::same",
                            "doc_title": "指南A",
                            "doc_version": None,
                            "page_no": 1,
                            "paragraph_id": "p1",
                            "quote_text": "q1",
                            "source_scope": "kb",
                            "source_kind": "kb",
                            "source_id": "doc-kb-1",
                            "source_chunk_id": "kb-chunk-1",
                            "retrieval_score": 0.8,
                        },
                        {
                            "evidence_id": "ev_stroke::same",
                            "doc_title": "指南B",
                            "doc_version": None,
                            "page_no": 2,
                            "paragraph_id": "p2",
                            "quote_text": "q2",
                            "source_scope": "kb",
                            "retrieval_score": 0.7,
                        },
                    ],
                }
            ],
            "aggregated_findings": [],
            "missing_facts_raw": {},
        }

        workflow = ReviewWorkflow(conn=object())
        workflow._persist_findings(state)

        evidence_ids: list[str] = []
        evidence_params: list[tuple] = []
        for call in mock_execute.call_args_list:
            sql = str(call.args[1] if len(call.args) > 1 else "")
            if "INSERT INTO evidence_links" not in sql:
                continue
            params = call.args[2] if len(call.args) > 2 else ()
            evidence_ids.append(str(params[0]))
            evidence_params.append(tuple(params))

        self.assertEqual(evidence_ids, ["run-x::fid-1::1", "run-x::fid-1::2"])
        self.assertEqual(len(set(evidence_ids)), 2)
        self.assertEqual(evidence_params[0][8:11], ("kb", "doc-kb-1", "kb-chunk-1"))
        self.assertEqual(evidence_params[1][8:11], (None, None, None))


class TestDualSourceEvidenceGate(unittest.TestCase):
    """P1-2: Verify issue/high without dual-source evidence triggers downgrade."""

    def test_missing_kb_triggers_downgrade(self) -> None:
        from app.graph.nodes.aggregate_findings import _degrade_issue_high_without_dual_evidence

        finding = {
            "finding_id": "f-dual-1",
            "finding_type": "issue",
            "risk_level": "high",
            "reasoning_path": "判定为不合理。",
            "recommendation": "停药。",
            "evidence": [
                {"source_scope": "case", "quote_text": "病历摘录"},
            ],
            "trigger_conditions": {"target_medications": ["药品A"]},
        }

        reason = _degrade_issue_high_without_dual_evidence(finding)
        self.assertIsNotNone(reason)
        self.assertIn("双源证据", reason)
        self.assertEqual(finding["finding_type"], "needs_plan")
        self.assertEqual(finding["risk_level"], "medium")

    def test_missing_case_triggers_downgrade(self) -> None:
        from app.graph.nodes.aggregate_findings import _degrade_issue_high_without_dual_evidence

        finding = {
            "finding_id": "f-dual-2",
            "finding_type": "issue",
            "risk_level": "high",
            "reasoning_path": "问题。",
            "recommendation": "调整。",
            "evidence": [
                {"source_scope": "kb", "quote_text": "指南条文"},
            ],
            "trigger_conditions": {"target_medications": ["药品B"]},
        }

        reason = _degrade_issue_high_without_dual_evidence(finding)
        self.assertIsNotNone(reason)
        self.assertIn("双源证据", reason)

    def test_missing_medication_triggers_downgrade(self) -> None:
        from app.graph.nodes.aggregate_findings import _degrade_issue_high_without_dual_evidence

        finding = {
            "finding_id": "f-dual-3",
            "finding_type": "issue",
            "risk_level": "high",
            "reasoning_path": "问题。",
            "recommendation": "调整。",
            "evidence": [
                {"source_scope": "case", "quote_text": "..."},
                {"source_scope": "kb", "quote_text": "..."},
            ],
        }

        reason = _degrade_issue_high_without_dual_evidence(finding)
        self.assertIsNotNone(reason)
        self.assertIn("目标用药", reason)

    def test_full_evidence_no_downgrade(self) -> None:
        from app.graph.nodes.aggregate_findings import _degrade_issue_high_without_dual_evidence

        finding = {
            "finding_id": "f-dual-4",
            "finding_type": "issue",
            "risk_level": "high",
            "reasoning_path": "问题。",
            "recommendation": "调整。",
            "evidence": [
                {"source_scope": "case", "quote_text": "病历"},
                {"source_scope": "kb", "quote_text": "指南"},
            ],
            "trigger_conditions": {"target_medications": ["药品C"]},
        }

        reason = _degrade_issue_high_without_dual_evidence(finding)
        self.assertIsNone(reason)
        self.assertEqual(finding["finding_type"], "issue")
        self.assertEqual(finding["risk_level"], "high")

    def test_aggregate_produces_warning_on_downgrade(self) -> None:
        from app.graph.nodes.aggregate_findings import aggregate_findings

        state = {
            "findings": [
                {
                    "finding_id": "f-agg-1",
                    "finding_type": "issue",
                    "risk_level": "high",
                    "reasoning_path": "发现问题。",
                    "recommendation": "建议调整。",
                    "evidence": [{"source_scope": "case", "quote_text": "..."}],
                    "trigger_conditions": {"target_medications": ["药品D"]},
                },
            ],
            "gating_missing_info": [],
            "runtime_options": {"strict_high_risk_gate": True},
            "warnings": [],
        }

        result = aggregate_findings(state)
        warnings = result.get("warnings") or []
        gate_warnings = [w for w in warnings if w.get("type") == "evidence_gate_downgraded"]
        self.assertTrue(len(gate_warnings) > 0, "Should produce evidence_gate_downgraded warning")
        self.assertIn("reason", gate_warnings[0])


if __name__ == "__main__":
    unittest.main()
