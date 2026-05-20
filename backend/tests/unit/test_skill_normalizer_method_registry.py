from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.skill_normalizer.ir_generator import infer_review_type
from app.services.skill_normalizer.chart_qc_catalog_library import load_catalog_detail
from app.services.skill_normalizer.models import IntentTuple
from app.services.skill_normalizer.registry import (
    LEGACY_NO_CATALOG,
    UNKNOWN_LEGACY_CONTRACT,
    authoring_hint_review_types,
    available_catalogs_for_review_type,
    available_facts_contracts_for_review_type,
    canonical_method_types,
    capability_type_for_review_type,
    default_facts_contract_for_review_type,
    get_method_type_entry,
    get_review_type_entry,
    is_chart_qc_compatible,
    list_chart_qc_compatibility_entries,
    list_method_type_registry_entries,
    knowledge_evidence_required_review_types,
    method_run_assertion_review_types,
    nl_authoring_supported_review_types,
    normalize_catalog_id,
    readiness_base_for_method_type,
)


class TestMethodTypeRegistrySkeleton(unittest.TestCase):
    def _intent(self, goal: str) -> IntentTuple:
        return IntentTuple(
            task_goal=goal,
            applicable_population="住院患者",
            judgment_criteria=["判断是否存在风险"],
            information_sources=["医嘱单", "病程记录"],
        )

    def test_future_method_types_are_registered_for_preview_but_not_persisted(self) -> None:
        entries = {entry.review_type: entry for entry in list_method_type_registry_entries()}
        preview_only_types = {
            "personalized_medication_plan",
            "insurance_audit",
            "clinical_pathway_review",
            "custom_clinical_method",
        }

        self.assertTrue(preview_only_types.issubset(entries))
        for review_type in preview_only_types:
            with self.subTest(review_type=review_type):
                entry = entries[review_type]
                self.assertEqual(entry.phase, "Phase 2")
                self.assertTrue(entry.authoring_hint_allowed)
                self.assertFalse(entry.nl_authoring_persist_supported)

    def test_insurance_appeal_has_phase6_hybrid_contract_and_dryrun_assertion_but_no_publish(self) -> None:
        entries = {entry.review_type: entry for entry in list_method_type_registry_entries()}
        entry = entries["insurance_appeal"]

        self.assertEqual(entry.phase, "Phase 6")
        self.assertEqual(entry.support_status, "planned_hybrid")
        self.assertEqual(entry.publish_gate, "never")
        self.assertEqual(entry.publish_blocked_reason, "type_not_publishable")
        self.assertEqual(entry.capability_type, "hybrid_method")
        self.assertEqual(entry.hybrid_contract_id, "insurance_appeal_hybrid_v1")
        self.assertEqual(entry.facts_contract_id, "generic_clinical_facts_contract_v1")
        self.assertTrue(entry.authoring_hint_allowed)
        self.assertTrue(entry.nl_authoring_persist_supported)
        self.assertTrue(entry.method_run_assertion_required)

    def test_followup_plan_is_phase5_publishable(self) -> None:
        entries = {entry.review_type: entry for entry in list_method_type_registry_entries()}
        entry = entries["followup_plan"]

        self.assertEqual(entry.phase, "Phase 5")
        self.assertEqual(entry.support_status, "v2_mvp_supported")
        self.assertEqual(entry.publish_gate, "after_dryrun")
        self.assertEqual(entry.publish_blocked_reason, "awaiting_dryrun")
        self.assertEqual(entry.facts_contract_id, "generic_clinical_facts_contract_v1")
        self.assertTrue(entry.authoring_hint_allowed)
        self.assertTrue(entry.nl_authoring_persist_supported)

    def test_stroke_medication_review_is_phase8_registry_first_pilot(self) -> None:
        entries = {entry.review_type: entry for entry in list_method_type_registry_entries()}
        entry = entries["stroke_medication_review"]

        self.assertEqual(entry.phase, "Phase 8")
        self.assertEqual(entry.method_type, "medication_analysis_case_review")
        self.assertEqual(entry.domain_variant, "stroke_medication_review")
        self.assertEqual(entry.support_status, "v2_mvp_supported")
        self.assertEqual(entry.publish_gate, "after_dryrun")
        self.assertEqual(entry.publish_blocked_reason, "awaiting_dryrun")
        self.assertEqual(entry.facts_contract_id, "generic_clinical_facts_contract_v1")
        self.assertEqual(entry.capability_type, "medication_analysis")
        self.assertTrue(entry.authoring_hint_allowed)
        self.assertTrue(entry.nl_authoring_persist_supported)
        self.assertTrue(entry.method_run_assertion_required)
        self.assertTrue(entry.knowledge_evidence_required)

    def test_medication_order_safety_review_uses_pharmacy_l1_contract(self) -> None:
        entries = {entry.review_type: entry for entry in list_method_type_registry_entries()}
        entry = entries["medication_order_safety_review"]

        self.assertEqual(entry.phase, "Pharmacy L1 v0")
        self.assertEqual(entry.method_type, "medication_analysis_case_review")
        self.assertEqual(entry.domain_variant, "medication_order_safety_review")
        self.assertEqual(entry.support_status, "v2_mvp_supported")
        self.assertEqual(entry.publish_gate, "after_dryrun")
        self.assertEqual(entry.publish_blocked_reason, "awaiting_dryrun")
        self.assertEqual(entry.facts_contract_id, "pharmacy_l1_core_v0_contract")
        self.assertEqual(entry.facts_contract_label, "药学 L1 核心事实契约 V0")
        self.assertEqual(entry.capability_type, "medication_analysis")
        self.assertTrue(entry.authoring_hint_allowed)
        self.assertFalse(entry.nl_authoring_persist_supported)
        self.assertTrue(entry.method_run_assertion_required)
        self.assertTrue(entry.knowledge_evidence_required)
        self.assertEqual(default_facts_contract_for_review_type("medication_order_safety_review"), "pharmacy_l1_core_v0_contract")
        self.assertEqual(
            available_facts_contracts_for_review_type("medication_order_safety_review"),
            ("pharmacy_l1_core_v0_contract",),
        )

    def test_medication_order_safety_review_does_not_pollute_method_type_fallback(self) -> None:
        self.assertEqual(
            get_review_type_entry("medication_order_safety_review").facts_contract_id,  # type: ignore[union-attr]
            "pharmacy_l1_core_v0_contract",
        )
        self.assertEqual(
            get_method_type_entry("medication_analysis_case_review").facts_contract_id,  # type: ignore[union-attr]
            "generic_clinical_facts_contract_v1",
        )
        self.assertEqual(
            readiness_base_for_method_type("medication_analysis_case_review")["facts_contract_id"],
            "generic_clinical_facts_contract_v1",
        )

    def test_authoring_whitelist_includes_preview_types_while_persist_whitelist_tracks_publishable_types(self) -> None:
        self.assertEqual(
            authoring_hint_review_types(),
            (
                "chart_qc_case_review",
                "medication_analysis_case_review",
                "medication_order_safety_review",
                "stroke_medication_review",
                "pneumonia_medication_review",
                "ppi_medication_review",
                "antibiotic_medication_review",
                "followup_plan",
                "personalized_medication_plan",
                "insurance_audit",
                "insurance_appeal",
                "clinical_pathway_review",
                "custom_clinical_method",
            ),
        )
        self.assertEqual(
            canonical_method_types(),
            (
                "chart_qc_case_review",
                "medication_analysis_case_review",
                "followup_plan",
                "personalized_medication_plan",
                "insurance_audit",
                "insurance_appeal",
                "clinical_pathway_review",
                "custom_clinical_method",
            ),
        )
        self.assertEqual(
            nl_authoring_supported_review_types(),
            (
                "chart_qc_case_review",
                "medication_analysis_case_review",
                "stroke_medication_review",
                "followup_plan",
                "insurance_appeal",
            ),
        )
        self.assertEqual(
            method_run_assertion_review_types(),
            (
                "medication_analysis_case_review",
                "stroke_medication_review",
                "followup_plan",
                "insurance_appeal",
            ),
        )
        self.assertEqual(
            knowledge_evidence_required_review_types(),
            (
                "medication_analysis_case_review",
                "stroke_medication_review",
            ),
        )

    def test_followup_hint_is_accepted_for_author_routing(self) -> None:
        routed = infer_review_type(
            self._intent("创建一个随访计划 Method"),
            applicable_review_type_hint="followup_plan",
        )

        self.assertEqual(routed["method_type"], "followup_plan")
        self.assertEqual(routed["applicable_review_type"], "followup_plan")
        self.assertEqual(routed["legacy_review_type"], "followup_plan")
        self.assertEqual(routed["review_type_source"], "author_hint")

    def test_phase2_keywords_auto_route_to_registered_method_type(self) -> None:
        routed = infer_review_type(self._intent("创建一个医保申诉材料生成方法"))

        self.assertEqual(routed["method_type"], "insurance_appeal")
        self.assertEqual(routed["applicable_review_type"], "insurance_appeal")
        self.assertEqual(routed["legacy_review_type"], "insurance_appeal")
        self.assertEqual(routed["review_type_source"], "auto_inferred")

    def test_medication_review_keywords_are_not_stolen_by_phase2_plan_keywords(self) -> None:
        routed = infer_review_type(self._intent("调整用药方案的合理性审查"))

        self.assertEqual(routed["method_type"], "medication_analysis_case_review")
        self.assertEqual(routed["applicable_review_type"], "medication_analysis_case_review")
        self.assertIsNone(routed["domain_variant"])
        self.assertEqual(routed["review_type_source"], "auto_inferred")

    def test_readiness_base_preserves_phase1_gates(self) -> None:
        chart_qc = readiness_base_for_method_type("chart_qc_case_review")
        self.assertEqual(chart_qc["support_status"], "existing_supported")
        self.assertEqual(chart_qc["publish_gate"], "existing_gate")
        self.assertIsNone(chart_qc["publish_blocked_reason"])

        medication = readiness_base_for_method_type("medication_analysis_case_review")
        self.assertEqual(medication["support_status"], "v2_mvp_supported")
        self.assertEqual(medication["publish_gate"], "after_dryrun")
        self.assertEqual(medication["publish_blocked_reason"], "awaiting_dryrun")

        candidate = readiness_base_for_method_type(None)
        self.assertEqual(candidate["support_status"], "candidate")
        self.assertEqual(candidate["publish_gate"], "never")
        self.assertEqual(candidate["publish_blocked_reason"], "method_type_not_confirmed")

    def test_chart_qc_compatibility_matrix_hides_legacy_by_default(self) -> None:
        visible = list_chart_qc_compatibility_entries()
        with_legacy = list_chart_qc_compatibility_entries(include_legacy=True)

        self.assertEqual(len(visible), 2)
        self.assertGreater(len(with_legacy), len(visible))
        by_catalog = {entry.catalog_id: entry for entry in visible}
        self.assertIn("chart_qc_shandong_inpatient_v1", by_catalog)
        self.assertIn("chart_qc_generic_inpatient_v1", by_catalog)
        self.assertTrue(by_catalog["chart_qc_shandong_inpatient_v1"].recommended)
        self.assertFalse(by_catalog["chart_qc_generic_inpatient_v1"].recommended)
        self.assertNotIn(LEGACY_NO_CATALOG, available_catalogs_for_review_type("chart_qc_case_review"))
        self.assertIn(
            LEGACY_NO_CATALOG,
            available_catalogs_for_review_type("chart_qc_case_review", include_legacy=True),
        )

    def test_chart_qc_compatibility_matrix_defines_default_v2_contract(self) -> None:
        self.assertEqual(default_facts_contract_for_review_type("chart_qc_case_review"), "chart_qc_inpatient_v2")
        self.assertEqual(
            readiness_base_for_method_type("chart_qc_case_review")["facts_contract_id"],
            "chart_qc_inpatient_v2",
        )
        self.assertEqual(
            available_facts_contracts_for_review_type("chart_qc_case_review"),
            ("chart_qc_inpatient_v2",),
        )
        self.assertTrue(
            is_chart_qc_compatible(
                review_type="chart_qc_case_review",
                catalog_id="chart_qc_shandong_inpatient_v1",
                facts_contract_id="chart_qc_inpatient_v2",
                report_template_id="chart_qc_inpatient_v1",
            )
        )
        self.assertTrue(
            is_chart_qc_compatible(
                review_type="chart_qc_case_review",
                catalog_id="chart_qc_generic_inpatient_v1",
                facts_contract_id="chart_qc_inpatient_v2",
                report_template_id="chart_qc_inpatient_v1",
            )
        )
        self.assertFalse(
            is_chart_qc_compatible(
                review_type="chart_qc_case_review",
                catalog_id=LEGACY_NO_CATALOG,
                facts_contract_id="chart_qc_inpatient_v1",
                report_template_id="chart_qc_inpatient_v1",
            )
        )
        self.assertTrue(
            is_chart_qc_compatible(
                review_type="chart_qc_case_review",
                catalog_id=LEGACY_NO_CATALOG,
                facts_contract_id="chart_qc_inpatient_v1",
                report_template_id="chart_qc_inpatient_v1",
                include_legacy=True,
            )
        )

    def test_generic_chart_qc_catalog_exposes_full_2025_rule_set(self) -> None:
        detail = load_catalog_detail("chart_qc_generic_inpatient_v1")

        rules = detail["rules"]
        self.assertEqual(detail["rule_count"], 48)
        self.assertEqual(len(rules), 48)
        self.assertEqual(rules[0]["rule_id"], "GEN-001")
        self.assertEqual(rules[-1]["rule_id"], "GEN-048")
        self.assertEqual(
            {rule["source_rule_ref"] for rule in rules},
            {f"指标名称 {index}" for index in range(1, 49)},
        )
        self.assertIn(
            "病历书写与管理制度",
            {rule.get("category") for rule in rules},
        )
        self.assertGreaterEqual(
            len([rule for rule in rules if rule.get("single_reject")]),
            8,
        )

    def test_normalize_catalog_id_maps_null_to_legacy_and_rejects_unknown_contract(self) -> None:
        self.assertEqual(normalize_catalog_id({"catalog_id": None}), LEGACY_NO_CATALOG)
        self.assertEqual(normalize_catalog_id({"catalog_id": "chart_qc_shandong_inpatient_v1"}), "chart_qc_shandong_inpatient_v1")
        with self.assertRaisesRegex(ValueError, "unknown_legacy_contract"):
            normalize_catalog_id({"facts_contract_id": UNKNOWN_LEGACY_CONTRACT, "catalog_id": None})

    def test_capability_type_mapping_preserves_existing_fallbacks(self) -> None:
        self.assertEqual(capability_type_for_review_type("chart_qc_case_review"), "chart_qc")
        self.assertEqual(
            capability_type_for_review_type("medication_analysis_case_review"),
            "medication_analysis",
        )
        self.assertEqual(capability_type_for_review_type("followup_plan"), "clinical_method")
        self.assertEqual(capability_type_for_review_type("insurance_appeal"), "hybrid_method")
        self.assertEqual(capability_type_for_review_type("stroke_medication_review"), "medication_analysis")
        self.assertEqual(capability_type_for_review_type("medication_order_safety_review"), "medication_analysis")
        self.assertEqual(capability_type_for_review_type("unknown_review_type"), "medication_review")
        self.assertEqual(capability_type_for_review_type(None), "chart_qc")


if __name__ == "__main__":
    unittest.main()
