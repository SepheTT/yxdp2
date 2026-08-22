from __future__ import annotations

import unittest

from app.services.document_dual_layer_rag_service import (
    _drop_exclusively_conflicting_groups,
    _recover_fragment_cover_span,
    _recover_layout_whitespace_quote,
    assess_answerability,
)


class DocumentRagUnitContractTests(unittest.TestCase):
    def test_exclusively_conflicting_group_is_hidden_from_model(self) -> None:
        candidates = [
            {
                "candidate_id": "wrong", "retrieval_group_id": "wrong-group",
                "constraint_conflicts": [{"unit_id": "unit_1"}],
            },
            {
                "candidate_id": "right", "retrieval_group_id": "right-group",
                "constraint_matches": [{"unit_id": "unit_1"}],
            },
            {"candidate_id": "neutral", "retrieval_group_id": "neutral-group"},
        ]

        result = _drop_exclusively_conflicting_groups(candidates)

        self.assertEqual([item["candidate_id"] for item in result], ["right", "neutral"])

    def test_reordered_table_fields_recover_one_exact_cover_span(self) -> None:
        source = "表格行：剂型: 胶囊；剂量: 45 mg；名称: 药物A"
        recovered = _recover_fragment_cover_span(
            "名称: 药物A\n表格行：剂型: 胶囊；剂量: 45 mg",
            source,
        )

        self.assertEqual(recovered, source)
        self.assertIn(recovered, source)

    def test_ellipsis_between_exact_table_fragments_recovers_source_span(self) -> None:
        source = "表格行：年龄: >15~23 kg；剂量: 45 mg；名称: 药物A"
        recovered = _recover_fragment_cover_span(
            "名称: 药物A...年龄: >15~23 kg；剂量: 45 mg",
            source,
        )

        self.assertEqual(recovered, "年龄: >15~23 kg；剂量: 45 mg；名称: 药物A")

    def test_layout_whitespace_quote_recovers_exact_source_span(self) -> None:
        source = "前文 PPI 试验性治疗\n阳性的标准是 RSI 评分降低≥6。 后文"
        recovered = _recover_layout_whitespace_quote(
            "PPI 试验性治疗阳性的标准是 RSI 评分降低≥6。",
            source,
        )

        self.assertEqual(recovered, "PPI 试验性治疗\n阳性的标准是 RSI 评分降低≥6。")
        self.assertIn(recovered, source)

    def test_same_subject_allows_long_contiguous_question_overlap(self) -> None:
        plan = {"units": [{
            "unit_id": "unit_1", "question_span": "哪些儿童流感患儿属于高风险人群？",
            "fact_targets": ["儿童流感"], "source_constraints": [],
            "hard_constraints": [], "requested_dimensions": [],
        }]}
        result, _meta = assess_answerability(
            question="哪些儿童流感患儿属于高风险人群？", question_plan=plan,
            candidates=[{
                "candidate_id": "candidate-1", "doc_id": "doc-1",
                "evidence_tier": "source_document",
                "text": "儿童流感高危人群包括低龄儿童和基础病患儿。",
            }],
            call_fn=lambda _context: ({
                "question_targets": [], "retrieval_focus_terms": [],
                "disposition_hint": "none", "clarifying_question": "",
                "resolved_claims": [{
                    "unit_id": "unit_1", "text": "低龄儿童和基础病患儿属于高危人群。",
                    "supports": [{
                        "candidate_id": "candidate-1",
                        "exact_quote": "儿童流感高危人群包括低龄儿童和基础病患儿。",
                        "fact_subject": "儿童流感高危人群", "subject_relation": "same",
                    }],
                }],
                "unresolved_claims": [],
            }, {"llm_mode": "remote"}),
        )

        self.assertEqual(result["answerability"], "direct")

    def test_instance_relation_is_proven_by_candidate_context_not_question_identity(self) -> None:
        plan = {
            "units": [{
                "unit_id": "unit_1",
                "question_span": "类别A应如何使用？",
                "fact_targets": ["类别A"],
                "source_constraints": [],
                "hard_constraints": [],
                "requested_dimensions": [],
            }]
        }
        result, _meta = assess_answerability(
            question="类别A应如何使用？",
            question_plan=plan,
            candidates=[{
                "candidate_id": "candidate-1",
                "doc_id": "doc-1",
                "evidence_tier": "source_document",
                "text": "类别A包含实例甲；实例甲的推荐用法为每日一次。",
                "section_path": [],
            }],
            call_fn=lambda _context: ({
                "question_targets": [],
                "retrieval_focus_terms": [],
                "disposition_hint": "none",
                "clarifying_question": "",
                "resolved_claims": [{
                    "unit_id": "unit_1",
                    "text": "实例甲的推荐用法为每日一次。",
                    "answered_dimensions": [],
                    "supports": [{
                        "candidate_id": "candidate-1",
                        "exact_quote": "类别A包含实例甲；实例甲的推荐用法为每日一次。",
                        "fact_subject": "实例甲",
                        "subject_relation": "instance_of",
                    }],
                }],
                "unresolved_claims": [],
            }, {"llm_mode": "remote"}),
        )

        self.assertEqual(result["answerability"], "direct")
        self.assertEqual(result["object_relation_counts"]["instance_of"], 1)
        self.assertNotIn("subject_identity_mismatch", result["support_rejection_codes"])

    def test_contextual_subject_requires_target_on_same_document_page(self) -> None:
        plan = {"units": [{
            "unit_id": "unit_1",
            "question_span": "老年患者使用对象A有哪些注意事项？",
            "fact_targets": ["对象A"],
            "context_qualifiers": ["老年患者"],
            "source_constraints": [],
            "hard_constraints": [],
            "requested_dimensions": ["注意事项"],
        }]}
        candidates = [
            {
                "candidate_id": "target-context", "doc_id": "doc-1", "page_no": 7,
                "evidence_tier": "source_document", "text": "对象A的药学特性。",
            },
            {
                "candidate_id": "recommendation", "doc_id": "doc-1", "page_no": 7,
                "evidence_tier": "source_document",
                "text": "对于老年患者，应从低剂量开始并密切监测。",
            },
        ]
        model_result = {
            "question_targets": [], "retrieval_focus_terms": [],
            "disposition_hint": "none", "clarifying_question": "",
            "resolved_claims": [{
                "unit_id": "unit_1", "text": "应从低剂量开始并密切监测。",
                "answered_dimensions": ["注意事项"],
                "supports": [{
                    "candidate_id": "recommendation",
                    "exact_quote": "对于老年患者，应从低剂量开始并密切监测。",
                    "fact_subject": "老年患者",
                    "subject_relation": "contextual_same",
                }],
            }],
            "unresolved_claims": [],
        }

        accepted, _meta = assess_answerability(
            question="老年患者使用对象A有哪些注意事项？",
            question_plan=plan,
            candidates=candidates,
            call_fn=lambda _context: (model_result, {"llm_mode": "remote"}),
        )
        rejected, _meta = assess_answerability(
            question="老年患者使用对象A有哪些注意事项？",
            question_plan=plan,
            candidates=[
                {**candidates[0], "page_no": 6},
                candidates[1],
            ],
            call_fn=lambda _context: (model_result, {"llm_mode": "remote"}),
        )

        self.assertEqual(accepted["answerability"], "direct")
        self.assertEqual(rejected["answerability"], "none")
        self.assertIn("contextual_subject_unproven", rejected["support_rejection_codes"])

    def test_missing_host_unit_cannot_be_reported_direct(self) -> None:
        plan = {
            "units": [
                {
                    "unit_id": "unit_1", "question_span": "对象A阈值",
                    "fact_targets": ["对象A"], "source_constraints": [],
                    "hard_constraints": [], "requested_dimensions": ["阈值"],
                },
                {
                    "unit_id": "unit_2", "question_span": "对象B阈值",
                    "fact_targets": ["对象B"], "source_constraints": [],
                    "hard_constraints": [], "requested_dimensions": ["阈值"],
                },
            ]
        }
        result, _meta = assess_answerability(
            question="对象A阈值；对象B阈值",
            question_plan=plan,
            candidates=[{
                "candidate_id": "candidate-1", "doc_id": "doc-1",
                "evidence_tier": "source_document", "text": "对象A阈值为10。",
            }],
            call_fn=lambda _context: ({
                "question_targets": [], "retrieval_focus_terms": [],
                "disposition_hint": "none", "clarifying_question": "",
                "resolved_claims": [{
                    "unit_id": "unit_1", "text": "对象A阈值为10。",
                    "answered_dimensions": ["阈值"],
                    "supports": [{
                        "candidate_id": "candidate-1", "exact_quote": "对象A阈值为10。",
                        "fact_subject": "对象A", "subject_relation": "same",
                    }],
                }],
                "unresolved_claims": [],
            }, {"llm_mode": "remote"}),
        )

        self.assertEqual(result["answerability"], "partial")
        self.assertEqual(
            {item["unit_id"]: item["status"] for item in result["unit_outcomes"]},
            {"unit_1": "answered", "unit_2": "unsupported"},
        )
        self.assertEqual(result["unanswered_question_spans"], ["对象B阈值"])

    def test_required_source_is_checked_independently_from_fact_subject(self) -> None:
        plan = {
            "units": [{
                "unit_id": "unit_1", "question_span": "对象A结论",
                "fact_targets": ["对象A"],
                "source_constraints": [{"doc_id": "required-doc", "doc_title": "指定文档"}],
                "hard_constraints": [], "requested_dimensions": [],
            }]
        }
        result, _meta = assess_answerability(
            question="根据指定文档说明对象A结论",
            question_plan=plan,
            candidates=[{
                "candidate_id": "candidate-1", "doc_id": "other-doc",
                "evidence_tier": "source_document", "text": "对象A结论为真。",
            }],
            call_fn=lambda _context: ({
                "question_targets": [], "retrieval_focus_terms": [],
                "disposition_hint": "none", "clarifying_question": "",
                "resolved_claims": [{
                    "unit_id": "unit_1", "text": "对象A结论为真。",
                    "supports": [{
                        "candidate_id": "candidate-1", "exact_quote": "对象A结论为真。",
                        "fact_subject": "对象A", "subject_relation": "same",
                    }],
                }],
                "unresolved_claims": [],
            }, {"llm_mode": "remote"}),
        )

        self.assertEqual(result["answerability"], "source_blocked")
        self.assertIn("source_constraint_mismatch", result["support_rejection_codes"])

    def test_matching_range_prevents_sibling_rows_from_blocking_unit(self) -> None:
        plan = {
            "units": [{
                "unit_id": "unit_1", "question_span": "18 kg时对象A的剂量和疗程",
                "fact_targets": ["对象A"], "source_constraints": [],
                "hard_constraints": [{"value": 18.0, "unit_token": "kg"}],
                "requested_dimensions": ["剂量", "疗程"],
            }]
        }
        result, _meta = assess_answerability(
            question="18 kg时对象A的剂量和疗程",
            question_plan=plan,
            candidates=[
                {
                    "candidate_id": "matching-row", "doc_id": "doc-1",
                    "evidence_tier": "source_document",
                    "text": "对象A；范围 >15~23 kg；剂量45；疗程5天。",
                    "constraint_matches": [{"unit_id": "unit_1"}],
                },
                {
                    "candidate_id": "sibling-row", "doc_id": "doc-1",
                    "evidence_tier": "source_document",
                    "text": "对象A；范围 >23~40 kg；剂量60；疗程5天。",
                    "constraint_conflicts": [{"unit_id": "unit_1"}],
                },
            ],
            call_fn=lambda _context: ({
                "question_targets": [], "retrieval_focus_terms": [],
                "disposition_hint": "none", "clarifying_question": "",
                "resolved_claims": [{
                    "unit_id": "unit_1", "text": "对象A剂量45，疗程5天。",
                    "answered_dimensions": ["剂量", "疗程"],
                    "supports": [{
                        "candidate_id": "matching-row",
                        "exact_quote": "对象A；范围 >15~23 kg；剂量45；疗程5天。",
                        "fact_subject": "对象A", "subject_relation": "same",
                    }],
                }],
                "unresolved_claims": [],
            }, {"llm_mode": "remote"}),
        )

        self.assertEqual(result["answerability"], "direct")
        self.assertEqual(result["unit_outcomes"][0]["status"], "answered")

    def test_all_declared_ranges_conflicting_blocks_unit(self) -> None:
        plan = {
            "units": [{
                "unit_id": "unit_1", "question_span": "18 kg时对象A的剂量",
                "fact_targets": ["对象A"], "source_constraints": [],
                "hard_constraints": [{"value": 18.0, "unit_token": "kg"}],
                "requested_dimensions": ["剂量"],
            }]
        }
        result, _meta = assess_answerability(
            question="18 kg时对象A的剂量", question_plan=plan,
            candidates=[{
                "candidate_id": "wrong-row", "doc_id": "doc-1",
                "evidence_tier": "source_document", "text": "对象A；范围 >23~40 kg。",
                "constraint_conflicts": [{"unit_id": "unit_1"}],
            }],
            call_fn=lambda _context: ({
                "question_targets": [], "retrieval_focus_terms": [],
                "disposition_hint": "none", "clarifying_question": "",
                "resolved_claims": [], "unresolved_claims": [],
            }, {"llm_mode": "remote"}),
        )

        self.assertEqual(result["answerability"], "constraint_blocked")


if __name__ == "__main__":
    unittest.main()
