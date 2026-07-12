from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class P0P1RegressionTests(unittest.TestCase):
    def test_issue_not_downgraded_when_reasoning_contains_unreasonable(self) -> None:
        from app.graph.nodes.finding_postprocess import postprocess_findings

        finding = {
            "finding_id": "f-1",
            "finding_type": "issue",
            "risk_level": "high",
            "reasoning_path": "病历显示阿司匹林100mg持续使用，当前判定不合理，存在出血风险。",
            "recommendation": "建议立即复核并调整方案。",
            "trigger_conditions": {
                "requires_medication": True,
                "title": "抗栓核查",
                "dedupe_key": "k1",
                "target_medications": ["阿司匹林"],
                "evidence_spans": ["阿司匹林100mg每日一次"],
            },
        }

        out = postprocess_findings([finding])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["finding_type"], "issue")
        self.assertEqual(out[0]["risk_level"], "high")

    @patch("app.services.kb_service.fetch_all")
    def test_bound_doc_ids_scope_uses_global_or_selected(self, mock_fetch_all) -> None:
        from app.services.kb_service import list_bound_doc_ids_for_skills

        mock_fetch_all.return_value = [
            {"doc_id": "d1"},
            {"doc_id": "d2"},
        ]

        out = list_bound_doc_ids_for_skills(object(), ["skill-1"], include_all_bound=False)
        self.assertEqual(out, ["d1", "d2"])

        sql = mock_fetch_all.call_args[0][1]
        params = mock_fetch_all.call_args[0][2]
        self.assertIn("binding_scope = 'global' OR skb.skill_id IN", sql)
        self.assertIn("enabled IS TRUE", sql)
        self.assertEqual(params, ("skill-1",))

    @patch("app.services.kb_service.fetch_all")
    def test_bound_doc_ids_all_bound_fallback_uses_unscoped_query(self, mock_fetch_all) -> None:
        from app.services.kb_service import list_bound_doc_ids_for_skills

        mock_fetch_all.return_value = [{"doc_id": "d9"}]
        out = list_bound_doc_ids_for_skills(object(), ["skill-1"], include_all_bound=True)
        self.assertEqual(out, ["d9"])

        sql = mock_fetch_all.call_args[0][1]
        params = mock_fetch_all.call_args[0][2]
        self.assertIn("enabled IS TRUE", sql)
        self.assertEqual(params, tuple())

    def test_normalize_rules_supports_imported_check_condition_action_fields(self) -> None:
        from app.graph.nodes.load_skill_version import normalize_rules

        rules = [
            {
                "id": "md_rule_1",
                "check": "抗栓治疗核查",
                "condition": "缺血性卒中患者需评估抗血小板适应证",
                "action": "结合出血风险给出调整建议",
                "severity": "high",
            },
            {
                "id": "md_rule_2",
                "check": "信息完整性核查",
                "condition": "请核对年龄 性别 NIHSS",
                "action": "补充缺失信息",
            },
        ]

        out = normalize_rules(rules)

        self.assertEqual(out[0]["rule_id"], "md_rule_1")
        self.assertEqual(out[0]["checkpoint"], "抗栓治疗核查")
        self.assertIn("指南 推荐", out[0]["retrieval_query_template"])
        self.assertTrue(out[0].get("requires_medication"))
        self.assertFalse(out[1].get("emits_finding", True))

    def test_query_term_cleanup_and_medication_extract(self) -> None:
        from app.graph.nodes.retrieve_evidence import _extract_medication_name, _normalize_query_terms

        terms = _normalize_query_terms(
            ["md_import_rule", "rule_id", "skill", "阿司匹林", "抗血小板", "condition", "指南 推荐"],
            max_items=20,
            max_term_len=40,
        )
        self.assertIn("阿司匹林", terms)
        self.assertIn("抗血小板", terms)
        self.assertNotIn("md_import_rule", terms)
        self.assertNotIn("skill", terms)

        med = _extract_medication_name(
            {
                "trigger_conditions": {
                    "target_medications": ["氯吡格雷", "阿司匹林"],
                    "title": "抗栓核查",
                }
            }
        )
        self.assertEqual(med, "氯吡格雷")

    def test_kb_noise_filter_drops_author_style_chunks(self) -> None:
        from app.graph.nodes.retrieve_evidence import _filter_noisy_kb_hits

        hits = [
            {"chunk_id": "c1", "_evidence_source": "case", "text": "医嘱：阿司匹林100mg qd", "_adjusted_score": 1.2},
            {
                "chunk_id": "k1",
                "_evidence_source": "kb",
                "text": "Smith John, Brown Alice, White Bob, Green Carol, Black David. Journal Vol. 12 Issue 3.",
                "_adjusted_score": 1.1,
            },
            {"chunk_id": "k2", "_evidence_source": "kb", "text": "指南推荐抗血小板用于缺血性卒中二级预防。", "_adjusted_score": 1.0},
        ]

        filtered, removed = _filter_noisy_kb_hits(hits)
        ids = [item["chunk_id"] for item in filtered]
        self.assertEqual(removed, 1)
        self.assertIn("c1", ids)
        self.assertIn("k2", ids)
        self.assertNotIn("k1", ids)

    def test_cross_bucket_conflict_keeps_issue_same_med_and_scope(self) -> None:
        from app.graph.nodes.aggregate_findings import aggregate_findings

        state = {
            "findings": [
                {
                    "finding_id": "f_issue",
                    "patient_id": "patient-1",
                    "finding_type": "issue",
                    "risk_level": "high",
                    "review_type": "stroke_medication_review",
                    "target_medication": "阿司匹林",
                    "trigger_conditions": {
                        "requires_medication": True,
                        "dedupe_key": "antiplatelet_scope",
                        "facts_id": "fact_1",
                        "target_medications": ["阿司匹林"],
                    },
                    "evidence": [{"source_scope": "case"}, {"source_scope": "kb"}],
                    "confidence_score": 0.9,
                },
                {
                    "finding_id": "f_needs",
                    "patient_id": "patient-1",
                    "finding_type": "needs_plan",
                    "risk_level": "medium",
                    "review_type": "stroke_medication_review",
                    "target_medication": "拜阿司匹林",
                    "trigger_conditions": {
                        "requires_medication": True,
                        "dedupe_key": "antiplatelet_scope",
                        "facts_id": "fact_1",
                        "target_medications": ["拜阿司匹林"],
                    },
                    "evidence": [{"source_scope": "case"}, {"source_scope": "kb"}],
                    "confidence_score": 0.6,
                },
            ],
            "runtime_options": {"cross_bucket_dedup": True, "strict_high_risk_gate": False},
            "warnings": [],
        }

        out = aggregate_findings(state)
        sections = out.get("report_sections") or {}
        self.assertEqual(len(sections.get("issue", [])), 1)
        self.assertEqual(len(sections.get("needs_plan", [])), 0)
        self.assertEqual(sections["issue"][0]["finding_id"], "f_issue")
        self.assertTrue(
            any(item.get("type") == "cross_bucket_conflict_resolved" for item in out.get("warnings", []))
        )

    def test_cross_bucket_no_merge_different_medication(self) -> None:
        from app.graph.nodes.aggregate_findings import aggregate_findings

        state = {
            "findings": [
                {
                    "finding_id": "f_issue_aspirin",
                    "patient_id": "patient-1",
                    "finding_type": "issue",
                    "risk_level": "high",
                    "review_type": "stroke_medication_review",
                    "target_medication": "阿司匹林",
                    "trigger_conditions": {"dedupe_key": "k_same", "target_medications": ["阿司匹林"]},
                    "evidence": [{"source_scope": "case"}, {"source_scope": "kb"}],
                },
                {
                    "finding_id": "f_needs_clopi",
                    "patient_id": "patient-1",
                    "finding_type": "needs_plan",
                    "risk_level": "medium",
                    "review_type": "stroke_medication_review",
                    "target_medication": "氯吡格雷",
                    "trigger_conditions": {"dedupe_key": "k_same", "target_medications": ["氯吡格雷"]},
                    "evidence": [{"source_scope": "case"}, {"source_scope": "kb"}],
                },
            ],
            "runtime_options": {"cross_bucket_dedup": True, "strict_high_risk_gate": False},
            "warnings": [],
        }
        out = aggregate_findings(state)
        sections = out.get("report_sections") or {}
        self.assertEqual(len(sections.get("issue", [])), 1)
        self.assertEqual(len(sections.get("needs_plan", [])), 1)

    def test_cross_bucket_no_merge_across_patients(self) -> None:
        from app.graph.nodes.aggregate_findings import aggregate_findings

        state = {
            "findings": [
                {
                    "finding_id": "patient-a::rule-1::hit",
                    "patient_id": "patient-a",
                    "finding_type": "needs_plan",
                    "risk_level": "medium",
                    "review_type": "ppi_medication_review",
                    "target_medication": "奥美拉唑",
                    "rule_id": "rule-1",
                    "evidence": [{"source_scope": "case"}],
                },
                {
                    "finding_id": "patient-b::rule-1::hit",
                    "patient_id": "patient-b",
                    "finding_type": "needs_plan",
                    "risk_level": "medium",
                    "review_type": "ppi_medication_review",
                    "target_medication": "奥美拉唑",
                    "rule_id": "rule-1",
                    "evidence": [{"source_scope": "case"}],
                },
            ],
            "runtime_options": {"cross_bucket_dedup": True, "strict_high_risk_gate": False},
            "warnings": [],
        }

        out = aggregate_findings(state)
        self.assertEqual(len((out.get("report_sections") or {}).get("needs_plan", [])), 2)

    def test_patient_scope_falls_back_to_finding_id_prefix(self) -> None:
        from app.graph.nodes.aggregate_findings import _conflict_key

        first = {
            "finding_id": "patient-a::rule-1::first",
            "review_type": "ppi_medication_review",
            "target_medication": "奥美拉唑",
            "rule_id": "rule-1",
        }
        second = {**first, "finding_id": "patient-b::rule-1::second"}

        self.assertNotEqual(_conflict_key(first), _conflict_key(second))

    def test_structured_authority_filter_and_trace_source(self) -> None:
        from app.graph.nodes.retrieve_evidence import (
            _evidence_source_from_hits,
            _filter_hits_for_structured_authority,
        )

        hits = [
            {"chunk_id": "case-1", "source_scope": "case"},
            {"chunk_id": "kb-1", "source_scope": "kb"},
        ]
        ordinary = _filter_hits_for_structured_authority({}, hits)
        structured = _filter_hits_for_structured_authority(
            {"requires_structured_kb_evidence": True},
            hits,
        )

        self.assertEqual(ordinary, hits)
        self.assertEqual([item["chunk_id"] for item in structured], ["case-1"])
        self.assertEqual(_evidence_source_from_hits(ordinary), "case+kb")
        self.assertEqual(_evidence_source_from_hits(structured), "case")
        self.assertEqual(_evidence_source_from_hits([hits[1]]), "kb")

    def test_cross_bucket_audit_merged_from(self) -> None:
        from app.graph.nodes.aggregate_findings import aggregate_findings

        state = {
            "findings": [
                {
                    "finding_id": "f_issue",
                    "patient_id": "patient-1",
                    "finding_type": "issue",
                    "risk_level": "high",
                    "review_type": "stroke_medication_review",
                    "target_medication": "阿司匹林",
                    "trigger_conditions": {"dedupe_key": "k_audit", "facts_id": "f_audit", "target_medications": ["阿司匹林"]},
                    "evidence": [{"source_scope": "case"}, {"source_scope": "kb"}],
                },
                {
                    "finding_id": "f_needs",
                    "patient_id": "patient-1",
                    "finding_type": "needs_plan",
                    "risk_level": "medium",
                    "review_type": "stroke_medication_review",
                    "target_medication": "拜阿司匹林",
                    "trigger_conditions": {"dedupe_key": "k_audit", "facts_id": "f_audit", "target_medications": ["拜阿司匹林"]},
                    "evidence": [{"source_scope": "case"}, {"source_scope": "kb"}],
                },
            ],
            "runtime_options": {"cross_bucket_dedup": True, "strict_high_risk_gate": False},
            "warnings": [],
        }
        out = aggregate_findings(state)
        kept = (out.get("report_sections") or {}).get("issue", [])[0]
        self.assertIn("f_needs", kept.get("merged_from", []))
        warning = next(
            item for item in out.get("warnings", [])
            if item.get("type") == "cross_bucket_conflict_resolved"
        )
        self.assertEqual(warning.get("kept_finding_id"), "f_issue")
        self.assertEqual(warning.get("dropped_finding_id"), "f_needs")

    def test_cross_bucket_merge_when_requires_medication_metadata_is_false(self) -> None:
        from app.graph.nodes.aggregate_findings import aggregate_findings

        state = {
            "findings": [
                {
                    "finding_id": "f_issue",
                    "patient_id": "patient-1",
                    "finding_type": "issue",
                    "risk_level": "high",
                    "review_type": "stroke_medication_review",
                    "target_medication": "阿司匹林",
                    "trigger_conditions": {
                        "requires_medication": False,
                        "dedupe_key": "k_meta_drift",
                        "target_medications": ["阿司匹林"],
                    },
                    "evidence": [{"source_scope": "case"}, {"source_scope": "kb"}],
                },
                {
                    "finding_id": "f_needs",
                    "patient_id": "patient-1",
                    "finding_type": "needs_plan",
                    "risk_level": "medium",
                    "review_type": "stroke_medication_review",
                    "target_medication": "拜阿司匹林",
                    "trigger_conditions": {
                        "requires_medication": False,
                        "dedupe_key": "k_meta_drift",
                        "target_medications": ["拜阿司匹林"],
                    },
                    "evidence": [{"source_scope": "case"}, {"source_scope": "kb"}],
                },
            ],
            "runtime_options": {"cross_bucket_dedup": True, "strict_high_risk_gate": False},
            "warnings": [],
        }
        out = aggregate_findings(state)
        sections = out.get("report_sections") or {}
        self.assertEqual(len(sections.get("issue", [])), 1)
        self.assertEqual(len(sections.get("needs_plan", [])), 0)

    def test_issue_high_gate_downgrades_without_case_and_kb(self) -> None:
        """issue/high + only KB → chain downgrade: issue→needs_plan→insufficient (no case)."""
        from app.graph.nodes.aggregate_findings import aggregate_findings

        state = {
            "findings": [
                {
                    "finding_id": "f_only_kb",
                    "finding_type": "issue",
                    "risk_level": "high",
                    "review_type": "stroke_medication_review",
                    "target_medication": "阿司匹林",
                    "trigger_conditions": {
                        "requires_medication": True,
                        "dedupe_key": "k1",
                        "target_medications": ["阿司匹林"],
                    },
                    "evidence": [{"source_scope": "kb"}],
                    "confidence_score": 0.8,
                }
            ],
            "runtime_options": {"strict_high_risk_gate": True, "cross_bucket_dedup": False},
            "warnings": [],
        }

        out = aggregate_findings(state)
        sections = out.get("report_sections") or {}
        self.assertEqual(len(sections.get("issue", [])), 0)
        # Chain downgrade: issue→needs_plan→insufficient (no case evidence)
        self.assertEqual(len(sections.get("needs_plan", [])), 0)
        self.assertTrue(
            any(item.get("type") == "evidence_gate_downgraded" for item in out.get("warnings", []))
        )

    def test_issue_high_gate_missing_medication(self) -> None:
        from app.graph.nodes.aggregate_findings import aggregate_findings

        state = {
            "findings": [
                {
                    "finding_id": "f_missing_med",
                    "finding_type": "issue",
                    "risk_level": "high",
                    "review_type": "stroke_medication_review",
                    "trigger_conditions": {"dedupe_key": "k_med_missing", "target_medications": []},
                    "evidence": [{"source_scope": "case"}, {"source_scope": "kb"}],
                }
            ],
            "runtime_options": {"strict_high_risk_gate": True, "cross_bucket_dedup": False},
            "warnings": [],
        }
        out = aggregate_findings(state)
        item = (out.get("report_sections") or {}).get("needs_plan", [])[0]
        self.assertEqual(item.get("finding_type"), "needs_plan")
        self.assertEqual(item.get("risk_level"), "medium")

    def test_issue_high_gate_missing_case_only(self) -> None:
        """issue/high + only KB → chain downgrade to insufficient (no case)."""
        from app.graph.nodes.aggregate_findings import aggregate_findings

        state = {
            "findings": [
                {
                    "finding_id": "f_missing_case",
                    "finding_type": "issue",
                    "risk_level": "high",
                    "review_type": "stroke_medication_review",
                    "target_medication": "阿司匹林",
                    "trigger_conditions": {"dedupe_key": "k_case_missing", "target_medications": ["阿司匹林"]},
                    "evidence": [{"source_scope": "kb"}],
                }
            ],
            "runtime_options": {"strict_high_risk_gate": True, "cross_bucket_dedup": False},
            "warnings": [],
        }
        out = aggregate_findings(state)
        sections = out.get("report_sections") or {}
        # Chain downgrade: issue→needs_plan→insufficient
        self.assertEqual(len(sections.get("issue", [])), 0)
        self.assertEqual(len(sections.get("needs_plan", [])), 0)
        gate_warnings = [w for w in out.get("warnings", []) if w.get("type") == "evidence_gate_downgraded"]
        self.assertEqual(len(gate_warnings), 2)  # two downgrades

    def test_chain_downgrade_rewrites_visible_labels_to_insufficient(self) -> None:
        """Evidence-gate downgrade must not leave stale [issue] text in the UI payload."""
        from app.graph.nodes.aggregate_findings import aggregate_findings

        state = {
            "findings": [
                {
                    "finding_id": "f_chain_label",
                    "finding_type": "issue",
                    "risk_level": "high",
                    "review_type": "stroke_medication_review",
                    "target_medication": "阿司匹林",
                    "conclusion": "[issue] 出院带药中未见抗血小板药物",
                    "reasoning_path": "结论：[issue] 出院带药中未见抗血小板药物，存在二级预防中断风险",
                    "trigger_conditions": {"dedupe_key": "k_chain_label", "target_medications": ["阿司匹林"]},
                    "evidence": [{"source_scope": "kb"}],
                }
            ],
            "runtime_options": {"strict_high_risk_gate": True, "cross_bucket_dedup": False},
            "warnings": [],
        }
        settings_mock = unittest.mock.MagicMock()
        settings_mock.strict_evidence_gate = True
        with patch("app.core.config.get_settings", return_value=settings_mock):
            out = aggregate_findings(state)

        item = (out.get("report_sections") or {}).get("insufficient", [])[0]
        self.assertEqual(item.get("finding_type"), "insufficient")
        self.assertTrue(str(item.get("conclusion") or "").startswith("[insufficient]"))
        self.assertIn("结论：[insufficient]", str(item.get("reasoning_path") or ""))
        self.assertNotIn("结论：[issue]", str(item.get("reasoning_path") or ""))

    def test_issue_without_dual_source_warning_for_issue_bucket(self) -> None:
        """With both gates off, issue/medium stays in issue bucket → observability warning."""
        import unittest.mock as mock
        from app.graph.nodes.aggregate_findings import aggregate_findings

        state = {
            "findings": [
                {
                    "finding_id": "f_issue_kb_only",
                    "finding_type": "issue",
                    "risk_level": "medium",
                    "review_type": "stroke_medication_review",
                    "target_medication": "阿司匹林",
                    "trigger_conditions": {"dedupe_key": "k_dual", "target_medications": ["阿司匹林"]},
                    "evidence": [{"source_scope": "kb"}],
                }
            ],
            "runtime_options": {"strict_high_risk_gate": False, "cross_bucket_dedup": False},
            "warnings": [],
        }
        settings_mock = mock.MagicMock()
        settings_mock.strict_evidence_gate = False
        with mock.patch("app.core.config.get_settings", return_value=settings_mock):
            out = aggregate_findings(state)
        warning = next((w for w in (out.get("warnings") or []) if w.get("type") == "issue_without_dual_source"), None)
        self.assertIsNotNone(warning)
        self.assertEqual(warning.get("finding_id"), "f_issue_kb_only")
        self.assertIn("case", str(warning.get("missing_source") or ""))

    def test_issue_high_gate_bypass_when_disabled(self) -> None:
        from app.graph.nodes.aggregate_findings import aggregate_findings

        state = {
            "findings": [
                {
                    "finding_id": "f_gate_off",
                    "finding_type": "issue",
                    "risk_level": "high",
                    "review_type": "stroke_medication_review",
                    "target_medication": "阿司匹林",
                    "trigger_conditions": {"dedupe_key": "k_gate_off", "target_medications": ["阿司匹林"]},
                    "evidence": [{"source_scope": "kb"}],
                }
            ],
            "runtime_options": {"strict_high_risk_gate": False, "cross_bucket_dedup": False},
            "warnings": [],
        }
        out = aggregate_findings(state)
        sections = out.get("report_sections") or {}
        self.assertEqual(len(sections.get("issue", [])), 1)
        self.assertEqual(sections["issue"][0].get("risk_level"), "high")

    def test_bind_evidence_keeps_case_anchor_when_candidates_exist(self) -> None:
        from app.tools.bind_evidence import bind_evidence

        finding = {
            "finding_id": "f_bind_case",
            "finding_type": "issue",
            "target_medication": "阿司匹林",
            "trigger_conditions": {"target_medications": ["阿司匹林"]},
        }
        evidence_chunks = [
            {
                "chunk_id": "kb-1",
                "_evidence_source": "kb",
                "doc_id": "doc-kb-1",
                "doc_title": "卒中指南",
                "paragraph_id": "g1",
                "page_no": 3,
                "text": "指南推荐抗血小板用于缺血性卒中二级预防，需评估出血风险。",
                "retrieval_score": 0.95,
            },
            {
                "chunk_id": "case-1",
                "_evidence_source": "case",
                "file_id": "file-case-1",
                "doc_title": "病历记录",
                "paragraph_id": "c1",
                "page_no": 1,
                "text": "w:tab w:spacing 病历显示阿司匹林100mg qd，后续出现胃管咖啡渣样物。",
                "retrieval_score": 0.7,
            },
        ]
        bound = bind_evidence(finding, evidence_chunks)
        scopes = [str(item.get("source_scope") or "").lower() for item in bound]
        case_item = next((item for item in bound if str(item.get("source_scope") or "").lower() == "case"), None)
        kb_item = next((item for item in bound if str(item.get("source_scope") or "").lower() == "kb"), None)
        self.assertIn("case", scopes)
        self.assertIsNotNone(case_item)
        self.assertIsNotNone(kb_item)
        assert case_item is not None
        assert kb_item is not None
        self.assertEqual(case_item.get("source_kind"), "case")
        self.assertEqual(case_item.get("source_id"), "file-case-1")
        self.assertIsNone(case_item.get("source_chunk_id"))
        self.assertEqual(kb_item.get("source_kind"), "kb")
        self.assertEqual(kb_item.get("source_id"), "doc-kb-1")
        self.assertEqual(kb_item.get("source_chunk_id"), "kb-1")

    def test_bind_evidence_accepts_json_table_cell_source_ids(self) -> None:
        from app.tools.bind_evidence import bind_evidence

        finding = {
            "finding_id": "f_ppi_json_cell",
            "finding_type": "issue",
            "target_medication": "艾司奥美拉唑",
        }
        bound = bind_evidence(
            finding,
            [
                {
                    "source_kind": "table_cell",
                    "_evidence_source": "table_cell",
                    "source_scope": "case",
                    "source_id": "job-1:record-1:drug-1:medications.dose",
                    "quote_text": "20mg",
                    "provenance": {
                        "row_idx": 1,
                        "sheet_name": "JSON",
                        "col_letter": "medications.dose",
                        "raw_value": "20mg",
                        "evidence_subtype": "json_primary",
                    },
                },
                {
                    "_evidence_source": "kb",
                    "source_kind": "kb",
                    "doc_id": "doc-kb-ppi",
                    "doc_title": "艾司奥美拉唑说明书",
                    "text": "艾司奥美拉唑反流性食管炎治疗剂量为40mg每日1次。",
                },
            ],
        )

        case_item = next((item for item in bound if item.get("source_kind") == "table_cell"), None)
        self.assertIsNotNone(case_item)
        assert case_item is not None
        self.assertEqual(case_item["source_scope"], "case")
        self.assertEqual(case_item["quote_text"], "20mg")

    def test_bind_evidence_rejects_malformed_table_cell_source_ids(self) -> None:
        from app.tools.bind_evidence import bind_evidence

        finding = {
            "finding_id": "f_bad_cell",
            "finding_type": "issue",
            "target_medication": "艾司奥美拉唑",
        }

        for source_id in ("a:b", "::a:b"):
            with self.subTest(source_id=source_id):
                bound = bind_evidence(
                    finding,
                    [
                        {
                            "source_kind": "table_cell",
                            "_evidence_source": "table_cell",
                            "source_scope": "case",
                            "source_id": source_id,
                            "quote_text": "20mg",
                            "provenance": {"row_idx": 1, "sheet_name": "JSON", "col_letter": "dose"},
                        }
                    ],
                )
                self.assertFalse(any(item.get("source_kind") == "table_cell" for item in bound))

    @patch("app.graph.nodes.generate_report.llm_generate_report")
    def test_overall_risk_clamped_by_findings_max(self, mock_llm_generate_report) -> None:
        from app.graph.nodes.generate_report import generate_report

        mock_llm_generate_report.return_value = (
            {"overall_summary": "模型给了中风险", "overall_risk_level": "medium"},
            {"task": "generate_report"},
        )
        state = {
            "findings": [
                {
                    "finding_id": "f1",
                    "finding_type": "issue",
                    "risk_level": "high",
                    "evidence": [{"source_scope": "case"}],
                }
            ],
            "flags": {"blocked": False},
            "llm_events": [],
        }
        out = generate_report(state)
        self.assertEqual(out.get("report", {}).get("overall_risk_level"), "high")

    @patch("app.graph.nodes.generate_report.llm_generate_report")
    def test_overall_risk_no_clamp_when_llm_higher(self, mock_llm_generate_report) -> None:
        from app.graph.nodes.generate_report import generate_report

        mock_llm_generate_report.return_value = (
            {"overall_summary": "模型判高风险", "overall_risk_level": "high"},
            {"task": "generate_report"},
        )
        state = {
            "findings": [
                {
                    "finding_id": "f1",
                    "finding_type": "needs_plan",
                    "risk_level": "medium",
                    "evidence": [{"source_scope": "case"}],
                }
            ],
            "flags": {"blocked": False},
            "llm_events": [],
        }
        out = generate_report(state)
        self.assertEqual(out.get("report", {}).get("overall_risk_level"), "high")

    @patch("app.graph.nodes.generate_report.llm_generate_report")
    def test_overall_risk_empty_findings_fallback(self, mock_llm_generate_report) -> None:
        from app.graph.nodes.generate_report import generate_report

        mock_llm_generate_report.return_value = (
            {"overall_summary": "", "overall_risk_level": "unknown"},
            {"task": "generate_report"},
        )
        state = {
            "findings": [],
            "review_types": ["stroke_medication_review"],
            "flags": {"blocked": False},
            "llm_events": [],
        }
        out = generate_report(state)
        report = out.get("report", {})
        self.assertEqual(report.get("overall_risk_level"), "low")
        self.assertEqual(report.get("final_outcome"), "insufficient_info")
        self.assertEqual(len(out.get("findings") or []), 1)

    def test_compute_final_outcome_blocked(self) -> None:
        from app.graph.routers import compute_final_outcome

        state = {"flags": {"blocked": True}, "findings": []}
        self.assertEqual(compute_final_outcome(state), "blocked")

    @patch("app.services.review_service._resolve_effective_skill_for_review_type")
    def test_kb_preflight_checks_auto_selected_path(self, mock_resolve_effective_skill_for_review_type) -> None:
        from app.services.review_service import _assert_kb_bindings_ready

        mock_resolve_effective_skill_for_review_type.return_value = (
            {"skill_id": "s1", "skill_name": "stroke_skill", "bound_doc_count": 0},
            "auto",
        )
        with self.assertRaises(ValueError):
            _assert_kb_bindings_ready(
                conn=object(),
                selected_skill_ids=[],
                review_types=["stroke_medication_review"],
                strict_mode=True,
                allow_case_only=False,
            )


if __name__ == "__main__":
    unittest.main()
