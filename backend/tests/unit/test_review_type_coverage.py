"""review_type coverage tests -- verify all finding production paths include review_type."""
from __future__ import annotations

import unittest


class TestRuleEngineFindingsHaveReviewType(unittest.TestCase):
    """Verify rule_engine.run_rules() always produces findings with review_type."""

    def _run_rules_with_minimal_context(self, review_types):
        from app.skills_runtime.rule_engine import run_rules

        patient_facts = {
            "chief_complaint": "headache",
            "known_allergies": "",
            "comorbidities": [],
            "text_length": 10,
            "document_profile": {"coverage": {}},
            "document_signals": {},
        }
        return run_rules(review_types, patient_facts, False)

    def test_insufficient_info_findings_have_review_type(self):
        """When context is insufficient, findings should still carry review_type."""
        findings = self._run_rules_with_minimal_context(["stroke_medication_review"])
        self.assertGreater(len(findings), 0, "Should produce at least one finding")
        for f in findings:
            self.assertIn("review_type", f, f"Finding {f.get('finding_id')} missing review_type")
            self.assertEqual(f["review_type"], "stroke_medication_review")

    def test_multiple_review_types_each_tagged(self):
        """Each finding should be tagged with the correct review_type."""
        findings = self._run_rules_with_minimal_context(
            ["stroke_medication_review", "ppi_medication_review"]
        )
        self.assertGreater(len(findings), 0)
        for f in findings:
            self.assertIn("review_type", f)
            self.assertIn(
                f["review_type"],
                {"stroke_medication_review", "ppi_medication_review"},
            )

    def test_skill_rules_findings_have_review_type(self):
        """When skill DSL rules produce findings, they should have review_type."""
        from app.skills_runtime.rule_engine import run_rules

        patient_facts = {
            "chief_complaint": "acute ischemic stroke",
            "known_allergies": "",
            "comorbidities": [],
            "text_length": 500,
            "missing_fields": [],
            "document_profile": {
                "coverage": {
                    "domain_hit_count": 3,
                    "diagnosis_count": 2,
                    "medication_count": 3,
                    "lab_line_count": 1,
                    "vital_line_count": 0,
                    "imaging_line_count": 1,
                    "procedure_line_count": 0,
                    "course_event_count": 1,
                },
                "diagnoses": ["acute ischemic stroke"],
                "medication_names": ["aspirin", "clopidogrel", "atorvastatin"],
                "medication_lines": ["aspirin 100mg qd", "clopidogrel 75mg qd"],
                "lab_lines": [],
                "vital_lines": [],
                "imaging_lines": [],
                "course_events": ["day 1: admitted"],
                "focus_terms": [],
            },
            "document_signals": {"meaningful_char_count": 200},
            "clinical_flags": {},
        }
        dsl = {
            "rules": [
                {
                    "id": "test_rule_1",
                    "check": "aspirin dosage check",
                    "condition": "aspirin dose should be appropriate",
                    "action": "verify aspirin indication",
                    "severity": "B",
                }
            ]
        }
        findings = run_rules(
            ["stroke_medication_review"],
            patient_facts,
            False,
            skill_dsl_bundle={"stroke_medication_review": dsl},
        )
        self.assertGreater(len(findings), 0, "Should produce at least one finding from skill rules")
        for f in findings:
            self.assertIn("review_type", f, f"Finding {f.get('finding_id')} missing review_type")
            self.assertEqual(f["review_type"], "stroke_medication_review")


class TestGenerateReportFallbackHasReviewType(unittest.TestCase):
    """Verify generate_report fallback finding includes review_type."""

    def test_fallback_finding_has_review_type(self):
        from app.graph.nodes.generate_report import generate_report

        state = {
            "findings": [],
            "review_types": ["pneumonia_medication_review"],
            "flags": {},
            "report": {},
            "llm_events": [],
        }
        result = generate_report(state)
        findings = result.get("findings", [])
        self.assertGreater(len(findings), 0, "Should have fallback finding")
        for f in findings:
            self.assertIn("review_type", f)
            self.assertEqual(f["review_type"], "pneumonia_medication_review")


class TestLegacyFallbackDefensiveReviewType(unittest.TestCase):
    """Verify run_skill_reasoning fallback defensively adds review_type."""

    def test_fallback_adds_review_type(self):
        from app.graph.nodes.run_skill_reasoning import _run_legacy_fallback

        state = {
            "review_types": ["stroke_medication_review"],
            "patient_facts": {
                "chief_complaint": "test",
                "text_length": 10,
                "document_profile": {"coverage": {}},
                "document_signals": {},
            },
            "skill_dsl_bundle": {},
            "findings": [],
        }
        _run_legacy_fallback(state, "stroke_medication_review", state["patient_facts"])
        self.assertGreater(len(state.get("findings", [])), 0, "Fallback should produce findings")
        for f in state.get("findings", []):
            self.assertIn("review_type", f)
            self.assertEqual(f["review_type"], "stroke_medication_review")


class TestLegacyFallbackAllMultiType(unittest.TestCase):
    """Verify _run_legacy_fallback_all does not misattribute review_type."""

    def test_fallback_all_multi_type_no_misattribution(self):
        """Each finding should have its correct review_type, not forced to first type."""
        from app.graph.nodes.run_skill_reasoning import _run_legacy_fallback_all

        state = {
            "review_types": ["stroke_medication_review", "ppi_medication_review"],
            "patient_facts": {
                "chief_complaint": "test",
                "text_length": 10,
                "document_profile": {"coverage": {}},
                "document_signals": {},
            },
            "skill_dsl_bundle": {},
            "findings": [],
        }
        _run_legacy_fallback_all(state, state["review_types"], state["patient_facts"])
        findings = state.get("findings", [])
        self.assertGreater(len(findings), 0, "Should produce findings for multiple types")
        for f in findings:
            self.assertIn("review_type", f, f"Finding {f.get('finding_id')} missing review_type")
            self.assertIn(
                f["review_type"],
                {"stroke_medication_review", "ppi_medication_review"},
                f"Finding has unexpected review_type: {f['review_type']}",
            )

    def test_fallback_all_empty_review_types_no_crash(self):
        """Empty review_types should not crash, just produce no findings."""
        from app.graph.nodes.run_skill_reasoning import _run_legacy_fallback_all

        state = {"findings": [], "skill_dsl_bundle": {}}
        _run_legacy_fallback_all(state, [], {"chief_complaint": "", "text_length": 0,
                                              "document_profile": {"coverage": {}},
                                              "document_signals": {}})
        # Should not crash; findings may be empty
        self.assertIsInstance(state.get("findings", []), list)


if __name__ == "__main__":
    unittest.main()
