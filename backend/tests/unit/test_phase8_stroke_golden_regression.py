from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.skill_authoring_service import resolve_default_authoring_preset_refs
from app.services.skill_normalizer.fixtures_registry import load_fixture
from app.services.skill_normalizer.ir_generator import generate, infer_review_type
from app.services.skill_normalizer.models import IntentTuple, SourceSpec
from app.services.skill_normalizer.registry import (
    capability_type_for_review_type,
    knowledge_evidence_required_review_types,
    method_run_assertion_review_types,
    nl_authoring_supported_review_types,
)


class TestPhase8StrokeGoldenRegression(unittest.TestCase):
    def _stroke_intent(self) -> IntentTuple:
        fixture = load_fixture("stroke_secondary_prevention")
        return IntentTuple(
            task_goal=fixture.nl_examples[0],
            applicable_population="急性缺血性脑卒中住院患者",
            judgment_criteria=[
                "检查缺血性脑卒中二级预防用药是否覆盖病例证据和知识证据",
                "核验双联抗血小板疗程、他汀强度、房颤状态和出血风险",
            ],
            information_sources=["入院记录", "医嘱单", "检验检查", "病程记录", "出院计划"],
            evidence_basis="必须引用病例证据和卒中二级预防知识证据。",
        )

    def test_stroke_golden_fixture_routes_to_registry_pilot_review_type(self) -> None:
        routed = infer_review_type(self._stroke_intent())

        self.assertEqual(routed["method_type"], "medication_analysis_case_review")
        self.assertEqual(routed["domain_variant"], "stroke_medication_review")
        self.assertEqual(routed["legacy_review_type"], "stroke_medication_review")
        self.assertEqual(routed["applicable_review_type"], "stroke_medication_review")
        self.assertEqual(routed["review_type_source"], "auto_inferred")

    def test_stroke_golden_fixture_generates_persistable_medication_blueprint(self) -> None:
        draft = generate(
            self._stroke_intent(),
            SourceSpec(type="clinical_experience"),
        )

        self.assertEqual(draft.method_type, "medication_analysis_case_review")
        self.assertEqual(draft.domain_variant, "stroke_medication_review")
        self.assertEqual(draft.legacy_review_type, "stroke_medication_review")
        self.assertEqual(draft.applicable_review_type, "stroke_medication_review")
        self.assertFalse(draft.needs_review_type_confirmation)
        self.assertTrue(draft.clinical_lines)
        self.assertIn("卒中分型", draft.clinical_lines[0].facts_required)
        self.assertIn("房颤状态", draft.clinical_lines[0].facts_required)

    def test_stroke_registry_pilot_reuses_medication_presets_and_assertion_gates(self) -> None:
        capability_type = capability_type_for_review_type("stroke_medication_review")
        preset_refs = resolve_default_authoring_preset_refs(
            review_type="stroke_medication_review",
            capability_type=capability_type,
        )

        self.assertEqual(capability_type, "medication_analysis")
        self.assertEqual(
            preset_refs,
            {
                "section_schema_id": "inpatient_cn_base_v1",
                "facts_contract_id": "generic_clinical_facts_contract_v1",
                "report_template_id": "medication_analysis_case_review_v1",
            },
        )
        self.assertIn("stroke_medication_review", nl_authoring_supported_review_types())
        self.assertIn("stroke_medication_review", method_run_assertion_review_types())
        self.assertIn("stroke_medication_review", knowledge_evidence_required_review_types())


if __name__ == "__main__":
    unittest.main()
