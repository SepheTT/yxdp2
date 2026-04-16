from __future__ import annotations

import unittest
from unittest.mock import patch


class DerivedViewsReasoningTests(unittest.TestCase):
    @patch("app.graph.nodes.run_skill_reasoning.llm_skill_reasoning")
    def test_run_skill_reasoning_marks_ai_derived_context_on_findings(self, mock_llm_skill_reasoning) -> None:
        from app.graph.nodes.run_skill_reasoning import run_skill_reasoning

        mock_llm_skill_reasoning.return_value = (
            {
                "findings": [
                    {
                        "rule_id": "rule-1",
                        "finding_type": "needs_plan",
                        "risk_level": "medium",
                        "reasoning_path": "需要结合病程进一步判断",
                    }
                ]
            },
            {"task": "skill_reasoning"},
        )

        state = {
            "review_types": ["stroke_medication_review"],
            "skill_dsl_bundle": {
                "stroke_medication_review": {"rules": [{"rule_id": "rule-1", "checkpoint": "抗栓核查"}]}
            },
            "patient_facts": {},
            "findings": [],
            "llm_events": [],
            "warnings": [],
            "missing_facts": [],
            "missing_facts_raw": {},
            "checked_facts": {},
            "derived_views_status": "ready",
            "derived_views": {
                "clinical_phase_draft": {"label": "AI 归纳结果"},
                "risk_event_draft": {"label": "AI 归纳结果"},
            },
        }

        result = run_skill_reasoning(state)
        finding = result["findings"][0]
        trigger = finding["trigger_conditions"]
        self.assertTrue(trigger["used_derived_views"])
        self.assertIn("clinical_phase_draft", trigger["derived_view_names"])
        self.assertIn("AI 归纳结果", finding["reasoning_path"])
