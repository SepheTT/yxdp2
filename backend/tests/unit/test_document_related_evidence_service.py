from __future__ import annotations

import copy
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services.document_grounded_chat_service import (
    V2_ANSWER_MAX_BYTES,
    _attach_related_evidence_preview_to_public_answer,
    _v2_answer_byte_size,
)
from app.services.document_related_evidence_service import (
    RELATED_EVIDENCE_MESSAGE,
    build_related_evidence_preview,
)


def _candidate(
    candidate_id: str = "candidate-1",
    text: str = "普通正文中的逐字原文。",
    **overrides: object,
) -> dict[str, object]:
    exact_scope = {
        "doc_id": "doc-1",
        "active_parse_run_id": "parse-1",
        "active_projection_id": "projection-1",
        "retrieval_tier": "canonical",
    }
    value: dict[str, object] = {
        "candidate_id": candidate_id,
        "evidence_tier": "source_document",
        "doc_id": "doc-1",
        "doc_title": "测试文档",
        "file_id": "file-1",
        "page_no": 7,
        "projection_id": "projection-1",
        "source_type": "paragraph",
        "paragraph_id": "paragraph-7",
        "text": text,
        "evidence_text_hash": "sha256:evidence",
        "exact_evidence_scope": exact_scope,
        "source_identity": {
            "doc_id": "doc-1",
            "file_id": "file-1",
            "page_no": 7,
            "storage_path": "/private/source.pdf",
            "provider": "internal-provider",
            "metadata": {"secret": "must-not-leak"},
            "exact_evidence_scope": exact_scope,
        },
        "parent_context": {
            "text": "这段父上下文绝不能进入 Preview。",
            "context_is_evidence": False,
        },
    }
    value.update(overrides)
    return value


def _build(
    candidates: list[dict[str, object]],
    **overrides: object,
) -> tuple[dict[str, object], dict[str, object]]:
    arguments: dict[str, object] = {
        "enabled": True,
        "final_route": "prose_rag",
        "answerability": "none",
        "answer_status": "not_found_in_document",
        "answer_text": "",
        "resolved_claim_count": 0,
        "winning_candidates": candidates,
        "max_items": 3,
        "max_chars": 600,
    }
    arguments.update(overrides)
    return build_related_evidence_preview(**arguments)  # type: ignore[arg-type]


def _source_candidate(
    candidate_id: str,
    *,
    doc_id: str,
    file_id: str,
    page_no: int,
    text: str,
) -> dict[str, object]:
    exact_scope = {
        "doc_id": doc_id,
        "active_parse_run_id": f"parse-{doc_id}",
        "active_projection_id": f"projection-{doc_id}",
        "retrieval_tier": "canonical",
    }
    return _candidate(
        candidate_id,
        text,
        doc_id=doc_id,
        file_id=file_id,
        page_no=page_no,
        projection_id=f"projection-{doc_id}",
        paragraph_id=f"paragraph-{page_no}",
        exact_evidence_scope=exact_scope,
        source_identity={
            "doc_id": doc_id,
            "file_id": file_id,
            "page_no": page_no,
            "exact_evidence_scope": exact_scope,
        },
    )


def _preview_settings(enabled: bool) -> SimpleNamespace:
    return SimpleNamespace(
        document_rag_related_evidence_preview_enabled=enabled,
        document_rag_related_evidence_preview_max_items=3,
        document_rag_related_evidence_preview_max_chars=600,
    )


def _public_v2_answer() -> dict[str, object]:
    return {
        "contract_version": "default_agent_kb_decision_v2",
        "decision_status": "ok",
        "answer_status": "not_found_in_document",
        "answerability": "none",
        "answer_text": "",
        "answer_markdown": "当前文档未检索到足够依据。",
        "answer_origin": "document_evidence",
        "evidence_tier": "none",
        "knowledge_citations": [],
        "raw_block_matches": [],
        "routing_trace": {"final_route": "prose_rag"},
        "retrieval_meta": {"existing": True, "padding": ""},
        "limitations": ["document_scope_only"],
        "safe_actions": ["clarify_question"],
    }


class DocumentRelatedEvidenceServiceTests(unittest.TestCase):
    def test_disabled_returns_none_without_reading_candidate_content(self) -> None:
        preview, audit = _build([_candidate()], enabled=False)

        self.assertEqual(preview, {
            "status": "none",
            "message": RELATED_EVIDENCE_MESSAGE,
            "items": [],
        })
        self.assertEqual(audit["status"], "disabled")

    def test_unanswered_prose_candidate_builds_whitelisted_preview(self) -> None:
        preview, audit = _build([_candidate()])

        self.assertEqual(preview["status"], "available")
        self.assertEqual(audit["status"], "available")
        item = preview["items"][0]  # type: ignore[index]
        self.assertEqual(item["exact_excerpt"], "普通正文中的逐字原文。")
        self.assertFalse(item["excerpt_truncated"])
        self.assertEqual(
            set(item["source_identity"]),
            {
                "doc_id",
                "file_id",
                "page_no",
                "version_id",
                "active_parse_run_id",
                "active_projection_id",
            },
        )
        self.assertEqual(item["source_identity"], {
            "doc_id": "doc-1",
            "file_id": "file-1",
            "page_no": 7,
            "version_id": None,
            "active_parse_run_id": "parse-1",
            "active_projection_id": "projection-1",
        })
        serialized = repr(preview)
        self.assertNotIn("storage_path", serialized)
        self.assertNotIn("internal-provider", serialized)
        self.assertNotIn("must-not-leak", serialized)

    def test_evidence_review_status_reuses_same_preview_contract(self) -> None:
        preview, audit = _build(
            [_candidate()],
            answer_status="evidence_review_required",
        )

        self.assertEqual(preview["status"], "available")
        self.assertEqual(audit["status"], "available")
        self.assertEqual(len(preview["items"]), 1)
        serialized = repr(preview)
        self.assertNotIn("父上下文", serialized)

    def test_nested_values_cannot_escape_through_whitelisted_scalar_fields(self) -> None:
        preview, _audit = _build([_candidate(
            doc_title={"nested_title": "must-not-leak"},
        )])

        item = preview["items"][0]  # type: ignore[index]
        self.assertEqual(item["doc_title"], "")
        self.assertNotIn("must-not-leak", repr(preview))

        rejected, _audit = _build([_candidate(
            evidence_text_hash={"nested_hash": "must-not-leak"},
        )])
        self.assertEqual(rejected["status"], "none")
        self.assertNotIn("must-not-leak", repr(rejected))

    def test_direct_partial_clarification_conflict_and_error_do_not_trigger(self) -> None:
        cases = [
            {"answerability": "direct", "answer_status": "answered"},
            {"answerability": "partial", "answer_status": "partial"},
            {"answerability": "needs_clarification", "answer_status": "needs_clarification"},
            {"answerability": "conflict", "answer_status": "evidence_conflict"},
            {"answerability": "none", "answer_status": "evidence_validation_failed"},
        ]
        for values in cases:
            with self.subTest(values=values):
                preview, _audit = _build([_candidate()], **values)
                self.assertEqual(preview["status"], "none")

    def test_formal_answer_or_resolved_claim_does_not_trigger(self) -> None:
        for values in (
            {"answer_text": "已有正式答案"},
            {"resolved_claim_count": 1},
        ):
            with self.subTest(values=values):
                preview, _audit = _build([_candidate()], **values)
                self.assertEqual(preview["status"], "none")

    def test_non_prose_route_does_not_trigger(self) -> None:
        preview, audit = _build([_candidate()], final_route="flow_visual")

        self.assertEqual(preview["status"], "none")
        self.assertEqual(audit["skip_reason"], "final_route_not_prose_rag")

    def test_structural_candidates_are_all_excluded(self) -> None:
        candidates = [
            _candidate(f"candidate-{source_type}", source_type=source_type)
            for source_type in (
                "table",
                "footnote",
                "figure",
                "graph",
                "flowchart",
                "visual",
                "semantic_search_unit",
            )
        ]
        candidates.extend([
            _candidate("candidate-ref", structural_ref={"unit_kind": "table_row"}),
            _candidate("candidate-role", membership_role="table_cell"),
            _candidate("candidate-unit", source_unit_id="flow_node_1"),
        ])

        preview, audit = _build(candidates)

        self.assertEqual(preview["status"], "none")
        self.assertEqual(audit["skip_reason"], "no_eligible_prose_candidate")

    def test_incomplete_or_conflicting_source_identity_is_excluded(self) -> None:
        missing_page = _candidate("missing-page", page_no=None)
        missing_page["source_identity"] = {
            **missing_page["source_identity"],  # type: ignore[arg-type]
            "page_no": None,
        }
        missing_version = _candidate("missing-version", projection_id=None)
        missing_version["exact_evidence_scope"] = {"doc_id": "doc-1"}
        missing_version["source_identity"] = {
            "doc_id": "doc-1",
            "file_id": "file-1",
            "page_no": 7,
            "exact_evidence_scope": {"doc_id": "doc-1"},
        }
        conflicting_doc = _candidate("conflict-doc")
        conflicting_doc["source_identity"] = {
            **conflicting_doc["source_identity"],  # type: ignore[arg-type]
            "doc_id": "doc-2",
        }
        conflicting_parse = _candidate("conflict-parse", parse_run_id="parse-2")

        preview, _audit = _build([
            missing_page,
            missing_version,
            conflicting_doc,
            conflicting_parse,
        ])

        self.assertEqual(preview["status"], "none")

    def test_excerpt_is_contiguous_bounded_and_marks_truncation_without_ellipsis(self) -> None:
        text = "甲" * 30 + "。" + "乙" * 80
        preview, _audit = _build([_candidate(text=text)], max_chars=50)

        item = preview["items"][0]  # type: ignore[index]
        excerpt = item["exact_excerpt"]
        self.assertTrue(item["excerpt_truncated"])
        self.assertLessEqual(len(excerpt), 50)
        self.assertIn(excerpt, text)
        self.assertNotIn("…", excerpt)
        self.assertEqual(excerpt, "甲" * 30 + "。")

    def test_untruncated_excerpt_is_exact_candidate_text(self) -> None:
        text = "  保留开头空格和结尾换行。\n"
        preview, _audit = _build([_candidate(text=text)])

        item = preview["items"][0]  # type: ignore[index]
        self.assertEqual(item["exact_excerpt"], text)
        self.assertFalse(item["excerpt_truncated"])

    def test_deduplicates_candidates_and_text_and_obeys_hard_item_limit(self) -> None:
        candidates = [
            _candidate("candidate-1", "正文一。"),
            _candidate("candidate-1", "重复 ID。"),
            _candidate("candidate-2", "正文一。"),
            _candidate("candidate-3", "正文三。"),
            _candidate("candidate-4", "正文四。"),
            _candidate("candidate-5", "正文五。"),
        ]

        preview, _audit = _build(candidates, max_items=99)

        items = preview["items"]  # type: ignore[assignment]
        self.assertEqual([item["candidate_id"] for item in items], [
            "candidate-1",
            "candidate-3",
            "candidate-4",
        ])

    def test_same_text_from_different_documents_is_preserved(self) -> None:
        preview, _audit = _build([
            _source_candidate(
                "doc-1-page-1",
                doc_id="doc-1",
                file_id="file-1",
                page_no=1,
                text="两份文档中的相同原文。",
            ),
            _source_candidate(
                "doc-2-page-9",
                doc_id="doc-2",
                file_id="file-2",
                page_no=9,
                text="两份文档中的相同原文。",
            ),
        ])

        self.assertEqual(
            [item["candidate_id"] for item in preview["items"]],  # type: ignore[index]
            ["doc-1-page-1", "doc-2-page-9"],
        )

    def test_same_text_from_different_pages_is_preserved(self) -> None:
        preview, _audit = _build([
            _source_candidate(
                "doc-1-page-1",
                doc_id="doc-1",
                file_id="file-1",
                page_no=1,
                text="同一文档不同页面的相同原文。",
            ),
            _source_candidate(
                "doc-1-page-2",
                doc_id="doc-1",
                file_id="file-1",
                page_no=2,
                text="同一文档不同页面的相同原文。",
            ),
        ])

        self.assertEqual(
            [item["page_no"] for item in preview["items"]],  # type: ignore[index]
            [1, 2],
        )

    def test_same_text_from_the_same_source_identity_is_deduplicated(self) -> None:
        preview, _audit = _build([
            _source_candidate(
                "same-source-1",
                doc_id="doc-1",
                file_id="file-1",
                page_no=1,
                text="同一来源的相同原文。",
            ),
            _source_candidate(
                "same-source-2",
                doc_id="doc-1",
                file_id="file-1",
                page_no=1,
                text="同一来源的相同原文。",
            ),
        ])

        self.assertEqual(
            [item["candidate_id"] for item in preview["items"]],  # type: ignore[index]
            ["same-source-1"],
        )

    def test_distinct_sources_with_same_text_still_obey_item_limit(self) -> None:
        preview, _audit = _build([
            _source_candidate(
                f"source-{index}",
                doc_id=f"doc-{index}",
                file_id=f"file-{index}",
                page_no=index,
                text="四个来源中的相同原文。",
            )
            for index in range(1, 5)
        ])

        self.assertEqual(
            [item["candidate_id"] for item in preview["items"]],  # type: ignore[index]
            ["source-1", "source-2", "source-3"],
        )

    def test_approved_or_empty_candidate_is_excluded(self) -> None:
        preview, _audit = _build([
            _candidate("approved", evidence_tier="approved_knowledge"),
            _candidate("empty", text=""),
        ])

        self.assertEqual(preview["status"], "none")

    def test_attachment_changes_only_preview_and_non_content_audit(self) -> None:
        result = _public_v2_answer()
        result["citations"] = [{"source": "unchanged"}]
        result["selected_candidates"] = [{"candidate_id": "selected-unchanged"}]
        original = copy.deepcopy(result)
        runtime_context = {
            "resolved_claim_count": 0,
            "winning_candidates": [_candidate()],
        }
        original_runtime_context = copy.deepcopy(runtime_context)
        with patch(
            "app.services.document_grounded_chat_service.get_settings",
            return_value=_preview_settings(True),
        ), patch("app.llm.client.get_llm_client") as llm:
            attached = _attach_related_evidence_preview_to_public_answer(
                result,
                final_route="prose_rag",
                runtime_context=runtime_context,
            )

        self.assertEqual(result, original)
        self.assertEqual(runtime_context, original_runtime_context)
        for field in (
            "answer_status",
            "answerability",
            "answer_text",
            "citations",
            "selected_candidates",
        ):
            self.assertEqual(attached[field], original[field])
        self.assertEqual(attached["related_evidence"]["status"], "available")
        self.assertTrue(attached["retrieval_meta"]["existing"])
        self.assertNotIn("exact_excerpt", repr(attached["retrieval_meta"]))
        llm.assert_not_called()

    def test_disabled_or_missing_runtime_context_is_byte_transparent(self) -> None:
        answer = _public_v2_answer()
        original = copy.deepcopy(answer)
        runtime_context = {
            "resolved_claim_count": 0,
            "winning_candidates": [_candidate()],
        }

        with patch(
            "app.services.document_grounded_chat_service.get_settings",
            return_value=_preview_settings(False),
        ):
            disabled = _attach_related_evidence_preview_to_public_answer(
                answer,
                final_route="prose_rag",
                runtime_context=runtime_context,
            )
        with patch(
            "app.services.document_grounded_chat_service.get_settings",
            return_value=_preview_settings(True),
        ):
            missing_context = _attach_related_evidence_preview_to_public_answer(
                answer,
                final_route="prose_rag",
                runtime_context=None,
            )

        self.assertIs(disabled, answer)
        self.assertIs(missing_context, answer)
        self.assertEqual(answer, original)
        self.assertEqual(_v2_answer_byte_size(disabled), _v2_answer_byte_size(original))
        self.assertNotIn("related_evidence", disabled)
        self.assertNotIn("related_evidence_preview", disabled["retrieval_meta"])

    def test_v2_overlay_accepts_exact_limit_and_drops_preview_one_byte_over(self) -> None:
        runtime_context = {
            "resolved_claim_count": 0,
            "winning_candidates": [_candidate()],
        }
        base = _public_v2_answer()
        with patch(
            "app.services.document_grounded_chat_service.get_settings",
            return_value=_preview_settings(True),
        ):
            small = _attach_related_evidence_preview_to_public_answer(
                base,
                final_route="prose_rag",
                runtime_context=runtime_context,
            )
        remaining = V2_ANSWER_MAX_BYTES - _v2_answer_byte_size(small)
        self.assertGreater(remaining, 1)

        exact = _public_v2_answer()
        exact["retrieval_meta"]["padding"] = "x" * remaining  # type: ignore[index]
        over = _public_v2_answer()
        over["retrieval_meta"]["padding"] = "x" * (remaining + 1)  # type: ignore[index]
        over_original = copy.deepcopy(over)
        with patch(
            "app.services.document_grounded_chat_service.get_settings",
            return_value=_preview_settings(True),
        ):
            exact_output = _attach_related_evidence_preview_to_public_answer(
                exact,
                final_route="prose_rag",
                runtime_context=runtime_context,
            )
            over_output = _attach_related_evidence_preview_to_public_answer(
                over,
                final_route="prose_rag",
                runtime_context=runtime_context,
            )

        self.assertEqual(_v2_answer_byte_size(exact_output), V2_ANSWER_MAX_BYTES)
        self.assertIn("related_evidence", exact_output)
        self.assertIs(over_output, over)
        self.assertEqual(over_output, over_original)
        self.assertNotIn("related_evidence", over_output)
        self.assertNotIn("related_evidence_preview", over_output["retrieval_meta"])
        self.assertNotEqual(over_output.get("answer_status"), "evidence_validation_failed")


if __name__ == "__main__":
    unittest.main()
