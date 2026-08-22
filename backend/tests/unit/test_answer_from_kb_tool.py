from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services.knowledge_source_projection_service import HostReceiptRegistry
from app.services.tool_runtime.answer_from_kb_tool import (
    _annotate_hard_constraint_conflicts,
    _prioritize_constraint_groups,
    _strip_model_citations,
    _unit_query,
    _unit_queries,
    _limit_question_plan_groups,
    _rank_question_plan_groups,
    build_answer_from_kb_runtime_tool,
)
from app.services.tool_runtime.evidence_tokens import EvidenceTokenLedger
from app.retrieval.pg_fts import _build_tsquery


class AnswerFromKbToolTests(unittest.TestCase):
    def test_conjunctive_lexical_query_preserves_all_analyzed_terms(self) -> None:
        disjunctive = _build_tsquery("对象A 老年患者")
        conjunctive = _build_tsquery("对象A 老年患者", operator=" & ")

        self.assertIn(" | ", disjunctive)
        self.assertIn(" & ", conjunctive)
        self.assertNotIn(" | ", conjunctive)

    def test_plan_group_ranking_inherits_subject_only_within_same_page(self) -> None:
        candidates = [
            {
                "candidate_id": "wrong-population",
                "retrieval_group_id": "wrong",
                "doc_id": "other-doc",
                "doc_title": "其他资料",
                "page_no": 2,
                "text": "老年患者的流行病学资料",
            },
            {
                "candidate_id": "subject-heading",
                "retrieval_group_id": "heading",
                "doc_id": "target-doc",
                "doc_title": "目标资料",
                "page_no": 7,
                "text": "对象A的药学特性",
            },
            {
                "candidate_id": "core-recommendation",
                "retrieval_group_id": "recommendation",
                "doc_id": "target-doc",
                "doc_title": "目标资料",
                "page_no": 7,
                "text": "对于老年患者，应从低剂量开始并密切监测。",
            },
            {
                "candidate_id": "same-page-table",
                "retrieval_group_id": "table",
                "doc_id": "target-doc",
                "doc_title": "目标资料",
                "page_no": 7,
                "text": "对象A的注意事项：单独配制。",
            },
        ]
        plan = {"units": [{
            "fact_targets": ["对象A"],
            "context_qualifiers": ["老年患者"],
            "requested_dimensions": ["注意事项"],
        }]}

        ranked = _rank_question_plan_groups(candidates, question_plan=plan)

        self.assertEqual(ranked[0]["candidate_id"], "core-recommendation")
        self.assertLess(
            [item["candidate_id"] for item in ranked].index("wrong-population"),
            len(ranked),
        )

    def test_unit_query_excludes_source_prefix_and_sibling_questions(self) -> None:
        query = _unit_query({
            "question_span": "根据长文档标题，RSI、",
            "fact_targets": ["RSI"],
            "requested_dimensions": ["诊断阈值"],
        })

        self.assertEqual(query, "RSI 诊断阈值")

    def test_unit_query_keeps_constraint_unit_but_not_point_value(self) -> None:
        query = _unit_query({
            "question_span": "18 kg时对象A的剂量",
            "fact_targets": ["对象A"],
            "requested_dimensions": ["剂量"],
            "hard_constraints": [{"value": 18.0, "unit_token": "kg"}],
        })

        self.assertEqual(query, "对象A 剂量 kg")
        self.assertNotIn("18", query)

    def test_unit_query_includes_non_numeric_context_qualifier(self) -> None:
        query = _unit_query({
            "question_span": "老年患者使用对象A有哪些注意事项？",
            "fact_targets": ["对象A"],
            "context_qualifiers": ["老年患者"],
            "requested_dimensions": ["注意事项"],
        })

        self.assertEqual(query, "对象A 老年患者 注意事项")

    def test_unit_queries_separate_context_and_answer_dimension(self) -> None:
        queries = _unit_queries({
            "fact_targets": ["对象A"],
            "context_qualifiers": ["老年患者"],
            "requested_dimensions": ["注意事项"],
        })

        self.assertEqual(
            queries,
            [
                "老年患者",
                "对象A 老年患者",
                "对象A 注意事项",
                "对象A 老年患者 注意事项",
            ],
        )

    def test_semantic_fallback_terms_drive_retrieval_without_becoming_targets(self) -> None:
        unit = {
            "fact_targets": [],
            "context_qualifiers": [],
            "requested_dimensions": [],
            "retrieval_terms": ["对象A", "高风险", "人群"],
            "retrieval_query": "哪些对象A属于高风险人群？",
        }

        self.assertEqual(_unit_query(unit), "哪些对象A属于高风险人群？")
        self.assertEqual(_unit_queries(unit), ["哪些对象A属于高风险人群？"])

    def test_generic_hard_constraint_annotation_keeps_all_candidates(self) -> None:
        candidates = [
            {"candidate_id": "header", "text": "规格表"},
            {"candidate_id": "low", "text": "适用范围: ≤15 kg；取值: A"},
            {"candidate_id": "match", "text": "适用范围: >15~23 kg；取值: B"},
            {"candidate_id": "high", "text": "适用范围: >23~40 kg；取值: C"},
        ]
        plan = {
            "units": [{
                "unit_id": "unit_1",
                "hard_constraints": [{"value": 18.0, "unit_token": "kg", "question_span": "18 kg"}],
            }]
        }

        result = _annotate_hard_constraint_conflicts(candidates, question_plan=plan)

        self.assertEqual([item["candidate_id"] for item in result], ["header", "low", "match", "high"])
        self.assertEqual(result[1]["constraint_conflicts"][0]["reason_code"], "hard_constraint_violation")
        self.assertNotIn("constraint_conflicts", result[2])
        self.assertEqual(result[2]["constraint_matches"][0]["reason_code"], "hard_constraint_match")
        self.assertIn("constraint_conflicts", result[3])

    def test_matching_constraint_group_is_prioritized_without_splitting(self) -> None:
        candidates = [
            {"candidate_id": "neutral-a", "retrieval_group_id": "g1"},
            {"candidate_id": "neutral-b", "retrieval_group_id": "g1"},
            {
                "candidate_id": "conflict", "retrieval_group_id": "g2",
                "constraint_conflicts": [{"unit_id": "unit_1"}],
            },
            {
                "candidate_id": "match", "retrieval_group_id": "g3",
                "constraint_matches": [{"unit_id": "unit_1"}],
            },
        ]

        result = _prioritize_constraint_groups(candidates)

        self.assertEqual(
            [item["candidate_id"] for item in result],
            ["match", "neutral-a", "neutral-b", "conflict"],
        )

    def test_constraint_match_does_not_outrank_the_planned_fact_target(self) -> None:
        candidates = _annotate_hard_constraint_conflicts([
            {
                "candidate_id": "wrong-object",
                "retrieval_group_id": "wrong",
                "source_type": "table_row",
                "text": "对象B适用范围 <20 kg，结果为10。表注：对象A存在特殊说明。",
            },
            {
                "candidate_id": "right-object",
                "retrieval_group_id": "right",
                "source_type": "table_row",
                "text": "对象A适用范围 >15~23 kg，结果为45。",
            },
        ], question_plan={"units": [{
            "unit_id": "unit_1",
            "fact_targets": ["对象A", "目标病症"],
            "hard_constraints": [{
                "value": 18.0,
                "unit_token": "kg",
                "question_span": "18 kg",
            }],
        }]})

        ranked = _rank_question_plan_groups(candidates, question_plan={"units": [{
            "unit_id": "unit_1",
            "fact_targets": ["对象A", "目标病症"],
            "hard_constraints": [{"value": 18.0, "unit_token": "kg"}],
        }]})

        self.assertEqual(ranked[0]["candidate_id"], "right-object")

    def test_required_sources_each_keep_a_complete_group_before_global_fill(self) -> None:
        candidates = [
            {
                "candidate_id": f"a-{index}",
                "retrieval_group_id": f"a-group-{index}",
                "doc_id": "doc-a",
            }
            for index in range(9)
        ] + [
            {
                "candidate_id": "b-1",
                "retrieval_group_id": "b-group",
                "doc_id": "doc-b",
            },
            {
                "candidate_id": "b-2",
                "retrieval_group_id": "b-group",
                "doc_id": "doc-b",
            },
        ]

        result = _limit_question_plan_groups(candidates, question_plan={"units": [{
            "source_constraints": [{"doc_id": "doc-a"}, {"doc_id": "doc-b"}],
        }]})

        self.assertEqual(len({item["retrieval_group_id"] for item in result}), 8)
        self.assertEqual(
            [item["candidate_id"] for item in result if item["doc_id"] == "doc-b"],
            ["b-1", "b-2"],
        )

    def test_required_sources_reserve_each_unit_document_lane(self) -> None:
        candidates = [
            {
                "candidate_id": f"a-{index}",
                "retrieval_group_id": f"a-group-{index}",
                "doc_id": "doc-a",
                "text": f"对象甲资料 {index}",
                "_rerank_score": 100.0 - index,
            }
            for index in range(7)
        ] + [
            {
                "candidate_id": "b-alpha",
                "retrieval_group_id": "b-alpha-group",
                "doc_id": "doc-b",
                "text": "对象甲资料",
                "_rerank_score": 99.0,
            },
            {
                "candidate_id": "b-beta",
                "retrieval_group_id": "b-beta-group",
                "doc_id": "doc-b",
                "text": "对象乙唯一证据",
                "_rerank_score": 1.0,
            },
        ]
        plan = {"units": [
            {
                "unit_id": "u1",
                "fact_targets": ["对象甲"],
                "source_constraints": [{"doc_id": "doc-a"}, {"doc_id": "doc-b"}],
            },
            {
                "unit_id": "u2",
                "fact_targets": ["对象乙"],
                "source_constraints": [{"doc_id": "doc-a"}, {"doc_id": "doc-b"}],
            },
        ]}

        result = _limit_question_plan_groups(candidates, question_plan=plan)

        self.assertIn("b-beta", [item["candidate_id"] for item in result])

    def test_independent_table_footnote_cannot_supply_row_target_score(self) -> None:
        plan = {"units": [{
            "unit_id": "unit_1",
            "fact_targets": ["对象A"],
            "hard_constraints": [{"value": 18.0, "unit_token": "kg"}],
        }]}
        candidates = _annotate_hard_constraint_conflicts([
            {
                "candidate_id": "wrong-row",
                "retrieval_group_id": "wrong",
                "doc_id": "doc",
                "membership_role": "row",
                "source_type": "table_row",
                "text": "对象B适用范围 >15~23 kg，结果10。表注：对象A另见说明",
            },
            {
                "candidate_id": "wrong-note",
                "retrieval_group_id": "wrong",
                "doc_id": "doc",
                "membership_role": "footnote",
                "source_type": "table_footnote",
                "text": "表注：对象A另见说明",
            },
            {
                "candidate_id": "right-row",
                "retrieval_group_id": "right",
                "doc_id": "doc",
                "membership_role": "row",
                "source_type": "table_row",
                "text": "对象A适用范围 >15~23 kg，结果45",
            },
        ], question_plan=plan)

        ranked = _rank_question_plan_groups(candidates, question_plan=plan)

        self.assertEqual(ranked[0]["candidate_id"], "right-row")

    def test_model_authored_citation_forms_are_removed_before_host_sources(self) -> None:
        text, count = _strip_model_citations(
            "结论《假指南》第9页 [12] 【3】 参考文献 8 https://fake.test/a DOI:10.1000/fake"
        )

        self.assertGreaterEqual(count, 6)
        for marker in ("《", "第9页", "[12]", "【3】", "参考文献", "http", "DOI"):
            self.assertNotIn(marker, text)

    def test_terminal_answer_mints_only_selected_receipts_and_tokens(self) -> None:
        candidates = [
            {
                "candidate_id": "selected",
                "doc_id": "doc-1",
                "doc_title": "文档甲.pdf",
                "page_no": 8,
                "chunk_id": "chunk-1",
                "text": "对象A的条件为18 kg，结果为45。",
                "retrieval_scores": {"lexical": 1.0},
            },
            {
                "candidate_id": "discarded",
                "doc_id": "doc-2",
                "doc_title": "文档乙.pdf",
                "page_no": 1,
                "chunk_id": "chunk-2",
                "text": "无关内容",
            },
        ]
        question_plan = {
            "plan_status": "planned",
            "units": [{
                "unit_id": "unit_1",
                "question_span": "对象A在18 kg条件下的结果是什么？",
                "fact_targets": ["对象A"],
                "hard_constraints": [{"value": 18.0, "unit_token": "kg"}],
                "source_constraints": [],
                "requested_dimensions": ["结果"],
            }],
        }
        registry = HostReceiptRegistry(request_id="test", run_id="run-1")
        ledger = EvidenceTokenLedger(run_id="run-1")

        def mint(hit):
            return registry.mint(
                document_id=hit["doc_id"], document_name=hit["doc_title"],
                usage="citation", runtime_owner="tool_runtime", chunk_id=hit["chunk_id"],
                page_no=hit["page_no"], excerpt=hit["text"], origin_run_id="run-1",
            ).source_ref

        with patch(
            "app.services.tool_runtime.answer_from_kb_tool._readable_documents",
            return_value=[],
        ), patch(
            "app.services.tool_runtime.answer_from_kb_tool.build_question_plan",
            return_value=(question_plan, {"planner_mode": "remote"}),
        ), patch(
            "app.services.tool_runtime.answer_from_kb_tool._retrieve_unit_candidates",
            return_value=(candidates, {"retrieval_status": "complete"}),
        ), patch(
            "app.services.tool_runtime.answer_from_kb_tool.assess_answerability",
            return_value=(
                {
                    "answerability": "direct",
                    "answer_text": "结果为45《伪造来源》第99页。",
                    "selected_candidate_ids": ["selected"],
                    "unanswered_question_spans": [],
                    "resolved_claims": [{"unit_id": "unit_1", "text": "结果为45"}],
                    "unit_outcomes": [{"unit_id": "unit_1", "status": "answered"}],
                },
                {"visible_candidate_count": 2, "structured_retry_count": 0},
            ),
        ):
            builder = build_answer_from_kb_runtime_tool(
                object(), user_id="u1", question="对象A在18 kg条件下的结果是什么？",
                dual_layer_scope={"ordinary_kb_doc_ids": ["doc-1", "doc-2"]},
                receipt_minter=mint,
            )
            result = builder.build_executor(
                SimpleNamespace(),
                SimpleNamespace(
                    knowledge_receipt_registry=registry,
                    evidence_ledger=ledger,
                ),
            )({}).payload

        self.assertTrue(result["terminal"])
        self.assertEqual(result["control"], "terminate")
        self.assertEqual(result["terminal_reason"], "default_agent_kb_v2")
        self.assertEqual(len(result["adopted_sources"]), 1)
        self.assertEqual(len(registry.receipts), 1)
        self.assertEqual(len(ledger), 1)
        self.assertNotIn("伪造来源", result["output"])
        self.assertIn("文档甲.pdf（第 8 页）", result["output"])
        self.assertEqual(result["trace_step"]["removed_citation_count"], 1)

    def test_double_generation_failure_is_safe_terminal_without_evidence(self) -> None:
        plan = {
            "plan_status": "planned",
            "units": [{
                "unit_id": "unit_1",
                "question_span": "对象A是什么？",
                "fact_targets": ["对象A"],
                "hard_constraints": [],
                "source_constraints": [],
                "requested_dimensions": [],
            }],
        }
        registry = HostReceiptRegistry(request_id="test", run_id="run-2")
        with patch(
            "app.services.tool_runtime.answer_from_kb_tool._readable_documents",
            return_value=[],
        ), patch(
            "app.services.tool_runtime.answer_from_kb_tool.build_question_plan",
            return_value=(plan, {"planner_mode": "remote"}),
        ), patch(
            "app.services.tool_runtime.answer_from_kb_tool._retrieve_unit_candidates",
            return_value=([{
                "candidate_id": "c1", "doc_id": "d1", "doc_title": "文档.pdf",
                "text": "对象A是一个对象。",
            }], {"retrieval_status": "complete"}),
        ), patch(
            "app.services.tool_runtime.answer_from_kb_tool.assess_answerability",
            side_effect=__import__(
                "app.services.document_dual_layer_rag_service",
                fromlist=["DocumentRagGenerationError"],
            ).DocumentRagGenerationError("failed"),
        ):
            builder = build_answer_from_kb_runtime_tool(
                object(), user_id="u1", question="对象A是什么？",
                dual_layer_scope={"ordinary_kb_doc_ids": ["d1"]},
                receipt_minter=lambda _hit: "source_ref",
            )
            result = builder.build_executor(
                SimpleNamespace(),
                SimpleNamespace(
                    knowledge_receipt_registry=registry,
                    evidence_ledger=EvidenceTokenLedger(run_id="run-2"),
                ),
            )({}).payload

        self.assertEqual(result["answerability"], "generation_error")
        self.assertEqual(result["decision_status"], "error")
        self.assertEqual(result["resolved_claims"], [])
        self.assertEqual(result["adopted_sources"], [])
        self.assertEqual(result["evidence_refs"], [])


if __name__ == "__main__":
    unittest.main()
