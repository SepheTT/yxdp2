from __future__ import annotations

from unittest import TestCase

from app.retrieval.linearrag.drug_normalizer import normalize_drug_name
from app.retrieval.linearrag.medical_ner import extract_entities
from app.retrieval.query_priority_terms import (
    augment_query_with_source_constraints,
    dosage_evidence_sufficient,
    prioritize_candidates,
    query_priority_profile,
)


class QueryPriorityTermsTests(TestCase):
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
