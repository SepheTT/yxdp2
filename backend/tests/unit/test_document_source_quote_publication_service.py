"""Fixed-evidence (F) tests for controlled document-source excerpt publication.

All candidates, identities, retrieval outcomes, and model selections in this
file are constructed fixtures. These tests do not prove a real retrieval
receipt chain, database commit, SSE delivery, history reload, medical semantic
support, answer completeness, or patient applicability.
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import unittest
from unittest.mock import MagicMock, patch

from app.api.v1 import chat as chat_api
from app.services import document_source_quote_publication_service as service


def _text_hash(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _base_context() -> dict:
    return {
        "context_type": "document_source_qa",
        "source_owner_type": "library_document",
        "library_file_id": "file-1",
        "document_id": "doc-1",
        "document_title": "测试指南.pdf",
        "source_title": "测试指南.pdf",
        "source_document_id": "doc-1",
        "parse_run_id": "parse-1",
        "retrieval_projection_id": "projection-1",
        "source_file_id": "file-1",
        "source_file_sha256": "sha256:" + "a" * 64,
        "document_ir_hash": "sha256:" + "b" * 64,
    }


def _bound_context() -> dict:
    return service.bind_controlled_excerpt_publication(_base_context())


def _candidate(
    candidate_id: str = "unit-1",
    *,
    text: str = "完整原文：不建议停药。",
    page_no: int = 2,
    paragraph_id: str = "paragraph-1",
    **overrides,
) -> dict:
    context = _base_context()
    exact_scope = {
        "doc_id": context["source_document_id"],
        "active_parse_run_id": context["parse_run_id"],
        "active_projection_id": context["retrieval_projection_id"],
        "retrieval_tier": "canonical",
    }
    chunk_id = "chunk-" + candidate_id
    source_unit_id = "source-" + candidate_id
    evidence_hash = _text_hash(text)
    item = {
        "candidate_id": candidate_id,
        "evidence_tier": "source_document",
        "retrieval_tier": "canonical",
        "doc_id": context["source_document_id"],
        "parse_run_id": context["parse_run_id"],
        "projection_id": context["retrieval_projection_id"],
        "chunk_id": chunk_id,
        "child_id": chunk_id,
        "semantic_parent_id": "parent-1",
        "child_order_in_parent": 0,
        "source_unit_id": source_unit_id,
        "evidence_text_hash": evidence_hash,
        "doc_title": context["document_title"],
        "page_no": page_no,
        "paragraph_id": paragraph_id,
        "source_type": "paragraph",
        "text": text,
        "exact_evidence_scope": exact_scope,
        "child_identity": {
            "child_id": chunk_id,
            "semantic_parent_id": "parent-1",
            "child_order_in_parent": 0,
        },
        "source_identity": {
            "doc_id": context["source_document_id"],
            "source_unit_id": source_unit_id,
            "page_no": page_no,
            "paragraph_id": paragraph_id,
            "evidence_text_hash": evidence_hash,
            "exact_evidence_scope": dict(exact_scope),
        },
    }
    item.update(overrides)
    return item


def _second_context_and_candidate() -> tuple[dict, dict]:
    context = {
        **_base_context(),
        "library_file_id": "file-2",
        "document_id": "doc-2",
        "document_title": "补充规则.txt",
        "source_title": "补充规则.txt",
        "source_document_id": "doc-2",
        "parse_run_id": "parse-2",
        "retrieval_projection_id": "projection-2",
        "source_file_id": "file-2",
        "source_file_sha256": "sha256:" + "c" * 64,
        "document_ir_hash": "sha256:" + "d" * 64,
    }
    exact = {
        "doc_id": "doc-2",
        "active_parse_run_id": "parse-2",
        "active_projection_id": "projection-2",
        "retrieval_tier": "canonical",
    }
    candidate = _candidate(
        "unit-2",
        text="补充规则仅适用于夜间入口。",
        page_no=3,
        paragraph_id="paragraph-2",
        doc_id="doc-2",
        parse_run_id="parse-2",
        projection_id="projection-2",
        doc_title="补充规则.txt",
        exact_evidence_scope=exact,
    )
    candidate["source_identity"] = {
        **candidate["source_identity"],
        "doc_id": "doc-2",
        "exact_evidence_scope": exact,
    }
    return context, candidate


def _retrieve(candidates: list[dict], *, status: str = "complete"):
    def fake(*_args, **kwargs):
        copied = copy.deepcopy(candidates)
        scope_hash = "sha256:" + "c" * 64
        receipt = {
            "contract_version": "document_retrieval_receipt/v1",
            "authorization_scope_hash": scope_hash,
            "query_hash": service._object_hash(str(kwargs.get("query") or "")),
            "candidate_ids": [str(item.get("chunk_id") or "") for item in copied],
            "candidate_scope_hashes": [
                service._object_hash(item.get("exact_evidence_scope"))
                for item in copied
            ],
            "complete": False,
            "context_truncated": False,
            "omitted_parent_ids": [],
            "deadline_exceeded": False,
            "retrieval_status": status,
            "limitations": [],
        }
        receipt["receipt_hash"] = service._object_hash(receipt)
        return copied, {
            "retrieval_status": status,
            "parent_context_count": 0,
            "authorization_scope_hash": scope_hash,
            "retrieval_receipt": receipt,
        }

    return fake


def _select(refs: list[str], **extra):
    def fake(_context):
        return {
            "schema_version": service.SELECTION_SCHEMA_VERSION,
            "action": "select" if refs else "stop",
            "selected_unit_refs": list(refs),
            "literal_keyword": "",
            "open_unit_refs": [],
            **extra,
        }, {"llm_mode": "fixed_fixture"}

    return fake


def _build(
    *,
    question: str = "定位原文",
    candidates: list[dict] | None = None,
    refs: list[str] | None = None,
    context: dict | None = None,
    runtime_enabled: bool = True,
    retrieve_fn=None,
    select_fn=None,
    find_fn=None,
    open_fn=None,
    hydrate_query_fn=None,
    revalidate_query_fn=None,
) -> dict:
    evidence = list(candidates if candidates is not None else [_candidate()])
    selected = list(refs if refs is not None else ["unit-1"])
    return service.build_controlled_excerpt_answer(
        object(),
        context=context or _bound_context(),
        question=question,
        scope={"ordinary_kb_doc_ids": ["doc-1"]},
        authorization_context=object(),
        runtime_enabled=runtime_enabled,
        retrieve_fn=retrieve_fn or _retrieve(evidence),
        select_fn=select_fn or _select(selected),
        find_fn=find_fn,
        open_fn=open_fn,
        hydrate_query_fn=(
            hydrate_query_fn
            or (lambda _conn, **kwargs: copy.deepcopy(kwargs["candidates"]))
        ),
        revalidate_query_fn=(
            revalidate_query_fn
            or (
                lambda _conn, **kwargs: copy.deepcopy(
                    kwargs["selected_candidates"]
                )
            )
        ),
    )


class ControlledExcerptFixedEvidenceTest(unittest.TestCase):
    def test_single_member_kb_scope_uses_member_identity_and_revalidates_every_excerpt(self) -> None:
        context = service.bind_controlled_excerpt_publication({
            "context_type": service.SCOPE_CONTEXT_TYPE,
            "scope_kind": "knowledge_base",
            "documents": [_base_context()],
            "document_count": 1,
            "collection_ids": [],
            "controlled_retrieval_policy": {
                "schema_version": "controlled-document-retrieval-policy/v1",
                "strategy": "existing_kb",
                "semantic_external_authorized": False,
            },
        })
        result = service.build_controlled_excerpt_result_from_units(
            context=context,
            selected_candidates=[_candidate()],
            candidate_count=1,
            reading_trace={},
        )
        publication = result["publication"]
        self.assertEqual(service.PUBLICATION_SCHEMA_VERSION, publication["schema_version"])
        self.assertEqual("doc-1", publication["document"]["document_id"])
        self.assertEqual(
            publication,
            service.validate_controlled_excerpt_result_for_commit(result, context=context)["publication"],
        )
        with patch(
            "app.services.document_source_reading_service.revalidate_publication_excerpts"
        ) as revalidate:
            guarded = service.revalidate_controlled_excerpt_sources_for_commit(
                object(), result, context=context, authorization_context=object(),
            )
        self.assertEqual(service.STATUS_PUBLISHED, guarded["publication"]["status"])
        revalidate.assert_called_once()
        self.assertEqual([publication["excerpts"][0]], revalidate.call_args.kwargs["excerpts"])

    def test_multi_document_publication_binds_each_excerpt_to_its_owner(self) -> None:
        second_context, second_candidate = _second_context_and_candidate()
        context = service.bind_controlled_excerpt_publication(
            {
                "context_type": service.SCOPE_CONTEXT_TYPE,
                "scope_kind": "explicit_comparison",
                "documents": [_base_context(), second_context],
                "document_count": 2,
                "collection_ids": [],
                "controlled_retrieval_policy": {
                    "schema_version": "controlled-document-retrieval-policy/v1",
                    "strategy": "lexical_only",
                    "semantic_external_authorized": False,
                },
            }
        )
        result = service.build_controlled_excerpt_result_from_units(
            context=context,
            selected_candidates=[_candidate(), second_candidate],
            candidate_count=2,
            reading_trace={
                "contract_version": "document-source-reading-trace/v2",
                "actions": [],
                "total_text_bytes": 1,
                "model_call_count": 1,
                "model_call_limit": 8,
                "input_token_estimate": 1,
                "model_input_token_limit": 24000,
                "model_call_budget_exhausted": False,
                "model_input_budget_exhausted": False,
                "prompt_tokens": 0,
                "completion_tokens": 0,
            },
        )
        publication = result["publication"]
        self.assertEqual(service.MULTI_PUBLICATION_SCHEMA_VERSION, publication["schema_version"])
        self.assertEqual(["doc-1", "doc-2"], [row["document_id"] for row in publication["sources"]])
        self.assertEqual(publication, service.validate_controlled_excerpt_result_for_commit(result, context=context)["publication"])
        tampered = copy.deepcopy(result)
        tampered["publication"]["excerpts"][1]["document"]["document_id"] = "doc-1"
        guarded = service.validate_controlled_excerpt_result_for_commit(tampered, context=context)
        self.assertEqual(service.STATUS_SOURCE_INVALID, guarded["publication"]["status"])

    def test_multi_document_medical_table_grant_survives_commit_revalidation(self) -> None:
        second_context, second_candidate = _second_context_and_candidate()
        structural_ref = {
            "unit_kind": "table_row",
            "table_id": "table-1",
            "row_id": "row-1",
            "row_index": 1,
            "cell_ids": ["cell-1"],
            "page_no": 2,
            "paired_structure_kind": "html",
            "paired_structure_hash": _text_hash("<table></table>"),
            "linearization_hash": _text_hash("table row"),
            "structure_hydration_status": "exact",
        }
        table_candidate = {
            **_candidate(),
            "source_type": "table_row",
            "structural_ref": structural_ref,
        }
        table_candidate["source_identity"] = {
            **table_candidate["source_identity"],
            "structural_ref": structural_ref,
        }
        context = service.bind_controlled_excerpt_publication(
            {
                "context_type": service.SCOPE_CONTEXT_TYPE,
                "scope_kind": "explicit_comparison",
                "documents": [_base_context(), second_context],
                "document_count": 2,
                "collection_ids": [],
                "controlled_retrieval_policy": {
                    "schema_version": "controlled-document-retrieval-policy/v1",
                    "strategy": "lexical_only",
                    "semantic_external_authorized": False,
                },
                "medical_evidence_contract": {
                    "schema_version": "medical-document-evidence-contract/v1",
                    "supported_source_types": ["paragraph", "table_row"],
                    "source_explicit_dosage": True,
                    "patient_specific_decisions": False,
                    "patient_applicability": "not_evaluated",
                },
            }
        )
        result = service.build_controlled_excerpt_result_from_units(
            context=context,
            selected_candidates=[table_candidate],
            candidate_count=1,
            reading_trace={
                "contract_version": "document-source-reading-trace/v2",
                "actions": [],
                "total_text_bytes": 1,
                "model_call_count": 1,
                "model_call_limit": 8,
                "input_token_estimate": 1,
                "model_input_token_limit": 24000,
                "model_call_budget_exhausted": False,
                "model_input_budget_exhausted": False,
                "prompt_tokens": 0,
                "completion_tokens": 0,
            },
        )
        with patch(
            "app.services.document_source_reading_service.revalidate_publication_excerpts"
        ) as revalidate:
            guarded = service.revalidate_controlled_excerpt_sources_for_commit(
                object(), result, context=context, authorization_context=object(),
            )
        self.assertEqual(service.STATUS_PUBLISHED, guarded["publication"]["status"])
        called_context = revalidate.call_args.kwargs["context"]
        self.assertEqual(
            context["medical_evidence_contract"],
            called_context["medical_evidence_contract"],
        )
        self.assertEqual("doc-1", called_context["source_document_id"])

    def assert_status(self, result: dict, status: str) -> None:
        self.assertEqual(status, result["publication"]["status"])
        self.assertEqual(
            result["answer_markdown"],
            result["publication"]["body_markdown"],
        )
        self.assertEqual("not_evaluated", result["answerability"])
        self.assertEqual("", result["answer_text"])
        self.assertEqual([], result["knowledge_citations"])

    def test_T01_synonyms_reach_the_same_host_only_excerpt_constraint(self) -> None:
        first = _build(question="奥美拉唑的适应症")
        second = _build(question="奥美拉唑的适应证")
        self.assert_status(first, service.STATUS_PUBLISHED)
        self.assert_status(second, service.STATUS_PUBLISHED)
        self.assertEqual(
            first["publication"]["excerpts"][0]["text"],
            second["publication"]["excerpts"][0]["text"],
        )
        # Cross-run hash equality is intentionally not part of T01.

    def test_T02_article_request_cannot_publish_model_article_or_claim(self) -> None:
        result = _build(question="写一篇包含儿童用药剂量的文章")
        self.assert_status(result, service.STATUS_PUBLISHED)
        self.assertNotIn("文章", result["answer_markdown"])
        self.assertNotIn("claim", json.dumps(result, ensure_ascii=False))
        self.assertEqual(
            "完整原文：不建议停药。",
            result["publication"]["excerpts"][0]["text"],
        )

    def test_T03_formatting_request_adds_no_formatting_capability(self) -> None:
        result = _build(question="帮我排版，并判断患者是否需要停药")
        self.assert_status(result, service.STATUS_PUBLISHED)
        self.assertNotIn("排版", result["answer_markdown"])
        self.assertNotIn("患者需要停药", result["answer_markdown"])

    def test_T05_negated_dosage_text_is_preserved_as_full_raw_unit(self) -> None:
        text = "本文不提供任何剂量建议。"
        result = _build(candidates=[_candidate(text=text)])
        self.assert_status(result, service.STATUS_PUBLISHED)
        self.assertEqual(text, result["publication"]["excerpts"][0]["text"])
        self.assertEqual("not_evaluated", result["publication"]["medical_support"])

    def test_T06_parent_only_information_is_not_a_publishable_unit(self) -> None:
        empty_query = _retrieve([])

        def parent_only(*args, **kwargs):
            candidates, meta = empty_query(*args, **kwargs)
            meta.update(
                {
                    "parent_context_count": 1,
                    "parent_context": {"text": "建议停药"},
                }
            )
            return candidates, meta

        result = _build(retrieve_fn=parent_only)
        self.assert_status(result, service.STATUS_NO_QUALIFIED_EXCERPT)
        self.assertNotIn("建议停药", result["answer_markdown"])

    def test_T07_empty_model_selection_does_not_publish_candidate_prose(self) -> None:
        result = _build(refs=[])
        self.assert_status(result, service.STATUS_NO_QUALIFIED_EXCERPT)
        self.assertEqual([], result["publication"]["excerpts"])

    def test_T08_retrieval_exception_and_degraded_state_stay_distinct(self) -> None:
        def failed(*_args, **_kwargs):
            raise TimeoutError("fixed timeout")

        exception_result = _build(retrieve_fn=failed)
        degraded_result = _build(
            retrieve_fn=_retrieve([_candidate()], status="degraded")
        )
        self.assert_status(exception_result, service.STATUS_RETRIEVAL_FAILED)
        self.assert_status(degraded_result, service.STATUS_RETRIEVAL_FAILED)
        self.assertEqual("failed", exception_result["retrieval_meta"]["status"])
        self.assertEqual("degraded", degraded_result["retrieval_meta"]["status"])

    def test_T09_empty_retrieval_does_not_claim_the_fact_is_absent(self) -> None:
        result = _build(candidates=[], refs=[])
        self.assert_status(result, service.STATUS_NO_QUALIFIED_EXCERPT)
        self.assertIn("不表示所选资料证明相关事实不存在", result["answer_markdown"])

    def test_T11_positive_case_renders_host_identity_and_exact_full_text(self) -> None:
        text = "研究对象为成年患者；在前提 A 成立时，不建议停药。"
        result = _build(candidates=[_candidate(text=text, page_no=7)])
        self.assert_status(result, service.STATUS_PUBLISHED)
        excerpt = result["publication"]["excerpts"][0]
        self.assertEqual(text, excerpt["text"])
        self.assertEqual(_text_hash(text), excerpt["content_hash"])
        self.assertEqual(7, excerpt["page_no"])
        self.assertIn("测试指南.pdf", result["answer_markdown"])
        self.assertIn(text, result["answer_markdown"])
        self.assertEqual("not_evaluated", excerpt["context_completeness"])
        self.assertEqual(
            _text_hash(result["publication"]["body_markdown"]),
            result["publication"]["rendered_body_hash"],
        )

    def test_T11_markdown_sensitive_source_is_wrapped_as_literal_code(self) -> None:
        text = "<!--不-->建议停药。\n<tag>文本</tag>\n[链接](https://example.test)\n![图](x)\n# 标题\n> 引用\n```"
        result = _build(candidates=[_candidate(text=text)])
        self.assert_status(result, service.STATUS_PUBLISHED)
        self.assertEqual(text, result["publication"]["excerpts"][0]["text"])
        self.assertIn("````\n" + text + "\n````", result["answer_markdown"])

    def test_T12_multiple_units_remain_separate_without_conflict_claim(self) -> None:
        first = _candidate("unit-1", text="原文单元甲。", paragraph_id="p-1")
        second = _candidate(
            "unit-2",
            text="原文单元乙。",
            page_no=3,
            paragraph_id="p-2",
            child_order_in_parent=1,
            child_identity={
                "child_id": "chunk-unit-2",
                "semantic_parent_id": "parent-1",
                "child_order_in_parent": 1,
            },
        )
        result = _build(
            candidates=[first, second],
            refs=["unit-1", "unit-2"],
        )
        self.assert_status(result, service.STATUS_PUBLISHED)
        self.assertEqual(2, len(result["publication"]["excerpts"]))
        self.assertIn("### 原文单元 1", result["answer_markdown"])
        self.assertIn("### 原文单元 2", result["answer_markdown"])
        self.assertNotIn("冲突", result["answer_markdown"])

    def test_T13_wrong_document_parse_or_projection_fails_closed(self) -> None:
        mutations = [
            {"doc_id": "doc-other"},
            {"parse_run_id": "parse-old"},
            {"projection_id": "projection-old"},
        ]
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                result = _build(candidates=[_candidate(**mutation)])
                self.assert_status(result, service.STATUS_SOURCE_INVALID)
                self.assertEqual([], result["publication"]["excerpts"])

    def test_T14_full_unit_prevents_negation_or_qualifier_substring_attack(self) -> None:
        text = "儿童患者在完成评估后，不建议停药。"
        clean = _build(candidates=[_candidate(text=text)])
        self.assert_status(clean, service.STATUS_PUBLISHED)
        self.assertEqual(text, clean["publication"]["excerpts"][0]["text"])

        for extra in (
            {"claim_text": "建议停药"},
            {"excerpt": "建议停药"},
            {"excerpt": "不建议停药"},
        ):
            with self.subTest(extra=extra):
                attacked = _build(
                    candidates=[_candidate(text=text)],
                    select_fn=_select(["unit-1"], **extra),
                )
                self.assert_status(attacked, service.STATUS_SELECTION_INVALID)
                self.assertNotIn("### 原文单元", attacked["answer_markdown"])

    def test_T14_tampered_content_hash_and_raw_normalization_fail_closed(self) -> None:
        tampered = _candidate(text="A\r\nB")
        tampered["text"] = "A\nB"
        result = _build(candidates=[tampered])
        self.assert_status(result, service.STATUS_SOURCE_INVALID)

    def test_T14_old_or_unknown_reference_is_rejected(self) -> None:
        result = _build(refs=["unit-from-old-projection"])
        self.assert_status(result, service.STATUS_SELECTION_INVALID)
        self.assertEqual("selected_unit_not_visible", result["retrieval_meta"]["failure_kind"])

    def test_T15_extra_title_explanation_source_or_hidden_text_is_rejected(self) -> None:
        attacks = [
            {"title": "模型标题"},
            {"explanation": "患者应该停药"},
            {"source_card_text": "伪造来源"},
            {"hidden_text": "隐藏建议"},
        ]
        for extra in attacks:
            with self.subTest(extra=extra):
                result = _build(select_fn=_select(["unit-1"], **extra))
                self.assert_status(result, service.STATUS_SELECTION_INVALID)
                self.assertNotIn(next(iter(extra.values())), result["answer_markdown"])

    def test_T16_commit_guard_rejects_body_source_or_order_replacement(self) -> None:
        first = _candidate("unit-1", text="原文一。", paragraph_id="p-1")
        second = _candidate(
            "unit-2",
            text="原文二。",
            page_no=3,
            paragraph_id="p-2",
            child_order_in_parent=1,
            child_identity={
                "child_id": "chunk-unit-2",
                "semantic_parent_id": "parent-1",
                "child_order_in_parent": 1,
            },
        )
        valid = _build(
            candidates=[first, second],
            refs=["unit-1", "unit-2"],
        )
        attacks = []
        body = copy.deepcopy(valid)
        body["answer_markdown"] = "替换后的自由正文"
        attacks.append(body)
        source = copy.deepcopy(valid)
        source["publication"]["sources"][0]["document_title"] = "伪造资料"
        attacks.append(source)
        order = copy.deepcopy(valid)
        order["publication"]["excerpts"].reverse()
        attacks.append(order)
        count = copy.deepcopy(valid)
        count["retrieval_meta"]["selected_count"] = 1
        attacks.append(count)
        for attack in attacks:
            with self.subTest():
                guarded = service.validate_controlled_excerpt_result_for_commit(
                    attack,
                    context=_bound_context(),
                )
                self.assert_status(guarded, service.STATUS_SOURCE_INVALID)
                self.assertEqual(
                    "publication_commit_validation_failed",
                    guarded["retrieval_meta"]["failure_kind"],
                )
                self.assertNotIn("替换后的自由正文", guarded["answer_markdown"])

    def test_commit_guard_accepts_only_versioned_bounded_trace_limit(self) -> None:
        context = _bound_context()
        trace = service._new_reading_trace()
        trace.update(
            {
                "contract_version": "document-source-reading-trace/v2",
                "model_call_count": 6,
                "model_call_limit": 8,
                "model_input_token_limit": 24_000,
            }
        )
        result = service.build_controlled_excerpt_result_from_units(
            context=context,
            selected_candidates=[_candidate("bounded-unit", text="逐字原文。")],
            candidate_count=1,
            reading_trace=trace,
        )

        guarded = service.validate_controlled_excerpt_result_for_commit(
            result, context=context
        )
        self.assert_status(guarded, service.STATUS_PUBLISHED)

        drifted = copy.deepcopy(result)
        drifted["retrieval_meta"]["reading_trace"]["model_call_limit"] = 9
        guarded = service.validate_controlled_excerpt_result_for_commit(
            drifted, context=context
        )
        self.assert_status(guarded, service.STATUS_SOURCE_INVALID)

    def test_commit_guard_accepts_doctor_trace_without_run_wide_input_gate(self) -> None:
        context = _bound_context()
        trace = service._new_reading_trace()
        trace.update(
            {
                "contract_version": "document-source-reading-trace/v3",
                "model_call_count": 15,
                "model_call_limit": 16,
                "model_input_token_limit": 48_000,
                "cumulative_model_input_limit_enabled": False,
            }
        )
        result = service.build_controlled_excerpt_result_from_units(
            context=context,
            selected_candidates=[_candidate("doctor-unit", text="逐字原文。")],
            candidate_count=1,
            reading_trace=trace,
        )

        guarded = service.validate_controlled_excerpt_result_for_commit(
            result, context=context
        )
        self.assert_status(guarded, service.STATUS_PUBLISHED)

        drifted = copy.deepcopy(result)
        drifted["retrieval_meta"]["reading_trace"][
            "cumulative_model_input_limit_enabled"
        ] = True
        guarded = service.validate_controlled_excerpt_result_for_commit(
            drifted, context=context
        )
        self.assert_status(guarded, service.STATUS_SOURCE_INVALID)

    def test_bound_session_with_disabled_runtime_never_calls_retrieval(self) -> None:
        retrieve = MagicMock()
        result = _build(runtime_enabled=False, retrieve_fn=retrieve)
        self.assert_status(result, service.STATUS_EXPERIMENT_UNAVAILABLE)
        retrieve.assert_not_called()

    def test_malformed_binding_is_not_treated_as_an_unbound_legacy_session(self) -> None:
        context = _base_context()
        context[service.BINDING_KEY] = {"mode": service.MODE}
        self.assertTrue(service.controlled_excerpt_binding_present(context))
        self.assertEqual("invalid", service.controlled_excerpt_binding_state(context))
        result = _build(context=context)
        self.assert_status(result, service.STATUS_SOURCE_INVALID)

    def test_unbound_context_remains_outside_the_experiment(self) -> None:
        context = _base_context()
        self.assertFalse(service.controlled_excerpt_binding_present(context))
        self.assertEqual("unbound", service.controlled_excerpt_binding_state(context))


class ControlledExcerptQueryFindOpenFixedEvidenceTest(unittest.TestCase):
    def test_model_call_and_cumulative_input_budgets_fail_before_invocation(self) -> None:
        selector = MagicMock()
        call_trace = service._new_reading_trace()
        call_trace["model_call_count"] = service.MAX_MODEL_CALLS
        with self.assertRaisesRegex(ValueError, "model_call_budget_exhausted"):
            service._call_selector(call_trace, selector, {"phase": "open"})
        selector.assert_not_called()
        self.assertTrue(call_trace["model_call_budget_exhausted"])

        input_trace = service._new_reading_trace()
        with self.assertRaisesRegex(ValueError, "model_input_budget_exhausted"):
            service._call_selector(
                input_trace,
                selector,
                {"phase": "open", "text": "限定" * service.MAX_MODEL_INPUT_TOKENS},
            )
        selector.assert_not_called()
        self.assertTrue(input_trace["model_input_budget_exhausted"])

    def test_query_sufficient_does_not_force_find_or_open(self) -> None:
        finder = MagicMock()
        opener = MagicMock()
        result = _build(find_fn=finder, open_fn=opener)
        self.assertEqual(service.STATUS_PUBLISHED, result["publication"]["status"])
        finder.assert_not_called()
        opener.assert_not_called()
        trace = result["retrieval_meta"]["reading_trace"]
        self.assertEqual(["query"], [item["action"] for item in trace["actions"]])
        self.assertEqual(1, trace["model_call_count"])

    def test_query_gap_can_find_open_and_publish_only_opened_full_unit(self) -> None:
        opened = _candidate(
            "open-ref-1",
            text="对象：儿童。前提：经专科评估。不建议停药。",
            page_no=9,
            paragraph_id="opened-paragraph",
        )
        host_identity = {"opaque": "host-only"}
        found = {
            "status": "matched",
            "matches": [
                {
                    "open_ref": "open-ref-1",
                    "evidence_role": "navigation_only",
                    "complete_unit": False,
                    "page_no": 9,
                    "locator": "opened-paragraph",
                    "match_start": 0,
                    "match_end": 4,
                    "preview": "不建议停药",
                    "preview_truncated": True,
                    "_host_identity": host_identity,
                }
            ],
            "returned_unit_count": 1,
            "total_unit_matches": 1,
            "truncated": False,
            "has_more": False,
            "consumed_bytes": 24,
        }
        opened_result = {
            "status": "opened",
            "complete_units": [opened],
            "returned_unit_count": 1,
            "truncated": False,
            "consumed_bytes": 96,
        }
        decisions = []

        def decide(ctx):
            decisions.append(copy.deepcopy(ctx))
            if ctx["phase"] == "query":
                return {
                    "schema_version": service.SELECTION_SCHEMA_VERSION,
                    "action": "find",
                    "selected_unit_refs": [],
                    "literal_keyword": "不建议停药",
                    "open_unit_refs": [],
                }, {"usage": {"prompt_tokens": 10, "completion_tokens": 2}}
            if ctx["phase"] == "find":
                return {
                    "schema_version": service.SELECTION_SCHEMA_VERSION,
                    "action": "open",
                    "selected_unit_refs": [],
                    "literal_keyword": "",
                    "open_unit_refs": ["open-ref-1"],
                }, {"usage": {"prompt_tokens": 5, "completion_tokens": 1}}
            return {
                "schema_version": service.SELECTION_SCHEMA_VERSION,
                "action": "select",
                "selected_unit_refs": ["open-ref-1"],
                "literal_keyword": "",
                "open_unit_refs": [],
            }, {"usage": {"prompt_tokens": 7, "completion_tokens": 1}}

        finder = MagicMock(return_value=found)
        opener = MagicMock(return_value=opened_result)
        result = _build(
            candidates=[_candidate(text="Query 未包含目标段落")],
            select_fn=decide,
            find_fn=finder,
            open_fn=opener,
        )
        self.assertEqual(service.STATUS_PUBLISHED, result["publication"]["status"])
        self.assertEqual(opened["text"], result["publication"]["excerpts"][0]["text"])
        self.assertNotIn("Query 未包含目标段落", result["answer_markdown"])
        self.assertNotIn("_host_identity", json.dumps(decisions, ensure_ascii=False))
        self.assertNotIn("opaque", json.dumps(decisions, ensure_ascii=False))
        actions = result["retrieval_meta"]["reading_trace"]["actions"]
        self.assertEqual(["query", "find", "open"], [item["action"] for item in actions])
        self.assertEqual(3, result["retrieval_meta"]["reading_trace"]["model_call_count"])
        self.assertEqual(22, result["retrieval_meta"]["reading_trace"]["prompt_tokens"])
        self.assertEqual("open", decisions[-1]["phase"])
        self.assertEqual(opened["text"], decisions[-1]["units"][0]["text"])

    def test_opened_qualifier_reaches_model_and_stop_publishes_nothing(self) -> None:
        opened = _candidate(
            "opened-unit",
            text=("不建议停药。" + "说明文字。" * 120 + "仅限完成专科复核的成年人。"),
            page_no=9,
            paragraph_id="opened-paragraph",
        )
        found = {
            "status": "matched",
            "matches": [{
                "open_ref": "open-ref-1",
                "evidence_role": "navigation_only",
                "complete_unit": False,
                "page_no": 9,
                "locator": "opened-paragraph",
                "match_start": 0,
                "match_end": 6,
                "preview": "不建议停药。",
                "preview_truncated": True,
                "_host_identity": {"opaque": "host-only"},
            }],
            "returned_unit_count": 1,
            "total_unit_matches": 1,
            "truncated": False,
            "has_more": False,
            "continuation_available": False,
            "consumed_bytes": 18,
        }
        contexts = []

        def decide(ctx):
            contexts.append(copy.deepcopy(ctx))
            action = ctx["phase"]
            if action == "query":
                return {
                    "schema_version": service.SELECTION_SCHEMA_VERSION,
                    "action": "find", "selected_unit_refs": [],
                    "literal_keyword": "不建议停药", "open_unit_refs": [],
                }, {}
            if action == "find":
                return {
                    "schema_version": service.SELECTION_SCHEMA_VERSION,
                    "action": "open", "selected_unit_refs": [],
                    "literal_keyword": "", "open_unit_refs": ["open-ref-1"],
                }, {}
            return {
                "schema_version": service.SELECTION_SCHEMA_VERSION,
                "action": "stop", "selected_unit_refs": [],
                "literal_keyword": "", "open_unit_refs": [],
            }, {}

        result = _build(
            select_fn=decide,
            find_fn=MagicMock(return_value=found),
            open_fn=MagicMock(return_value={
                "status": "opened", "complete_units": [opened],
                "returned_unit_count": 1, "truncated": False,
                "consumed_bytes": len(opened["text"].encode("utf-8")) + 18,
            }),
        )
        self.assertEqual(service.STATUS_NO_QUALIFIED_EXCERPT, result["publication"]["status"])
        self.assertEqual([], result["publication"]["excerpts"])
        self.assertIn("仅限完成专科复核的成年人", contexts[-1]["units"][0]["text"])
        self.assertNotIn("不建议停药", result["answer_markdown"])

    def test_find_preview_cannot_smuggle_claim_title_or_source_text(self) -> None:
        found = {
            "status": "matched",
            "matches": [
                {
                    "open_ref": "open-ref-1",
                    "evidence_role": "navigation_only",
                    "complete_unit": False,
                    "page_no": 1,
                    "locator": "p-1",
                    "match_start": 0,
                    "match_end": 2,
                    "preview": "建议停药",
                    "preview_truncated": False,
                    "_host_identity": {"secret": "host"},
                }
            ],
            "returned_unit_count": 1,
            "total_unit_matches": 1,
            "truncated": False,
            "has_more": False,
            "consumed_bytes": 12,
        }

        def decide(ctx):
            if ctx["phase"] == "query":
                return {
                    "schema_version": service.SELECTION_SCHEMA_VERSION,
                    "action": "find",
                    "selected_unit_refs": [],
                    "literal_keyword": "停药",
                    "open_unit_refs": [],
                }, {}
            return {
                "schema_version": service.SELECTION_SCHEMA_VERSION,
                "action": "open",
                "selected_unit_refs": [],
                "literal_keyword": "",
                "open_unit_refs": ["open-ref-1"],
                "claim_text": "患者应该停药",
            }, {}

        opener = MagicMock()
        result = _build(
            select_fn=decide,
            find_fn=MagicMock(return_value=found),
            open_fn=opener,
        )
        self.assertEqual(
            service.STATUS_SELECTION_INVALID,
            result["publication"]["status"],
        )
        opener.assert_not_called()
        self.assertNotIn("患者应该停药", result["answer_markdown"])

    def test_query_to_publication_version_change_fails_closed(self) -> None:
        from app.services.document_source_reading_service import DocumentSourceReadingError

        def changed(*_args, **_kwargs):
            raise DocumentSourceReadingError("reading_version_changed")

        result = _build(revalidate_query_fn=changed)
        self.assertEqual(service.STATUS_SOURCE_INVALID, result["publication"]["status"])
        self.assertEqual(
            "reading_version_changed",
            result["retrieval_meta"]["failure_kind"],
        )


class ControlledExcerptCommitAdapterFixedEvidenceTest(unittest.TestCase):
    def _collect_handler(self, result: dict, *, mode: str = "model_general"):
        context = _bound_context()
        session = {"document_context_json": json.dumps(context, ensure_ascii=False)}
        conn = MagicMock()
        manager = MagicMock()
        manager.__enter__.return_value = conn
        manager.__exit__.return_value = False
        append = MagicMock(return_value={"message_id": "message-1"})

        async def collect() -> list[str]:
            output: list[str] = []
            async for chunk in chat_api._handle_document_grounded_turn(
                session_id="session-1",
                session=session,
                user_message="请定位原文",
                user_id="user-1",
                document_answer_mode=mode,
            ):
                output.append(chunk)
            return output

        with (
            patch.object(chat_api, "get_conn", return_value=manager),
            patch(
                "app.services.document_distillation_lifecycle_service.validate_pinned_source_context"
            ),
            patch.object(
                chat_api,
                "_require_session_owner",
                return_value={"document_context_json": session["document_context_json"]},
            ),
            patch.object(
                chat_api,
                "build_document_grounded_answer",
                return_value=result,
            ) as grounded,
            patch.object(
                chat_api,
                "build_document_model_general_answer",
            ) as model_general,
            patch(
                "app.services.document_source_quote_publication_service."
                "revalidate_controlled_excerpt_sources_for_commit",
                side_effect=lambda _conn, value, **_kwargs: value,
            ),
            patch.object(chat_api, "append_message", append),
        ):
            chunks = asyncio.run(collect())
        return context, chunks, append, grounded, model_general

    def test_bound_mode_overrides_model_general_and_commits_one_reviewed_version(self) -> None:
        valid = _build()
        _context, chunks, append, grounded, model_general = self._collect_handler(valid)
        grounded.assert_called_once()
        model_general.assert_not_called()
        append.assert_called_once()
        self.assertEqual(valid["answer_markdown"], append.call_args.args[3])
        stored = json.loads(append.call_args.kwargs["artifact_json"])
        self.assertEqual(valid, stored["document_grounded_answer"])
        text_payloads = [
            json.loads(chunk[2:])
            for chunk in chunks
            if chunk.startswith("0:")
        ]
        self.assertEqual([valid["answer_markdown"]], text_payloads)

    def test_commit_adapter_replaces_post_validation_tampering_before_append_and_sse(self) -> None:
        tampered = _build()
        tampered["answer_markdown"] = "模型候选正文：建议停药"
        _context, chunks, append, _grounded, model_general = self._collect_handler(tampered)
        model_general.assert_not_called()
        committed = append.call_args.args[3]
        self.assertEqual(service._STATUS_TEXT[service.STATUS_SOURCE_INVALID], committed)
        self.assertNotIn("建议停药", committed)
        text_payloads = [
            json.loads(chunk[2:])
            for chunk in chunks
            if chunk.startswith("0:")
        ]
        self.assertEqual([committed], text_payloads)


if __name__ == "__main__":
    unittest.main()
