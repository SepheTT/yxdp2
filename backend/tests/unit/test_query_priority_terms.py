from __future__ import annotations

from unittest import TestCase

from app.retrieval.linearrag.drug_normalizer import normalize_drug_name
from app.retrieval.linearrag.medical_ner import extract_entities
from app.retrieval.query_priority_terms import (
    augment_query_with_source_constraints,
    dosage_evidence_sufficient,
    prioritize_candidates,
    query_priority_profile,
    select_lexical_anchor_facets,
    select_lexical_dimension_facets,
    select_lexical_entity_facets,
    select_lexical_query_facets,
    select_lexical_query_terms,
    select_lexical_residual_relation_facets,
)
from app.retrieval.pg_fts import lexical_terms
from app.services.document_ingest_contract import analyze_search_text


class QueryPriorityTermsTests(TestCase):
    def test_unknown_relation_facets_are_literal_bounded_and_stable(self) -> None:
        cases = {
            "奥美拉唑的适应症": ["适应", "应症"],
            "奥美拉唑的适应证": ["适应", "应证"],
            "奥美拉唑用于什么": ["用于"],
            "奥美拉唑有哪些禁忌": ["禁忌"],
            "奥美拉唑需要监测什么": ["需要", "要监", "监测"],
        }

        for query, expected in cases.items():
            with self.subTest(query=query):
                facets = select_lexical_residual_relation_facets(query)
                self.assertEqual(facets, expected)
                self.assertEqual(
                    facets,
                    select_lexical_residual_relation_facets(query),
                )
                self.assertLessEqual(len(facets), 8)
                self.assertNotIn("奥美拉唑", facets)

        self.assertEqual(
            select_lexical_residual_relation_facets("奥美拉唑 30mg 的疗程"),
            [],
        )

    def test_residual_relation_facets_exclude_all_classified_signals(self) -> None:
        expected = {
            "PPI疗程": {
                "entity": ["ppi"],
                "dimension": ["疗程"],
                "residual": [],
            },
            "PPI相互作用": {
                "entity": ["ppi"],
                "dimension": ["相互", "作用"],
                "residual": [],
            },
            "奥美拉唑的适应症": {
                "entity": ["奥美拉唑"],
                "dimension": [],
                "residual": ["适应", "应症"],
            },
            "奥美拉唑的规格": {
                "entity": ["奥美拉唑"],
                "dimension": ["规格"],
                "residual": [],
            },
        }

        for query, values in expected.items():
            with self.subTest(query=query):
                entity = select_lexical_entity_facets(query)
                anchor = select_lexical_anchor_facets(query)
                dimension = select_lexical_dimension_facets(query)
                residual = select_lexical_residual_relation_facets(query)
                self.assertEqual(entity, values["entity"])
                self.assertEqual(dimension, values["dimension"])
                self.assertEqual(residual, values["residual"])
                self.assertFalse(set(entity) & set(residual))
                self.assertFalse(set(anchor) & set(residual))
                self.assertFalse(set(dimension) & set(residual))

        self.assertLessEqual(
            len(select_lexical_residual_relation_facets("甲乙丙丁戊己庚辛壬癸")),
            8,
        )

    def test_longest_drug_span_keeps_shorter_entity_out_of_longer_query(self) -> None:
        self.assertEqual(
            select_lexical_entity_facets("艾司奥美拉唑的适应症"),
            ["艾司奥美拉唑"],
        )
        self.assertEqual(
            select_lexical_entity_facets("奥美拉唑与艾司奥美拉唑的差异"),
            ["奥美拉唑", "艾司奥美拉唑"],
        )

    def test_exact_entity_and_relation_rank_before_substring_only(self) -> None:
        ranked = prioritize_candidates(
            "奥美拉唑的适应症",
            [
                {
                    "chunk_id": "substring-relation",
                    "text": "艾司奥美拉唑适应症包括胃食管反流病。",
                    "retrieval_score": 1.0,
                },
                {
                    "chunk_id": "exact-only",
                    "text": "奥美拉唑规格为20mg。",
                    "retrieval_score": 0.9,
                },
                {
                    "chunk_id": "exact-relation",
                    "text": "奥美拉唑适应症包括胃溃疡。",
                    "retrieval_score": 0.1,
                },
                {
                    "chunk_id": "score-only",
                    "text": "适应症背景资料。",
                    "retrieval_score": 2.0,
                },
            ],
            4,
        )

        self.assertEqual(
            [item["chunk_id"] for item in ranked],
            ["exact-relation", "exact-only", "substring-relation", "score-only"],
        )
        self.assertFalse(ranked[2]["_query_entity_match"])
        self.assertTrue(ranked[2]["_query_entity_substring_match"])

    def test_query_facets_preserve_frozen_entities_and_answer_dimensions(self) -> None:
        cases = {
            "根据知识库，可疑咽喉反流性疾病患者的 RSI 和 RFS 初步诊断阈值分别是多少？": (
                "rsi", "rfs", "初步", "诊断", "阈值",
            ),
            "《国家基本药物目录（2026年版）》中，奥司他韦收录了哪些剂型和规格？": (
                "2026", "奥司他韦", "剂型", "规格",
            ),
            "奥美拉唑或艾司奥美拉唑与氯吡格雷联用是否必须换成其他 PPI？请同时说明作用机制、证据不确定性和共识最终建议。": (
                "ppi", "奥美拉唑", "艾司奥美拉唑", "氯吡格雷", "作用", "机制", "证据", "不确", "建议",
            ),
            "PPI表格批量筛查时，哪些药物与PPI同用需要进入相互作用维度复核？还需要检查哪些事实完整性和特殊人群字段？": (
                "ppi", "相互", "作用", "事实", "完整", "特殊", "人群",
            ),
        }

        for query, required in cases.items():
            with self.subTest(query=query):
                facets = select_lexical_query_facets(query)
                self.assertEqual(facets, select_lexical_query_facets(query))
                self.assertLessEqual(len(facets), 16)
                for facet in required:
                    self.assertIn(facet, facets)

        self.assertNotIn(
            "clopidogrel",
            select_lexical_query_facets("氯吡格雷与 PPI 联用建议"),
        )
        catalog_facets = select_lexical_query_facets(
            "《国家基本药物目录（2026年版）》中，奥司他韦有哪些剂型和规格？"
        )
        self.assertLess(
            catalog_facets.index("奥司他韦"),
            catalog_facets.index("2026"),
        )

    def test_dimension_facets_are_compact_non_overlapping_query_literals(self) -> None:
        facets = select_lexical_dimension_facets(
            "请说明初步诊断阈值、证据不确定性、最终建议、事实完整性和特殊人群。"
        )

        for facet in ("初步", "诊断", "阈值", "证据", "不确", "定性", "最终", "建议", "事实", "完整", "特殊", "人群"):
            self.assertIn(facet, facets)
        self.assertNotIn("步诊", facets)

    def test_anchor_facets_exclude_generic_answer_dimensions(self) -> None:
        facets = select_lexical_anchor_facets(
            "18 kg儿童使用奥司他韦时，请说明单次治疗剂量和规格"
        )

        for facet in ("奥司他韦", "18kg"):
            self.assertIn(facet, facets)
        for facet in ("18", "kg", "次", "儿童", "治疗", "剂量", "规格"):
            self.assertNotIn(facet, facets)

        entity_facets = select_lexical_entity_facets(
            "18 kg儿童使用奥司他韦和 PPI"
        )
        self.assertEqual(entity_facets, ["奥司他韦", "ppi"])

    def test_query_selection_preserves_late_frozen_constraints_within_24_terms(self) -> None:
        cases = {
            "根据知识库，可疑咽喉反流性疾病患者的 RSI 和 RFS 初步诊断阈值分别是多少？请引用文档和页码。": (
                "rsi", "rfs", "阈值",
            ),
            "《国家基本药物目录（2026年版）》中，奥司他韦收录了哪些剂型和规格？": (
                "2026", "奥司", "司他", "他韦", "剂型", "规格",
            ),
            "奥美拉唑或艾司奥美拉唑与氯吡格雷联用是否必须换成其他 PPI？请同时说明作用机制、证据不确定性和共识最终建议。": (
                "ppi", "氯吡", "吡格", "格雷", "作用", "机制", "证据", "不确", "建议",
            ),
            "PPI表格批量筛查时，哪些药物与PPI同用需要进入相互作用维度复核？还需要检查哪些事实完整性和特殊人群字段？": (
                "ppi", "相互", "作用", "事实", "完整", "特殊", "人群",
            ),
            "请结合《儿童流感诊疗及预防指南》和《国家基本药物目录（2026年版）》回答：18 kg儿童的奥司他韦治疗剂量是多少，目录中是否存在可直接匹配该单次剂量的规格？分别引用两个来源。": (
                "2026", "18", "kg", "奥司", "司他", "他韦", "治疗", "单次", "剂量", "规格",
            ),
        }

        for query, required in cases.items():
            with self.subTest(query=query):
                selected = select_lexical_query_terms(query, limit=24)
                self.assertLessEqual(len(selected), 24)
                self.assertEqual(selected, select_lexical_query_terms(query, limit=24))
                self.assertTrue(set(selected).issubset(analyze_search_text(query).split()))
                for term in required:
                    self.assertIn(term, selected)

    def test_prioritized_budget_recovers_tail_literals_without_expanding_24(self) -> None:
        query = (
            "请根据当前可访问知识库逐项核对背景说明、适用范围、一般原则、"
            "相关定义、常见情况和补充说明，并最终回答未标注具体规格时的规格处理。"
        )

        baseline = lexical_terms(query, limit=24)
        prioritized = select_lexical_query_terms(query, limit=24)

        self.assertEqual(len(baseline), 24)
        self.assertEqual(len(prioritized), 24)
        self.assertNotIn("规格", baseline)
        self.assertIn("规格", prioritized)
        self.assertEqual(prioritized, select_lexical_query_terms(query, limit=24))

    def test_query_selection_is_deduplicated_and_punctuation_safe(self) -> None:
        selected = select_lexical_query_terms(
            "PPI PPI RSI RFS eGFR 2026版，规格、规格",
            limit=24,
        )

        self.assertEqual(len(selected), len(set(selected)))
        for term in ("ppi", "rsi", "rfs", "egfr", "2026", "规格"):
            self.assertIn(term, selected)
        self.assertEqual(select_lexical_query_terms("，。？！", limit=24), [])

    def test_augments_missing_numeric_boundary_and_parallel_intents(self) -> None:
        result = augment_query_with_source_constraints(
            "奥司他韦 儿童 流感 剂量",
            "15 kg儿童患流感时，奥司他韦治疗和预防的剂量、次数及疗程分别是什么？",
        )

        self.assertIn("15 kg", result.effective_query)
        self.assertIn("治疗", result.effective_query)
        self.assertIn("预防", result.effective_query)
        self.assertIn("疗程", result.effective_query)
        self.assertGreaterEqual(result.appended_constraint_count, 1)

    def test_augments_user_answer_dimensions_dropped_by_model_rewrite(self) -> None:
        result = augment_query_with_source_constraints(
            "奥美拉唑 艾司奥美拉唑 氯吡格雷 CYP2C19 推荐",
            (
                "奥美拉唑或艾司奥美拉唑与氯吡格雷联用是否必须换成其他 PPI？"
                "请同时说明作用机制、证据不确定性和共识最终建议。"
            ),
        )

        self.assertIn("作用机制", result.effective_query)
        self.assertIn("证据不确定性", result.effective_query)
        self.assertIn("最终建议", result.effective_query)
        self.assertGreaterEqual(result.appended_intent_count, 3)

    def test_recognizes_equivalent_units_and_preserves_ranges_dates_and_versions(self) -> None:
        equivalent = augment_query_with_source_constraints(
            "儿童 15kg 治疗",
            "体重15公斤儿童如何治疗？",
        )
        self.assertEqual(equivalent.appended_constraint_count, 0)

        bounded = augment_query_with_source_constraints(
            "指南 儿童",
            "按2024版指南，年龄≥6岁且体重20~40 kg的儿童预防疗程是什么？",
        )
        for literal in ("2024版", "≥6岁", "20~40 kg"):
            self.assertIn(literal, bounded.effective_query)
        self.assertIn("预防", bounded.effective_query)
        self.assertIn("疗程", bounded.effective_query)

    def test_anchor_facets_bind_spaced_numeric_units(self) -> None:
        self.assertEqual(
            select_lexical_anchor_facets("奥司他韦 18 kg 儿童"),
            ["奥司他韦", "18kg"],
        )
        self.assertEqual(
            select_lexical_anchor_facets("剂量 18 mg/kg"),
            ["18mg/kg"],
        )
        self.assertEqual(
            select_lexical_anchor_facets("18个月儿童"),
            ["18个月"],
        )

    def test_missing_source_does_not_invent_constraints(self) -> None:
        result = augment_query_with_source_constraints("奥司他韦 剂量", None)
        self.assertEqual(result.effective_query, "奥司他韦 剂量")
        self.assertEqual(result.source_status, "source_message_unavailable")
        self.assertEqual(result.appended_constraint_count, 0)

    def test_derives_bare_drug_name_without_changing_linearrag_contract(self) -> None:
        profile = query_priority_profile("玛巴洛沙韦儿童用法用量?")

        self.assertIn("玛巴洛沙韦", profile.entity_terms)
        self.assertIn("儿童", profile.intent_terms)
        self.assertIn("用法用量", profile.intent_terms)
        self.assertIsNone(normalize_drug_name("玛巴洛沙韦"))
        self.assertEqual(extract_entities("玛巴洛沙韦儿童用法用量?"), [])

    def test_brand_and_existing_generic_names_keep_canonical_expansions(self) -> None:
        self.assertIn("奥司他韦", query_priority_profile("奥司他韦儿童剂量").entity_terms)
        brand = query_priority_profile("速福达儿童剂量")
        self.assertIn("速福达", brand.entity_terms)
        self.assertIn("玛巴洛沙韦", brand.entity_terms)

    def test_priority_sort_lifts_complete_entity_and_preserves_no_entity_order(self) -> None:
        irrelevant = [
            {
                "chunk_id": f"noise-{index}",
                "text": "儿童系统应用用法与安全要求",
                "retrieval_score": 0.99 - index * 0.01,
            }
            for index in range(20)
        ]
        evidence = {
            "chunk_id": "dose-table",
            "text": "药物名称：玛巴洛沙韦；儿童体重 20~<80 kg；治疗剂量 40 mg；1次",
            "retrieval_score": 0.4,
        }

        ranked = prioritize_candidates(
            "玛巴洛沙韦儿童用法用量?",
            [*irrelevant, evidence],
            12,
        )
        self.assertEqual(ranked[0]["chunk_id"], "dose-table")
        self.assertTrue(ranked[0]["_query_entity_match"])

        original = prioritize_candidates("儿童一般治疗原则", irrelevant, 5)
        self.assertEqual([item["chunk_id"] for item in original], [f"noise-{i}" for i in range(5)])

    def test_reranked_entity_precedes_reserved_entity_with_incomparable_score(self) -> None:
        candidates = [
            {
                "chunk_id": "reranked",
                "text": "玛巴洛沙韦儿童剂量",
                "_rerank_score": 0.2,
                "retrieval_score": 0.1,
            },
            {
                "chunk_id": "reserved",
                "text": "玛巴洛沙韦儿童剂量",
                "retrieval_score": 99.0,
            },
        ]
        ranked = prioritize_candidates(
            "玛巴洛沙韦儿童用法用量",
            candidates,
            2,
            prefer_score_key="_rerank_score",
        )
        self.assertEqual([item["chunk_id"] for item in ranked], ["reranked", "reserved"])

    def test_dosage_sufficiency_requires_entity_and_dosage_in_same_result(self) -> None:
        self.assertTrue(
            dosage_evidence_sufficient(
                "玛巴洛沙韦儿童剂量",
                [{"content": "玛巴洛沙韦：体重 20~<80 kg，治疗剂量 40 mg"}],
            )
        )
        self.assertFalse(
            dosage_evidence_sufficient(
                "玛巴洛沙韦儿童剂量",
                [{"content": "质子泵抑制剂用于儿童时应谨慎调整剂量"}],
            )
        )
        self.assertIsNone(dosage_evidence_sufficient("流感预防原则", []))
