from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.skill_normalizer.pipeline import (
    NL_AUTHORING_SUPPORTED_REVIEW_TYPES,
    _build_method_readiness,
    _nl_authoring_supports_review_type,
    _nl_case_review_pipeline,
    _resolve_chart_qc_selection,
)
from app.services.skill_normalizer.ir_generator import infer_review_type
from app.services.skill_normalizer.models import IntentTuple


def _settings(**overrides):
    base = {
        "v2_runner_enabled": True,
        "v2_runner_skill_allowlist": ("sk-nl-1",),
        "v2_runner_capability_allowlist": (),
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def _skill_version(pipeline, capability_type):
    skill_config = {"capability_type": capability_type, "pipeline": pipeline}
    return {
        "skill_id": "sk-nl-1",
        "skill_version_id": "sv-nl-1",
        "capability_type": capability_type,
        "skill_config_json": json.dumps(skill_config, ensure_ascii=False),
    }


class TestNLCaseReviewPipelineShape(unittest.TestCase):
    """Regression: NL drafts persist reasoning_schema → load_skill_version sets
    reasoning_mode='platform_prompt'. run_skill_reasoning / llm_reason silently
    skip platform_prompt review_types; only run_reasoning_units actually
    executes the authored units. The generated NL pipeline must therefore
    route through run_reasoning_units (with build_document_sections /
    chunk_documents hydrated upstream), not llm_reason — otherwise dryruns
    produce no authored findings, fall back to a system finding, and still
    come back as 'success'/approvable."""

    def test_chart_qc_pipeline_uses_run_reasoning_units(self) -> None:
        steps = _nl_case_review_pipeline("chart_qc")
        self.assertIn("run_reasoning_units", steps)
        self.assertNotIn("llm_reason", steps)

    def test_chart_qc_selection_includes_contract_version_compat(self) -> None:
        selection = _resolve_chart_qc_selection(review_type="chart_qc_case_review")
        compat = selection["contract_version_compat"]
        self.assertEqual(compat["selected_contract"], "chart_qc_inpatient_v2")
        self.assertEqual(compat["selected_report_template_id"], "chart_qc_inpatient_v1")
        self.assertIn("chart_qc_inpatient_v2", compat["alternatives"])

    def test_pipeline_inserts_chunk_documents_after_parse_pdf(self) -> None:
        # parse_pdf produces parsed_pages; chunk_documents converts those into
        # state.chunks / retrieval_chunks which extract_patient_facts and
        # build_document_sections both consume. Without chunk_documents both
        # nodes silently degrade and reasoning runs against an empty case.
        for capability in ("chart_qc", "medication_review", "medication_analysis", "clinical_method", "hybrid_method"):
            steps = _nl_case_review_pipeline(capability)
            parse_idx = steps.index("parse_pdf")
            self.assertEqual(steps[parse_idx + 1], "chunk_documents", capability)

    def test_pipeline_includes_build_document_sections_for_all_capabilities(self) -> None:
        # run_reasoning_units' hydration prereqs include build_document_sections
        # for every capability — section_files / section_schema is what each
        # unit consumes.
        for capability in ("chart_qc", "medication_review", "medication_analysis", "clinical_method", "hybrid_method"):
            steps = _nl_case_review_pipeline(capability)
            self.assertIn("build_document_sections", steps, capability)

    def test_chart_qc_pipeline_passes_dispatch_validation(self) -> None:
        from app.skills_runtime.dispatch import should_use_v2_runner

        pipeline = _nl_case_review_pipeline("chart_qc")
        decision = should_use_v2_runner(
            skill_id="sk-nl-1",
            capability_type="chart_qc",
            skill_version=_skill_version(pipeline, "chart_qc"),
            settings=_settings(),
        )
        self.assertTrue(
            decision.use_v2,
            f"chart_qc NL pipeline must dispatch to V2; got reason={decision.reason}, "
            f"plan_errors={getattr(decision.plan, 'errors', None)}",
        )
        self.assertEqual(decision.execution_path, "v2_declarative")

    def test_medication_review_pipeline_passes_dispatch_validation(self) -> None:
        from app.skills_runtime.dispatch import should_use_v2_runner

        pipeline = _nl_case_review_pipeline("medication_review")
        decision = should_use_v2_runner(
            skill_id="sk-nl-1",
            capability_type="medication_review",
            skill_version=_skill_version(pipeline, "medication_review"),
            settings=_settings(),
        )
        self.assertTrue(
            decision.use_v2,
            f"medication_review NL pipeline must dispatch to V2; got reason={decision.reason}, "
            f"plan_errors={getattr(decision.plan, 'errors', None)}",
        )

    def test_medication_analysis_pipeline_passes_dispatch_validation(self) -> None:
        from app.skills_runtime.dispatch import should_use_v2_runner

        pipeline = _nl_case_review_pipeline("medication_analysis")
        decision = should_use_v2_runner(
            skill_id="sk-nl-1",
            capability_type="medication_analysis",
            skill_version=_skill_version(pipeline, "medication_analysis"),
            settings=_settings(),
        )
        self.assertTrue(
            decision.use_v2,
            f"medication_analysis NL pipeline must dispatch to V2; got reason={decision.reason}, "
            f"plan_errors={getattr(decision.plan, 'errors', None)}",
        )

    def test_clinical_method_pipeline_passes_dispatch_validation(self) -> None:
        from app.skills_runtime.dispatch import should_use_v2_runner

        pipeline = _nl_case_review_pipeline("clinical_method")
        decision = should_use_v2_runner(
            skill_id="sk-nl-1",
            capability_type="clinical_method",
            skill_version=_skill_version(pipeline, "clinical_method"),
            settings=_settings(),
        )
        self.assertTrue(
            decision.use_v2,
            f"clinical_method NL pipeline must dispatch to V2; got reason={decision.reason}, "
            f"plan_errors={getattr(decision.plan, 'errors', None)}",
        )

    def test_hybrid_method_pipeline_persists_artifacts_and_passes_dispatch_validation(self) -> None:
        from app.skills_runtime.dispatch import should_use_v2_runner

        pipeline = _nl_case_review_pipeline("hybrid_method")
        self.assertIn("persist_artifact", pipeline)
        self.assertGreater(pipeline.index("persist_artifact"), pipeline.index("generate_report"))
        decision = should_use_v2_runner(
            skill_id="sk-nl-1",
            capability_type="hybrid_method",
            skill_version=_skill_version(pipeline, "hybrid_method"),
            settings=_settings(),
        )
        self.assertTrue(
            decision.use_v2,
            f"hybrid_method NL pipeline must dispatch to V2; got reason={decision.reason}, "
            f"plan_errors={getattr(decision.plan, 'errors', None)}",
        )

    def test_chart_qc_pipeline_populates_chart_assets_after_sections(self) -> None:
        # Regression: build_report_inputs / project_compiler_shadow read
        # state.chart_assets / qc_verifier_context, and run_reasoning_units
        # uses qc_verifier_context to attach chart_document_id /
        # chart_section_id onto findings. Without populate_chart_assets the
        # chart_qc pipeline still dispatches as v2_eligible but writes no
        # projection / shadow rows and produces weak chart anchors.
        steps = _nl_case_review_pipeline("chart_qc")
        sections_idx = steps.index("build_document_sections")
        self.assertIn("extract_chart_sections", steps)
        self.assertIn("populate_chart_assets", steps)
        self.assertGreater(steps.index("extract_chart_sections"), sections_idx)
        self.assertGreater(steps.index("populate_chart_assets"), sections_idx)
        # populate_chart_assets must precede run_reasoning_units / compiler tail
        self.assertLess(steps.index("populate_chart_assets"), steps.index("run_reasoning_units"))
        self.assertLess(steps.index("populate_chart_assets"), steps.index("build_report_inputs"))

    def test_non_chart_qc_pipeline_omits_chart_qc_only_steps(self) -> None:
        # populate_chart_assets has capabilities=("chart_qc",) in
        # pipeline_contracts, so emitting it for medication_* would invalidate
        # the plan. Other capabilities should NOT include it.
        for capability in ("medication_review", "medication_analysis", "clinical_method", "hybrid_method"):
            steps = _nl_case_review_pipeline(capability)
            self.assertNotIn("populate_chart_assets", steps, capability)
            self.assertNotIn("extract_chart_sections", steps, capability)
            self.assertNotIn("compile_chart_qc_report", steps, capability)


class TestNLAuthoringSupportedReviewTypes(unittest.TestCase):
    """NL authoring supports chart_qc plus publishable V2 clinical methods.

    Phase 8 opens selected domain variants through registry opt-in while the
    remaining variants still travel on the canonical medication method type.
    """

    def test_chart_qc_review_is_supported(self) -> None:
        self.assertTrue(_nl_authoring_supports_review_type("chart_qc_case_review"))
        self.assertIn("chart_qc_case_review", NL_AUTHORING_SUPPORTED_REVIEW_TYPES)

    def test_medication_analysis_review_is_supported(self) -> None:
        self.assertTrue(_nl_authoring_supports_review_type("medication_analysis_case_review"))
        self.assertIn("medication_analysis_case_review", NL_AUTHORING_SUPPORTED_REVIEW_TYPES)

    def test_followup_plan_review_is_supported(self) -> None:
        self.assertTrue(_nl_authoring_supports_review_type("followup_plan"))
        self.assertIn("followup_plan", NL_AUTHORING_SUPPORTED_REVIEW_TYPES)

    def test_insurance_appeal_review_is_supported_for_hybrid_dryrun(self) -> None:
        self.assertTrue(_nl_authoring_supports_review_type("insurance_appeal"))
        self.assertIn("insurance_appeal", NL_AUTHORING_SUPPORTED_REVIEW_TYPES)

    def test_stroke_domain_variant_is_supported_as_phase8_pilot(self) -> None:
        self.assertTrue(_nl_authoring_supports_review_type("stroke_medication_review"))
        self.assertIn("stroke_medication_review", NL_AUTHORING_SUPPORTED_REVIEW_TYPES)

    def test_remaining_domain_variants_are_not_directly_supported_review_types(self) -> None:
        for review_type in (
            "pneumonia_medication_review",
            "ppi_medication_review",
            "antibiotic_medication_review",
        ):
            self.assertFalse(
                _nl_authoring_supports_review_type(review_type),
                f"{review_type} must stay a domain_variant, not a persisted applicable_review_type",
            )

    def test_empty_review_type_is_unsupported(self) -> None:
        self.assertFalse(_nl_authoring_supports_review_type(None))
        self.assertFalse(_nl_authoring_supports_review_type(""))


class TestPhase1MethodRouting(unittest.TestCase):
    def _intent(self, goal: str) -> IntentTuple:
        return IntentTuple(
            task_goal=goal,
            applicable_population="住院患者",
            judgment_criteria=["判断是否存在用药问题"],
            information_sources=["医嘱单", "病程记录"],
        )

    def test_generic_medication_review_routes_to_phase1_method_type(self) -> None:
        goals = [
            "创建一个用药点评 Method",
            "创建一个药学点评 Method",
            "创建一个用药审查 Method",
            "创建一个合理用药 Method",
            "创建一个合理用药完整性 Method",
        ]
        for goal in goals:
            with self.subTest(goal=goal):
                routed = infer_review_type(self._intent(goal))

                self.assertEqual(routed["method_type"], "medication_analysis_case_review")
                self.assertIsNone(routed["domain_variant"])
                self.assertEqual(routed["applicable_review_type"], "medication_analysis_case_review")
                self.assertEqual(routed["review_type_source"], "auto_inferred")

    def test_domain_medication_review_routes_to_method_type_plus_variant(self) -> None:
        cases = {
            "创建一个脑卒中用药点评 Method": "stroke_medication_review",
            "创建一个肺炎用药点评 Method": "pneumonia_medication_review",
            "创建一个 PPI 用药点评 Method": "ppi_medication_review",
            "创建一个抗菌药用药点评 Method": "antibiotic_medication_review",
        }
        for goal, expected_variant in cases.items():
            with self.subTest(goal=goal):
                routed = infer_review_type(self._intent(goal))

                self.assertEqual(routed["method_type"], "medication_analysis_case_review")
                self.assertEqual(routed["domain_variant"], expected_variant)
                self.assertEqual(routed["legacy_review_type"], expected_variant)
                expected_applicable = (
                    "stroke_medication_review"
                    if expected_variant == "stroke_medication_review"
                    else "medication_analysis_case_review"
                )
                self.assertEqual(routed["applicable_review_type"], expected_applicable)

    def test_phase8_stroke_domain_hint_persists_as_pilot_review_type(self) -> None:
        routed = infer_review_type(
            self._intent("创建一个脑卒中用药点评 Method"),
            applicable_review_type_hint="stroke_medication_review",
        )

        self.assertEqual(routed["method_type"], "medication_analysis_case_review")
        self.assertEqual(routed["domain_variant"], "stroke_medication_review")
        self.assertEqual(routed["legacy_review_type"], "stroke_medication_review")
        self.assertEqual(routed["applicable_review_type"], "stroke_medication_review")
        self.assertEqual(routed["review_type_source"], "author_hint")

    def test_chart_qc_description_still_routes_to_chart_qc(self) -> None:
        routed = infer_review_type(self._intent("创建一个病历质控 Method，检查记录完整性"))

        self.assertEqual(routed["method_type"], "chart_qc_case_review")
        self.assertEqual(routed["applicable_review_type"], "chart_qc_case_review")
        self.assertEqual(routed["review_type_source"], "auto_inferred")

    def test_candidate_readiness_reports_missing_facts_contract(self) -> None:
        draft = type(
            "Draft",
            (),
            {
                "method_type": None,
                "domain_variant": None,
                "legacy_review_type": None,
                "applicable_review_type": None,
            },
        )()

        readiness = _build_method_readiness(draft=draft, warnings=[])

        self.assertEqual(readiness["support_status"], "candidate")
        codes = {item["code"] for item in readiness["warnings"]}
        self.assertIn("method_type_not_publishable", codes)
        self.assertIn("facts_contract_missing", codes)

    def test_medication_readiness_explains_recommended_capabilities(self) -> None:
        draft = type(
            "Draft",
            (),
            {
                "method_type": "medication_analysis_case_review",
                "domain_variant": None,
                "legacy_review_type": None,
                "applicable_review_type": "medication_analysis_case_review",
            },
        )()

        readiness = _build_method_readiness(draft=draft, warnings=[])

        self.assertEqual(readiness["method_type"], "medication_analysis_case_review")
        self.assertLessEqual(len(readiness["capability_chain"]), 6)
        self.assertTrue(all(group.get("reason") for group in readiness["capability_chain"]))
        self.assertNotIn("capability_catalog_mismatch", {item["code"] for item in readiness["warnings"]})

    def test_stroke_readiness_uses_medication_method_with_domain_variant_warning(self) -> None:
        draft = type(
            "Draft",
            (),
            {
                "method_type": "medication_analysis_case_review",
                "domain_variant": "stroke_medication_review",
                "legacy_review_type": "stroke_medication_review",
                "applicable_review_type": "stroke_medication_review",
            },
        )()

        readiness = _build_method_readiness(draft=draft, warnings=[])

        self.assertEqual(readiness["method_type"], "medication_analysis_case_review")
        self.assertEqual(readiness["domain_variant"], "stroke_medication_review")
        self.assertEqual(readiness["domain_variant_label"], "脑卒中用药点评")
        self.assertEqual(readiness["support_status"], "v2_mvp_supported")
        self.assertEqual(readiness["publish_gate"], "after_dryrun")
        self.assertEqual(readiness["publish_blocked_reason"], "awaiting_dryrun")
        self.assertEqual(readiness["facts_contract_id"], "generic_clinical_facts_contract_v1")
        codes = {item["code"] for item in readiness["warnings"]}
        self.assertIn("domain_variant_registry_pilot", codes)
        self.assertNotIn("domain_variant_not_optimized", codes)
        self.assertNotIn("method_type_not_publishable", codes)

    def test_followup_plan_readiness_is_publishable_after_dryrun(self) -> None:
        draft = type(
            "Draft",
            (),
            {
                "method_type": "followup_plan",
                "domain_variant": None,
                "legacy_review_type": "followup_plan",
                "applicable_review_type": "followup_plan",
            },
        )()

        readiness = _build_method_readiness(draft=draft, warnings=[])

        self.assertEqual(readiness["method_type"], "followup_plan")
        self.assertEqual(readiness["support_status"], "v2_mvp_supported")
        self.assertEqual(readiness["publish_gate"], "after_dryrun")
        self.assertEqual(readiness["publish_blocked_reason"], "awaiting_dryrun")
        self.assertEqual(readiness["facts_contract_id"], "generic_clinical_facts_contract_v1")
        self.assertLessEqual(len(readiness["capability_chain"]), 6)
        self.assertNotIn("method_type_not_publishable", {item["code"] for item in readiness["warnings"]})
        self.assertNotIn("capability_catalog_mismatch", {item["code"] for item in readiness["warnings"]})

    def test_insurance_appeal_readiness_exposes_hybrid_contract_without_publish(self) -> None:
        draft = type(
            "Draft",
            (),
            {
                "method_type": "insurance_appeal",
                "domain_variant": None,
                "legacy_review_type": "insurance_appeal",
                "applicable_review_type": "insurance_appeal",
            },
        )()

        readiness = _build_method_readiness(draft=draft, warnings=[])

        self.assertEqual(readiness["method_type"], "insurance_appeal")
        self.assertEqual(readiness["support_status"], "planned_hybrid")
        self.assertEqual(readiness["publish_gate"], "never")
        self.assertFalse(readiness["publish_allowed_now"])
        self.assertEqual(readiness["hybrid_contract"]["contract_id"], "insurance_appeal_hybrid_v1")
        self.assertEqual(readiness["hybrid_gate_readiness"]["status"], "contract_defined")
        self.assertEqual(
            {item["label"] for item in readiness["hybrid_gate_readiness"]["checks"]},
            {"脚本兼容性扫描", "医保政策依据校验", "输出物完整性"},
        )
        self.assertEqual(
            readiness["evidence_policy_summary"],
            "医保申诉材料必须同时覆盖病例证据、医保政策依据和输出物完整性。",
        )
        self.assertEqual(
            {item["label"] for item in readiness["hybrid_contract"]["artifact_schema"]["outputs"]},
            {"申诉正文", "证据附录", "结构化问题点"},
        )
        self.assertLessEqual(len(readiness["capability_chain"]), 6)
        self.assertIn("method_type_not_publishable", {item["code"] for item in readiness["warnings"]})
        self.assertNotIn("hybrid_contract_mismatch", {item["code"] for item in readiness["warnings"]})

    def test_hybrid_contract_mismatch_warning_surfaces_validator_issues(self) -> None:
        draft = type(
            "Draft",
            (),
            {
                "method_type": "insurance_appeal",
                "domain_variant": None,
                "legacy_review_type": "insurance_appeal",
                "applicable_review_type": "insurance_appeal",
            },
        )()

        with patch(
            "app.services.skill_normalizer.pipeline.validate_hybrid_method_contract_for_method",
            return_value=["policy_kb_dependency_missing"],
        ):
            readiness = _build_method_readiness(draft=draft, warnings=[])

        warning = next(item for item in readiness["warnings"] if item["code"] == "hybrid_contract_mismatch")
        self.assertEqual(warning["severity"], "blocking")
        self.assertEqual(warning["issues"], ["policy_kb_dependency_missing"])


if __name__ == "__main__":
    unittest.main()
