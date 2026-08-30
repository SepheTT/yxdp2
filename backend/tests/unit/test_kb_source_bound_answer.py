from __future__ import annotations

import unittest

from app.services.agent_default_finalizer_service import (
    KB_EVIDENCE_BINDING_FAILED_CODE,
    _finalize_source_bound_candidate,
    _source_bound_searches,
)
from app.services.knowledge_source_projection_service import (
    RUNTIME_OWNER_TOOL_RUNTIME,
    SCOPE_SYSTEM_KB,
    USAGE_CITATION,
    HostReceiptRegistry,
)
from app.services.tool_runtime.kb_source_bound_answer import (
    ORIGINAL_LABEL,
    SOURCE_BOUND_ALL_BLOCKS_REMOVED_TEXT,
    SOURCE_BOUND_FORMAT_FAILED_TEXT,
    SOURCE_BOUND_HIDDEN_NOTICE,
    SOURCE_BOUND_INFERENCE_NOTICE,
    SUMMARY_LABEL,
    SourceBoundCatalogEntry,
    finalize_source_bound_answer,
    high_risk_summary_reason,
    parse_source_bound_blocks,
)


def _registry(run_id: str = "run-1", token: str = "catalog") -> HostReceiptRegistry:
    return HostReceiptRegistry(
        request_id=f"request-{token}",
        scope=SCOPE_SYSTEM_KB,
        run_id=run_id,
        registry_token=token,
    )


def _mint(
    registry: HostReceiptRegistry,
    *,
    document_id: str,
    title: str,
    page: int,
    excerpt: str,
    chunk: str | None = None,
):
    return registry.mint(
        document_id=document_id,
        document_name=title,
        usage=USAGE_CITATION,
        runtime_owner=RUNTIME_OWNER_TOOL_RUNTIME,
        chunk_id=chunk or f"chunk-{document_id}-{page}",
        page_no=page,
        exact_evidence_scope={
            "doc_id": document_id,
            "retrieval_tier": "canonical",
            "active_parse_run_id": f"parse-{document_id}",
            "active_projection_id": f"projection-{document_id}",
        },
        excerpt=excerpt,
        evidence_text_hash=(document_id[0] if document_id else "a") * 64,
        origin_run_id=registry.run_id,
        channel="search_skill_kb",
    )


def _block(label: str, body: str, *refs: str) -> str:
    return "\n".join((label, body, *(f"[[source:{ref}]]" for ref in refs)))


def _catalog(*receipts) -> tuple[SourceBoundCatalogEntry, ...]:
    return tuple(
        SourceBoundCatalogEntry(receipt.source_ref, receipt, rank)
        for rank, receipt in enumerate(receipts)
    )


def _search_row(
    registry: HostReceiptRegistry,
    receipts,
    *,
    invocation: str = "invocation-1",
    audit_status: str = "success",
    status: str = "succeeded",
    content_override: str | None = None,
):
    results = [
        {
            "content": content_override if content_override is not None else receipt.excerpt,
            "source_ref": receipt.source_ref,
        }
        for receipt in receipts
    ]
    if audit_status == "empty":
        results = []
    return {
        "invocation_id": invocation,
        "tool_name": "search_skill_kb",
        "status": status,
        "receipt_id": f"receipt-{invocation}",
        "result_json": {
            "ok": status == "succeeded",
            "results": results,
            "_host_finalizer": {
                "knowledge_scope": SCOPE_SYSTEM_KB,
                "kb_search_audit": [{"status": audit_status}],
                "source_receipts": (
                    [] if audit_status == "empty"
                    else [receipt.to_public() for receipt in receipts]
                ),
            },
        },
    }


class SourceBoundBlockGrammarTests(unittest.TestCase):
    def test_valid_blocks_are_linear_and_markers_are_private(self):
        registry = _registry()
        quote = _mint(
            registry,
            document_id="alpha",
            title="指南.pdf",
            page=3,
            excerpt="这是完整模型可见原文。",
        )
        candidate = "\n\n".join((
            _block(ORIGINAL_LABEL, "完整模型可见", quote.source_ref),
            _block(SUMMARY_LABEL, "这是普通机制说明。", quote.source_ref),
        ))

        parsed = parse_source_bound_blocks(candidate)
        self.assertEqual(len(parsed or ()), 2)
        result = finalize_source_bound_answer(candidate, catalog=_catalog(quote))

        self.assertEqual(result.adopted_receipts, (quote,))
        self.assertNotIn("[[source:", result.final_text)
        self.assertNotIn(ORIGINAL_LABEL, result.final_text)
        self.assertNotIn(SUMMARY_LABEL, result.final_text)
        self.assertIn(SOURCE_BOUND_INFERENCE_NOTICE, result.final_text)

    def test_format_defects_fail_without_smart_repair(self):
        ref = "src1-catalog"
        valid = _block(ORIGINAL_LABEL, "正文", ref)
        cases = {
            "free_text": f"前言\n\n{valid}",
            "inline_marker": f"{ORIGINAL_LABEL}\n正文 [[source:{ref}]]",
            "body_after_marker": f"{valid}\n继续正文",
            "nested": f"{ORIGINAL_LABEL}\n正文\n{SUMMARY_LABEL}\n[[source:{ref}]]",
            "source_line": f"{SUMMARY_LABEL}\n来源：某指南\n[[source:{ref}]]",
            "title_page_list": f"{SUMMARY_LABEL}\n《某指南》第 3 页\n[[source:{ref}]]",
            "footnote": f"{SUMMARY_LABEL}\n结论[^1]\n[[source:{ref}]]",
            "json": f"{SUMMARY_LABEL}\n{{\"answer\": 1}}\n[[source:{ref}]]",
            "yaml": f"{SUMMARY_LABEL}\n---\nanswer: yes\n[[source:{ref}]]",
            "nul": valid + "\x00",
            "control": valid + "\x7f",
            "bad_ref": f"{ORIGINAL_LABEL}\n正文\n[[source:not-a-ref]]",
        }
        for name, candidate in cases.items():
            with self.subTest(name=name):
                self.assertIsNone(parse_source_bound_blocks(candidate))

    def test_complexity_and_length_limits(self):
        ref = "src1-catalog"
        self.assertIsNone(parse_source_bound_blocks(_block(ORIGINAL_LABEL, "x" * 601, ref)))
        self.assertIsNone(parse_source_bound_blocks(_block(SUMMARY_LABEL, "x" * 501, ref)))
        too_many_refs = "\n\n".join(
            _block(SUMMARY_LABEL, f"正文 {index}", ref, ref, ref)
            for index in range(5)
        )
        self.assertIsNone(parse_source_bound_blocks(too_many_refs))
        too_many_blocks = "\n\n".join(
            _block(SUMMARY_LABEL, f"正文 {index}", ref) for index in range(13)
        )
        self.assertIsNone(parse_source_bound_blocks(too_many_blocks))
        self.assertIsNone(parse_source_bound_blocks("x" * (128 * 1024 + 1)))

    def test_format_failure_is_nonempty_and_distinct_from_evidence_failure(self):
        result = finalize_source_bound_answer("普通自由正文", catalog=())
        self.assertTrue(result.format_invalid)
        self.assertIsNone(result.error_reason)
        self.assertEqual(result.final_text, SOURCE_BOUND_FORMAT_FAILED_TEXT)


class SourceBoundOriginalTextTests(unittest.TestCase):
    def test_declared_source_exact_substring_is_adopted(self):
        registry = _registry()
        receipt = _mint(
            registry, document_id="alpha", title="指南.pdf", page=1,
            excerpt="前文。逐字原文。后文。",
        )
        result = finalize_source_bound_answer(
            _block(ORIGINAL_LABEL, "逐字原文。", receipt.source_ref),
            catalog=_catalog(receipt),
        )
        self.assertEqual(result.final_text, "逐字原文。")
        self.assertEqual(result.adopted_receipts, (receipt,))
        self.assertEqual(result.exact_text_source_rebound_count, 0)

    def test_wrong_declared_source_rebinds_only_on_one_exact_identity(self):
        registry = _registry()
        wrong = _mint(
            registry, document_id="alpha", title="A.pdf", page=1, excerpt="其他原文。",
        )
        right = _mint(
            registry, document_id="beta", title="B.pdf", page=2, excerpt="唯一逐字原文。",
        )
        result = finalize_source_bound_answer(
            _block(ORIGINAL_LABEL, "唯一逐字原文。", wrong.source_ref),
            catalog=_catalog(wrong, right),
        )
        self.assertEqual(result.adopted_receipts, (right,))
        self.assertEqual(result.exact_text_source_rebound_count, 1)
        self.assertNotIn(wrong.source_ref, result.final_text)

    def test_zero_or_multiple_identity_matches_delete_quote(self):
        registry = _registry()
        declared = _mint(
            registry, document_id="alpha", title="A.pdf", page=1, excerpt="其他。",
        )
        first = _mint(
            registry, document_id="beta", title="B.pdf", page=2, excerpt="共同逐字。",
        )
        second = _mint(
            registry, document_id="gamma", title="C.pdf", page=3, excerpt="共同逐字。",
        )
        no_match = finalize_source_bound_answer(
            _block(ORIGINAL_LABEL, "不存在。", declared.source_ref),
            catalog=_catalog(declared, first, second),
        )
        ambiguous = finalize_source_bound_answer(
            _block(ORIGINAL_LABEL, "共同逐字。", declared.source_ref),
            catalog=_catalog(declared, first, second),
        )
        self.assertEqual(no_match.final_text, SOURCE_BOUND_ALL_BLOCKS_REMOVED_TEXT)
        self.assertIn("original_text_not_served", no_match.removed_reasons)
        self.assertIn("original_text_source_ambiguous", ambiguous.removed_reasons)

    def test_duplicate_refs_in_one_identity_choose_earliest_rank(self):
        first_registry = _registry(token="one")
        first = _mint(
            first_registry, document_id="same", title="Same.pdf", page=4,
            excerpt="重复模型可见原文。", chunk="same-chunk",
        )
        second_registry = _registry(token="two")
        second = _mint(
            second_registry, document_id="same", title="Same.pdf", page=4,
            excerpt="重复模型可见原文。", chunk="same-chunk",
        )
        wrong = _mint(
            first_registry, document_id="wrong", title="Wrong.pdf", page=1, excerpt="其他。",
        )
        result = finalize_source_bound_answer(
            _block(ORIGINAL_LABEL, "重复模型可见原文。", wrong.source_ref),
            catalog=(
                SourceBoundCatalogEntry(wrong.source_ref, wrong, 0),
                SourceBoundCatalogEntry(second.source_ref, second, 2),
                SourceBoundCatalogEntry(first.source_ref, first, 1),
            ),
        )
        self.assertEqual(result.adopted_receipts, (first,))

    def test_collision_is_discovered_from_full_catalog(self):
        registry = _registry()
        first = _mint(
            registry, document_id="alpha", title="【2026年发布】同名指南.pdf", page=9,
            excerpt="A 文档逐字。",
        )
        second = _mint(
            registry, document_id="beta", title="同名指南.pdf", page=9,
            excerpt="B 文档逐字。",
        )
        result = finalize_source_bound_answer(
            _block(ORIGINAL_LABEL, "A 文档逐字。", first.source_ref),
            catalog=_catalog(first, second),
        )
        self.assertEqual(result.error_reason, "ambiguous_document_name")
        self.assertEqual(result.final_text, "")

    def test_collision_used_only_by_deleted_block_does_not_remove_safe_block(self):
        registry = _registry()
        collision_a = _mint(
            registry, document_id="alpha", title="同名指南.pdf", page=9, excerpt="A。",
        )
        collision_b = _mint(
            registry, document_id="beta", title="同名指南.pdf", page=9, excerpt="B。",
        )
        safe = _mint(
            registry, document_id="safe", title="安全指南.pdf", page=1, excerpt="安全原文。",
        )
        candidate = "\n\n".join((
            _block(ORIGINAL_LABEL, "不存在的冲突原文", collision_a.source_ref),
            _block(ORIGINAL_LABEL, "安全原文。", safe.source_ref),
        ))
        result = finalize_source_bound_answer(
            candidate, catalog=_catalog(collision_a, collision_b, safe),
        )
        self.assertIsNone(result.error_reason)
        self.assertEqual(result.adopted_receipts, (safe,))
        self.assertIn(SOURCE_BOUND_HIDDEN_NOTICE, result.final_text)


class SourceBoundSummaryGrammarTests(unittest.TestCase):
    def test_frozen_high_risk_categories_are_removed(self):
        cases = (
            "剂量为 20 mg", "阈值 RSI＞13", "每周两次", "每隔2周3次",
            "隔周一次", "q12h", "bid", "早餐前服用", "疗程由医生决定",
            "口服给药", "静脉滴注", "使用胶囊剂", "需要干混悬剂",
            "45 mg与15 mg可组合出60 mg", "可凑成60 mg", "按体积量取",
            "漏服后不应双倍补服", "建议用药",
        )
        for body in cases:
            with self.subTest(body=body):
                self.assertIsNotNone(
                    high_risk_summary_reason(body, user_question="临床问题")
                )

    def test_latin_alphanumeric_identifiers_and_locators_are_not_quantities(self):
        body = "COX-2、H2、B12 与 CYP2C19 是相关标识符，见2026年版第14页[121-123]。"
        self.assertIsNone(high_risk_summary_reason(body, user_question="解释这些标识符"))

    def test_user_number_exception_is_literal_and_cannot_add_units_or_operations(self):
        question = "患者当前数值为60，如何理解？"
        self.assertIsNone(high_risk_summary_reason("该数值60高于所述边界。", user_question=question))
        self.assertEqual(
            high_risk_summary_reason("该数值为60 mg。", user_question=question),
            "model_added_quantity",
        )
        self.assertEqual(
            high_risk_summary_reason("可达到60。", user_question=question),
            "preparation_operation",
        )
        self.assertEqual(
            high_risk_summary_reason(
                "30 mg×2。", user_question="是否可以30 mg×2？"
            ),
            "preparation_operation",
        )

    def test_q12_q15_counterexamples_are_removed_even_with_sources(self):
        registry = _registry()
        receipt = _mint(
            registry, document_id="alpha", title="目录.pdf", page=44,
            excerpt="规格包括45 mg、15 mg和60 mg。双倍剂量无获益。",
        )
        for body in (
            "45 mg与15 mg可组合出60 mg。", "可拼配成60 mg。", "30 mg×2。",
            "按体积量取。", "不应在漏服后双倍补服。",
        ):
            with self.subTest(body=body):
                result = finalize_source_bound_answer(
                    _block(SUMMARY_LABEL, body, receipt.source_ref),
                    catalog=_catalog(receipt),
                )
                self.assertEqual(result.final_text, SOURCE_BOUND_ALL_BLOCKS_REMOVED_TEXT)
                self.assertEqual(result.adopted_receipts, ())

    def test_removed_block_sources_do_not_leak_into_adoption(self):
        registry = _registry()
        safe = _mint(
            registry, document_id="safe", title="安全.pdf", page=1, excerpt="安全原文。",
        )
        removed = _mint(
            registry, document_id="removed", title="删除.pdf", page=2, excerpt="规格原文。",
        )
        candidate = "\n\n".join((
            _block(ORIGINAL_LABEL, "安全原文。", safe.source_ref),
            _block(SUMMARY_LABEL, "45 mg与15 mg可组合出60 mg。", removed.source_ref),
        ))
        result = finalize_source_bound_answer(candidate, catalog=_catalog(safe, removed))
        self.assertEqual(result.adopted_receipts, (safe,))
        self.assertNotIn(removed.source_ref, result.final_text)


class SourceBoundSearchAggregationTests(unittest.TestCase):
    def test_multiple_searches_aggregate_success_and_ignore_empty_or_failed(self):
        first_registry = _registry(token="one")
        first = _mint(
            first_registry, document_id="alpha", title="A.pdf", page=1, excerpt="A 原文。",
        )
        second_registry = _registry(token="two")
        second = _mint(
            second_registry, document_id="beta", title="B.pdf", page=2, excerpt="B 原文。",
        )
        empty_registry = _registry(token="empty")
        rows = [
            _search_row(second_registry, [second], invocation="second"),
            _search_row(empty_registry, [], invocation="empty", audit_status="empty"),
            _search_row(first_registry, [first], invocation="first"),
            {"tool_name": "search_skill_kb", "status": "failed", "result_json": {}},
        ]
        aggregation = _source_bound_searches(rows, "run-1")
        self.assertEqual(aggregation.valid_success_count, 2)
        self.assertEqual(aggregation.valid_empty_count, 1)
        self.assertEqual(aggregation.failed_count, 1)
        self.assertTrue(aggregation.partial_retrieval)
        self.assertEqual([item.source_ref for item in aggregation.catalog], [
            second.source_ref, first.source_ref,
        ])

    def test_receipt_content_or_origin_mismatch_classifies_failed(self):
        registry = _registry()
        receipt = _mint(
            registry, document_id="alpha", title="A.pdf", page=1, excerpt="served",
        )
        mismatch = _source_bound_searches(
            [_search_row(registry, [receipt], content_override="different")], "run-1"
        )
        self.assertEqual(mismatch.valid_success_count, 0)
        self.assertEqual(mismatch.failed_count, 1)

        foreign_registry = _registry(run_id="other-run", token="foreign")
        foreign = _mint(
            foreign_registry, document_id="beta", title="B.pdf", page=2, excerpt="foreign",
        )
        cross_run = _source_bound_searches(
            [_search_row(foreign_registry, [foreign])], "run-1"
        )
        self.assertEqual(cross_run.valid_success_count, 0)
        self.assertEqual(cross_run.failed_count, 1)

    def test_ref_from_failed_search_fails_closed_if_model_adopts_it(self):
        good_registry = _registry(token="good")
        good = _mint(
            good_registry, document_id="good", title="Good.pdf", page=1, excerpt="good text",
        )
        failed_registry = _registry(token="failed")
        failed = _mint(
            failed_registry, document_id="failed", title="Failed.pdf", page=2, excerpt="bad text",
        )
        aggregation = _source_bound_searches([
            _search_row(good_registry, [good], invocation="good"),
            _search_row(
                failed_registry, [failed], invocation="failed", status="failed"
            ),
        ], "run-1")
        result = _finalize_source_bound_candidate(
            _block(ORIGINAL_LABEL, "bad text", failed.source_ref),
            aggregation=aggregation,
            user_question="",
        )
        self.assertEqual(result.error_code, KB_EVIDENCE_BINDING_FAILED_CODE)
        self.assertEqual(result.knowledge_grounding["status"], "not_used")
        self.assertEqual(result.knowledge_grounding["sources"], [])


if __name__ == "__main__":
    unittest.main()
