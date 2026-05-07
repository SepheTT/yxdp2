from __future__ import annotations

import asyncio
import copy
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi import HTTPException

from app.api.v1.review_artifacts import (
    _merge_editable_content_json,
    _validate_content_json,
    render_artifact_markdown,
)
from app.api.v1.skills_from_blueprint import derive_chat_draft_skill_payload
from app.api.v1.skills_from_blueprint import create_skill_from_chat_draft
from app.api.v1.skills_from_blueprint import create_skill_from_decision_tree_template
from app.api.v1.skills_from_blueprint import create_skill_from_weighted_scoring_template
from app.api.v1.skills_from_blueprint import CHAT_DRAFT_MAX_LENGTH
from app.api.v1.skills import (
    _authoring_bundle_from_row,
    _assert_regression_suite_gate_passed,
    _raise_regression_suite_constraint_error,
    delete_regression_suite,
    draft_decision_tree_light_edit_from_text,
    get_archetype_version_diff,
    list_regression_suites,
    preview_decision_tree_light_edit,
    preview_decision_tree_light_edit_batch,
    preview_weighted_scoring,
    preview_weighted_scoring_batch,
    save_regression_suite,
    save_decision_tree_light_edit,
    save_weighted_scoring_light_edit,
    update_regression_suite,
)
from app.graph.nodes.generate_artifact_from_blueprint import generate_artifact_from_blueprint
from app.graph.workflow import _select_skill_path
from app.skill_runtime.archetypes import (
    build_decision_tree_authoring_bundle,
    build_linear_artifact_authoring_bundle,
    build_weighted_scoring_authoring_bundle,
    compile_decision_tree_blueprint,
    compile_linear_artifact_blueprint,
    compile_weighted_scoring_blueprint,
)
from app.skill_runtime.blueprints import BLUEPRINT_REGISTRY
from app.schemas.auth import CurrentUser


class _FakeLLM:
    def __init__(self, content_json: dict):
        self.content_json = content_json
        self.calls: list[dict] = []

    def call_structured(self, **kwargs):
        self.calls.append(kwargs)
        return {"content_json": self.content_json}, {"model_name": "unit-test-model"}


class _FakeRequest:
    def __init__(self, body):
        self._body = body

    async def json(self):
        return self._body


class ArtifactFirstV0Tests(unittest.TestCase):
    def _valid_artifact_content(self) -> dict:
        return {
            "_meta": {
                "blueprint_id": "inpatient_medication_record",
                "blueprint_version": 1,
                "generated_at": "2026-05-06T01:02:03Z",
                "model_name": "unit-test-model",
                "source_case_id": "case-1",
                "source_run_id": "run-1",
                "source_case_skill_run_id": "csr-1",
            },
            "sections": [
                {
                    "section_id": "summary",
                    "block_type": "narrative",
                    "title": "摘要",
                    "data": {"text": "ok"},
                }
            ],
        }

    def test_blueprint_registry_has_v0_products(self):
        self.assertIn("inpatient_medication_record", BLUEPRINT_REGISTRY)
        self.assertIn("medication_review_report", BLUEPRINT_REGISTRY)
        self.assertIn("treatment_plan_assessment", BLUEPRINT_REGISTRY)
        self.assertIn("medication_reconciliation", BLUEPRINT_REGISTRY)
        for blueprint in BLUEPRINT_REGISTRY.values():
            self.assertEqual(blueprint["blueprint_id"], blueprint["artifact_kind"])
            self.assertGreaterEqual(len(blueprint.get("sections") or []), 1)
            for section in blueprint["sections"]:
                self.assertTrue(section.get("section_id"))
                self.assertTrue(section.get("title"))
                self.assertTrue(section.get("block_type"))

    def test_generate_artifact_from_blueprint_writes_platform_document_output(self):
        blueprint = BLUEPRINT_REGISTRY["inpatient_medication_record"]
        generated = {
            "sections": [
                {
                    "section_id": item["section_id"],
                    "block_type": item["block_type"],
                    "title": item["title"],
                    "data": {"text": "ok"} if item["block_type"] == "narrative" else {},
                }
                for item in blueprint["sections"]
            ]
        }
        state = {
            "run_id": "run-1",
            "case_id": "case-1",
            "current_case_skill_run_id": "csr-1",
            "review_types": ["medication_analysis_case_review"],
            "skill_meta_bundle": {
                "medication_analysis_case_review": {
                    "skill_id": "skill-1",
                    "output_object_types": ["review_artifact"],
                }
            },
            "skill_authoring_bundle": {
                "medication_analysis_case_review": {"artifact_blueprint": blueprint}
            },
            "patient_facts": {},
            "parsed_text": "测试病历文本",
        }
        with patch(
            "app.graph.nodes.generate_artifact_from_blueprint.get_llm_client",
            return_value=_FakeLLM(generated),
        ):
            result = generate_artifact_from_blueprint(state)
        outputs = result.get("platform_document_outputs") or []
        self.assertEqual(len(outputs), 1)
        self.assertEqual(outputs[0]["artifact_kind"], "inpatient_medication_record")
        self.assertFalse(outputs[0].get("error"))
        self.assertEqual(result["report"]["final_outcome"], "normal")
        content = outputs[0]["output"]
        self.assertEqual(content["_meta"]["source_case_skill_run_id"], "csr-1")
        self.assertEqual(len(content["sections"]), len(blueprint["sections"]))

    def test_linear_artifact_bundle_compiles_to_blueprint_shape(self):
        blueprint = BLUEPRINT_REGISTRY["inpatient_medication_record"]
        bundle = build_linear_artifact_authoring_bundle(
            blueprint=blueprint,
            template_parameters={
                "specialty_focus": "neurology",
                "attention_points": ["抗栓治疗", "肝肾功能"],
                "allow_section_toggle": True,
            },
        )

        self.assertEqual(bundle["builder_version"], "archetype_v1")
        self.assertEqual(bundle["archetype"], "linear_artifact")
        self.assertEqual(bundle["archetype_config"]["template_parameters"]["specialty_focus"], "neurology")

        compiled = compile_linear_artifact_blueprint(bundle)
        self.assertEqual(compiled["artifact_kind"], "inpatient_medication_record")
        self.assertEqual(compiled["builder_version"], "archetype_v1")
        self.assertEqual(compiled["archetype"], "linear_artifact")
        self.assertEqual(compiled["template_parameters"]["attention_points"], ["抗栓治疗", "肝肾功能"])
        self.assertEqual(len(compiled["sections"]), len(blueprint["sections"]))
        self.assertIn("重点关注：抗栓治疗、肝肾功能", compiled["sections"][0]["instructions"])
        self.assertIn("场景侧重：神经内科/卒中（neurology）", compiled["sections"][0]["instructions"])

    def test_decision_tree_bundle_compiles_to_blueprint_shape(self):
        bundle = build_decision_tree_authoring_bundle(template_id="ppi_sup_decision_tree_v1")

        self.assertEqual(bundle["builder_version"], "archetype_v1")
        self.assertEqual(bundle["archetype"], "decision_tree")
        self.assertEqual(bundle["artifact_kind"], "clinical_decision_tree_report")

        compiled = compile_decision_tree_blueprint(bundle)
        self.assertEqual(compiled["generation_strategy"], "decision_tree_deterministic")
        self.assertEqual(compiled["archetype"], "decision_tree")
        self.assertIn("decision_tree_config", compiled)
        self.assertEqual(compiled["sections"][0]["section_id"], "decision_summary")

    def test_weighted_scoring_bundle_compiles_to_blueprint_shape(self):
        bundle = build_weighted_scoring_authoring_bundle(template_id="centralized_procurement_weighted_scoring_v1")

        self.assertEqual(bundle["builder_version"], "archetype_v1")
        self.assertEqual(bundle["archetype"], "weighted_scoring")
        self.assertEqual(bundle["artifact_kind"], "drug_procurement_evaluation_report")

        compiled = compile_weighted_scoring_blueprint(bundle)
        self.assertEqual(compiled["generation_strategy"], "weighted_scoring_deterministic")
        self.assertEqual(compiled["archetype"], "weighted_scoring")
        self.assertIn("weighted_scoring_config", compiled)
        self.assertEqual(compiled["sections"][0]["section_id"], "scoring_summary")

    def test_weighted_scoring_config_rejects_fail_open_shapes(self):
        def _bundle() -> dict:
            return build_weighted_scoring_authoring_bundle(template_id="centralized_procurement_weighted_scoring_v1")

        cases: list[tuple[str, dict, str]] = []

        duplicate_parent = _bundle()
        duplicate_parent["archetype_config"]["indicators"][1]["id"] = "clinical_value"
        cases.append(("duplicate parent id", duplicate_parent, "weighted_scoring_indicator_ids_invalid"))

        weight_sum_mismatch = _bundle()
        weight_sum_mismatch["archetype_config"]["indicators"][0]["children"][0]["weight"] = 10
        cases.append(("weight sum mismatch", weight_sum_mismatch, "weighted_scoring_indicator_weights_sum_invalid"))

        duplicate_rubric_label = _bundle()
        levels = duplicate_rubric_label["archetype_config"]["indicators"][0]["children"][1]["scoring_rule"]["levels"]
        levels[1]["label"] = levels[0]["label"]
        cases.append(("duplicate rubric label", duplicate_rubric_label, "weighted_scoring_rubric_invalid"))

        missing_operator = _bundle()
        when = missing_operator["archetype_config"]["indicators"][2]["children"][1]["scoring_rule"]["rules"][0]["when"]
        when.pop("gte")
        cases.append(("missing conditional operator", missing_operator, "weighted_scoring_condition_operator_missing"))

        invalid_points = _bundle()
        invalid_points["archetype_config"]["indicators"][0]["children"][0]["scoring_rule"]["rules"][0]["points"] = 11
        cases.append(("points out of range", invalid_points, "weighted_scoring_points_invalid"))

        for name, bundle, expected in cases:
            with self.subTest(name=name):
                with self.assertRaises(ValueError) as raised:
                    compile_weighted_scoring_blueprint(bundle)
                self.assertIn(expected, str(raised.exception))

    def test_generate_artifact_accepts_decision_tree_authoring_bundle(self):
        bundle = build_decision_tree_authoring_bundle(template_id="ppi_sup_decision_tree_v1")
        state = {
            "run_id": "run-ppi",
            "case_id": "case-ppi",
            "current_case_skill_run_id": "csr-ppi",
            "review_types": ["medication_analysis_case_review"],
            "skill_meta_bundle": {
                "medication_analysis_case_review": {
                    "skill_id": "skill-ppi",
                    "output_object_types": ["review_artifact"],
                }
            },
            "skill_authoring_bundle": {
                "medication_analysis_case_review": bundle
            },
            "patient_facts": {},
            "parsed_text": "患者入住 ICU，感染性休克，予机械通气治疗，凝血功能异常，需评估 SUP 预防。",
        }

        result = generate_artifact_from_blueprint(state)

        outputs = result.get("platform_document_outputs") or []
        self.assertEqual(len(outputs), 1)
        self.assertEqual(outputs[0]["artifact_kind"], "clinical_decision_tree_report")
        self.assertFalse(outputs[0].get("error"))
        self.assertTrue(outputs[0].get("degraded"))
        self.assertEqual(result["report"]["final_outcome"], "insufficient_info")
        content = outputs[0]["output"]
        self.assertEqual(content["_meta"]["degraded_reason"], "decision_tree_keyword_scan_demo")
        summary = next(section for section in content["sections"] if section["section_id"] == "decision_summary")
        self.assertEqual(summary["data"]["outcome"], "建议考虑 PPI/SUP 预防")
        actions = next(section for section in content["sections"] if section["section_id"] == "recommended_actions")
        self.assertTrue(any("PPI" in item for item in actions["data"]["items"]))

    def test_generate_artifact_accepts_weighted_scoring_authoring_bundle(self):
        bundle = build_weighted_scoring_authoring_bundle(template_id="centralized_procurement_weighted_scoring_v1")
        state = {
            "run_id": "run-score",
            "case_id": "case-score",
            "current_case_skill_run_id": "csr-score",
            "review_types": ["medication_analysis_case_review"],
            "skill_meta_bundle": {
                "medication_analysis_case_review": {
                    "skill_id": "skill-score",
                    "output_object_types": ["review_artifact"],
                }
            },
            "skill_authoring_bundle": {"medication_analysis_case_review": bundle},
            "patient_facts": {
                "drug_profile": {
                    "consistency_evaluation_passed": True,
                    "safety": {"serious_adverse_reaction_signal": "未见明确严重风险信号"},
                    "special_population": {"risk_level": "老年/肝肾功能异常/妊娠等人群说明充分"},
                },
                "guideline": {"recommendation_level": "强推荐或一线选择"},
                "procurement": {"supply_stability_level": "近 12 月供应稳定"},
                "price": {"decrease_percent": 35},
            },
            "parsed_text": "",
        }

        result = generate_artifact_from_blueprint(state)

        outputs = result.get("platform_document_outputs") or []
        self.assertEqual(len(outputs), 1)
        self.assertEqual(outputs[0]["artifact_kind"], "drug_procurement_evaluation_report")
        self.assertFalse(outputs[0].get("error"))
        self.assertFalse(outputs[0].get("degraded"))
        content = outputs[0]["output"]
        summary = next(section for section in content["sections"] if section["section_id"] == "scoring_summary")
        self.assertEqual(summary["data"]["grade"], "优先纳入")
        self.assertEqual(summary["data"]["total_score"], "94.0")
        indicators = next(section for section in content["sections"] if section["section_id"] == "indicator_scores")
        self.assertTrue(all(row.get("indicator_id") for row in indicators["data"]["rows"]))

    def test_weighted_scoring_no_input_values_degrades_with_specific_copy(self):
        bundle = build_weighted_scoring_authoring_bundle(template_id="centralized_procurement_weighted_scoring_v1")
        state = {
            "run_id": "run-score",
            "case_id": "case-score",
            "current_case_skill_run_id": "csr-score",
            "review_types": ["medication_analysis_case_review"],
            "skill_meta_bundle": {
                "medication_analysis_case_review": {
                    "skill_id": "skill-score",
                    "output_object_types": ["review_artifact"],
                }
            },
            "skill_authoring_bundle": {"medication_analysis_case_review": bundle},
            "patient_facts": {},
            "parsed_text": "",
        }

        result = generate_artifact_from_blueprint(state)

        output = result["platform_document_outputs"][0]
        self.assertTrue(output["degraded"])
        self.assertIn("未提供可评分字段", result["report"]["overall_summary"])
        self.assertNotIn("本地保底", result["report"]["overall_summary"])
        content = output["output"]
        self.assertEqual(content["_meta"]["degraded_reason"], "weighted_scoring_no_input_values")
        warning_codes = {item.get("code") for item in content["_warnings"]}
        self.assertNotIn("weighted_scoring_no_input_values", warning_codes)
        summary = next(section for section in content["sections"] if section["section_id"] == "scoring_summary")
        self.assertEqual(summary["data"]["total_score"], "未评估")
        self.assertEqual(summary["data"]["grade"], "数据不足")

    def test_weighted_scoring_partial_text_scan_and_local_extension_warnings(self):
        bundle = build_weighted_scoring_authoring_bundle(template_id="centralized_procurement_weighted_scoring_v1")
        bundle["local_extensions"] = [{"id": "hospital_bonus", "content": {"bonus": 5}}]
        state = {
            "run_id": "run-score",
            "case_id": "case-score",
            "current_case_skill_run_id": "csr-score",
            "review_types": ["medication_analysis_case_review"],
            "skill_meta_bundle": {
                "medication_analysis_case_review": {
                    "skill_id": "skill-score",
                    "output_object_types": ["review_artifact"],
                }
            },
            "skill_authoring_bundle": {"medication_analysis_case_review": bundle},
            "patient_facts": {"price": {"decrease_percent": 35}},
            "parsed_text": "指南强推荐作为一线选择。",
        }

        result = generate_artifact_from_blueprint(state)

        content = result["platform_document_outputs"][0]["output"]
        warning_codes = {item.get("code") for item in content["_warnings"]}
        self.assertIn("weighted_scoring_partial_input_values", warning_codes)
        self.assertIn("weighted_scoring_text_scan_requires_review", warning_codes)
        self.assertIn("weighted_scoring_local_extensions_ignored", warning_codes)

    def _decision_tree_state(self, parsed_text: str, patient_facts: dict | None = None) -> dict:
        return {
            "run_id": "run-ppi",
            "case_id": "case-ppi",
            "current_case_skill_run_id": "csr-ppi",
            "review_types": ["medication_analysis_case_review"],
            "skill_meta_bundle": {
                "medication_analysis_case_review": {
                    "skill_id": "skill-ppi",
                    "output_object_types": ["review_artifact"],
                }
            },
            "skill_authoring_bundle": {
                "medication_analysis_case_review": build_decision_tree_authoring_bundle(
                    template_id="ppi_sup_decision_tree_v1"
                )
            },
            "patient_facts": patient_facts or {},
            "parsed_text": parsed_text,
        }

    def test_decision_tree_negated_text_does_not_trigger_active_bleeding(self):
        result = generate_artifact_from_blueprint(
            self._decision_tree_state("患者无活动性消化道出血，无机械通气，无凝血异常，未进入ICU。")
        )

        output = (result.get("platform_document_outputs") or [])[0]
        content = output["output"]
        summary = next(section for section in content["sections"] if section["section_id"] == "decision_summary")
        criteria = next(section for section in content["sections"] if section["section_id"] == "criteria_results")
        self.assertEqual(summary["data"]["outcome"], "暂不支持常规预防性 PPI")
        self.assertNotEqual(summary["data"]["matched_branch"], "已出现消化道出血相关信息")
        self.assertTrue(all(row["result"] == "未命中" for row in criteria["data"]["rows"]))
        self.assertTrue(output.get("degraded"))
        self.assertEqual(result["report"]["final_outcome"], "insufficient_info")

    def test_decision_tree_suffix_negation_does_not_trigger_active_bleeding(self):
        result = generate_artifact_from_blueprint(
            self._decision_tree_state("查体提示消化道出血阴性，凝血功能异常否认，机械通气阴性。")
        )

        content = (result.get("platform_document_outputs") or [])[0]["output"]
        summary = next(section for section in content["sections"] if section["section_id"] == "decision_summary")
        criteria = next(section for section in content["sections"] if section["section_id"] == "criteria_results")
        self.assertNotEqual(summary["data"]["matched_branch"], "已出现消化道出血相关信息")
        self.assertTrue(all(row["result"] == "未命中" for row in criteria["data"]["rows"]))

    def test_decision_tree_uncertain_negation_preserved_as_positive(self):
        result = generate_artifact_from_blueprint(self._decision_tree_state("不能排除消化道出血，需进一步评估。"))

        content = (result.get("platform_document_outputs") or [])[0]["output"]
        summary = next(section for section in content["sections"] if section["section_id"] == "decision_summary")
        self.assertEqual(summary["data"]["matched_branch"], "已出现消化道出血相关信息")
        self.assertEqual(summary["data"]["outcome"], "需要治疗性评估")

    def test_decision_tree_empty_text_is_degraded_insufficient_info(self):
        result = generate_artifact_from_blueprint(self._decision_tree_state(""))

        output = (result.get("platform_document_outputs") or [])[0]
        content = output["output"]
        summary = next(section for section in content["sections"] if section["section_id"] == "decision_summary")
        self.assertTrue(output.get("degraded"))
        self.assertEqual(content["_meta"]["degraded_reason"], "decision_tree_no_parsed_text")
        self.assertEqual(summary["data"]["outcome"], "信息不足，无法判断 PPI/SUP 适应证")
        self.assertEqual(result["report"]["final_outcome"], "insufficient_info")

    def test_decision_tree_active_bleeding_takes_priority_over_ppi_branch(self):
        result = generate_artifact_from_blueprint(
            self._decision_tree_state("患者有活动性消化道出血，同时机械通气并存在凝血功能异常。")
        )

        content = (result.get("platform_document_outputs") or [])[0]["output"]
        summary = next(section for section in content["sections"] if section["section_id"] == "decision_summary")
        self.assertEqual(summary["data"]["matched_branch"], "已出现消化道出血相关信息")
        self.assertEqual(summary["data"]["outcome"], "需要治疗性评估")

    def test_decision_tree_single_major_factor_meets_ppi_threshold(self):
        result = generate_artifact_from_blueprint(self._decision_tree_state("患者机械通气治疗，需评估 SUP 预防。"))

        content = (result.get("platform_document_outputs") or [])[0]["output"]
        summary = next(section for section in content["sections"] if section["section_id"] == "decision_summary")
        self.assertEqual(summary["data"]["outcome"], "建议考虑 PPI/SUP 预防")

    def test_decision_tree_single_minor_factor_does_not_meet_ppi_threshold(self):
        result = generate_artifact_from_blueprint(self._decision_tree_state("患者入住 ICU，需评估 SUP 预防。"))

        content = (result.get("platform_document_outputs") or [])[0]["output"]
        summary = next(section for section in content["sections"] if section["section_id"] == "decision_summary")
        self.assertEqual(summary["data"]["outcome"], "暂不支持常规预防性 PPI")
        self.assertEqual(summary["data"]["matched_groups"], "未达到聚合阈值")

    def test_decision_tree_two_minor_factors_meet_ppi_threshold(self):
        result = generate_artifact_from_blueprint(self._decision_tree_state("患者入住 ICU，并使用大剂量激素治疗。"))

        content = (result.get("platform_document_outputs") or [])[0]["output"]
        summary = next(section for section in content["sections"] if section["section_id"] == "decision_summary")
        self.assertEqual(summary["data"]["outcome"], "建议考虑 PPI/SUP 预防")
        self.assertIn("SUP 次要危险因素", summary["data"]["matched_groups"])

    def test_decision_tree_structured_signal_bypasses_no_parsed_text_degrade(self):
        result = generate_artifact_from_blueprint(
            self._decision_tree_state(
                "",
                patient_facts={"clinical_flags": {"mechanical_ventilation": True}},
            )
        )

        output = (result.get("platform_document_outputs") or [])[0]
        content = output["output"]
        summary = next(section for section in content["sections"] if section["section_id"] == "decision_summary")
        self.assertEqual(content["_meta"]["degraded_reason"], "decision_tree_keyword_scan_demo")
        self.assertEqual(summary["data"]["outcome"], "建议考虑 PPI/SUP 预防")

    def test_decision_tree_id_collision_rejected(self):
        bundle = build_decision_tree_authoring_bundle(template_id="ppi_sup_decision_tree_v1")
        bundle["archetype_config"]["evidence_groups"][0]["id"] = "active_gi_bleeding"

        with self.assertRaises(ValueError) as raised:
            compile_decision_tree_blueprint(bundle)
        self.assertIn("decision_tree_id_collision", str(raised.exception))

    def test_chat_draft_derives_linear_artifact_template_parameters(self):
        blueprint = BLUEPRINT_REGISTRY["inpatient_medication_record"]
        draft = derive_chat_draft_skill_payload(
            conversation_text="我想做一个脑卒中住院药历，重点看抗栓治疗、肝肾功能、出院带药和随访。",
            blueprint=blueprint,
        )

        self.assertEqual(draft["name"], "脑卒中住院药历生成")
        params = draft["template_parameters"]
        self.assertEqual(params["specialty_focus"], "neurology")
        self.assertIn("肝肾功能", params["attention_points"])
        self.assertIn("出院带药与随访", params["attention_points"])

    def test_chat_draft_explicit_attention_points_merge_with_inferred_points(self):
        blueprint = BLUEPRINT_REGISTRY["inpatient_medication_record"]
        draft = derive_chat_draft_skill_payload(
            conversation_text="心衰患者住院药历，需要关注剂量调整和监测计划。",
            blueprint=blueprint,
            template_parameters={"attention_points": ["药物相互作用"]},
        )

        params = draft["template_parameters"]
        self.assertEqual(params["specialty_focus"], "cardiology")
        self.assertEqual(params["attention_points"][0], "药物相互作用")
        self.assertIn("用药调整建议", params["attention_points"])

    def _assert_chat_draft_route_rejects(self, body, *, status_code: int, code: str):
        async def _run():
            return await create_skill_from_chat_draft(
                _FakeRequest(body),
                conn=None,
                current_user=CurrentUser(
                    user_id="admin",
                    role="admin",
                    display_name="admin",
                    auth_method="test",
                    access_profile="standard",
                    is_clinical_reviewer=True,
                ),
            )

        with self.assertRaises(HTTPException) as raised:
            asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, status_code)
        detail = raised.exception.detail
        self.assertIsInstance(detail, dict)
        self.assertEqual(detail.get("code"), code)

    def test_chat_draft_route_rejects_non_object_body(self):
        self._assert_chat_draft_route_rejects(
            [],
            status_code=400,
            code="invalid_body",
        )

    def test_chat_draft_route_rejects_forbidden_fields(self):
        self._assert_chat_draft_route_rejects(
            {"conversation_text": "创建住院药历", "status": "published"},
            status_code=400,
            code="unsupported_field",
        )

    def test_chat_draft_route_rejects_non_inpatient_artifact_kind(self):
        self._assert_chat_draft_route_rejects(
            {"conversation_text": "创建用药点评报告", "target_artifact_kind": "medication_review_report"},
            status_code=400,
            code="unsupported_chat_draft_artifact_kind",
        )

    def test_chat_draft_route_rejects_empty_conversation_text(self):
        self._assert_chat_draft_route_rejects(
            {"conversation_text": "   "},
            status_code=400,
            code="chat_draft_text_required",
        )

    def test_chat_draft_route_rejects_empty_string_conversation_text_with_required_code(self):
        self._assert_chat_draft_route_rejects(
            {"conversation_text": ""},
            status_code=400,
            code="chat_draft_text_required",
        )

    def test_chat_draft_route_rejects_missing_conversation_text_with_required_code(self):
        self._assert_chat_draft_route_rejects(
            {},
            status_code=400,
            code="chat_draft_text_required",
        )

    def test_chat_draft_route_rejects_too_long_conversation_text(self):
        self._assert_chat_draft_route_rejects(
            {"conversation_text": "x" * (CHAT_DRAFT_MAX_LENGTH + 1)},
            status_code=400,
            code="chat_draft_text_too_long",
        )

    def test_chat_draft_authoring_bundle_records_derivation_method(self):
        from app.api.v1.skills_from_blueprint import _persist_linear_artifact_skill

        captured: list[tuple[str, tuple]] = []

        def _fake_execute(_conn, sql, params=()):
            captured.append((sql, params))

        with patch("app.api.v1.skills_from_blueprint.execute", side_effect=_fake_execute), patch(
            "app.api.v1.skills_from_blueprint.fetch_one",
            return_value=None,
        ):
            result = _persist_linear_artifact_skill(
                conn=object(),
                current_user=CurrentUser(
                    user_id="admin",
                    role="admin",
                    display_name="admin",
                    auth_method="test",
                    access_profile="standard",
                    is_clinical_reviewer=True,
                ),
                artifact_kind="inpatient_medication_record",
                blueprint=BLUEPRINT_REGISTRY["inpatient_medication_record"],
                name="住院药历生成",
                description="desc",
                template_parameters={},
                authoring_source="chat_solidified_linear_artifact_v1",
                logic_notes="notes",
                release_note="release",
                derivation_method={"method": "keyword_heuristic", "builder": "chat_solidified_v1"},
            )

        self.assertEqual(result["status"], "published")
        version_insert = next(item for item in captured if "INSERT INTO skill_versions" in item[0])
        authoring_bundle_json = version_insert[1][12]
        authoring_bundle = json.loads(authoring_bundle_json)
        extension = next(item for item in authoring_bundle["local_extensions"] if item["id"] == "derivation_method")
        self.assertEqual(extension["content"]["method"], "keyword_heuristic")
        self.assertEqual(extension["content"]["builder"], "chat_solidified_v1")

    def test_decision_tree_template_route_creates_published_skill(self):
        captured: list[tuple[str, tuple]] = []

        def _fake_execute(_conn, sql, params=()):
            captured.append((sql, params))

        async def _run():
            return await create_skill_from_decision_tree_template(
                _FakeRequest({"template_id": "ppi_sup_decision_tree_v1"}),
                conn=object(),
                current_user=CurrentUser(
                    user_id="admin",
                    role="admin",
                    display_name="admin",
                    auth_method="test",
                    access_profile="standard",
                    is_clinical_reviewer=True,
                ),
            )

        with patch("app.api.v1.skills_from_blueprint.execute", side_effect=_fake_execute), patch(
            "app.api.v1.skills_from_blueprint.fetch_one",
            return_value=None,
        ):
            result = asyncio.run(_run())

        self.assertEqual(result["data"]["status"], "published")
        self.assertEqual(result["data"]["archetype"], "decision_tree")
        version_insert = next(item for item in captured if "INSERT INTO skill_versions" in item[0])
        authoring_bundle = json.loads(version_insert[1][12])
        self.assertEqual(authoring_bundle["archetype"], "decision_tree")
        self.assertEqual(authoring_bundle["source_template"]["template_id"], "ppi_sup_decision_tree_v1")

    def test_decision_tree_template_route_rejects_forbidden_fields(self):
        async def _run():
            return await create_skill_from_decision_tree_template(
                _FakeRequest({"template_id": "ppi_sup_decision_tree_v1", "status": "published"}),
                conn=None,
                current_user=CurrentUser(
                    user_id="admin",
                    role="admin",
                    display_name="admin",
                    auth_method="test",
                    access_profile="standard",
                    is_clinical_reviewer=True,
                ),
            )

        with self.assertRaises(HTTPException) as raised:
            asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(raised.exception.detail.get("code"), "unsupported_field")

    def test_decision_tree_template_route_rejects_unknown_template(self):
        async def _run():
            return await create_skill_from_decision_tree_template(
                _FakeRequest({"template_id": "unknown_tree"}),
                conn=None,
                current_user=CurrentUser(
                    user_id="admin",
                    role="admin",
                    display_name="admin",
                    auth_method="test",
                    access_profile="standard",
                    is_clinical_reviewer=True,
                ),
            )

        with self.assertRaises(HTTPException) as raised:
            asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(raised.exception.detail.get("code"), "unsupported_decision_tree_template:unknown_tree")

    def test_weighted_scoring_template_route_creates_published_skill(self):
        captured: list[tuple[str, tuple]] = []

        def _fake_execute(_conn, sql, params=()):
            captured.append((sql, params))

        async def _run():
            return await create_skill_from_weighted_scoring_template(
                _FakeRequest({"template_id": "centralized_procurement_weighted_scoring_v1"}),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch("app.api.v1.skills_from_blueprint.execute", side_effect=_fake_execute), patch(
            "app.api.v1.skills_from_blueprint.fetch_one",
            return_value=None,
        ):
            result = asyncio.run(_run())

        self.assertEqual(result["data"]["status"], "published")
        self.assertEqual(result["data"]["archetype"], "weighted_scoring")
        version_insert = next(item for item in captured if "INSERT INTO skill_versions" in item[0])
        authoring_bundle = json.loads(version_insert[1][12])
        self.assertEqual(authoring_bundle["archetype"], "weighted_scoring")
        self.assertEqual(authoring_bundle["source_template"]["template_id"], "centralized_procurement_weighted_scoring_v1")

    def test_weighted_scoring_template_route_rejects_forbidden_fields(self):
        async def _run():
            return await create_skill_from_weighted_scoring_template(
                _FakeRequest({"template_id": "centralized_procurement_weighted_scoring_v1", "status": "published"}),
                conn=None,
                current_user=self._admin_user(),
            )

        with self.assertRaises(HTTPException) as raised:
            asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(raised.exception.detail.get("code"), "unsupported_field")

    def test_weighted_scoring_template_route_rejects_unknown_template(self):
        async def _run():
            return await create_skill_from_weighted_scoring_template(
                _FakeRequest({"template_id": "unknown_scoring"}),
                conn=None,
                current_user=self._admin_user(),
            )

        with self.assertRaises(HTTPException) as raised:
            asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(raised.exception.detail.get("code"), "unsupported_weighted_scoring_template:unknown_scoring")

    def test_regression_suite_route_saves_and_lists_cases(self):
        captured: list[tuple[str, tuple]] = []

        def _fake_execute(_conn, sql, params=()):
            captured.append((sql, params))

        async def _save():
            return await save_regression_suite(
                "skill-ppi",
                _FakeRequest(
                    {
                        "suite_name": "PPI smoke",
                        "archetype": "decision_tree",
                        "is_default": True,
                        "cases": [
                            {
                                "name": "ventilation",
                                "parsed_text": "患者机械通气治疗。",
                                "expected": {"outcome": "建议考虑 PPI/SUP 预防"},
                            }
                        ],
                    }
                ),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch("app.api.v1.skills.fetch_one", side_effect=[self._decision_tree_base_row(), None]), patch(
            "app.api.v1.skills.execute",
            side_effect=_fake_execute,
        ):
            saved = asyncio.run(_save())

        self.assertEqual(saved["data"]["archetype"], "decision_tree")
        self.assertEqual(saved["data"]["cases"][0]["name"], "ventilation")
        self.assertTrue(saved["data"]["is_default"])
        self.assertIn("UPDATE skill_regression_suites", captured[0][0])
        insert = next(item for item in captured if "INSERT INTO skill_regression_suites" in item[0])
        self.assertEqual(insert[1][3], "PPI smoke")
        self.assertIs(insert[1][5], True)

        fetch_all_calls: list[tuple[str, tuple]] = []

        def _fake_fetch_all(_conn, sql, params=()):
            fetch_all_calls.append((sql, params))
            return [
                {
                    "suite_id": "suite-1",
                    "skill_id": "skill-ppi",
                    "archetype": "decision_tree",
                    "suite_name": "PPI smoke",
                    "cases_json": json.dumps(saved["data"]["cases"], ensure_ascii=False),
                    "is_default": True,
                    "created_by": "admin",
                    "updated_by": "admin",
                    "created_at": "now",
                    "updated_at": "now",
                }
            ]

        with patch("app.api.v1.skills.fetch_all", side_effect=_fake_fetch_all):
            listed = list_regression_suites("skill-ppi", archetype="decision_tree", conn=object(), current_user=self._admin_user())
        self.assertEqual(listed["data"][0]["suite_name"], "PPI smoke")
        self.assertTrue(listed["data"][0]["is_default"])
        self.assertIn("ORDER BY is_default DESC", fetch_all_calls[0][0])
        self.assertEqual(fetch_all_calls[0][1], ("skill-ppi", "decision_tree"))

    def test_regression_suite_route_rejects_duplicate_name_before_insert(self):
        captured: list[tuple[str, tuple]] = []

        async def _run():
            return await save_regression_suite(
                "skill-ppi",
                _FakeRequest(
                    {
                        "suite_name": "PPI smoke",
                        "archetype": "decision_tree",
                        "cases": [{"name": "case", "parsed_text": "患者机械通气治疗。", "expected": {"outcome": "建议考虑 PPI/SUP 预防"}}],
                    }
                ),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch(
            "app.api.v1.skills.fetch_one",
            side_effect=[self._decision_tree_base_row(), {"suite_id": "existing-suite"}],
        ), patch("app.api.v1.skills.execute", side_effect=lambda _conn, sql, params=(): captured.append((sql, params))):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.detail.get("code"), "regression_suite_name_conflict")
        self.assertFalse(captured)

    def test_regression_suite_route_filters_and_rejects_unsupported_archetype(self):
        with self.assertRaises(HTTPException) as raised:
            list_regression_suites("skill-ppi", archetype="linear_artifact", conn=object(), current_user=self._admin_user())
        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(raised.exception.detail.get("code"), "unsupported_regression_suite_archetype")

    def test_regression_suite_route_deletes_only_bound_skill_suite(self):
        captured: list[tuple[str, tuple]] = []

        def _fake_execute(_conn, sql, params=()):
            captured.append((sql, params))

        with patch(
            "app.api.v1.skills.fetch_one",
            return_value={"suite_id": "suite-1", "skill_id": "skill-ppi", "archetype": "decision_tree", "cases_json": "[]"},
        ), patch("app.api.v1.skills.execute", side_effect=_fake_execute):
            result = delete_regression_suite("skill-ppi", "suite-1", conn=object(), current_user=self._admin_user())
        self.assertTrue(result["data"]["deleted"])
        self.assertEqual(len(captured), 1)
        self.assertIn("DELETE FROM skill_regression_suites", captured[0][0])
        self.assertEqual(captured[0][1], ("skill-ppi", "suite-1"))

        captured.clear()
        with patch("app.api.v1.skills.fetch_one", return_value=None), patch(
            "app.api.v1.skills.execute",
            side_effect=_fake_execute,
        ):
            with self.assertRaises(HTTPException) as raised:
                delete_regression_suite("other-skill", "suite-1", conn=object(), current_user=self._admin_user())
        self.assertEqual(raised.exception.status_code, 404)
        self.assertEqual(raised.exception.detail.get("code"), "regression_suite_not_found")
        self.assertFalse(captured)

    def test_regression_suite_route_updates_cases_name_and_default(self):
        captured: list[tuple[str, tuple]] = []
        suite_row = {
            "suite_id": "suite-1",
            "skill_id": "skill-ppi",
            "archetype": "decision_tree",
            "suite_name": "Old smoke",
            "cases_json": json.dumps(
                [{"name": "old", "parsed_text": "旧病例", "expected": {"outcome": "旧"}}],
                ensure_ascii=False,
            ),
            "is_default": False,
            "created_by": "admin",
            "created_at": "created",
        }

        def _fake_execute(_conn, sql, params=()):
            captured.append((sql, params))

        async def _run():
            return await update_regression_suite(
                "skill-ppi",
                "suite-1",
                _FakeRequest(
                    {
                        "suite_name": "New smoke",
                        "is_default": True,
                        "cases": [
                            {
                                "name": "new",
                                "parsed_text": "患者机械通气治疗。",
                                "expected": {"outcome": "建议考虑 PPI/SUP 预防"},
                            }
                        ],
                    }
                ),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch("app.api.v1.skills.fetch_one", side_effect=[suite_row, None]), patch(
            "app.api.v1.skills.execute",
            side_effect=_fake_execute,
        ):
            result = asyncio.run(_run())

        self.assertEqual(result["data"]["suite_name"], "New smoke")
        self.assertEqual(result["data"]["cases"][0]["name"], "new")
        self.assertTrue(result["data"]["is_default"])
        self.assertIn("UPDATE skill_regression_suites", captured[0][0])
        self.assertIn("UPDATE skill_regression_suites", captured[1][0])
        self.assertEqual(captured[1][1][0], "New smoke")

    def test_regression_suite_update_route_rejects_empty_and_forbidden_body(self):
        async def _empty():
            return await update_regression_suite(
                "skill-ppi",
                "suite-1",
                _FakeRequest({}),
                conn=object(),
                current_user=self._admin_user(),
            )

        with self.assertRaises(HTTPException) as raised:
            asyncio.run(_empty())
        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(raised.exception.detail.get("code"), "regression_suite_update_no_changes")

        async def _forbidden():
            return await update_regression_suite(
                "skill-ppi",
                "suite-1",
                _FakeRequest({"archetype": "weighted_scoring"}),
                conn=object(),
                current_user=self._admin_user(),
            )

        with self.assertRaises(HTTPException) as raised:
            asyncio.run(_forbidden())
        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(raised.exception.detail.get("code"), "unsupported_field")

    def test_regression_suite_update_route_rejects_invalid_cases_without_execute(self):
        captured: list[tuple[str, tuple]] = []
        suite_row = {
            "suite_id": "suite-1",
            "skill_id": "skill-ppi",
            "archetype": "decision_tree",
            "suite_name": "Smoke",
            "cases_json": "[]",
            "is_default": False,
        }

        async def _run():
            return await update_regression_suite(
                "skill-ppi",
                "suite-1",
                _FakeRequest({"cases": [{"name": "bad", "expected": {"outcome": "x", "data_path": "evil"}}]}),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch("app.api.v1.skills.fetch_one", return_value=suite_row), patch(
            "app.api.v1.skills.execute",
            side_effect=lambda _conn, sql, params=(): captured.append((sql, params)),
        ):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, 422)
        self.assertEqual(raised.exception.detail.get("code"), "invalid_regression_suite_cases")
        self.assertFalse(captured)

    def test_regression_suite_update_route_rejects_duplicate_name_without_execute(self):
        captured: list[tuple[str, tuple]] = []
        suite_row = {
            "suite_id": "suite-1",
            "skill_id": "skill-ppi",
            "archetype": "decision_tree",
            "suite_name": "Old",
            "cases_json": "[]",
            "is_default": False,
        }

        async def _run():
            return await update_regression_suite(
                "skill-ppi",
                "suite-1",
                _FakeRequest({"suite_name": "Existing"}),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch("app.api.v1.skills.fetch_one", side_effect=[suite_row, {"suite_id": "suite-2"}]), patch(
            "app.api.v1.skills.execute",
            side_effect=lambda _conn, sql, params=(): captured.append((sql, params)),
        ):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.detail.get("code"), "regression_suite_name_conflict")
        self.assertFalse(captured)

    def test_regression_suite_update_route_can_rename_or_toggle_default_without_cases(self):
        suite_row = {
            "suite_id": "suite-1",
            "skill_id": "skill-ppi",
            "archetype": "decision_tree",
            "suite_name": "Old",
            "cases_json": json.dumps(
                [{"name": "kept", "parsed_text": "患者机械通气治疗。", "expected": {"outcome": "建议考虑 PPI/SUP 预防"}}],
                ensure_ascii=False,
            ),
            "is_default": True,
            "created_by": "admin",
            "created_at": "created",
        }

        async def _rename():
            return await update_regression_suite(
                "skill-ppi",
                "suite-1",
                _FakeRequest({"suite_name": "Renamed"}),
                conn=object(),
                current_user=self._admin_user(),
            )

        captured: list[tuple[str, tuple]] = []
        with patch("app.api.v1.skills.fetch_one", side_effect=[suite_row, None]), patch(
            "app.api.v1.skills.execute",
            side_effect=lambda _conn, sql, params=(): captured.append((sql, params)),
        ):
            result = asyncio.run(_rename())
        self.assertEqual(result["data"]["suite_name"], "Renamed")
        self.assertEqual(result["data"]["cases"][0]["name"], "kept")
        self.assertEqual(len(captured), 1)

        async def _unset_default():
            return await update_regression_suite(
                "skill-ppi",
                "suite-1",
                _FakeRequest({"is_default": False}),
                conn=object(),
                current_user=self._admin_user(),
            )

        captured.clear()
        with patch("app.api.v1.skills.fetch_one", return_value=suite_row), patch(
            "app.api.v1.skills.execute",
            side_effect=lambda _conn, sql, params=(): captured.append((sql, params)),
        ):
            result = asyncio.run(_unset_default())
        self.assertFalse(result["data"]["is_default"])
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0][1][2], False)

    def test_regression_suite_update_route_sets_default_with_clear_transition(self):
        suite_row = {
            "suite_id": "suite-1",
            "skill_id": "skill-ppi",
            "archetype": "decision_tree",
            "suite_name": "Smoke",
            "cases_json": json.dumps(
                [{"name": "kept", "parsed_text": "患者机械通气治疗。", "expected": {"outcome": "建议考虑 PPI/SUP 预防"}}],
                ensure_ascii=False,
            ),
            "is_default": False,
            "created_by": "admin",
            "created_at": "created",
        }

        async def _set_default():
            return await update_regression_suite(
                "skill-ppi",
                "suite-1",
                _FakeRequest({"is_default": True}),
                conn=object(),
                current_user=self._admin_user(),
            )

        captured: list[tuple[str, tuple]] = []
        with patch("app.api.v1.skills.fetch_one", return_value=suite_row), patch(
            "app.api.v1.skills.execute",
            side_effect=lambda _conn, sql, params=(): captured.append((sql, params)),
        ):
            result = asyncio.run(_set_default())
        self.assertTrue(result["data"]["is_default"])
        self.assertEqual(len(captured), 2)
        self.assertIn("SET is_default = FALSE", captured[0][0])
        self.assertEqual(captured[0][1], ("skill-ppi", "decision_tree"))
        self.assertTrue(captured[1][1][2])

    def test_regression_suite_constraint_error_prefers_pg_constraint_name(self):
        class _Diag:
            constraint_name = "uq_skill_regression_suites_name_ci"

        class _UniqueViolation(Exception):
            diag = _Diag()

            def __str__(self):
                return "duplicate key value violates unique constraint"

        with self.assertRaises(HTTPException) as raised:
            _raise_regression_suite_constraint_error(_UniqueViolation(), suite_name="Smoke")
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.detail.get("code"), "regression_suite_name_conflict")
        self.assertEqual(raised.exception.detail.get("suite_name"), "Smoke")

    def test_regression_suite_update_route_rejects_missing_suite_without_execute(self):
        captured: list[tuple[str, tuple]] = []

        async def _run():
            return await update_regression_suite(
                "skill-ppi",
                "missing-suite",
                _FakeRequest({"is_default": True}),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch("app.api.v1.skills.fetch_one", return_value=None), patch(
            "app.api.v1.skills.execute",
            side_effect=lambda _conn, sql, params=(): captured.append((sql, params)),
        ):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, 404)
        self.assertEqual(raised.exception.detail.get("code"), "regression_suite_not_found")
        self.assertFalse(captured)

    def test_regression_suite_update_route_rejects_too_many_cases_before_fetch(self):
        captured: list[tuple[str, tuple]] = []

        async def _run():
            return await update_regression_suite(
                "skill-ppi",
                "suite-1",
                _FakeRequest(
                    {
                        "cases": [
                            {"name": f"case-{index}", "parsed_text": "患者机械通气治疗。"}
                            for index in range(21)
                        ]
                    }
                ),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch("app.api.v1.skills.fetch_one", return_value={"suite_id": "suite-1"}), patch(
            "app.api.v1.skills.execute",
            side_effect=lambda _conn, sql, params=(): captured.append((sql, params)),
        ):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, 422)
        self.assertEqual(raised.exception.detail.get("code"), "invalid_regression_suite_request")
        self.assertFalse(captured)

    def test_regression_suite_update_route_rejects_blank_suite_name_without_execute(self):
        captured: list[tuple[str, tuple]] = []
        suite_row = {
            "suite_id": "suite-1",
            "skill_id": "skill-ppi",
            "archetype": "decision_tree",
            "suite_name": "Old",
            "cases_json": "[]",
            "is_default": False,
        }

        async def _run():
            return await update_regression_suite(
                "skill-ppi",
                "suite-1",
                _FakeRequest({"suite_name": "   "}),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch("app.api.v1.skills.fetch_one", return_value=suite_row), patch(
            "app.api.v1.skills.execute",
            side_effect=lambda _conn, sql, params=(): captured.append((sql, params)),
        ):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, 422)
        self.assertEqual(raised.exception.detail.get("code"), "regression_suite_name_required")
        self.assertFalse(captured)

    def test_regression_suite_route_rejects_archetype_skill_mismatch(self):
        async def _run():
            return await save_regression_suite(
                "skill-ppi",
                _FakeRequest(
                    {
                        "suite_name": "wrong archetype",
                        "archetype": "weighted_scoring",
                        "cases": [{"name": "weighted case", "values": {}, "expected": {"grade": "数据不足"}}],
                    }
                ),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch("app.api.v1.skills.fetch_one", return_value=self._decision_tree_base_row()):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(raised.exception.detail.get("code"), "regression_suite_archetype_skill_mismatch")

    def test_regression_suite_route_rejects_skill_without_published_version(self):
        async def _run():
            return await save_regression_suite(
                "skill-draft-only",
                _FakeRequest(
                    {
                        "suite_name": "draft only",
                        "archetype": "decision_tree",
                        "cases": [{"name": "case", "parsed_text": "患者机械通气治疗。", "expected": {"outcome": "建议考虑 PPI/SUP 预防"}}],
                    }
                ),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch(
            "app.api.v1.skills.fetch_one",
            side_effect=[None, {"skill_id": "skill-draft-only"}],
        ):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(raised.exception.detail.get("code"), "skill_no_published_version")

    def test_regression_suite_route_rejects_missing_skill(self):
        async def _run():
            return await save_regression_suite(
                "missing-skill",
                _FakeRequest(
                    {
                        "suite_name": "missing skill",
                        "archetype": "decision_tree",
                        "cases": [{"name": "case", "parsed_text": "患者机械通气治疗。", "expected": {"outcome": "建议考虑 PPI/SUP 预防"}}],
                    }
                ),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch("app.api.v1.skills.fetch_one", side_effect=[None, None]):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, 404)
        self.assertEqual(raised.exception.detail.get("code"), "skill_not_found")

    def test_regression_suite_route_rejects_invalid_cases(self):
        async def _run():
            return await save_regression_suite(
                "skill-ppi",
                _FakeRequest(
                    {
                        "suite_name": "bad",
                        "archetype": "decision_tree",
                        "cases": [{"name": "nested", "expected": {"outcome": "x", "data_path": "evil"}}],
                    }
                ),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch("app.api.v1.skills.fetch_one", return_value={"skill_id": "skill-ppi"}):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, 422)
        self.assertEqual(raised.exception.detail.get("code"), "invalid_regression_suite_cases")

    def _decision_tree_base_row(self, bundle: dict | None = None) -> dict:
        return {
            "skill_version_id": "base-version",
            "skill_id": "skill-ppi",
            "skill_name": "PPI/SUP 决策树",
            "skill_status": "published",
            "skill_archived_at": None,
            "clinical_intent": "PPI/SUP 决策树",
            "skill_config_json": "{}",
            "reasoning_schema_json": "{}",
            "authoring_bundle_json": json.dumps(
                bundle or build_decision_tree_authoring_bundle(template_id="ppi_sup_decision_tree_v1"),
                ensure_ascii=False,
            ),
        }

    def _weighted_scoring_base_row(self, bundle: dict | None = None) -> dict:
        row = self._decision_tree_base_row(
            bundle or build_weighted_scoring_authoring_bundle(template_id="centralized_procurement_weighted_scoring_v1")
        )
        row["skill_id"] = "skill-score"
        row["skill_name"] = "集采药品综合评价评分"
        return row

    def _skill_builder_fetch_one(
        self,
        *,
        base_row: dict,
        skill_id: str,
        suite_row: dict | None = None,
        target_row: dict | None = None,
        current_published_version_id: str = "base-version",
        skill_status: str = "published",
        skill_archived_at: str | None = None,
        name_conflict_row: dict | None = None,
    ):
        def _fake_fetch_one(_conn, sql, params=()):
            compact = " ".join(str(sql).split())
            if "LOWER(suite_name) = LOWER(%s)" in compact:
                return name_conflict_row
            if "FROM skill_regression_suites" in compact and "WHERE skill_id = %s AND suite_id = %s" in compact:
                if suite_row is None:
                    raise AssertionError("Unexpected _load_regression_suite call without suite_row fixture")
                return suite_row
            if "FROM skill_versions sv" in compact and "JOIN skills s ON s.skill_id = sv.skill_id" in compact:
                version_id = str(params[1]) if len(params) > 1 else ""
                if target_row is not None and version_id == str(target_row.get("skill_version_id") or ""):
                    return target_row
                return base_row
            if "SELECT skill_id, status, archived_at FROM skills" in compact:
                return {"skill_id": skill_id, "status": skill_status, "archived_at": skill_archived_at}
            if "SELECT skill_version_id FROM skill_versions" in compact and "is_published = 1" in compact:
                return {"skill_version_id": current_published_version_id}
            if compact == "SELECT skill_id FROM skills WHERE skill_id = %s":
                return {"skill_id": skill_id}
            raise AssertionError(f"Unexpected fetch_one SQL in skill-builder acceptance test: {compact}")

        return _fake_fetch_one

    def _admin_user(self) -> CurrentUser:
        return CurrentUser(
            user_id="admin",
            role="admin",
            display_name="admin",
            auth_method="test",
            access_profile="standard",
            is_clinical_reviewer=True,
        )

    def _preview_decision_tree(self, body: dict, *, base_row: dict | None = None) -> dict:
        captured: list[tuple[str, tuple]] = []

        def _fake_execute(_conn, sql, params=()):
            captured.append((sql, params))

        async def _run():
            return await preview_decision_tree_light_edit(
                "skill-ppi",
                _FakeRequest(body),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch(
            "app.api.v1.skills.fetch_one",
            return_value=base_row or self._decision_tree_base_row(),
        ), patch("app.api.v1.skills.execute", side_effect=_fake_execute):
            result = asyncio.run(_run())
        self.assertFalse(captured)
        return result

    def _assert_preview_decision_tree_rejects(
        self,
        body: dict,
        *,
        status_code: int,
        code: str,
        base_row: dict | None = None,
    ) -> HTTPException:
        captured: list[tuple[str, tuple]] = []

        def _fake_execute(_conn, sql, params=()):
            captured.append((sql, params))

        async def _run():
            return await preview_decision_tree_light_edit(
                "skill-ppi",
                _FakeRequest(body),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch(
            "app.api.v1.skills.fetch_one",
            return_value=base_row or self._decision_tree_base_row(),
        ), patch("app.api.v1.skills.execute", side_effect=_fake_execute):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, status_code)
        detail = raised.exception.detail
        if isinstance(detail, dict):
            self.assertEqual(detail.get("code"), code)
        else:
            self.assertEqual(detail, code)
        self.assertFalse(captured)
        return raised.exception

    def _preview_weighted_scoring(self, body: dict, *, base_row: dict | None = None) -> dict:
        captured: list[tuple[str, tuple]] = []

        def _fake_execute(_conn, sql, params=()):
            captured.append((sql, params))

        async def _run():
            return await preview_weighted_scoring(
                "skill-score",
                _FakeRequest(body),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch(
            "app.api.v1.skills.fetch_one",
            return_value=base_row or self._weighted_scoring_base_row(),
        ), patch("app.api.v1.skills.execute", side_effect=_fake_execute):
            result = asyncio.run(_run())
        self.assertFalse(captured)
        return result

    def _assert_preview_weighted_scoring_rejects(
        self,
        body: dict,
        *,
        status_code: int,
        code: str,
        base_row: dict | None = None,
    ) -> HTTPException:
        captured: list[tuple[str, tuple]] = []

        def _fake_execute(_conn, sql, params=()):
            captured.append((sql, params))

        async def _run():
            return await preview_weighted_scoring(
                "skill-score",
                _FakeRequest(body),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch(
            "app.api.v1.skills.fetch_one",
            return_value=base_row or self._weighted_scoring_base_row(),
        ), patch("app.api.v1.skills.execute", side_effect=_fake_execute):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, status_code)
        detail = raised.exception.detail
        if isinstance(detail, dict):
            self.assertEqual(detail.get("code"), code)
        else:
            self.assertEqual(detail, code)
        self.assertFalse(captured)
        return raised.exception

    def _preview_weighted_scoring_batch(self, body: dict, *, base_row: dict | None = None) -> dict:
        captured: list[tuple[str, tuple]] = []

        def _fake_execute(_conn, sql, params=()):
            captured.append((sql, params))

        async def _run():
            return await preview_weighted_scoring_batch(
                "skill-score",
                _FakeRequest(body),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch(
            "app.api.v1.skills.fetch_one",
            return_value=base_row or self._weighted_scoring_base_row(),
        ), patch("app.api.v1.skills.execute", side_effect=_fake_execute):
            result = asyncio.run(_run())
        self.assertFalse(captured)
        return result

    def _assert_preview_weighted_scoring_batch_rejects(
        self,
        body: dict,
        *,
        status_code: int,
        code: str,
        base_row: dict | None = None,
    ) -> HTTPException:
        captured: list[tuple[str, tuple]] = []

        def _fake_execute(_conn, sql, params=()):
            captured.append((sql, params))

        async def _run():
            return await preview_weighted_scoring_batch(
                "skill-score",
                _FakeRequest(body),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch(
            "app.api.v1.skills.fetch_one",
            return_value=base_row or self._weighted_scoring_base_row(),
        ), patch("app.api.v1.skills.execute", side_effect=_fake_execute):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, status_code)
        detail = raised.exception.detail
        if isinstance(detail, dict):
            self.assertEqual(detail.get("code"), code)
        else:
            self.assertEqual(detail, code)
        self.assertFalse(captured)
        return raised.exception

    def _assert_save_weighted_scoring_rejects(
        self,
        body: dict,
        *,
        status_code: int,
        code: str,
        fetch_one_side_effect: list[dict] | None = None,
    ) -> HTTPException:
        captured: list[tuple[str, tuple]] = []

        def _fake_execute(_conn, sql, params=()):
            captured.append((sql, params))

        async def _run():
            return await save_weighted_scoring_light_edit(
                "skill-score",
                _FakeRequest(body),
                conn=object(),
                current_user=self._admin_user(),
            )

        fetch_one_patch = (
            patch("app.api.v1.skills.fetch_one", side_effect=fetch_one_side_effect)
            if fetch_one_side_effect is not None
            else patch("app.api.v1.skills.fetch_one", return_value=self._weighted_scoring_base_row())
        )
        with fetch_one_patch, patch("app.api.v1.skills.execute", side_effect=_fake_execute):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, status_code)
        detail = raised.exception.detail
        if isinstance(detail, dict):
            self.assertEqual(detail.get("code"), code)
        else:
            self.assertEqual(detail, code)
        self.assertFalse(captured)
        return raised.exception

    def _draft_decision_tree_from_text(self, body: dict, *, base_row: dict | None = None) -> dict:
        captured: list[tuple[str, tuple]] = []

        def _fake_execute(_conn, sql, params=()):
            captured.append((sql, params))

        async def _run():
            return await draft_decision_tree_light_edit_from_text(
                "skill-ppi",
                _FakeRequest(body),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch(
            "app.api.v1.skills.fetch_one",
            return_value=base_row or self._decision_tree_base_row(),
        ), patch("app.api.v1.skills.execute", side_effect=_fake_execute):
            result = asyncio.run(_run())
        self.assertFalse(captured)
        return result

    def _assert_draft_decision_tree_rejects(
        self,
        body: dict,
        *,
        status_code: int,
        code: str,
        base_row: dict | None = None,
    ) -> HTTPException:
        captured: list[tuple[str, tuple]] = []

        def _fake_execute(_conn, sql, params=()):
            captured.append((sql, params))

        async def _run():
            return await draft_decision_tree_light_edit_from_text(
                "skill-ppi",
                _FakeRequest(body),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch(
            "app.api.v1.skills.fetch_one",
            return_value=base_row or self._decision_tree_base_row(),
        ), patch("app.api.v1.skills.execute", side_effect=_fake_execute):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, status_code)
        detail = raised.exception.detail
        if isinstance(detail, dict):
            self.assertEqual(detail.get("code"), code)
        else:
            self.assertEqual(detail, code)
        self.assertFalse(captured)
        return raised.exception

    def _preview_decision_tree_batch(self, body: dict, *, base_row: dict | None = None) -> dict:
        captured: list[tuple[str, tuple]] = []

        def _fake_execute(_conn, sql, params=()):
            captured.append((sql, params))

        async def _run():
            return await preview_decision_tree_light_edit_batch(
                "skill-ppi",
                _FakeRequest(body),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch(
            "app.api.v1.skills.fetch_one",
            return_value=base_row or self._decision_tree_base_row(),
        ), patch("app.api.v1.skills.execute", side_effect=_fake_execute):
            result = asyncio.run(_run())
        self.assertFalse(captured)
        return result

    def _assert_preview_decision_tree_batch_rejects(
        self,
        body: dict,
        *,
        status_code: int,
        code: str,
        base_row: dict | None = None,
    ) -> HTTPException:
        captured: list[tuple[str, tuple]] = []

        def _fake_execute(_conn, sql, params=()):
            captured.append((sql, params))

        async def _run():
            return await preview_decision_tree_light_edit_batch(
                "skill-ppi",
                _FakeRequest(body),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch(
            "app.api.v1.skills.fetch_one",
            return_value=base_row or self._decision_tree_base_row(),
        ), patch("app.api.v1.skills.execute", side_effect=_fake_execute):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, status_code)
        detail = raised.exception.detail
        if isinstance(detail, dict):
            self.assertEqual(detail.get("code"), code)
        else:
            self.assertEqual(detail, code)
        self.assertFalse(captured)
        return raised.exception

    def test_decision_tree_light_edit_route_creates_published_version(self):
        captured: list[tuple[str, tuple]] = []

        def _fake_execute(_conn, sql, params=()):
            captured.append((sql, params))

        async def _run():
            return await save_decision_tree_light_edit(
                "skill-ppi",
                _FakeRequest(
                    {
                        "base_version_id": "base-version",
                        "criteria": [
                            {
                                "id": "active_gi_bleeding",
                                "label": "存在活动性消化道出血或柏油样便",
                                "keywords": ["柏油样便"],
                            }
                        ],
                        "actions": [
                            {
                                "id": "active_bleeding_action",
                                "text": "发现柏油样便时，优先进入治疗性评估并人工复核。",
                            }
                        ],
                        "reassessment": {"instruction": "每日复核出血证据与 SUP 适应证。"},
                    }
                ),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch("app.api.v1.skills.fetch_one", return_value=self._decision_tree_base_row()), patch(
            "app.api.v1.skills.execute",
            side_effect=_fake_execute,
        ):
            result = asyncio.run(_run())

        self.assertEqual(result["data"]["status"], "published")
        self.assertEqual(result["data"]["archetype"], "decision_tree")
        self.assertEqual(result["data"]["edited"]["criteria"], 1)
        self.assertEqual(result["data"]["edited"]["actions"], 1)
        self.assertTrue(any("UPDATE skill_versions SET is_published = 0" in item[0] for item in captured))
        version_insert = next(item for item in captured if "INSERT INTO skill_versions" in item[0])
        inserted_bundle = json.loads(version_insert[1][12])
        inserted_compiled = json.loads(version_insert[1][7])
        self.assertEqual(inserted_compiled["archetype"], "decision_tree")
        self.assertEqual(json.loads(version_insert[1][13]), ["review_artifact"])
        criterion = next(
            item
            for item in inserted_bundle["archetype_config"]["criteria"]
            if item["id"] == "active_gi_bleeding"
        )
        self.assertEqual(criterion["keywords"], ["柏油样便"])
        self.assertTrue(
            any(item.get("id") == "decision_tree_light_edit" for item in inserted_bundle.get("local_extensions") or [])
        )

        state = self._decision_tree_state("患者出现柏油样便，需评估。")
        state["skill_authoring_bundle"]["medication_analysis_case_review"] = inserted_bundle
        runtime_result = generate_artifact_from_blueprint(state)
        content = runtime_result["platform_document_outputs"][0]["output"]
        summary = next(section for section in content["sections"] if section["section_id"] == "decision_summary")
        self.assertEqual(summary["data"]["matched_branch"], "已出现消化道出血相关信息")

    def test_decision_tree_light_edit_route_rejects_non_decision_tree_skill(self):
        linear_bundle = build_linear_artifact_authoring_bundle(blueprint=BLUEPRINT_REGISTRY["inpatient_medication_record"])

        async def _run():
            return await save_decision_tree_light_edit(
                "skill-linear",
                _FakeRequest({"base_version_id": "base-version", "criteria": []}),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch("app.api.v1.skills.fetch_one", return_value=self._decision_tree_base_row(linear_bundle)):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(raised.exception.detail.get("code"), "not_decision_tree_skill")

    def test_decision_tree_light_edit_route_rejects_unknown_criterion(self):
        async def _run():
            return await save_decision_tree_light_edit(
                "skill-ppi",
                _FakeRequest({"base_version_id": "base-version", "criteria": [{"id": "unknown", "keywords": ["x"]}]}),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch("app.api.v1.skills.fetch_one", return_value=self._decision_tree_base_row()):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(raised.exception.detail.get("code"), "unknown_decision_tree_criterion")

    def test_decision_tree_light_edit_route_rejects_unknown_action(self):
        async def _run():
            return await save_decision_tree_light_edit(
                "skill-ppi",
                _FakeRequest({"base_version_id": "base-version", "actions": [{"id": "unknown", "text": "x"}]}),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch("app.api.v1.skills.fetch_one", return_value=self._decision_tree_base_row()):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(raised.exception.detail.get("code"), "unknown_decision_tree_action")

    def test_decision_tree_light_edit_route_rejects_forbidden_fields(self):
        async def _run():
            return await save_decision_tree_light_edit(
                "skill-ppi",
                _FakeRequest({"base_version_id": "base-version", "status": "published"}),
                conn=object(),
                current_user=self._admin_user(),
            )

        with self.assertRaises(HTTPException) as raised:
            asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(raised.exception.detail.get("code"), "unsupported_field")

    def test_decision_tree_light_edit_route_rejects_nested_extra_field(self):
        async def _run():
            return await save_decision_tree_light_edit(
                "skill-ppi",
                _FakeRequest(
                    {
                        "base_version_id": "base-version",
                        "criteria": [{"id": "active_gi_bleeding", "data_path": "patient_facts.evil"}],
                    }
                ),
                conn=object(),
                current_user=self._admin_user(),
            )

        with self.assertRaises(HTTPException) as raised:
            asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, 422)
        self.assertEqual(raised.exception.detail.get("code"), "invalid_decision_tree_edit_request")

    def test_decision_tree_light_edit_route_with_publish_false_keeps_current_published_version(self):
        captured: list[tuple[str, tuple]] = []

        def _fake_execute(_conn, sql, params=()):
            captured.append((sql, params))

        async def _run():
            return await save_decision_tree_light_edit(
                "skill-ppi",
                _FakeRequest(
                    {
                        "base_version_id": "base-version",
                        "criteria": [
                            {
                                "id": "active_gi_bleeding",
                                "label": "活动性消化道出血信号",
                                "keywords": ["活动性消化道出血"],
                            }
                        ],
                        "publish": False,
                    }
                ),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch(
            "app.api.v1.skills.fetch_one",
            side_effect=[
                self._decision_tree_base_row(),
                {"skill_id": "skill-ppi", "status": "published", "archived_at": None},
            ],
        ), patch("app.api.v1.skills.execute", side_effect=_fake_execute):
            result = asyncio.run(_run())

        self.assertEqual(result["data"]["status"], "draft")
        self.assertFalse(any("UPDATE skill_versions SET is_published = 0" in item[0] for item in captured))
        version_insert = next(item for item in captured if "INSERT INTO skill_versions" in item[0])
        self.assertEqual(version_insert[1][14], 0)
        self.assertTrue(any("UPDATE skills SET updated_by" in item[0] for item in captured))

    def test_decision_tree_light_edit_route_publish_false_rejects_archived_skill(self):
        captured: list[tuple[str, tuple]] = []

        def _fake_execute(_conn, sql, params=()):
            captured.append((sql, params))

        async def _run():
            return await save_decision_tree_light_edit(
                "skill-ppi",
                _FakeRequest(
                    {
                        "base_version_id": "base-version",
                        "criteria": [
                            {
                                "id": "active_gi_bleeding",
                                "label": "活动性消化道出血信号",
                                "keywords": ["活动性消化道出血"],
                            }
                        ],
                        "publish": False,
                    }
                ),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch(
            "app.api.v1.skills.fetch_one",
            side_effect=[
                self._decision_tree_base_row(),
                {"skill_id": "skill-ppi", "status": "archived", "archived_at": None},
            ],
        ), patch("app.api.v1.skills.execute", side_effect=_fake_execute):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.detail, "skill_archived_must_restore_first")
        self.assertFalse(captured)

    def test_decision_tree_light_edit_route_rejects_stale_base_version_on_publish(self):
        async def _run():
            return await save_decision_tree_light_edit(
                "skill-ppi",
                _FakeRequest(
                    {
                        "base_version_id": "base-version",
                        "criteria": [
                            {
                                "id": "active_gi_bleeding",
                                "label": "活动性消化道出血信号",
                                "keywords": ["活动性消化道出血"],
                            }
                        ],
                    }
                ),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch(
            "app.api.v1.skills.fetch_one",
            side_effect=[
                self._decision_tree_base_row(),
                {"skill_id": "skill-ppi", "status": "published", "archived_at": None},
                {"skill_version_id": "newer-version"},
            ],
        ):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.detail.get("code"), "decision_tree_base_version_not_current")

    def test_decision_tree_light_edit_route_rejects_archived_skill_on_publish(self):
        captured: list[tuple[str, tuple]] = []

        def _fake_execute(_conn, sql, params=()):
            captured.append((sql, params))

        async def _run():
            return await save_decision_tree_light_edit(
                "skill-ppi",
                _FakeRequest(
                    {
                        "base_version_id": "base-version",
                        "criteria": [
                            {
                                "id": "active_gi_bleeding",
                                "label": "活动性消化道出血信号",
                                "keywords": ["活动性消化道出血"],
                            }
                        ],
                    }
                ),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch(
            "app.api.v1.skills.fetch_one",
            side_effect=[
                self._decision_tree_base_row(),
                {"skill_id": "skill-ppi", "status": "archived", "archived_at": None},
            ],
        ), patch("app.api.v1.skills.execute", side_effect=_fake_execute):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.detail, "skill_archived_must_restore_first")
        self.assertFalse(captured)

    def test_decision_tree_light_edit_route_rejects_drift_skill_on_publish(self):
        captured: list[tuple[str, tuple]] = []

        def _fake_execute(_conn, sql, params=()):
            captured.append((sql, params))

        async def _run():
            return await save_decision_tree_light_edit(
                "skill-ppi",
                _FakeRequest(
                    {
                        "base_version_id": "base-version",
                        "criteria": [
                            {
                                "id": "active_gi_bleeding",
                                "label": "活动性消化道出血信号",
                                "keywords": ["活动性消化道出血"],
                            }
                        ],
                    }
                ),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch(
            "app.api.v1.skills.fetch_one",
            side_effect=[
                self._decision_tree_base_row(),
                {"skill_id": "skill-ppi", "status": "published", "archived_at": "2026-05-07T00:00:00Z"},
            ],
        ), patch("app.api.v1.skills.execute", side_effect=_fake_execute):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.detail, "skill_drift_repair_required")
        self.assertFalse(captured)

    def test_decision_tree_light_edit_route_regression_gate_blocks_failed_suite(self):
        captured: list[tuple[str, tuple]] = []

        def _fake_execute(_conn, sql, params=()):
            captured.append((sql, params))

        suite_row = {
            "suite_id": "suite-ppi",
            "skill_id": "skill-ppi",
            "archetype": "decision_tree",
            "suite_name": "PPI gate",
            "cases_json": json.dumps(
                [
                    {
                        "name": "wrong expected",
                        "parsed_text": "患者机械通气治疗。",
                        "expected": {"outcome": "暂不支持常规预防性 PPI"},
                    }
                ],
                ensure_ascii=False,
            ),
        }

        async def _run():
            return await save_decision_tree_light_edit(
                "skill-ppi",
                _FakeRequest(
                    {
                        "base_version_id": "base-version",
                        "regression_suite_id": "suite-ppi",
                        "criteria": [
                            {
                                "id": "active_gi_bleeding",
                                "label": "活动性消化道出血信号",
                                "keywords": ["活动性消化道出血"],
                            }
                        ],
                    }
                ),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch("app.api.v1.skills.fetch_one", side_effect=[self._decision_tree_base_row(), suite_row]), patch(
            "app.api.v1.skills.execute",
            side_effect=_fake_execute,
        ):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.detail.get("code"), "regression_suite_gate_failed")
        self.assertFalse(captured)

    def test_decision_tree_light_edit_route_regression_gate_blocks_unasserted_suite(self):
        captured: list[tuple[str, tuple]] = []

        def _fake_execute(_conn, sql, params=()):
            captured.append((sql, params))

        suite_row = {
            "suite_id": "suite-skipped",
            "skill_id": "skill-ppi",
            "archetype": "decision_tree",
            "suite_name": "PPI skipped",
            "cases_json": json.dumps([{"name": "no assertions", "parsed_text": "患者机械通气治疗。"}], ensure_ascii=False),
        }

        async def _run():
            return await save_decision_tree_light_edit(
                "skill-ppi",
                _FakeRequest(
                    {
                        "base_version_id": "base-version",
                        "regression_suite_id": "suite-skipped",
                        "criteria": [
                            {
                                "id": "active_gi_bleeding",
                                "label": "活动性消化道出血信号",
                                "keywords": ["活动性消化道出血"],
                            }
                        ],
                    }
                ),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch("app.api.v1.skills.fetch_one", side_effect=[self._decision_tree_base_row(), suite_row]), patch(
            "app.api.v1.skills.execute",
            side_effect=_fake_execute,
        ):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.detail.get("code"), "regression_suite_gate_not_asserted")
        self.assertFalse(captured)

    def test_decision_tree_light_edit_route_regression_gate_passes_before_insert(self):
        captured: list[tuple[str, tuple]] = []

        def _fake_execute(_conn, sql, params=()):
            captured.append((sql, params))

        suite_row = {
            "suite_id": "suite-pass",
            "skill_id": "skill-ppi",
            "archetype": "decision_tree",
            "suite_name": "PPI pass",
            "cases_json": json.dumps(
                [
                    {
                        "name": "ventilation",
                        "parsed_text": "患者机械通气治疗。",
                        "expected": {"outcome": "建议考虑 PPI/SUP 预防"},
                    }
                ],
                ensure_ascii=False,
            ),
        }

        async def _run():
            return await save_decision_tree_light_edit(
                "skill-ppi",
                _FakeRequest(
                    {
                        "base_version_id": "base-version",
                        "regression_suite_id": "suite-pass",
                        "criteria": [
                            {
                                "id": "active_gi_bleeding",
                                "label": "活动性消化道出血信号",
                                "keywords": ["活动性消化道出血"],
                            }
                        ],
                    }
                ),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch(
            "app.api.v1.skills.fetch_one",
            side_effect=[
                self._decision_tree_base_row(),
                suite_row,
                {"skill_id": "skill-ppi", "status": "published", "archived_at": None},
                {"skill_version_id": "base-version"},
            ],
        ), patch("app.api.v1.skills.execute", side_effect=_fake_execute):
            result = asyncio.run(_run())
        self.assertEqual(result["data"]["status"], "published")
        self.assertTrue(any("INSERT INTO skill_versions" in sql for sql, _params in captured))

    def test_skill_builder_acceptance_chain_saves_gated_version_and_diff(self):
        base_row = self._decision_tree_base_row()
        suite_cases = [
            {
                "name": "ventilation",
                "parsed_text": "患者机械通气治疗。",
                "expected": {"outcome": "建议考虑 PPI/SUP 预防"},
            }
        ]

        create_writes: list[tuple[str, tuple]] = []
        create_fetch_one = self._skill_builder_fetch_one(base_row=base_row, skill_id="skill-ppi")
        with patch("app.api.v1.skills.uuid.uuid4", return_value="suite-acceptance"), patch(
            "app.api.v1.skills.fetch_one",
            side_effect=create_fetch_one,
        ), patch(
            "app.api.v1.skills.execute",
            side_effect=lambda _conn, sql, params=(): create_writes.append((sql, params)),
        ):
            created_suite = asyncio.run(
                save_regression_suite(
                    "skill-ppi",
                    _FakeRequest(
                        {
                            "suite_name": "Phase 8a acceptance",
                            "archetype": "decision_tree",
                            "cases": suite_cases,
                            "is_default": False,
                        }
                    ),
                    conn=object(),
                    current_user=self._admin_user(),
                )
            )
        self.assertEqual(created_suite["data"]["suite_id"], "suite-acceptance")
        self.assertFalse(created_suite["data"]["is_default"])
        self.assertEqual(len(create_writes), 1)
        self.assertIn("INSERT INTO skill_regression_suites", create_writes[0][0])

        suite_row = {
            "suite_id": "suite-acceptance",
            "skill_id": "skill-ppi",
            "archetype": "decision_tree",
            "suite_name": "Phase 8a acceptance",
            "cases_json": json.dumps(suite_cases, ensure_ascii=False),
            "is_default": False,
            "created_by": "admin",
            "created_at": "created",
        }
        default_writes: list[tuple[str, tuple]] = []
        default_fetch_one = self._skill_builder_fetch_one(base_row=base_row, skill_id="skill-ppi", suite_row=suite_row)
        with patch("app.api.v1.skills.fetch_one", side_effect=default_fetch_one), patch(
            "app.api.v1.skills.execute",
            side_effect=lambda _conn, sql, params=(): default_writes.append((sql, params)),
        ):
            default_suite = asyncio.run(
                update_regression_suite(
                    "skill-ppi",
                    "suite-acceptance",
                    _FakeRequest({"is_default": True}),
                    conn=object(),
                    current_user=self._admin_user(),
                )
            )
        self.assertTrue(default_suite["data"]["is_default"])
        self.assertEqual(len(default_writes), 2)
        self.assertIn("SET is_default = FALSE", default_writes[0][0])
        self.assertTrue(default_writes[1][1][2])

        gate_suite_row = {**suite_row, "is_default": True}
        save_writes: list[tuple[str, tuple]] = []
        save_fetch_one = self._skill_builder_fetch_one(
            base_row=base_row,
            skill_id="skill-ppi",
            suite_row=gate_suite_row,
        )
        with patch("app.api.v1.skills.uuid.uuid4", return_value="version-acceptance"), patch(
            "app.api.v1.skills._assert_regression_suite_gate_passed",
            wraps=_assert_regression_suite_gate_passed,
        ) as gate_spy, patch(
            "app.api.v1.skills.fetch_one",
            side_effect=save_fetch_one,
        ), patch(
            "app.api.v1.skills.execute",
            side_effect=lambda _conn, sql, params=(): save_writes.append((sql, params)),
        ):
            saved_version = asyncio.run(
                save_decision_tree_light_edit(
                    "skill-ppi",
                    _FakeRequest(
                        {
                            "base_version_id": "base-version",
                            "regression_suite_id": "suite-acceptance",
                            "criteria": [
                                {
                                    "id": "active_gi_bleeding",
                                    "label": "活动性消化道出血信号",
                                    "keywords": ["活动性消化道出血", "黑便"],
                                }
                            ],
                            "release_note": "Phase 8a acceptance gate passed",
                            "publish": True,
                        }
                    ),
                    conn=object(),
                    current_user=self._admin_user(),
                )
            )
        gate_spy.assert_called_once()
        self.assertEqual(gate_spy.call_args.kwargs["suite_id"], "suite-acceptance")
        self.assertEqual(saved_version["data"]["skill_version_id"], "version-acceptance")
        version_insert = next(item for item in save_writes if "INSERT INTO skill_versions" in item[0])
        self.assertEqual(version_insert[1][0], "version-acceptance")
        self.assertEqual(version_insert[1][15], "Phase 8a acceptance gate passed")

        target_bundle = json.loads(version_insert[1][12])
        target_row = self._decision_tree_base_row(target_bundle)
        target_row["skill_version_id"] = "version-acceptance"
        diff_fetch_one = self._skill_builder_fetch_one(
            base_row=base_row,
            skill_id="skill-ppi",
            target_row=target_row,
        )
        with patch("app.api.v1.skills.fetch_one", side_effect=diff_fetch_one):
            diff = get_archetype_version_diff(
                "skill-ppi",
                base_version_id="base-version",
                target_version_id="version-acceptance",
                conn=object(),
                current_user=self._admin_user(),
            )
        self.assertEqual(diff["data"]["archetype"], "decision_tree")
        self.assertGreater(diff["data"]["total_changes"], 0)
        self.assertTrue(any(item["path"].endswith(".label") for item in diff["data"]["changes"]))

    def test_skill_builder_weighted_scoring_acceptance_chain_saves_gated_version_and_diff(self):
        base_row = self._weighted_scoring_base_row()
        suite_cases = [
            {
                "name": "high score",
                "values": {
                    "drug_profile": {
                        "consistency_evaluation_passed": True,
                        "safety": {"serious_adverse_reaction_signal": "未见明确严重风险信号"},
                        "special_population": {"risk_level": "老年/肝肾功能异常/妊娠等人群说明充分"},
                    },
                    "guideline": {"recommendation_level": "强推荐或一线选择"},
                    "procurement": {"supply_stability_level": "近 12 月供应稳定"},
                    "price": {"decrease_percent": 35},
                },
                "expected": {"grade": "优先纳入", "total_score_gte": 90},
            }
        ]

        create_writes: list[tuple[str, tuple]] = []
        create_fetch_one = self._skill_builder_fetch_one(base_row=base_row, skill_id="skill-score")
        with patch("app.api.v1.skills.uuid.uuid4", return_value="suite-score-acceptance"), patch(
            "app.api.v1.skills.fetch_one",
            side_effect=create_fetch_one,
        ), patch(
            "app.api.v1.skills.execute",
            side_effect=lambda _conn, sql, params=(): create_writes.append((sql, params)),
        ):
            created_suite = asyncio.run(
                save_regression_suite(
                    "skill-score",
                    _FakeRequest(
                        {
                            "suite_name": "Phase 8b weighted acceptance",
                            "archetype": "weighted_scoring",
                            "cases": suite_cases,
                            "is_default": False,
                        }
                    ),
                    conn=object(),
                    current_user=self._admin_user(),
                )
            )
        self.assertEqual(created_suite["data"]["suite_id"], "suite-score-acceptance")
        self.assertFalse(created_suite["data"]["is_default"])
        self.assertEqual(len(create_writes), 1)
        self.assertIn("INSERT INTO skill_regression_suites", create_writes[0][0])

        suite_row = {
            "suite_id": "suite-score-acceptance",
            "skill_id": "skill-score",
            "archetype": "weighted_scoring",
            "suite_name": "Phase 8b weighted acceptance",
            "cases_json": json.dumps(suite_cases, ensure_ascii=False),
            "is_default": False,
            "created_by": "admin",
            "created_at": "created",
        }
        default_writes: list[tuple[str, tuple]] = []
        default_fetch_one = self._skill_builder_fetch_one(base_row=base_row, skill_id="skill-score", suite_row=suite_row)
        with patch("app.api.v1.skills.fetch_one", side_effect=default_fetch_one), patch(
            "app.api.v1.skills.execute",
            side_effect=lambda _conn, sql, params=(): default_writes.append((sql, params)),
        ):
            default_suite = asyncio.run(
                update_regression_suite(
                    "skill-score",
                    "suite-score-acceptance",
                    _FakeRequest({"is_default": True}),
                    conn=object(),
                    current_user=self._admin_user(),
                )
            )
        self.assertTrue(default_suite["data"]["is_default"])
        self.assertEqual(len(default_writes), 2)
        self.assertIn("SET is_default = FALSE", default_writes[0][0])
        self.assertTrue(default_writes[1][1][2])

        gate_suite_row = {**suite_row, "is_default": True}
        save_writes: list[tuple[str, tuple]] = []
        save_fetch_one = self._skill_builder_fetch_one(
            base_row=base_row,
            skill_id="skill-score",
            suite_row=gate_suite_row,
        )
        with patch("app.api.v1.skills.uuid.uuid4", return_value="weighted-version-acceptance"), patch(
            "app.api.v1.skills._assert_regression_suite_gate_passed",
            wraps=_assert_regression_suite_gate_passed,
        ) as gate_spy, patch(
            "app.api.v1.skills.fetch_one",
            side_effect=save_fetch_one,
        ), patch(
            "app.api.v1.skills.execute",
            side_effect=lambda _conn, sql, params=(): save_writes.append((sql, params)),
        ):
            saved_version = asyncio.run(
                save_weighted_scoring_light_edit(
                    "skill-score",
                    _FakeRequest(
                        {
                            "base_version_id": "base-version",
                            "regression_suite_id": "suite-score-acceptance",
                            "value_sources": [
                                {
                                    "source_id": "guideline_recommendation_level",
                                    "label": "指南推荐强度（院内复核）",
                                }
                            ],
                            "release_note": "Phase 8b weighted acceptance gate passed",
                            "publish": True,
                        }
                    ),
                    conn=object(),
                    current_user=self._admin_user(),
                )
            )
        gate_spy.assert_called_once()
        self.assertEqual(gate_spy.call_args.kwargs["suite_id"], "suite-score-acceptance")
        self.assertEqual(saved_version["data"]["skill_version_id"], "weighted-version-acceptance")
        version_insert = next(item for item in save_writes if "INSERT INTO skill_versions" in item[0])
        self.assertEqual(version_insert[1][0], "weighted-version-acceptance")
        self.assertEqual(version_insert[1][15], "Phase 8b weighted acceptance gate passed")

        target_bundle = json.loads(version_insert[1][12])
        target_row = self._weighted_scoring_base_row(target_bundle)
        target_row["skill_version_id"] = "weighted-version-acceptance"
        diff_fetch_one = self._skill_builder_fetch_one(
            base_row=base_row,
            skill_id="skill-score",
            target_row=target_row,
        )
        with patch("app.api.v1.skills.fetch_one", side_effect=diff_fetch_one):
            diff = get_archetype_version_diff(
                "skill-score",
                base_version_id="base-version",
                target_version_id="weighted-version-acceptance",
                conn=object(),
                current_user=self._admin_user(),
            )
        self.assertEqual(diff["data"]["archetype"], "weighted_scoring")
        self.assertGreater(diff["data"]["total_changes"], 0)
        self.assertTrue(any(item["path"].startswith("value_sources.") for item in diff["data"]["changes"]))
        self.assertTrue(
            any(
                item["path"].endswith(".label") and item["after"] == "指南推荐强度（院内复核）"
                for item in diff["data"]["changes"]
            )
        )

    def test_skill_builder_acceptance_gate_failure_blocks_version_insert(self):
        captured: list[tuple[str, tuple]] = []
        suite_row = {
            "suite_id": "suite-acceptance-fail",
            "skill_id": "skill-ppi",
            "archetype": "decision_tree",
            "suite_name": "acceptance fail",
            "cases_json": json.dumps(
                [
                    {
                        "name": "wrong expectation",
                        "parsed_text": "患者机械通气治疗。",
                        "expected": {"outcome": "暂不支持常规预防性 PPI"},
                    }
                ],
                ensure_ascii=False,
            ),
        }
        fetch_one = self._skill_builder_fetch_one(
            base_row=self._decision_tree_base_row(),
            skill_id="skill-ppi",
            suite_row=suite_row,
        )
        with patch("app.api.v1.skills.fetch_one", side_effect=fetch_one), patch(
            "app.api.v1.skills.execute",
            side_effect=lambda _conn, sql, params=(): captured.append((sql, params)),
        ):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(
                    save_decision_tree_light_edit(
                        "skill-ppi",
                        _FakeRequest(
                            {
                                "base_version_id": "base-version",
                                "regression_suite_id": "suite-acceptance-fail",
                                "criteria": [
                                    {
                                        "id": "active_gi_bleeding",
                                        "label": "活动性消化道出血信号",
                                        "keywords": ["活动性消化道出血"],
                                    }
                                ],
                            }
                        ),
                        conn=object(),
                        current_user=self._admin_user(),
                    )
                )
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.detail.get("code"), "regression_suite_gate_failed")
        self.assertFalse(captured)

    def test_skill_builder_acceptance_no_suite_save_semantics_are_explicit(self):
        cases = [
            (
                "decision_tree",
                "skill-ppi",
                self._decision_tree_base_row(),
                save_decision_tree_light_edit,
                {
                    "base_version_id": "base-version",
                    "criteria": [
                        {
                            "id": "active_gi_bleeding",
                            "label": "活动性消化道出血信号",
                            "keywords": ["活动性消化道出血", "黑便"],
                        }
                    ],
                    "release_note": "No suite acceptance decision tree",
                },
                "decision-nosuite-version",
            ),
            (
                "weighted_scoring",
                "skill-score",
                self._weighted_scoring_base_row(),
                save_weighted_scoring_light_edit,
                {
                    "base_version_id": "base-version",
                    "value_sources": [
                        {"source_id": "guideline_recommendation_level", "label": "指南推荐强度（院内复核）"}
                    ],
                    "release_note": "No suite acceptance weighted scoring",
                },
                "weighted-nosuite-version",
            ),
        ]
        for archetype, skill_id, base_row, handler, body, version_id in cases:
            with self.subTest(archetype=archetype):
                captured: list[tuple[str, tuple]] = []
                fetch_one = self._skill_builder_fetch_one(base_row=base_row, skill_id=skill_id)
                with patch("app.api.v1.skills.uuid.uuid4", return_value=version_id), patch(
                    "app.api.v1.skills._assert_regression_suite_gate_passed",
                    wraps=_assert_regression_suite_gate_passed,
                ) as gate_spy, patch(
                    "app.api.v1.skills.fetch_one",
                    side_effect=fetch_one,
                ), patch(
                    "app.api.v1.skills.execute",
                    side_effect=lambda _conn, sql, params=(): captured.append((sql, params)),
                ):
                    result = asyncio.run(
                        handler(
                            skill_id,
                            _FakeRequest(body),
                            conn=object(),
                            current_user=self._admin_user(),
                        )
                    )
                gate_spy.assert_called_once()
                self.assertIsNone(gate_spy.call_args.kwargs["suite_id"])
                self.assertEqual(result["data"]["skill_version_id"], version_id)
                self.assertTrue(any("INSERT INTO skill_versions" in sql for sql, _params in captured))

    def test_decision_tree_preview_route_runs_without_persisting(self):
        result = self._preview_decision_tree(
            {
                "base_version_id": "base-version",
                "parsed_text": "患者入住 ICU，感染性休克，予机械通气治疗，凝血功能异常。",
            }
        )

        data = result["data"]
        self.assertEqual(data["summary"]["outcome"], "建议考虑 PPI/SUP 预防")
        self.assertEqual(data["summary"]["matched_branch"], "达到 SUP 高危预防条件")
        self.assertTrue(data["degraded"])
        self.assertEqual(data["degraded_reason"], "decision_tree_keyword_scan_demo")
        self.assertGreaterEqual(len(data["criteria_results"]), 1)

    def test_decision_tree_preview_route_rejects_non_decision_tree_skill(self):
        linear_bundle = build_linear_artifact_authoring_bundle(blueprint=BLUEPRINT_REGISTRY["inpatient_medication_record"])

        self._assert_preview_decision_tree_rejects(
            {"base_version_id": "base-version", "parsed_text": "患者入住 ICU。"},
            status_code=400,
            code="not_decision_tree_skill",
            base_row=self._decision_tree_base_row(linear_bundle),
        )

    def test_decision_tree_preview_route_empty_text_is_degraded(self):
        result = self._preview_decision_tree({"base_version_id": "base-version", "parsed_text": ""})
        data = result["data"]
        self.assertTrue(data["degraded"])
        self.assertEqual(data["degraded_reason"], "decision_tree_no_parsed_text")
        self.assertEqual(data["summary"]["outcome"], "信息不足，无法判断 PPI/SUP 适应证")
        self.assertTrue(any(item.get("code") == "decision_tree_no_parsed_text" for item in data["warnings"]))

    def test_decision_tree_preview_route_negated_text_does_not_trigger_active_bleeding(self):
        result = self._preview_decision_tree(
            {
                "base_version_id": "base-version",
                "parsed_text": "患者无活动性消化道出血，无机械通气，无凝血异常，未进入ICU。",
            }
        )
        data = result["data"]
        self.assertNotEqual(data["summary"]["matched_branch"], "已出现消化道出血相关信息")
        self.assertEqual(data["summary"]["outcome"], "暂不支持常规预防性 PPI")
        active_row = next(row for row in data["criteria_results"] if "活动性消化道出血" in row.get("criterion", ""))
        self.assertEqual(active_row["result"], "未命中")

    def test_decision_tree_preview_route_uses_unsaved_keyword_edits(self):
        result = self._preview_decision_tree(
            {
                "base_version_id": "base-version",
                "parsed_text": "患者出现柏油样便，需评估。",
                "criteria": [
                    {
                        "id": "active_gi_bleeding",
                        "label": "存在活动性消化道出血或柏油样便",
                        "keywords": ["柏油样便"],
                    }
                ],
            }
        )
        data = result["data"]
        self.assertEqual(data["summary"]["matched_branch"], "已出现消化道出血相关信息")
        self.assertEqual(data["summary"]["outcome"], "需要治疗性评估")
        active_row = next(row for row in data["criteria_results"] if "柏油样便" in row.get("criterion", ""))
        self.assertEqual(active_row["result"], "命中")
        self.assertEqual(data["edited"]["criteria"], 1)

    def test_decision_tree_preview_route_rejects_forbidden_fields(self):
        raised = self._assert_preview_decision_tree_rejects(
            {"base_version_id": "base-version", "parsed_text": "患者入住 ICU。", "status": "published", "branches": []},
            status_code=400,
            code="unsupported_field",
        )
        self.assertEqual(raised.detail.get("fields"), ["branches", "status"])

    def test_decision_tree_preview_route_rejects_nested_extra_fields(self):
        self._assert_preview_decision_tree_rejects(
            {
                "base_version_id": "base-version",
                "parsed_text": "患者入住 ICU。",
                "criteria": [{"id": "active_gi_bleeding", "data_path": "patient_facts.evil"}],
            },
            status_code=422,
            code="invalid_decision_tree_preview_request",
        )

    def test_decision_tree_preview_route_rejects_too_long_parsed_text(self):
        self._assert_preview_decision_tree_rejects(
            {"base_version_id": "base-version", "parsed_text": "x" * 20001},
            status_code=422,
            code="invalid_decision_tree_preview_request",
        )

    def test_decision_tree_preview_route_structured_signal_bypasses_no_parsed_text_degrade(self):
        result = self._preview_decision_tree(
            {
                "base_version_id": "base-version",
                "parsed_text": "",
                "patient_facts": {"clinical_flags": {"mechanical_ventilation": True}},
            }
        )
        data = result["data"]
        self.assertTrue(data["degraded"])
        self.assertEqual(data["degraded_reason"], "decision_tree_keyword_scan_demo")
        self.assertEqual(data["summary"]["outcome"], "建议考虑 PPI/SUP 预防")

    def test_decision_tree_draft_from_text_returns_unsaved_edits_without_persisting(self):
        result = self._draft_decision_tree_from_text(
            {
                "base_version_id": "base-version",
                "draft_text": "本院 SOP：柏油样便、便血、机械通气和气管插管均需纳入识别；每日复评停药条件。",
            }
        )
        data = result["data"]
        self.assertTrue(data["requires_doctor_confirmation"])
        criteria = data["draft"]["criteria"]
        active = next(item for item in criteria if item["id"] == "active_gi_bleeding")
        ventilation = next(item for item in criteria if item["id"] == "mechanical_ventilation_present")
        self.assertIn("柏油样便", active["keywords"])
        self.assertIn("气管插管", ventilation["keywords"])
        self.assertIn("每日复评", data["draft"]["reassessment"]["instruction"])

    def test_decision_tree_draft_from_text_rejects_forbidden_fields(self):
        raised = self._assert_draft_decision_tree_rejects(
            {
                "base_version_id": "base-version",
                "draft_text": "机械通气",
                "branches": [],
            },
            status_code=400,
            code="unsupported_field",
        )
        self.assertEqual(raised.detail.get("fields"), ["branches"])

    def test_decision_tree_draft_from_text_rejects_too_long_text(self):
        self._assert_draft_decision_tree_rejects(
            {
                "base_version_id": "base-version",
                "draft_text": "x" * 12001,
            },
            status_code=422,
            code="invalid_decision_tree_draft_request",
        )

    def test_decision_tree_draft_from_text_rejects_non_decision_tree_skill(self):
        self._assert_draft_decision_tree_rejects(
            {
                "base_version_id": "base-version",
                "draft_text": "机械通气",
            },
            status_code=400,
            code="not_decision_tree_skill",
            base_row=self._weighted_scoring_base_row(),
        )

    def test_weighted_scoring_preview_route_runs_without_persisting(self):
        result = self._preview_weighted_scoring(
            {
                "base_version_id": "base-version",
                "values": {
                    "drug_profile": {
                        "consistency_evaluation_passed": True,
                        "safety": {"serious_adverse_reaction_signal": "未见明确严重风险信号"},
                        "special_population": {"risk_level": "老年/肝肾功能异常/妊娠等人群说明充分"},
                    },
                    "guideline": {"recommendation_level": "强推荐或一线选择"},
                    "procurement": {"supply_stability_level": "近 12 月供应稳定"},
                    "price": {"decrease_percent": 35},
                },
            }
        )
        data = result["data"]
        self.assertEqual(data["artifact_kind"], "drug_procurement_evaluation_report")
        self.assertEqual(data["summary"]["grade"], "优先纳入")
        self.assertEqual(data["summary"]["total_score"], "94.0")
        self.assertEqual(len(data["indicator_scores"]), 6)

    def test_weighted_scoring_preview_route_uses_unsaved_rule_edits(self):
        result = self._preview_weighted_scoring(
            {
                "base_version_id": "base-version",
                "values": {
                    "drug_profile": {
                        "consistency_evaluation_passed": True,
                        "safety": {"serious_adverse_reaction_signal": "未见明确严重风险信号"},
                        "special_population": {"risk_level": "老年/肝肾功能异常/妊娠等人群说明充分"},
                    },
                    "guideline": {"recommendation_level": "强推荐或一线选择"},
                    "procurement": {"supply_stability_level": "近 12 月供应稳定"},
                    "price": {"decrease_percent": 35},
                },
                "rules": [
                    {
                        "indicator_id": "guideline_recommendation",
                        "levels": [{"label": "强推荐或一线选择", "points": 8}],
                    }
                ],
            }
        )
        data = result["data"]
        self.assertEqual(data["summary"]["total_score"], "90.0")
        self.assertEqual(data["edited"]["rules"], 1)

    def test_weighted_scoring_preview_route_rejects_forbidden_fields(self):
        raised = self._assert_preview_weighted_scoring_rejects(
            {
                "base_version_id": "base-version",
                "values": {},
                "branches": [],
            },
            status_code=400,
            code="unsupported_field",
        )
        self.assertEqual(raised.detail.get("fields"), ["branches"])

    def test_weighted_scoring_preview_route_rejects_non_weighted_scoring_skill(self):
        self._assert_preview_weighted_scoring_rejects(
            {
                "base_version_id": "base-version",
                "values": {},
            },
            status_code=400,
            code="not_weighted_scoring_skill",
            base_row=self._decision_tree_base_row(),
        )

    def test_weighted_scoring_preview_route_rejects_large_or_deep_json(self):
        self._assert_preview_weighted_scoring_rejects(
            {
                "base_version_id": "base-version",
                "values": {"payload": "x" * (33 * 1024)},
            },
            status_code=422,
            code="invalid_weighted_scoring_preview_request",
        )
        self._assert_preview_weighted_scoring_rejects(
            {
                "base_version_id": "base-version",
                "values": {"a": {"b": {"c": {"d": {"e": {"f": 1}}}}}},
            },
            status_code=422,
            code="invalid_weighted_scoring_preview_request",
        )
        deep: dict = {}
        cursor = deep
        for _ in range(1100):
            cursor["x"] = {}
            cursor = cursor["x"]
        self._assert_preview_weighted_scoring_rejects(
            {
                "base_version_id": "base-version",
                "values": deep,
            },
            status_code=422,
            code="invalid_weighted_scoring_preview_request",
        )

    def test_weighted_scoring_preview_batch_route_scores_expected_cases_without_persisting(self):
        result = self._preview_weighted_scoring_batch(
            {
                "base_version_id": "base-version",
                "cases": [
                    {
                        "name": "full high score",
                        "values": {
                            "drug_profile": {
                                "consistency_evaluation_passed": True,
                                "safety": {"serious_adverse_reaction_signal": "未见明确严重风险信号"},
                                "special_population": {"risk_level": "老年/肝肾功能异常/妊娠等人群说明充分"},
                            },
                            "guideline": {"recommendation_level": "强推荐或一线选择"},
                            "procurement": {"supply_stability_level": "近 12 月供应稳定"},
                            "price": {"decrease_percent": 35},
                        },
                        "expected": {
                            "grade": "优先纳入",
                            "total_score_gte": 90,
                            "indicator_scores": {"cost_effectiveness": {"points": "10/10", "weighted_score": 20}},
                        },
                    },
                    {
                        "name": "no input",
                        "values": {},
                        "expected": {
                            "grade": "数据不足",
                            "degraded_reason": "weighted_scoring_no_input_values",
                            "total_score": "未评估",
                        },
                    },
                    {
                        "name": "text scan",
                        "parsed_text": "指南强推荐作为一线选择，未见明确严重风险信号，老年/肝肾功能异常/妊娠等人群说明充分。",
                        "expected": {"warnings_contains": "weighted_scoring_text_scan_requires_review"},
                    },
                    {"name": "skipped case", "values": {}},
                ],
            }
        )
        data = result["data"]
        self.assertEqual(data["total"], 4)
        self.assertEqual(data["passed"], 3)
        self.assertEqual(data["failed"], 0)
        self.assertEqual(data["skipped"], 1)

    def test_weighted_scoring_preview_batch_route_reports_expected_failures(self):
        result = self._preview_weighted_scoring_batch(
            {
                "base_version_id": "base-version",
                "cases": [
                    {
                        "name": "wrong expectation",
                        "values": {},
                        "expected": {"grade": "优先纳入"},
                    }
                ],
            }
        )
        data = result["data"]
        self.assertEqual(data["failed"], 1)
        self.assertEqual(data["results"][0]["status"], "failed")
        self.assertEqual(data["results"][0]["failures"][0]["field"], "grade")

    def test_weighted_scoring_preview_batch_route_rejects_boundary_violations(self):
        self._assert_preview_weighted_scoring_batch_rejects(
            {"base_version_id": "base-version", "cases": [], "status": "published"},
            status_code=400,
            code="unsupported_field",
        )
        self._assert_preview_weighted_scoring_batch_rejects(
            {"base_version_id": "base-version", "cases": []},
            status_code=422,
            code="invalid_weighted_scoring_preview_batch_request",
        )
        self._assert_preview_weighted_scoring_batch_rejects(
            {
                "base_version_id": "base-version",
                "cases": [{"name": f"case-{index}"} for index in range(21)],
            },
            status_code=422,
            code="invalid_weighted_scoring_preview_batch_request",
        )
        self._assert_preview_weighted_scoring_batch_rejects(
            {
                "base_version_id": "base-version",
                "cases": [{"name": "too long", "parsed_text": "x" * 20001}],
            },
            status_code=422,
            code="invalid_weighted_scoring_preview_batch_request",
        )
        self._assert_preview_weighted_scoring_batch_rejects(
            {
                "base_version_id": "base-version",
                "cases": [{"name": "nested extra", "expected": {"grade": "数据不足", "data_path": "evil"}}],
            },
            status_code=422,
            code="invalid_weighted_scoring_preview_batch_request",
        )

    def test_weighted_scoring_light_edit_route_creates_published_version(self):
        captured: list[tuple[str, tuple]] = []

        def _fake_execute(_conn, sql, params=()):
            captured.append((sql, params))

        async def _run():
            return await save_weighted_scoring_light_edit(
                "skill-score",
                _FakeRequest(
                    {
                        "base_version_id": "base-version",
                        "value_sources": [
                            {"source_id": "guideline_recommendation_level", "label": "指南推荐强度（院内复核）"}
                        ],
                        "rules": [
                            {
                                "indicator_id": "guideline_recommendation",
                                "levels": [{"label": "强推荐或一线选择", "points": 8}],
                            }
                        ],
                    }
                ),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch("app.api.v1.skills.fetch_one", return_value=self._weighted_scoring_base_row()), patch(
            "app.api.v1.skills.execute",
            side_effect=_fake_execute,
        ):
            result = asyncio.run(_run())

        self.assertEqual(result["data"]["status"], "published")
        self.assertEqual(result["data"]["archetype"], "weighted_scoring")
        self.assertEqual(result["data"]["edited"]["value_sources"], 1)
        self.assertEqual(result["data"]["edited"]["rules"], 1)
        self.assertTrue(any("UPDATE skill_versions SET is_published = 0" in item[0] for item in captured))
        version_insert = next(item for item in captured if "INSERT INTO skill_versions" in item[0])
        inserted_bundle = json.loads(version_insert[1][12])
        inserted_compiled = json.loads(version_insert[1][7])
        self.assertEqual(inserted_compiled["archetype"], "weighted_scoring")
        self.assertEqual(json.loads(version_insert[1][13]), ["review_artifact"])
        source = next(
            item
            for item in inserted_bundle["archetype_config"]["value_sources"]
            if item["source_id"] == "guideline_recommendation_level"
        )
        self.assertEqual(source["label"], "指南推荐强度（院内复核）")
        self.assertTrue(
            any(item.get("id") == "weighted_scoring_light_edit" for item in inserted_bundle.get("local_extensions") or [])
        )
        state = {
            "run_id": "run-score-edited",
            "case_id": "case-score-edited",
            "current_case_skill_run_id": "csr-score-edited",
            "review_types": ["medication_analysis_case_review"],
            "skill_meta_bundle": {
                "medication_analysis_case_review": {
                    "skill_id": "skill-score",
                    "output_object_types": ["review_artifact"],
                }
            },
            "skill_authoring_bundle": {"medication_analysis_case_review": inserted_bundle},
            "patient_facts": {
                "drug_profile": {
                    "consistency_evaluation_passed": True,
                    "safety": {"serious_adverse_reaction_signal": "未见明确严重风险信号"},
                    "special_population": {"risk_level": "老年/肝肾功能异常/妊娠等人群说明充分"},
                },
                "guideline": {"recommendation_level": "强推荐或一线选择"},
                "procurement": {"supply_stability_level": "近 12 月供应稳定"},
                "price": {"decrease_percent": 35},
            },
            "parsed_text": "",
        }
        artifact = generate_artifact_from_blueprint(state)["platform_document_outputs"][0]["output"]
        warning_codes = {item.get("code") for item in artifact["_warnings"]}
        self.assertNotIn("weighted_scoring_local_extensions_ignored", warning_codes)

    def test_weighted_scoring_light_edit_route_rejects_forbidden_and_nested_extra_fields(self):
        async def _run_forbidden():
            return await save_weighted_scoring_light_edit(
                "skill-score",
                _FakeRequest({"base_version_id": "base-version", "branches": []}),
                conn=object(),
                current_user=self._admin_user(),
            )

        with self.assertRaises(HTTPException) as raised:
            asyncio.run(_run_forbidden())
        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(raised.exception.detail.get("code"), "unsupported_field")

        async def _run_nested():
            return await save_weighted_scoring_light_edit(
                "skill-score",
                _FakeRequest(
                    {
                        "base_version_id": "base-version",
                        "value_sources": [{"source_id": "guideline_recommendation_level", "data_path": "evil"}],
                    }
                ),
                conn=object(),
                current_user=self._admin_user(),
            )

        with self.assertRaises(HTTPException) as nested:
            asyncio.run(_run_nested())
        self.assertEqual(nested.exception.status_code, 422)
        self.assertEqual(nested.exception.detail.get("code"), "invalid_weighted_scoring_edit_request")

    def test_weighted_scoring_light_edit_route_rejects_unknown_and_invalid_edits(self):
        async def _run_unknown():
            return await save_weighted_scoring_light_edit(
                "skill-score",
                _FakeRequest({"base_version_id": "base-version", "indicators": [{"id": "missing", "label": "Missing"}]}),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch("app.api.v1.skills.fetch_one", return_value=self._weighted_scoring_base_row()):
            with self.assertRaises(HTTPException) as unknown:
                asyncio.run(_run_unknown())
        self.assertEqual(unknown.exception.detail.get("code"), "unknown_weighted_scoring_indicator")

        async def _run_invalid_weight():
            return await save_weighted_scoring_light_edit(
                "skill-score",
                _FakeRequest({"base_version_id": "base-version", "indicators": [{"id": "cost_effectiveness", "weight": 1}]}),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch("app.api.v1.skills.fetch_one", return_value=self._weighted_scoring_base_row()):
            with self.assertRaises(HTTPException) as invalid:
                asyncio.run(_run_invalid_weight())
        self.assertEqual(invalid.exception.detail.get("code"), "weighted_scoring_indicator_weights_sum_invalid")

    def test_weighted_scoring_light_edit_route_rejects_no_change_and_unknown_nested_edits(self):
        self._assert_save_weighted_scoring_rejects(
            {"base_version_id": "base-version"},
            status_code=400,
            code="weighted_scoring_no_changes",
        )
        self._assert_save_weighted_scoring_rejects(
            {
                "base_version_id": "base-version",
                "rules": [
                    {
                        "indicator_id": "guideline_recommendation",
                        "levels": [{"label": "不存在", "points": 8}],
                    }
                ],
            },
            status_code=400,
            code="unknown_weighted_scoring_rubric_level",
        )
        self._assert_save_weighted_scoring_rejects(
            {
                "base_version_id": "base-version",
                "rules": [{"indicator_id": "cost_effectiveness", "rules": [{"index": 99, "points": 8}]}],
            },
            status_code=400,
            code="unknown_weighted_scoring_conditional_rule",
        )
        self._assert_save_weighted_scoring_rejects(
            {
                "base_version_id": "base-version",
                "normalization": {"grade_rules": [{"index": 99, "grade": "Missing"}]},
            },
            status_code=400,
            code="unknown_weighted_scoring_grade_rule",
        )
        self._assert_save_weighted_scoring_rejects(
            {
                "base_version_id": "base-version",
                "rules": [{"indicator_id": "cost_effectiveness", "levels": [{"label": "x", "points": 8}]}],
            },
            status_code=400,
            code="weighted_scoring_rule_not_rubric",
        )
        self._assert_save_weighted_scoring_rejects(
            {
                "base_version_id": "base-version",
                "rules": [{"indicator_id": "guideline_recommendation", "rules": [{"index": 0, "points": 8}]}],
            },
            status_code=400,
            code="weighted_scoring_rule_not_conditional_points",
        )

    def test_weighted_scoring_light_edit_route_rejects_rubric_label_conflict(self):
        self._assert_save_weighted_scoring_rejects(
            {
                "base_version_id": "base-version",
                "rules": [
                    {
                        "indicator_id": "guideline_recommendation",
                        "levels": [{"label": "强推荐或一线选择", "new_label": "可选或二线选择"}],
                    }
                ],
            },
            status_code=400,
            code="weighted_scoring_rubric_level_label_conflict",
        )

    def test_weighted_scoring_light_edit_route_publish_false_rejects_archived_skill(self):
        self._assert_save_weighted_scoring_rejects(
            {
                "base_version_id": "base-version",
                "publish": False,
                "value_sources": [{"source_id": "guideline_recommendation_level", "label": "指南推荐强度（院内复核）"}],
            },
            status_code=409,
            code="skill_archived_must_restore_first",
            fetch_one_side_effect=[
                self._weighted_scoring_base_row(),
                {"skill_id": "skill-score", "status": "archived", "archived_at": None},
            ],
        )

    def test_weighted_scoring_light_edit_route_rejects_archived_and_drift_skill(self):
        self._assert_save_weighted_scoring_rejects(
            {
                "base_version_id": "base-version",
                "value_sources": [{"source_id": "guideline_recommendation_level", "label": "指南推荐强度（院内复核）"}],
            },
            status_code=409,
            code="skill_archived_must_restore_first",
            fetch_one_side_effect=[
                self._weighted_scoring_base_row(),
                {"skill_id": "skill-score", "status": "archived", "archived_at": None},
            ],
        )
        self._assert_save_weighted_scoring_rejects(
            {
                "base_version_id": "base-version",
                "value_sources": [{"source_id": "guideline_recommendation_level", "label": "指南推荐强度（院内复核）"}],
            },
            status_code=409,
            code="skill_drift_repair_required",
            fetch_one_side_effect=[
                self._weighted_scoring_base_row(),
                {"skill_id": "skill-score", "status": "published", "archived_at": "2026-05-07T00:00:00Z"},
            ],
        )

    def test_weighted_scoring_light_edit_route_rejects_stale_base_version(self):
        captured: list[tuple[str, tuple]] = []

        def _fake_execute(_conn, sql, params=()):
            captured.append((sql, params))

        async def _run():
            return await save_weighted_scoring_light_edit(
                "skill-score",
                _FakeRequest(
                    {
                        "base_version_id": "base-version",
                        "value_sources": [
                            {"source_id": "guideline_recommendation_level", "label": "指南推荐强度（院内复核）"}
                        ],
                    }
                ),
                conn=object(),
                current_user=self._admin_user(),
            )

        with patch(
            "app.api.v1.skills.fetch_one",
            side_effect=[
                self._weighted_scoring_base_row(),
                {"skill_id": "skill-score", "status": "published", "archived_at": None},
                {"skill_version_id": "newer-version"},
            ],
        ), patch("app.api.v1.skills.execute", side_effect=_fake_execute):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(_run())
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(raised.exception.detail.get("code"), "weighted_scoring_base_version_not_current")
        self.assertFalse(captured)

    def test_weighted_scoring_light_edit_route_regression_gate_blocks_failed_suite(self):
        suite_row = {
            "suite_id": "suite-score",
            "skill_id": "skill-score",
            "archetype": "weighted_scoring",
            "suite_name": "score gate",
            "cases_json": json.dumps(
                [
                    {
                        "name": "wrong expected",
                        "values": {},
                        "expected": {"grade": "优先纳入"},
                    }
                ],
                ensure_ascii=False,
            ),
        }
        self._assert_save_weighted_scoring_rejects(
            {
                "base_version_id": "base-version",
                "regression_suite_id": "suite-score",
                "value_sources": [{"source_id": "guideline_recommendation_level", "label": "指南推荐强度（院内复核）"}],
            },
            status_code=409,
            code="regression_suite_gate_failed",
            fetch_one_side_effect=[self._weighted_scoring_base_row(), suite_row],
        )

    def test_weighted_scoring_light_edit_route_rejects_regression_suite_archetype_mismatch(self):
        suite_row = {
            "suite_id": "suite-decision",
            "skill_id": "skill-score",
            "archetype": "decision_tree",
            "suite_name": "wrong gate",
            "cases_json": json.dumps(
                [{"name": "dt", "parsed_text": "患者机械通气治疗。", "expected": {"outcome": "建议考虑 PPI/SUP 预防"}}],
                ensure_ascii=False,
            ),
        }
        self._assert_save_weighted_scoring_rejects(
            {
                "base_version_id": "base-version",
                "regression_suite_id": "suite-decision",
                "value_sources": [{"source_id": "guideline_recommendation_level", "label": "指南推荐强度（院内复核）"}],
            },
            status_code=400,
            code="regression_suite_archetype_mismatch",
            fetch_one_side_effect=[self._weighted_scoring_base_row(), suite_row],
        )

    def test_archetype_version_diff_reports_decision_tree_and_weighted_scoring_changes(self):
        decision_target = build_decision_tree_authoring_bundle(template_id="ppi_sup_decision_tree_v1")
        decision_target["archetype_config"]["criteria"][0]["label"] = "活动性消化道出血信号"

        with patch(
            "app.api.v1.skills.fetch_one",
            side_effect=[self._decision_tree_base_row(), self._decision_tree_base_row(decision_target)],
        ):
            decision_diff = get_archetype_version_diff(
                "skill-ppi",
                base_version_id="base-version",
                target_version_id="target-version",
                conn=object(),
                current_user=self._admin_user(),
            )
        self.assertEqual(decision_diff["data"]["archetype"], "decision_tree")
        self.assertTrue(any(item["path"].endswith(".label") for item in decision_diff["data"]["changes"]))

        weighted_target = build_weighted_scoring_authoring_bundle(template_id="centralized_procurement_weighted_scoring_v1")
        weighted_target["archetype_config"]["value_sources"][0]["label"] = "指南推荐强度（院内复核）"
        with patch(
            "app.api.v1.skills.fetch_one",
            side_effect=[self._weighted_scoring_base_row(), self._weighted_scoring_base_row(weighted_target)],
        ):
            weighted_diff = get_archetype_version_diff(
                "skill-score",
                base_version_id="base-version",
                target_version_id="target-version",
                conn=object(),
                current_user=self._admin_user(),
            )
        self.assertEqual(weighted_diff["data"]["archetype"], "weighted_scoring")
        self.assertTrue(any(item["path"].startswith("value_sources.") for item in weighted_diff["data"]["changes"]))

    def test_archetype_version_diff_reports_added_and_removed_nested_items(self):
        decision_base = build_decision_tree_authoring_bundle(template_id="ppi_sup_decision_tree_v1")
        decision_target = copy.deepcopy(decision_base)
        removed_criterion_id = decision_target["archetype_config"]["criteria"][0]["id"]
        decision_target["archetype_config"]["criteria"] = decision_target["archetype_config"]["criteria"][1:]
        decision_target["archetype_config"]["criteria"].append(
            {"id": "new_local_factor", "label": "新增院内因素", "keywords": ["院内新增"]}
        )
        with patch(
            "app.api.v1.skills.fetch_one",
            side_effect=[self._decision_tree_base_row(decision_base), self._decision_tree_base_row(decision_target)],
        ):
            decision_diff = get_archetype_version_diff(
                "skill-ppi",
                base_version_id="base-version",
                target_version_id="target-version",
                conn=object(),
                current_user=self._admin_user(),
            )
        decision_changes = {item["path"]: item for item in decision_diff["data"]["changes"]}
        self.assertEqual(decision_changes[f"criteria.{removed_criterion_id}.label"]["kind"], "removed")
        self.assertEqual(decision_changes["criteria.new_local_factor.label"]["kind"], "added")

        weighted_base = build_weighted_scoring_authoring_bundle(template_id="centralized_procurement_weighted_scoring_v1")
        weighted_target = copy.deepcopy(weighted_base)
        clinical_children = weighted_target["archetype_config"]["indicators"][0]["children"]
        guideline_rule = clinical_children[1]["scoring_rule"]
        guideline_rule["levels"].append({"label": "新增推荐等级", "points": 4})
        cost_rule = weighted_target["archetype_config"]["indicators"][2]["children"][1]["scoring_rule"]
        cost_rule["rules"].append({"when": {"field": "price_decrease_percent", "gte": 50}, "points": 10})
        weighted_target["archetype_config"]["normalization"]["grade_rules"].append({"gte": 95, "grade": "重点优先"})
        with patch(
            "app.api.v1.skills.fetch_one",
            side_effect=[self._weighted_scoring_base_row(weighted_base), self._weighted_scoring_base_row(weighted_target)],
        ):
            weighted_diff = get_archetype_version_diff(
                "skill-score",
                base_version_id="base-version",
                target_version_id="target-version",
                conn=object(),
                current_user=self._admin_user(),
            )
        weighted_changes = {item["path"]: item for item in weighted_diff["data"]["changes"]}
        self.assertEqual(weighted_changes["rules.guideline_recommendation.levels.3.label"]["kind"], "added")
        self.assertEqual(weighted_changes["rules.cost_effectiveness.rules.3.points"]["kind"], "added")
        self.assertEqual(weighted_changes["normalization.grade_rules.3.grade"]["kind"], "added")

    def test_archetype_version_diff_rejects_unsupported_and_mismatched_archetypes(self):
        linear_row = self._decision_tree_base_row(
            build_linear_artifact_authoring_bundle(blueprint=BLUEPRINT_REGISTRY["inpatient_medication_record"])
        )
        with patch("app.api.v1.skills.fetch_one", side_effect=[linear_row, linear_row]):
            with self.assertRaises(HTTPException) as unsupported:
                get_archetype_version_diff(
                    "skill-linear",
                    base_version_id="base-version",
                    target_version_id="target-version",
                    conn=object(),
                    current_user=self._admin_user(),
                )
        self.assertEqual(unsupported.exception.status_code, 400)
        self.assertEqual(unsupported.exception.detail.get("code"), "unsupported_archetype_diff")

        weighted_as_ppi = self._decision_tree_base_row(
            build_weighted_scoring_authoring_bundle(template_id="centralized_procurement_weighted_scoring_v1")
        )
        with patch("app.api.v1.skills.fetch_one", side_effect=[self._decision_tree_base_row(), weighted_as_ppi]):
            with self.assertRaises(HTTPException) as mismatch:
                get_archetype_version_diff(
                    "skill-ppi",
                    base_version_id="base-version",
                    target_version_id="target-version",
                    conn=object(),
                    current_user=self._admin_user(),
                )
        self.assertEqual(mismatch.exception.status_code, 400)
        self.assertEqual(mismatch.exception.detail.get("code"), "archetype_diff_mismatch")

    def test_authoring_bundle_from_row_rejects_unknown_expected_archetype(self):
        with self.assertRaises(HTTPException) as raised:
            _authoring_bundle_from_row(self._weighted_scoring_base_row(), expected_archetype="weighted-scoring")
        self.assertEqual(raised.exception.status_code, 400)
        self.assertEqual(raised.exception.detail.get("code"), "unknown_expected_archetype:weighted-scoring")

    def test_decision_tree_preview_batch_route_scores_expected_cases_without_persisting(self):
        result = self._preview_decision_tree_batch(
            {
                "base_version_id": "base-version",
                "cases": [
                    {
                        "name": "major factor",
                        "parsed_text": "患者机械通气治疗，需评估 SUP 预防。",
                        "expected": {
                            "outcome": "建议考虑 PPI/SUP 预防",
                            "matched_branch": "达到 SUP 高危预防条件",
                            "matched_groups_contains": "SUP 主要危险因素",
                            "criteria": {"机械通气": True},
                        },
                    },
                    {
                        "name": "intentional mismatch",
                        "parsed_text": "患者入住 ICU。",
                        "expected": {"outcome": "建议考虑 PPI/SUP 预防"},
                    },
                ],
            }
        )
        data = result["data"]
        self.assertEqual(data["total"], 2)
        self.assertEqual(data["passed"], 1)
        self.assertEqual(data["failed"], 1)
        self.assertEqual(data["skipped"], 0)
        self.assertEqual(data["results"][0]["status"], "passed")
        self.assertEqual(data["results"][1]["status"], "failed")
        self.assertTrue(data["results"][0]["passed"])
        self.assertFalse(data["results"][1]["passed"])
        self.assertEqual(data["results"][1]["failures"][0]["field"], "outcome")

    def test_decision_tree_preview_batch_route_marks_cases_without_expected_as_skipped(self):
        result = self._preview_decision_tree_batch(
            {
                "base_version_id": "base-version",
                "cases": [{"name": "exploratory", "parsed_text": "患者机械通气治疗。"}],
            }
        )
        data = result["data"]
        self.assertEqual(data["passed"], 0)
        self.assertEqual(data["failed"], 0)
        self.assertEqual(data["skipped"], 1)
        self.assertEqual(data["results"][0]["status"], "skipped")
        self.assertFalse(data["results"][0]["passed"])

    def test_decision_tree_preview_batch_route_reports_ambiguous_criterion_contains_match(self):
        result = self._preview_decision_tree_batch(
            {
                "base_version_id": "base-version",
                "criteria": [
                    {
                        "id": "active_gi_bleeding",
                        "label": "消化道出血",
                        "keywords": ["消化道出血"],
                    },
                    {
                        "id": "coagulopathy",
                        "label": "消化道出血相关凝血异常",
                        "keywords": ["凝血功能异常"],
                    },
                ],
                "cases": [
                    {
                        "name": "ambiguous contains",
                        "parsed_text": "患者消化道出血并有凝血功能异常。",
                        "expected": {"criteria": {"出血": True}},
                    }
                ],
            }
        )
        data = result["data"]
        self.assertEqual(data["passed"], 0)
        self.assertEqual(data["failed"], 1)
        self.assertEqual(data["results"][0]["status"], "failed")
        self.assertEqual(data["results"][0]["failures"][0]["actual"], "ambiguous_contains_match")

    def test_decision_tree_preview_batch_route_uses_unsaved_keyword_edits(self):
        result = self._preview_decision_tree_batch(
            {
                "base_version_id": "base-version",
                "criteria": [
                    {
                        "id": "active_gi_bleeding",
                        "label": "存在活动性消化道出血或柏油样便",
                        "keywords": ["柏油样便"],
                    }
                ],
                "cases": [
                    {
                        "name": "unsaved keyword",
                        "parsed_text": "患者出现柏油样便，需评估。",
                        "expected": {
                            "outcome": "需要治疗性评估",
                            "matched_branch": "已出现消化道出血相关信息",
                            "criteria": {"柏油样便": "命中"},
                        },
                    }
                ],
            }
        )
        data = result["data"]
        self.assertEqual(data["passed"], 1)
        self.assertEqual(data["failed"], 0)
        self.assertEqual(data["edited"]["criteria"], 1)

    def test_decision_tree_preview_batch_route_rejects_forbidden_fields(self):
        raised = self._assert_preview_decision_tree_batch_rejects(
            {"base_version_id": "base-version", "cases": [], "status": "published", "branches": []},
            status_code=400,
            code="unsupported_field",
        )
        self.assertEqual(raised.detail.get("fields"), ["branches", "status"])

    def test_decision_tree_preview_batch_route_rejects_empty_cases(self):
        self._assert_preview_decision_tree_batch_rejects(
            {"base_version_id": "base-version", "cases": []},
            status_code=422,
            code="invalid_decision_tree_preview_batch_request",
        )

    def test_decision_tree_preview_batch_route_rejects_nested_extra_fields(self):
        self._assert_preview_decision_tree_batch_rejects(
            {
                "base_version_id": "base-version",
                "criteria": [{"id": "active_gi_bleeding", "data_path": "patient_facts.evil"}],
                "cases": [{"name": "case", "parsed_text": "患者入住 ICU。"}],
            },
            status_code=422,
            code="invalid_decision_tree_preview_batch_request",
        )

    def test_decision_tree_preview_batch_route_rejects_too_many_cases(self):
        self._assert_preview_decision_tree_batch_rejects(
            {
                "base_version_id": "base-version",
                "cases": [{"name": f"case-{index}", "parsed_text": "患者入住 ICU。"} for index in range(21)],
            },
            status_code=422,
            code="invalid_decision_tree_preview_batch_request",
        )

    def test_decision_tree_preview_batch_route_rejects_too_long_case_text(self):
        self._assert_preview_decision_tree_batch_rejects(
            {
                "base_version_id": "base-version",
                "cases": [{"name": "too long", "parsed_text": "x" * 20001}],
            },
            status_code=422,
            code="invalid_decision_tree_preview_batch_request",
        )

    def test_from_blueprint_authoring_bundle_is_linear_artifact_v1(self):
        from app.api.v1.skills_from_blueprint import _authoring_bundle

        blueprint = BLUEPRINT_REGISTRY["inpatient_medication_record"]
        bundle = _authoring_bundle(blueprint)

        self.assertEqual(bundle["builder_version"], "archetype_v1")
        self.assertEqual(bundle["archetype"], "linear_artifact")
        self.assertEqual(bundle["artifact_kind"], "inpatient_medication_record")
        self.assertNotIn("artifact_blueprint", bundle)
        self.assertEqual(bundle["archetype_config"]["sections"], blueprint["sections"])

    def test_generate_artifact_accepts_linear_artifact_authoring_bundle(self):
        blueprint = BLUEPRINT_REGISTRY["inpatient_medication_record"]
        bundle = build_linear_artifact_authoring_bundle(
            blueprint=blueprint,
            template_parameters={"specialty_focus": "cardiology", "attention_points": ["用药时间轴"]},
        )
        generated = {
            "sections": [
                {
                    "section_id": item["section_id"],
                    "block_type": item["block_type"],
                    "title": item["title"],
                    "data": {"text": "ok"} if item["block_type"] == "narrative" else {},
                }
                for item in blueprint["sections"]
            ]
        }
        state = {
            "run_id": "run-1",
            "case_id": "case-1",
            "current_case_skill_run_id": "csr-1",
            "review_types": ["medication_analysis_case_review"],
            "skill_meta_bundle": {
                "medication_analysis_case_review": {
                    "skill_id": "skill-1",
                    "output_object_types": ["review_artifact"],
                }
            },
            "skill_authoring_bundle": {
                "medication_analysis_case_review": bundle,
            },
            "patient_facts": {},
            "parsed_text": "测试病历文本",
        }
        fake_llm = _FakeLLM(generated)
        with patch(
            "app.graph.nodes.generate_artifact_from_blueprint.get_llm_client",
            return_value=fake_llm,
        ):
            result = generate_artifact_from_blueprint(state)

        self.assertEqual(result["artifact_blueprint"]["builder_version"], "archetype_v1")
        self.assertEqual(result["artifact_blueprint"]["template_parameters"]["specialty_focus"], "cardiology")
        self.assertEqual(result["report"]["final_outcome"], "normal")
        self.assertEqual(result["platform_document_outputs"][0]["artifact_kind"], "inpatient_medication_record")
        sent_blueprint = fake_llm.calls[0]["context"]["artifact_blueprint"]
        self.assertEqual(sent_blueprint["template_parameters"]["attention_points"], ["用药时间轴"])

    def test_generate_artifact_uses_degraded_local_fallback_when_llm_returns_empty_sections(self):
        blueprint = BLUEPRINT_REGISTRY["inpatient_medication_record"]
        state = {
            "run_id": "run-1",
            "case_id": "case-1",
            "current_case_skill_run_id": "csr-1",
            "review_types": ["medication_analysis_case_review"],
            "skill_meta_bundle": {
                "medication_analysis_case_review": {
                    "skill_id": "skill-1",
                    "output_object_types": ["review_artifact"],
                }
            },
            "skill_authoring_bundle": {
                "medication_analysis_case_review": {"artifact_blueprint": blueprint}
            },
            "patient_facts": {"chief_complaint": "反复上腹痛伴恶心三天"},
            "parsed_text": (
                "姓名：张三 性别：男 年龄：56岁。主要诊断为胆总管结石伴胆管炎，"
                "其他诊断包括高血压病与脂肪肝。给予补液、抗感染、抑酸及解痉治疗，"
                "出院记录注明低脂饮食、按时复诊及监测肝功能。"
            ),
        }
        with patch(
            "app.graph.nodes.generate_artifact_from_blueprint.get_llm_client",
            return_value=_FakeLLM({}),
        ):
            result = generate_artifact_from_blueprint(state)

        content = result["platform_document_outputs"][0]["output"]
        self.assertEqual(result["report"]["final_outcome"], "insufficient_info")
        self.assertEqual(len(content["sections"]), len(blueprint["sections"]))
        self.assertEqual(content["_meta"]["degraded_reason"], "local_fallback")
        self.assertIn(
            {"code": "artifact_generation_used_local_fallback", "section_id": ""},
            content["_warnings"],
        )
        summary = next(section for section in content["sections"] if section["section_id"] == "patient_summary")
        self.assertEqual(summary["data"]["patient_name"], "张三")
        self.assertEqual(summary["data"]["chief_complaint"], "反复上腹痛伴恶心三天")
        timeline = next(section for section in content["sections"] if section["section_id"] == "medication_timeline")
        self.assertGreaterEqual(len(timeline["data"]["rows"]), 1)
        self.assertTrue(result["platform_document_outputs"][0]["degraded"])
        narrative = next(section for section in content["sections"] if section["section_id"] == "therapy_assessment")
        self.assertIn("抗感染", narrative["data"]["text"])

    def test_local_fallback_does_not_emit_biliary_terms_for_unrelated_case(self):
        blueprint = BLUEPRINT_REGISTRY["inpatient_medication_record"]
        state = {
            "run_id": "run-1",
            "case_id": "case-1",
            "current_case_skill_run_id": "csr-1",
            "review_types": ["medication_analysis_case_review"],
            "skill_meta_bundle": {
                "medication_analysis_case_review": {
                    "skill_id": "skill-1",
                    "output_object_types": ["review_artifact"],
                }
            },
            "skill_authoring_bundle": {
                "medication_analysis_case_review": {"artifact_blueprint": blueprint}
            },
            "patient_facts": {"chief_complaint": "活动后气促伴下肢水肿一周"},
            "parsed_text": (
                "姓名：李四 性别：男性 年龄：72岁。主要诊断为慢性心力衰竭急性加重，"
                "合并高血压病、2型糖尿病。住院期间给予利尿、控制血压、监测电解质等处理。"
            ),
        }
        with patch(
            "app.graph.nodes.generate_artifact_from_blueprint.get_llm_client",
            return_value=_FakeLLM({}),
        ):
            result = generate_artifact_from_blueprint(state)

        content_text = str(result["platform_document_outputs"][0]["output"])
        self.assertNotIn("ERCP", content_text)
        self.assertNotIn("胆总管", content_text)
        self.assertNotIn("胆道感染", content_text)
        self.assertNotIn("脂肪肝", content_text)
        self.assertIn("病历文本未明确提及治疗/用药类别。", content_text)
        self.assertNotIn("病历文本明确提及的治疗/用药类别包括：未在病历中明确体现", content_text)

    def test_empty_llm_sections_blocks_non_inpatient_artifact_kind(self):
        blueprint = BLUEPRINT_REGISTRY["medication_review_report"]
        state = {
            "run_id": "run-1",
            "case_id": "case-1",
            "current_case_skill_run_id": "csr-1",
            "review_types": ["medication_analysis_case_review"],
            "skill_meta_bundle": {
                "medication_analysis_case_review": {
                    "skill_id": "skill-1",
                    "output_object_types": ["review_artifact"],
                }
            },
            "skill_authoring_bundle": {
                "medication_analysis_case_review": {"artifact_blueprint": blueprint}
            },
            "patient_facts": {},
            "parsed_text": "测试病历文本",
        }
        with patch(
            "app.graph.nodes.generate_artifact_from_blueprint.get_llm_client",
            return_value=_FakeLLM({}),
        ):
            result = generate_artifact_from_blueprint(state)

        self.assertEqual(result["report"]["final_outcome"], "blocked")
        self.assertTrue(result["platform_document_outputs"][0]["error"])
        self.assertIn("artifact_generation_empty_sections", result["platform_document_outputs"][0]["output"]["raw_output"])

    def test_workflow_routes_artifact_only_skill_without_selected_skill_ids(self):
        state = {
            "review_types": ["medication_analysis_case_review"],
            "runtime_options": {},
            "skill_meta_bundle": {
                "medication_analysis_case_review": {
                    "output_object_types": ["review_artifact"],
                    "reasoning_mode": "artifact_only",
                }
            },
        }

        self.assertEqual(_select_skill_path(state), "artifact")

    def test_workflow_does_not_route_multi_review_type_to_single_artifact_node(self):
        state = {
            "review_types": ["medication_analysis_case_review", "ppi_medication_review"],
            "runtime_options": {},
            "skill_meta_bundle": {
                "medication_analysis_case_review": {
                    "output_object_types": ["review_artifact"],
                    "reasoning_mode": "artifact_only",
                },
                "ppi_medication_review": {
                    "reasoning_mode": "rule_based",
                },
            },
        }

        self.assertEqual(_select_skill_path(state), "rules_only")

    def test_review_artifact_content_meta_fields_must_be_non_empty(self):
        content = self._valid_artifact_content()
        content["_meta"]["source_case_skill_run_id"] = ""

        with self.assertRaises(HTTPException) as raised:
            _validate_content_json(content)

        self.assertEqual(raised.exception.status_code, 422)
        self.assertEqual(raised.exception.detail["code"], "empty_meta_fields")
        self.assertIn("source_case_skill_run_id", raised.exception.detail["fields"])

    def test_review_artifact_section_title_must_be_non_empty(self):
        content = self._valid_artifact_content()
        content["sections"][0]["title"] = " "

        with self.assertRaises(HTTPException) as raised:
            _validate_content_json(content)

        self.assertEqual(raised.exception.status_code, 422)
        self.assertIn("sections[0].title must be non-empty", str(raised.exception.detail))

    def test_review_artifact_patch_preserves_generated_at_and_adds_last_edited_at(self):
        old_content = self._valid_artifact_content()
        new_content = self._valid_artifact_content()
        new_content["_meta"]["generated_at"] = "2099-01-01T00:00:00Z"
        new_content["sections"][0]["data"] = {"text": "edited"}

        merged = _merge_editable_content_json(
            old_content=old_content,
            new_content=new_content,
            edited_at="2026-05-06T02:03:04Z",
        )

        self.assertEqual(merged["_meta"]["generated_at"], "2026-05-06T01:02:03Z")
        self.assertEqual(merged["_meta"]["last_edited_at"], "2026-05-06T02:03:04Z")
        self.assertEqual(merged["sections"][0]["data"]["text"], "edited")

    def test_review_artifact_patch_rejects_immutable_meta_changes(self):
        old_content = self._valid_artifact_content()
        new_content = self._valid_artifact_content()
        new_content["_meta"]["blueprint_id"] = "other_blueprint"

        with self.assertRaises(HTTPException) as raised:
            _merge_editable_content_json(
                old_content=old_content,
                new_content=new_content,
                edited_at="2026-05-06T02:03:04Z",
            )

        self.assertEqual(raised.exception.status_code, 422)
        self.assertEqual(raised.exception.detail["code"], "blueprint_id_immutable")
        self.assertEqual(raised.exception.detail["field"], "blueprint_id")

    def test_artifact_markdown_renderer_handles_table_sections(self):
        markdown = render_artifact_markdown(
            {
                "artifact_id": "a1",
                "artifact_kind": "inpatient_medication_record",
                "title": "住院药历",
                "content_json": {
                    "_meta": {},
                    "_warnings": [],
                    "sections": [
                        {
                            "section_id": "medication_timeline",
                            "block_type": "table",
                            "title": "住院用药时间轴",
                            "data": {"rows": [{"time": "D1", "medication": "阿司匹林"}]},
                        }
                    ],
                },
            }
        )
        self.assertIn("# 住院药历", markdown)
        self.assertIn("| time | medication |", markdown)
        self.assertIn("| D1 | 阿司匹林 |", markdown)

    def test_audit_payload_tolerates_llm_event_without_model_version(self):
        from app.tools.write_audit import build_audit_payload

        payload = build_audit_payload(
            run_id="run-1",
            report={"overall_summary": "ok"},
            trace=[],
            skill_versions=[],
            llm_events=[{"model_name": "unit-test-model", "prompt_hash": "hash-1"}],
        )

        self.assertEqual(payload["model_name"], "unit-test-model")
        self.assertEqual(payload["model_version"], "phase1-mvp")


if __name__ == "__main__":
    unittest.main()
