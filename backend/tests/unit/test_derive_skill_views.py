from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone
from unittest.mock import patch


class DeriveSkillViewsTests(unittest.TestCase):
    def _base_state(self) -> dict:
        return {
            "patient_facts": {
                "diagnoses": ["急性脑梗死", "高血压"],
                "medications": [
                    {"name": "阿司匹林", "dose": "100mg", "frequency": "qd", "route": "po"},
                    {"name": "阿托伐他汀", "dose": "20mg", "frequency": "qn", "route": "po"},
                ],
                "course_events": [
                    {"time": "2026-04-01", "event": "入院后启动阿司匹林 100mg qd"},
                    {"time": "2026-04-02", "event": "继续阿托伐他汀 20mg qn"},
                ],
                "clinical_flags": {
                    "has_gi_bleed_signal": True,
                    "has_worsening_neuro_signal": False,
                },
            },
            "clinical_decision_facts": {
                "clinical_typing": {
                    "therapy_context": ["antithrombotic_management"],
                    "gi_bleeding_event": "yes",
                    "infection_event": "unknown",
                },
                "missing_critical_info": [
                    {
                        "code": "missing_nihss_score",
                        "label": "缺少 NIHSS 评分",
                        "why_it_matters": "影响卒中严重程度判断",
                        "severity": "medium",
                    }
                ],
            },
            "skill_config_bundle": {
                "stroke_medication_review": {
                    "derived_views": {
                        "enabled": True,
                        "optional_views": [
                            "medication_timeline_draft",
                            "risk_event_draft",
                            "clinical_phase_draft",
                        ],
                        "required_local_views": [],
                    }
                }
            },
            "warnings": [],
        }

    def test_derive_skill_views_generates_requested_views(self) -> None:
        from app.graph.nodes.derive_skill_views import derive_skill_views

        result = derive_skill_views(self._base_state())

        self.assertEqual(result["derived_views_status"], "ready")
        self.assertEqual(
            set(result["derived_views"].keys()),
            {"medication_timeline_draft", "risk_event_draft", "clinical_phase_draft"},
        )
        for item in result["derived_views"].values():
            self.assertTrue(item["is_ai_derived"])
            self.assertEqual(item["label"], "AI 归纳结果")

    @patch("app.graph.nodes.derive_skill_views._build_risk_event_draft", side_effect=ValueError("boom"))
    def test_derive_skill_views_marks_partial_on_optional_failure(self, _mock_build) -> None:
        from app.graph.nodes.derive_skill_views import derive_skill_views

        result = derive_skill_views(self._base_state())

        self.assertEqual(result["derived_views_status"], "partial")
        self.assertIn("medication_timeline_draft", result["derived_views"])
        self.assertTrue(any(item.get("type") == "derived_views_generation_degraded" for item in result["warnings"]))

    @patch("app.graph.nodes.derive_skill_views._build_clinical_phase_draft", side_effect=ValueError("boom"))
    def test_derive_skill_views_marks_failed_when_required_view_missing(self, _mock_build) -> None:
        from app.graph.nodes.derive_skill_views import derive_skill_views

        state = self._base_state()
        state["skill_config_bundle"]["stroke_medication_review"]["derived_views"]["optional_views"] = ["clinical_phase_draft"]
        state["skill_config_bundle"]["stroke_medication_review"]["derived_views"]["required_local_views"] = ["clinical_phase_draft"]

        result = derive_skill_views(state)

        self.assertEqual(result["derived_views_status"], "failed")
        self.assertEqual(result["derived_views"], {})
        self.assertTrue(result["manual_review_recommended"])
        self.assertTrue(any(item.get("type") == "required_local_views_unavailable" for item in result["warnings"]))

    @patch("app.graph.nodes.derive_skill_views._build_clinical_phase_draft", side_effect=ValueError("boom"))
    def test_derive_skill_views_attempts_required_view_even_when_not_optional(self, _mock_build) -> None:
        from app.graph.nodes.derive_skill_views import derive_skill_views

        state = self._base_state()
        state["skill_config_bundle"]["stroke_medication_review"]["derived_views"]["optional_views"] = []
        state["skill_config_bundle"]["stroke_medication_review"]["derived_views"]["required_local_views"] = ["clinical_phase_draft"]

        result = derive_skill_views(state)

        self.assertEqual(result["derived_views_status"], "failed")
        self.assertEqual(result["derived_views"], {})
        self.assertTrue(result["manual_review_recommended"])
        required_warning = next(
            item for item in result["warnings"]
            if item.get("type") == "required_local_views_unavailable"
        )
        self.assertEqual(required_warning["missing_required_views"], ["clinical_phase_draft"])

    @patch("app.graph.nodes.derive_skill_views._build_clinical_phase_draft", side_effect=ValueError("boom"))
    def test_derive_skill_views_marks_partial_and_manual_review_when_required_subset_fails(self, _mock_build) -> None:
        from app.graph.nodes.derive_skill_views import derive_skill_views

        state = self._base_state()
        state["skill_config_bundle"]["stroke_medication_review"]["derived_views"]["optional_views"] = [
            "medication_timeline_draft",
            "clinical_phase_draft",
        ]
        state["skill_config_bundle"]["stroke_medication_review"]["derived_views"]["required_local_views"] = [
            "clinical_phase_draft",
        ]

        result = derive_skill_views(state)

        self.assertEqual(result["derived_views_status"], "partial")
        self.assertIn("medication_timeline_draft", result["derived_views"])
        self.assertNotIn("clinical_phase_draft", result["derived_views"])
        self.assertTrue(result["manual_review_recommended"])
        required_warning = next(
            item for item in result["warnings"]
            if item.get("type") == "required_local_views_unavailable"
        )
        self.assertEqual(required_warning["missing_required_views"], ["clinical_phase_draft"])


class GenerateReportDerivedViewsTests(unittest.TestCase):
    @patch("app.graph.nodes.generate_report.llm_generate_report")
    def test_generate_report_includes_ai_derived_notice(self, mock_llm_generate_report) -> None:
        from app.graph.nodes.generate_report import generate_report

        mock_llm_generate_report.return_value = (
            {"overall_summary": "已完成总结", "overall_risk_level": "medium"},
            {"task": "generate_report"},
        )
        state = {
            "review_types": ["stroke_medication_review"],
            "findings": [
                {
                    "finding_id": "f-1",
                    "finding_type": "needs_plan",
                    "risk_level": "medium",
                    "evidence": [{"source_scope": "case"}],
                }
            ],
            "flags": {"blocked": False},
            "llm_events": [],
            "derived_views": {"clinical_phase_draft": {"label": "AI 归纳结果"}},
            "derived_views_status": "ready",
        }

        result = generate_report(state)
        report = result["report"]
        self.assertEqual(report["derived_views_status"], "ready")
        self.assertIn("AI 归纳结果", report["derived_views_notice"])
        self.assertIn("AI 归纳结果", report["overall_summary"])


class FinalizeRunDerivedViewsTests(unittest.TestCase):
    def test_finalize_run_persists_explicit_partial_status(self) -> None:
        from app.graph.nodes.finalize_run import finalize_run

        executed: list[tuple[str, tuple]] = []

        def _record_execute(_conn, query: str, params: tuple) -> None:
            executed.append((" ".join(query.split()), params))

        state = {
            "run_id": "run-1",
            "flags": {"blocked": False},
            "errors": [],
            "warnings": [],
            "derived_views": {"clinical_phase_draft": {"label": "AI 归纳结果"}},
            "derived_views_status": "partial",
            "case_basic": {"case_id": "case-1", "case_version": 1},
            "clinical_decision_facts": {"clinical_typing": {}, "missing_critical_info": []},
            "resolved_rule_assets": [],
            "reference_scope": {"doc_ids": []},
            "resolved_data_sources": [],
            "report": {
                "overall_summary": "done",
                "overall_risk_level": "medium",
                "derived_views_notice": "本次输出部分参考了 AI 归纳结果。",
            },
        }

        with patch("app.graph.nodes.finalize_run.execute", side_effect=_record_execute):
            finalize_run(state, object(), datetime.now(timezone.utc))

        self.assertEqual(len(executed), 1)
        params = executed[0][1]
        analysis_result = json.loads(params[7])
        self.assertEqual(params[6], "case_platform_v1")
        self.assertEqual(params[9], "partial")
        self.assertTrue(analysis_result["degraded"])
        self.assertFalse(analysis_result["manual_review_recommended"])

    def test_finalize_run_marks_manual_review_recommended_when_required_views_failed(self) -> None:
        from app.graph.nodes.finalize_run import finalize_run

        executed: list[tuple[str, tuple]] = []

        def _record_execute(_conn, query: str, params: tuple) -> None:
            executed.append((" ".join(query.split()), params))

        state = {
            "run_id": "run-required-failed",
            "flags": {"blocked": False},
            "errors": [],
            "warnings": [
                {
                    "type": "required_local_views_unavailable",
                    "message": "声明的 required_local_views 未能生成，当前 run 已降级为仅依赖稳定底座。",
                }
            ],
            "manual_review_recommended": True,
            "derived_views": {},
            "derived_views_status": "failed",
            "case_basic": {"case_id": "case-1", "case_version": 1},
            "clinical_decision_facts": {"clinical_typing": {}, "missing_critical_info": []},
            "resolved_rule_assets": [],
            "reference_scope": {"doc_ids": []},
            "resolved_data_sources": [],
            "report": {
                "overall_summary": "done",
                "overall_risk_level": "medium",
                "derived_views_notice": "AI 归纳结果未能完整生成，本次分析已回退到稳定底座继续执行。",
            },
        }

        with patch("app.graph.nodes.finalize_run.execute", side_effect=_record_execute):
            finalize_run(state, object(), datetime.now(timezone.utc))

        params = executed[0][1]
        analysis_result = json.loads(params[7])
        self.assertEqual(params[9], "failed")
        self.assertTrue(analysis_result["degraded"])
        self.assertTrue(analysis_result["manual_review_recommended"])
        self.assertTrue(analysis_result["report"]["manual_review_recommended"])
