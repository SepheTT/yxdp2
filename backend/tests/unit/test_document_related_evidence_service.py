from __future__ import annotations

import copy
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services.document_dual_layer_rag_service import run_dual_layer_rag
from app.services.document_related_evidence_service import (
    RELATED_EVIDENCE_MESSAGE,
    build_related_evidence_preview,
)


def _candidate(
    candidate_id: str = "candidate-1",
    *,
    text: str = "相关正文原文。第二句用于核对。",
    source_type: str = "paragraph",
    page_no: int | None = 3,
) -> dict:
    exact_scope = {
        "doc_id": "doc-1",
        "retrieval_tier": "canonical",
        "active_parse_run_id": "parse-1",
        "active_projection_id": "projection-1",
    }
    return {
        "candidate_id": candidate_id,
        "evidence_tier": "source_document",
        "doc_id": "doc-1",
        "doc_title": "示例指南",
        "page_no": page_no,
        "source_type": source_type,
        "paragraph_id": "paragraph-1",
        "text": text,
        "evidence_text_hash": "sha256:evidence",
        "exact_evidence_scope": exact_scope,
        "source_identity": {
            "doc_id": "doc-1",
            "file_id": "file-1",
            "page_no": page_no,
            "exact_evidence_scope": dict(exact_scope),
        },
    }


def _build(**overrides):
    values = {
        "enabled": True,
        "final_route": "prose_rag",
        "answerability": "none",
        "resolved_claims": [],
        "winning_candidates": [_candidate()],
        "max_items": 3,
        "max_chars": 600,
    }
    values.update(overrides)
    return build_related_evidence_preview(**values)


class DocumentRelatedEvidenceServiceTests(unittest.TestCase):
    def test_disabled_flag_returns_no_preview(self) -> None:
        preview, audit = _build(enabled=False)
        self.assertEqual(preview["status"], "none")
        self.assertEqual(audit["status"], "disabled")
        self.assertEqual(audit["item_count"], 0)

    def test_non_none_answerabilities_are_not_eligible(self) -> None:
        for answerability in (
            "direct",
            "partial",
            "needs_clarification",
            "conflict",
            "generation_error",
        ):
            with self.subTest(answerability=answerability):
                preview, audit = _build(answerability=answerability)
                self.assertEqual(preview["status"], "none")
                self.assertEqual(audit["status"], "not_eligible")
                self.assertEqual(audit["skip_reason"], "answerability_not_none")

    def test_non_prose_final_route_is_not_eligible(self) -> None:
        for route in ("structural", "flow_visual", "structural_partial"):
            with self.subTest(route=route):
                preview, audit = _build(final_route=route)
                self.assertEqual(preview["status"], "none")
                self.assertEqual(audit["skip_reason"], "final_route_not_prose_rag")

    def test_resolved_claims_block_preview(self) -> None:
        preview, audit = _build(resolved_claims=[{"text": "已形成命题"}])
        self.assertEqual(preview["status"], "none")
        self.assertEqual(audit["skip_reason"], "resolved_claims_present")

    def test_prose_none_builds_fixed_preview_contract(self) -> None:
        preview, audit = _build()
        self.assertEqual(preview["status"], "available")
        self.assertEqual(preview["message"], RELATED_EVIDENCE_MESSAGE)
        self.assertEqual(len(preview["items"]), 1)
        self.assertEqual(preview["items"][0]["source_type"], "prose")
        self.assertEqual(preview["items"][0]["doc_title"], "示例指南")
        self.assertEqual(audit, {
            "status": "available",
            "candidate_count": 1,
            "item_count": 1,
            "skip_reason": None,
        })

    def test_table_and_flow_candidates_are_excluded(self) -> None:
        table = _candidate("table", source_type="table_cell")
        flow = _candidate("flow", source_type="paragraph")
        flow["structural_ref"] = {"unit_kind": "figure_edge", "figure_id": "figure-1"}
        preview, audit = _build(winning_candidates=[table, flow])
        self.assertEqual(preview["status"], "none")
        self.assertEqual(audit["status"], "empty")
        self.assertEqual(audit["skip_reason"], "no_eligible_prose_candidate")

    def test_incomplete_or_conflicting_source_identity_is_excluded(self) -> None:
        missing_page = _candidate("missing-page", page_no=None)
        missing_version = _candidate("missing-version")
        missing_version["exact_evidence_scope"] = {"doc_id": "doc-1"}
        missing_version["source_identity"]["exact_evidence_scope"] = {"doc_id": "doc-1"}
        conflicting_doc = _candidate("conflict")
        conflicting_doc["source_identity"]["doc_id"] = "doc-2"
        preview, audit = _build(
            winning_candidates=[missing_page, missing_version, conflicting_doc]
        )
        self.assertEqual(preview["status"], "none")
        self.assertEqual(audit["status"], "empty")

    def test_excerpt_is_contiguous_bounded_source_substring(self) -> None:
        text = "甲" * 70 + "。" + "乙" * 80
        preview, _audit = _build(
            winning_candidates=[_candidate(text=text)],
            max_chars=100,
        )
        excerpt = preview["items"][0]["exact_excerpt"]
        self.assertLessEqual(len(excerpt), 100)
        self.assertIn(excerpt, text)
        self.assertTrue(excerpt.endswith("。"))

    def test_parent_context_is_never_used(self) -> None:
        candidate = _candidate(text="候选原文")
        candidate["parent_context"] = {
            "text": "只存在于父上下文的内容",
            "context_is_evidence": False,
        }
        preview, _audit = _build(winning_candidates=[candidate])
        excerpt = preview["items"][0]["exact_excerpt"]
        self.assertEqual(excerpt, "候选原文")
        self.assertNotIn("父上下文", excerpt)

    def test_duplicate_candidate_and_duplicate_excerpt_are_removed(self) -> None:
        first = _candidate("same", text="同一原文")
        duplicate_id = _candidate("same", text="不同但重复 ID")
        duplicate_text = _candidate("other", text="同一原文")
        preview, audit = _build(
            winning_candidates=[first, duplicate_id, duplicate_text]
        )
        self.assertEqual([item["candidate_id"] for item in preview["items"]], ["same"])
        self.assertEqual(audit["candidate_count"], 3)
        self.assertEqual(audit["item_count"], 1)

    def test_item_limit_preserves_winning_candidate_order(self) -> None:
        candidates = [_candidate(f"candidate-{index}", text=f"原文 {index}") for index in range(5)]
        preview, _audit = _build(winning_candidates=candidates, max_items=3)
        self.assertEqual(
            [item["candidate_id"] for item in preview["items"]],
            ["candidate-0", "candidate-1", "candidate-2"],
        )

    def test_configuration_cannot_exceed_public_item_or_character_caps(self) -> None:
        candidates = [
            _candidate(f"candidate-{index}", text=(str(index) * 700))
            for index in range(5)
        ]
        preview, _audit = _build(
            winning_candidates=candidates,
            max_items=99,
            max_chars=9999,
        )
        self.assertEqual(len(preview["items"]), 3)
        self.assertTrue(
            all(len(item["exact_excerpt"]) <= 600 for item in preview["items"])
        )

    def test_build_does_not_mutate_answer_fields_candidates_or_call_llm(self) -> None:
        candidate = _candidate()
        candidates_before = copy.deepcopy([candidate])
        answer_fields = {
            "answerability": "none",
            "answer_text": "",
            "citations": [],
        }
        answer_before = copy.deepcopy(answer_fields)
        with patch("app.llm.client.get_llm_client") as get_llm_client:
            _build(winning_candidates=[candidate])
        get_llm_client.assert_not_called()
        self.assertEqual([candidate], candidates_before)
        self.assertEqual(answer_fields, answer_before)

    def test_run_dual_layer_rag_wires_preview_without_model_or_answer_changes(self) -> None:
        candidate = _candidate()
        decision = {
            "answerability": "none",
            "answer_text": "",
            "selected_candidate_ids": [],
            "missing_information": "",
            "clarifying_question": "",
            "question_targets": [],
            "retrieval_focus_terms": [],
            "resolved_claims": [],
            "object_relation_counts": {},
            "support_rejection_codes": ["model_returned_no_support"],
        }
        settings = SimpleNamespace(
            document_rag_related_evidence_preview_enabled=True,
            document_rag_related_evidence_preview_max_items=3,
            document_rag_related_evidence_preview_max_chars=600,
        )
        with (
            patch(
                "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
                return_value=(
                    [candidate],
                    {"retrieval_mode": "lexical_only", "reranker_applied": False},
                ),
            ),
            patch(
                "app.services.document_dual_layer_rag_service.assess_answerability",
                return_value=(decision, {"llm_mode": "stub", "answerability_call_count": 0}),
            ),
            patch(
                "app.services.document_dual_layer_rag_service.get_settings",
                return_value=settings,
            ),
            patch("app.llm.client.get_llm_client") as get_llm_client,
        ):
            result = run_dual_layer_rag(object(), question="问题", scope={})

        get_llm_client.assert_not_called()
        self.assertEqual(result["answerability"], "none")
        self.assertEqual(result["answer_text"], "")
        self.assertEqual(result["selected_candidates"], [])
        self.assertEqual(result["related_evidence"]["status"], "available")
        self.assertEqual(
            result["retrieval_meta"]["related_evidence_preview"]["item_count"],
            1,
        )


if __name__ == "__main__":
    unittest.main()
