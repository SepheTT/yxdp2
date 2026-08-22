from __future__ import annotations

import unittest

from app.services.document_rag_question_plan_service import (
    _annotations_are_semantically_complete,
    build_question_plan,
)


class DocumentRagQuestionPlanServiceTests(unittest.TestCase):
    def test_empty_annotation_is_semantically_incomplete(self) -> None:
        proposed = [{"unit_id": "unit_1", "question_span": "哪些对象属于高风险人群？"}]

        self.assertFalse(_annotations_are_semantically_complete(
            {"units": [{
                "unit_id": "unit_1",
                "fact_targets": [],
                "requested_dimensions": [],
            }]},
            proposed_units=proposed,
        ))

    def test_one_sided_comparison_annotation_is_semantically_incomplete(self) -> None:
        proposed = [{"unit_id": "unit_1", "question_span": "对象A与对象B的建议有何不同？"}]

        self.assertFalse(_annotations_are_semantically_complete(
            {"units": [{
                "unit_id": "unit_1",
                "fact_targets": ["对象A"],
                "requested_dimensions": [],
            }]},
            proposed_units=proposed,
        ))
        self.assertTrue(_annotations_are_semantically_complete(
            {"units": [{
                "unit_id": "unit_1",
                "fact_targets": ["对象A", "对象B"],
                "requested_dimensions": ["建议有何不同"],
            }]},
            proposed_units=proposed,
        ))
    def test_parallel_identifiers_cannot_be_silently_collapsed(self) -> None:
        plan, _meta = build_question_plan(
            question="请分别说明 AXI、BXR 和 CTP 的阈值。",
            readable_documents=[],
            call_fn=lambda _context: (
                {
                    "units": [{
                        "unit_id": "unit_1",
                        "fact_targets": ["AXI"],
                        "requested_dimensions": ["阈值"],
                    }]
                },
                {"llm_mode": "remote"},
            ),
        )

        retrieval_queries = " ".join(
            str(unit.get("retrieval_query") or "") for unit in plan["units"]
        )
        self.assertTrue(all(value in retrieval_queries for value in ("AXI", "BXR", "CTP")))
        self.assertTrue(all(not unit["fact_targets"] for unit in plan["units"]))
        self.assertGreaterEqual(len(plan["units"]), 3)

    def test_explicit_titles_are_source_constraints_not_fact_targets(self) -> None:
        title = "文档甲规范.pdf"
        plan, _meta = build_question_plan(
            question="比较《文档甲规范》和《文档乙规范》的相同点与差异。",
            readable_documents=[
                {"doc_id": "a", "doc_title": title},
                {"doc_id": "b", "doc_title": "文档乙规范.pdf"},
            ],
            call_fn=lambda context: (
                {
                    "units": [
                        {
                            "unit_id": item["unit_id"],
                            "fact_targets": [],
                            "requested_dimensions": [
                                value
                                for value in ("相同点", "差异")
                                if value in item["question_span"]
                            ],
                        }
                        for item in context["proposed_units"]
                    ]
                },
                {"llm_mode": "remote"},
            ),
        )

        source_ids = {
            item["doc_id"]
            for unit in plan["units"]
            for item in unit["source_constraints"]
        }
        fact_targets = {
            value
            for unit in plan["units"]
            for value in unit["fact_targets"]
        }
        self.assertEqual(source_ids, {"a", "b"})
        self.assertNotIn("文档甲规范", fact_targets)
        self.assertNotIn("文档乙规范", fact_targets)

    def test_version_number_inside_source_title_is_not_a_hard_constraint(self) -> None:
        title = "规范（2022版）.pdf"
        plan, _ = build_question_plan(
            question="根据《规范（2022版）》，指标A的阈值是什么？",
            readable_documents=[{"doc_id": "doc", "doc_title": title}],
            call_fn=lambda context: ({
                "units": [{
                    "unit_id": context["proposed_units"][0]["unit_id"],
                    "fact_targets": ["指标A"],
                    "requested_dimensions": ["阈值"],
                }],
            }, {"llm_mode": "remote"}),
        )

        self.assertEqual(plan["units"][0]["hard_constraints"], [])

    def test_planner_failure_keeps_host_units(self) -> None:
        plan, meta = build_question_plan(
            question="甲项、乙项和丙项分别是什么？",
            readable_documents=[],
            call_fn=lambda _context: (_ for _ in ()).throw(RuntimeError("boom")),
        )

        self.assertEqual(plan["plan_status"], "fallback_host_units")
        self.assertEqual(meta["planner_mode"], "fallback_host_units")
        self.assertGreaterEqual(len(plan["units"]), 3)
        self.assertTrue(all(unit["retrieval_terms"] for unit in plan["units"]))
        self.assertTrue(all(unit["origin"] == "host_semantic_fallback" for unit in plan["units"]))
        self.assertNotIn(
            "甲项、乙项和丙项分别是什么",
            {target for unit in plan["units"] for target in unit["fact_targets"]},
        )

    def test_numeric_qualifier_is_not_a_fact_target(self) -> None:
        plan, _meta = build_question_plan(
            question="18 kg儿童使用药物A的剂量是什么？",
            readable_documents=[],
            call_fn=lambda _context: (
                {
                    "units": [{
                        "unit_id": "unit_1",
                        "fact_targets": ["kg", "18 kg儿童", "药物A"],
                        "requested_dimensions": ["剂量"],
                    }]
                },
                {"llm_mode": "remote"},
            ),
        )

        unit = plan["units"][0]
        self.assertEqual(unit["fact_targets"], ["药物A"])
        self.assertEqual(unit["hard_constraints"][0]["question_span"], "18 kg")

    def test_postposed_dimension_is_shared_by_parallel_units(self) -> None:
        plan, _meta = build_question_plan(
            question="AXI、BXR 的诊断阈值分别是多少？",
            readable_documents=[],
            call_fn=lambda context: (
                {
                    "units": [
                        {
                            "unit_id": item["unit_id"],
                            "fact_targets": [
                                value for value in ("AXI", "BXR")
                                if value in item["question_span"]
                            ],
                            "requested_dimensions": ["诊断阈值"]
                            if "诊断阈值" in item["question_span"] else [],
                        }
                        for item in context["proposed_units"]
                    ]
                },
                {"llm_mode": "remote"},
            ),
        )

        self.assertEqual(len(plan["units"]), 2)
        self.assertTrue(all(unit["requested_dimensions"] == ["诊断阈值"] for unit in plan["units"]))
        self.assertTrue(all(unit["answer_form"] == "scalar" for unit in plan["units"]))

    def test_population_context_is_separate_from_fact_target(self) -> None:
        plan, _meta = build_question_plan(
            question="老年患者使用药物A有哪些注意事项？",
            readable_documents=[],
            call_fn=lambda _context: ({
                "units": [{
                    "unit_id": "unit_1", "fact_targets": ["药物A"],
                    "context_qualifiers": ["老年患者"],
                    "requested_dimensions": ["注意事项"],
                }]
            }, {"llm_mode": "remote"}),
        )

        unit = plan["units"][0]
        self.assertEqual(unit["fact_targets"], ["药物A"])
        self.assertEqual(unit["context_qualifiers"], ["老年患者"])

    def test_unjoined_disease_and_drug_cannot_become_parallel_fact_axis(self) -> None:
        question = "18 kg儿童患流感，奥司他韦治疗剂量和疗程是什么？"
        plan, meta = build_question_plan(
            question=question,
            readable_documents=[],
            call_fn=lambda context: ({
                "units": [{
                    "unit_id": context["proposed_units"][0]["unit_id"],
                    "fact_targets": ["流感", "奥司他韦"],
                    "context_qualifiers": ["儿童"],
                    "requested_dimensions": ["治疗剂量", "疗程"],
                }],
            }, {"llm_mode": "remote"}),
        )

        self.assertEqual(plan["plan_status"], "fallback_host_units")
        self.assertEqual(plan["units"][0]["fact_targets"], [])
        self.assertEqual(meta["planner_mode"], "fallback_host_units")

    def test_enumeration_uses_core_entity_instead_of_generic_patient_role(self) -> None:
        question = "哪些儿童流感患儿属于重症或危重症的高风险人群？"
        plan, _meta = build_question_plan(
            question=question,
            readable_documents=[],
            call_fn=lambda context: ({
                "units": [{
                    "unit_id": context["proposed_units"][0]["unit_id"],
                    "fact_targets": ["儿童流感患儿"],
                    "requested_dimensions": ["重症或危重症的高风险人群"],
                }],
            }, {"llm_mode": "remote"}),
        )

        self.assertEqual(plan["units"][0]["answer_form"], "enumerate")
        self.assertEqual(plan["units"][0]["fact_targets"], ["儿童流感"])

    def test_scoped_two_document_reference_binds_both_unique_sources(self) -> None:
        plan, _meta = build_question_plan(
            question="两份PPI共识对PPI与氯吡格雷联用建议有哪些异同？",
            readable_documents=[
                {"doc_id": "a", "doc_title": "质子泵抑制剂优化应用专家共识.pdf"},
                {"doc_id": "b", "doc_title": "质子泵抑制剂审方规则专家共识.pdf"},
            ],
            call_fn=lambda context: ({
                "units": [{
                    "unit_id": context["proposed_units"][0]["unit_id"],
                    "fact_targets": ["PPI", "氯吡格雷"],
                    "requested_dimensions": ["联用建议", "异同"],
                }],
            }, {"llm_mode": "remote"}),
        )

        self.assertEqual(len(plan["units"]), 1)
        self.assertEqual(
            {item["doc_id"] for item in plan["units"][0]["source_constraints"]},
            {"a", "b"},
        )
        self.assertEqual(plan["units"][0]["answer_form"], "compare")
        self.assertEqual(plan["units"][0]["relation_frames"], [{
            "relation_id": "relation_1",
            "participants": ["PPI", "氯吡格雷"],
            "predicate_span": "联用建议",
            "comparison_modes": ["similarity", "difference"],
        }])
        self.assertEqual(plan["units"][0]["requested_dimensions"], ["联用建议"])

    def test_independent_entity_attribute_comparison_is_not_relation_frame(self) -> None:
        question = "比较设备A和设备B的功率差异。"
        plan, _meta = build_question_plan(
            question=question,
            readable_documents=[
                {"doc_id": "a", "doc_title": "手册甲.pdf"},
                {"doc_id": "b", "doc_title": "手册乙.pdf"},
            ],
            call_fn=lambda context: ({
                "units": [{
                    "unit_id": context["proposed_units"][0]["unit_id"],
                    "fact_targets": ["设备A", "设备B"],
                    "requested_dimensions": ["功率差异"],
                }],
            }, {"llm_mode": "remote"}),
        )

        self.assertEqual(plan["units"][0]["relation_frames"], [])

    def test_non_comparison_joint_scheme_is_one_relation(self) -> None:
        question = "根除失败后，对象A加对象B双联补救方案应如何使用？"
        plan, _meta = build_question_plan(
            question=question,
            readable_documents=[],
            call_fn=lambda context: ({
                "units": [{
                    "unit_id": context["proposed_units"][0]["unit_id"],
                    "fact_targets": ["对象A", "对象B"],
                    "requested_dimensions": ["使用"],
                }],
            }, {"llm_mode": "remote"}),
        )

        unit = plan["units"][0]
        self.assertEqual(unit["plan_status"] if "plan_status" in unit else plan["plan_status"], "planned")
        self.assertEqual(unit["requested_dimensions"], [])
        self.assertEqual(unit["relation_frames"], [{
            "relation_id": "relation_1",
            "participants": ["对象A", "对象B"],
            "predicate_span": "双联补救方案",
            "comparison_modes": [],
        }])

    def test_planner_failure_keeps_literal_joint_relation_axes(self) -> None:
        question = "场景失败后，对象A加对象B双联补救方案应如何使用？"
        plan, meta = build_question_plan(
            question=question,
            readable_documents=[],
            call_fn=lambda _context: (_ for _ in ()).throw(RuntimeError("planner down")),
        )

        unit = plan["units"][0]
        self.assertEqual(plan["plan_status"], "fallback_host_units")
        self.assertEqual(meta["planner_mode"], "fallback_host_units")
        self.assertEqual(unit["fact_targets"], ["A", "B"])
        self.assertEqual(unit["requested_dimensions"], [])
        self.assertEqual(
            unit["relation_frames"][0]["participants"],
            ["A", "B"],
        )

    def test_planner_failure_recovers_source_constrained_comparison_relation(self) -> None:
        title_a = "来源甲共识.pdf"
        title_b = "来源乙共识.pdf"
        question = f"请比较《{title_a}》和《{title_b}》对PPI与氯吡格雷联用建议的异同。"
        plan, meta = build_question_plan(
            question=question,
            readable_documents=[
                {"doc_id": "a", "doc_title": title_a},
                {"doc_id": "b", "doc_title": title_b},
            ],
            call_fn=lambda _context: (_ for _ in ()).throw(RuntimeError("planner down")),
        )

        unit = plan["units"][0]
        self.assertEqual(plan["plan_status"], "fallback_host_units")
        self.assertEqual(meta["planner_mode"], "fallback_host_units")
        self.assertEqual(unit["fact_targets"], ["PPI", "氯吡格雷"])
        self.assertEqual(unit["requested_dimensions"], ["联用建议"])
        self.assertEqual(unit["relation_frames"], [{
            "relation_id": "relation_1",
            "participants": ["PPI", "氯吡格雷"],
            "predicate_span": "联用建议",
            "comparison_modes": ["similarity", "difference"],
        }])

    def test_ambiguous_scoped_document_reference_requires_clarification(self) -> None:
        plan, meta = build_question_plan(
            question="两份PPI共识有哪些异同？",
            readable_documents=[
                {"doc_id": "a", "doc_title": "共识甲.pdf"},
                {"doc_id": "b", "doc_title": "共识乙.pdf"},
                {"doc_id": "c", "doc_title": "共识丙.pdf"},
            ],
            call_fn=lambda _context: self.fail("ambiguous source must not call planner"),
        )

        self.assertEqual(plan["plan_status"], "needs_clarification")
        self.assertEqual(plan["reason_codes"], ["source_reference_ambiguous"])
        self.assertEqual(meta["planner_call_count"], 0)

    def test_full_pdf_titles_do_not_split_comparison_object_relation(self) -> None:
        title_a = "质子泵抑制剂优化应用专家共识.pdf"
        title_b = "质子泵抑制剂审方规则专家共识.pdf"
        question = f"请比较《{title_a}》和《{title_b}》对PPI与氯吡格雷联用建议的异同。"
        plan, _meta = build_question_plan(
            question=question,
            readable_documents=[
                {"doc_id": "a", "doc_title": title_a},
                {"doc_id": "b", "doc_title": title_b},
            ],
            call_fn=lambda context: ({
                "units": [{
                    "unit_id": context["proposed_units"][0]["unit_id"],
                    "fact_targets": ["PPI", "氯吡格雷"],
                    "requested_dimensions": ["联用建议", "异同"],
                }],
            }, {"llm_mode": "remote"}),
        )

        self.assertEqual(len(plan["units"]), 1)
        self.assertIn("PPI与氯吡格雷", plan["units"][0]["question_span"])
        self.assertEqual(plan["units"][0]["answer_form"], "compare")

    def test_source_filtering_revalidates_planner_semantics(self) -> None:
        question = "比较《文档甲规范》和《文档乙规范》中PPI建议的异同。"
        plan, meta = build_question_plan(
            question=question,
            readable_documents=[
                {"doc_id": "a", "doc_title": "文档甲规范.pdf"},
                {"doc_id": "b", "doc_title": "文档乙规范.pdf"},
            ],
            call_fn=lambda context: ({
                "units": [{
                    "unit_id": context["proposed_units"][0]["unit_id"],
                    "fact_targets": ["文档甲规范", "PPI"],
                    "requested_dimensions": ["异同"],
                }],
            }, {"llm_mode": "remote"}),
        )

        self.assertEqual(plan["plan_status"], "fallback_host_units")
        self.assertEqual(plan["units"][0]["origin"], "host_semantic_fallback")
        self.assertEqual(plan["units"][0]["fact_targets"], [])
        self.assertEqual(
            meta["planner_error_code"],
            "question_plan_annotation_incomplete",
        )


if __name__ == "__main__":
    unittest.main()
