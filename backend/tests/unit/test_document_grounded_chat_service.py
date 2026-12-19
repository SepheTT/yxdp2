from __future__ import annotations

import asyncio
import copy
import json
import inspect
import hashlib
import re
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from pydantic import ValidationError

from app.services.document_grounded_chat_service import (
    V2_ANSWER_MAX_BYTES,
    _attach_answerability_runtime_telemetry_to_public_answer,
    _attach_related_evidence_preview_to_public_answer,
    _finalize_evidence_review_answer,
    _format_dual_layer_answer,
    _project_evidence_review_preview,
    _v2_answer_byte_size,
    build_document_grounded_answer,
    build_document_model_general_answer,
    build_multi_document_grounded_answer,
    create_remediation_case,
    load_document_answer_source,
    _require_direct_document_access,
    search_run_structural_blocks,
)
from app.services.document_dual_layer_rag_service import keep_retrieval_order
from app.services.document_structural_receipt_service import (
    issue_structural_lookup_receipt,
    issue_structural_receipt,
    structural_result,
)
from app.skills_runtime.structured_asset_provenance import quote_hash
from app.services.knowledge_item_service import (
    _source_grounding_score,
    analyze_source_grounding_text,
    source_grounding_query_units,
)
from app.api.v1 import chat as chat_api
from app.api.v1 import document_distillation as document_distillation_api


_TEST_ACTOR_USER_ID = "user-1"
_TEST_SESSION_ID = "session-1"


def _preview_test_settings(enabled: bool) -> SimpleNamespace:
    return SimpleNamespace(
        document_rag_related_evidence_preview_enabled=enabled,
        document_rag_related_evidence_preview_max_items=3,
        document_rag_related_evidence_preview_max_chars=600,
    )


def _preview_test_candidate() -> dict[str, object]:
    exact_scope = {
        "doc_id": "doc-preview",
        "active_parse_run_id": "parse-preview",
        "active_projection_id": "projection-preview",
        "retrieval_tier": "canonical",
    }
    return {
        "candidate_id": "candidate-preview",
        "evidence_tier": "source_document",
        "retrieval_tier": "canonical",
        "doc_id": "doc-preview",
        "doc_title": "测试文档",
        "file_id": "file-preview",
        "page_no": 7,
        "projection_id": "projection-preview",
        "source_type": "paragraph",
        "paragraph_id": "paragraph-7",
        "text": "检索到了相关正文，但尚不足以形成可验证答案。",
        "exact_evidence_scope": exact_scope,
        "source_identity": {
            "doc_id": "doc-preview",
            "file_id": "file-preview",
            "page_no": 7,
            "exact_evidence_scope": exact_scope,
        },
    }


def _evidence_review_result() -> dict[str, object]:
    return {
        "decision_status": "ok",
        "answer_status": "evidence_review_required",
        "answerability": "none",
        "answer_text": "",
        "answer_markdown": "",
        "clarifying_question": "",
        "missing_information": "已检索到相关文献原文，但当前模式未生成结论性答案，请核对下方节选。",
        "evidence_tier": "none",
        "selected_candidates": [],
        "resolved_claims": [],
        "unresolved_claims": [],
        "retrieval_mode": "lexical_only",
        "reranker_applied": False,
        "retrieval_meta": {
            "prose_response_mode": "evidence_only",
            "target_rescue_attempted": False,
            "target_rescue_applied": False,
            "target_rescue_added_count": 0,
            "target_rescue_skip_reason": "prose_response_mode_evidence_only",
            "answerability_call_count": 0,
            "structured_retry_count": 0,
        },
        "answerability_model_mode": "disabled",
        "absence_proven": False,
        "answer_interpretation": "related_evidence_only",
        "limitations": ["generative_answer_disabled", "evidence_requires_user_review"],
        "safe_actions": [
            "review_related_evidence",
            "open_source_document",
            "refine_question",
        ],
        "routing_trace": {
            "retrieved_candidate_count": 1,
            "visible_candidate_count": 0,
            "support_outcome": "none",
            "support_reason_codes": ["generative_answer_disabled"],
            "target_rescue_attempted": False,
            "target_rescue_applied": False,
            "target_rescue_added_count": 0,
            "target_rescue_skip_reason": "prose_response_mode_evidence_only",
            "prose_response_mode": "evidence_only",
            "answerability_model_attempted": False,
            "answerability_call_count": 0,
            "structured_retry_count": 0,
            "retrieval_elapsed_ms": 4.0,
            "total_elapsed_ms": 5.0,
        },
    }
def _structural_scope() -> dict[str, str]:
    return {
        "source_document_id": "doc-1",
        "parse_run_id": "parse-1",
        "document_ir_hash": "sha256:ir",
        "structure_annotation_id": "annotation-1",
        "annotation_hash": "sha256:annotation",
        "projection_id": "projection-1",
    }


def _structural_record(
    unit_id: str,
    evidence: str,
    *,
    unit_kind: str,
    binding: dict[str, str],
) -> dict[str, object]:
    evidence_hash = "sha256:" + hashlib.sha256(evidence.encode("utf-8")).hexdigest()
    return {
        **_structural_scope(),
        "unit_id": unit_id,
        "source_key": unit_id,
        "unit_kind": unit_kind,
        "evidence_text": evidence,
        "quote_text": evidence,
        "matched_excerpt": evidence,
        "evidence_text_hash": evidence_hash,
        "raw_text_hash": evidence_hash,
        "structural_binding": binding,
    }


def _valid_table_lookup_structural_answer() -> dict[str, object]:
    record = _structural_record(
        "table-unit-1",
        "表题：测试表\n行：对象A\n列：属性B\n单元格：值C",
        unit_kind="table_slot",
        binding={
            "source_kind": "table",
            "caption": "测试表",
            "row_label": "对象A",
            "column_label": "属性B",
        },
    )
    receipt = issue_structural_lookup_receipt(
        kind="table",
        exact_document_scope=_structural_scope(),
        anchor_identity={"table_ids": ["table-1"], "figure_ids": []},
        predicate={"operation": "exact_structural_lookup"},
        returned_unit_ids=["table-unit-1"],
        unit_hashes={"table-unit-1": str(record["evidence_text_hash"])},
    )
    result = structural_result(receipt=receipt, records=[record])
    return {
        "contract_version": "document_structure_answer/v1",
        "answer_status": "answered",
        "answerability": "direct",
        "answer_text": "对象A × 属性B = 值C。",
        "answer_markdown": "对象A × 属性B = 值C。",
        "retrieval_path": "table_deterministic_adapter",
        "raw_block_matches": [record],
        "structural_result": result,
        "structural_receipt": receipt,
    }


def _valid_flow_root_structural_answer() -> dict[str, object]:
    record = _structural_record(
        "flow-root-1",
        "流程图起始步骤：步骤A",
        unit_kind="figure_root",
        binding={
            "source_kind": "flow",
            "figure_caption": "测试流程",
            "root_node": "步骤A",
            "edge_relation": "flow_root",
        },
    )
    receipt = issue_structural_lookup_receipt(
        kind="flow",
        exact_document_scope=_structural_scope(),
        anchor_identity={"table_ids": [], "figure_ids": ["figure-1"]},
        predicate={"operation": "exact_structural_lookup"},
        returned_unit_ids=["flow-root-1"],
        unit_hashes={"flow-root-1": str(record["evidence_text_hash"])},
    )
    result = structural_result(receipt=receipt, records=[record])
    return {
        "contract_version": "document_structure_answer/v1",
        "answer_status": "answered",
        "answerability": "direct",
        "answer_text": "流程图的起始步骤：步骤A。",
        "answer_markdown": "流程图的起始步骤：步骤A。",
        "retrieval_path": "flow_deterministic_adapter",
        "raw_block_matches": [record],
        "structural_result": result,
        "structural_receipt": receipt,
    }


def _trusted_chat_conn():
    """Connection stub whose persisted session belongs to the trusted actor."""

    class _Cursor:
        def fetchall(self):
            return []

        def fetchone(self):
            return {"user_id": _TEST_ACTOR_USER_ID}

    class _Conn:
        def execute(self, query, params=None):
            del query, params
            return _Cursor()

    return _Conn()


def _no_canonical_conn():
    """Connection stub for documents that have not been rebuilt yet.

    D10 routes a rebuilt document to its canonical KB projection and leaves an
    un-rebuilt one on its `document_source` run. These two cases exercise the
    un-rebuilt half, so the join finds nothing and every run stays legacy.
    """

    class _Cursor:
        def fetchall(self):
            return []

        def fetchone(self):
            return {"user_id": _TEST_ACTOR_USER_ID}

    class _Conn:
        def execute(self, query, params=None):
            return _Cursor()

    return _Conn()


class DocumentGroundedChatServiceTests(unittest.TestCase):
    def test_generation_error_is_rendered_as_model_unavailable_not_document_miss(self) -> None:
        result = _format_dual_layer_answer(
            {
                "decision_status": "model_error",
                "answer_status": "generation_error",
                "answerability": "none",
                "answer_text": "",
                "selected_candidates": [],
                "retrieval_meta": {},
            }
        )

        self.assertEqual(result["answer_status"], "generation_error")
        self.assertIn("模型当前不可用", result["answer_markdown"])
        self.assertIn("不代表文档没有", result["answer_markdown"])

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        # This legacy test class predates the production kill switch and
        # exercises the structural branch explicitly. Mode-default behavior is
        # covered by the dedicated structural QA mode tests.
        self.structural_mode_patcher = patch(
            "app.services.document_grounded_chat_service._structural_qa_mode",
            return_value="active",
        )
        self.structural_mode_patcher.start()
        self.addCleanup(self.structural_mode_patcher.stop)
        self.direct_access_patcher = patch(
            "app.services.document_grounded_chat_service._require_direct_document_access"
        )
        self.direct_access = self.direct_access_patcher.start()
        self.addCleanup(self.direct_access_patcher.stop)
        self.run_dir = Path(self.tmp.name)
        (self.run_dir / "scope_contract.json").write_text(
            json.dumps({"selected_structure_node_ids": ["node-1"]}), encoding="utf-8"
        )
        (self.run_dir / "structure_map.json").write_text(
            json.dumps({"nodes": [{"structure_node_id": "node-1", "structural_block_ids": ["block-1"]}]}),
            encoding="utf-8",
        )
        (self.run_dir / "structural_packet.json").write_text(
            json.dumps(
                {
                    "blocks": [
                        {
                            "block_id": "block-1",
                            "source_role": "recommendation",
                            "page_no": 7,
                            "locator": "page:7",
                            "raw_text_hash": "sha256:block",
                            "text": "妊娠期使用抗癫痫药物时应监测血药浓度。",
                        },
                        {
                            "block_id": "block-bib",
                            "source_role": "bibliography",
                            "text": "妊娠期参考文献列表",
                        },
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_chinese_query_score_uses_character_bigrams(self) -> None:
        score = _source_grounding_score(
            {"claim_text": "妊娠期患者需要进行血药浓度监测"},
            [],
            "妊娠期怎么监测血药浓度",
            ["妊娠期怎么监测血药浓度"],
        )
        self.assertGreater(score, 0)

    def test_cross_topic_medical_queries_do_not_match_generic_terms(self) -> None:
        heart_item = {"claim_text": "用药前评估心血管风险并监测血压和心电图"}
        for query in (
            "肿瘤化疗方案的剂量如何调整",
            "高血压患者的降压治疗方案",
            "这份指南的推荐意见是什么",
        ):
            score = _source_grounding_score(heart_item, [], query, [query])
            self.assertEqual(score, 0, query)
            self.assertEqual(search_run_structural_blocks(self.run_dir, query), [], query)

    def test_source_quote_cannot_make_an_unrelated_claim_match(self) -> None:
        item = {
            "claim_text": "常规化疗前不建议预防性使用质子泵抑制剂",
            "normalized_payload_json": json.dumps({"guidance_note": "PPI 在肿瘤患者临床应用"}, ensure_ascii=False),
        }
        refs = [{"quote_text": "肿瘤化疗方案可能需要根据患者情况调整药物剂量"}]
        self.assertEqual(_source_grounding_score(item, refs, "肿瘤化疗方案剂量", []), 0)

    def test_clinical_intent_terms_are_not_stop_words(self) -> None:
        units = source_grounding_query_units("肿瘤化疗方案剂量调整")
        self.assertTrue({"方案", "剂量", "调整"}.issubset(units))

    def test_ascii_alias_is_atomic_and_does_not_emit_substrings(self) -> None:
        analysis = analyze_source_grounding_text("抗癫痫药治疗期间监测")
        units = source_grounding_query_units("抗癫痫药治疗期间监测")
        self.assertIn("asm", units)
        self.assertNotIn("as", units)
        self.assertNotIn("sm", units)
        self.assertEqual(analysis.analyzer_version, "source_grounding_terms_v2")

    def test_generic_warfarin_monitoring_paraphrase_matches(self) -> None:
        score = _source_grounding_score(
            {"claim_text": "华法林治疗期间应定期监测 INR。"},
            [],
            "服用华法林需要监测什么指标？",
            [],
        )
        self.assertGreater(score, 0)

    def test_direct_recommendation_outranks_question_summary_and_long_body(self) -> None:
        blocks = [
            {
                "block_id": "direct",
                "source_role": "recommendation",
                "page_no": 3,
                "raw_start_offset": 100,
                "text": "推荐意见：华法林治疗期间应定期监测 INR，并依据结果调整剂量。",
            },
            {
                "block_id": "question",
                "source_role": "clinical_question",
                "page_no": 2,
                "raw_start_offset": 50,
                "text": "临床问题：华法林治疗期间需要监测 INR 吗？",
            },
            {
                "block_id": "summary",
                "source_role": "explanatory_body",
                "page_no": 8,
                "raw_start_offset": 0,
                "text": "5 小结 推荐意见汇总 " + ("华法林 治疗 监测 INR 其他内容 " * 90),
            },
        ]
        (self.run_dir / "structural_packet.json").write_text(
            json.dumps({"blocks": blocks}, ensure_ascii=False), encoding="utf-8"
        )
        (self.run_dir / "structure_map.json").write_text(
            json.dumps({"nodes": [{"structure_node_id": "node-1", "structural_block_ids": ["direct", "question", "summary"]}]}),
            encoding="utf-8",
        )
        matches = search_run_structural_blocks(self.run_dir, "服用华法林需要监测什么指标？")
        self.assertEqual(matches[0]["block_id"], "direct")
        self.assertEqual(matches[0]["locator_quality"], "direct")
        self.assertEqual(next(row for row in matches if row["block_id"] == "question")["locator_quality"], "topic_only")

    def test_repeated_header_is_masked_without_mutating_packet(self) -> None:
        blocks = []
        for page_no in range(1, 4):
            blocks.append(
                {
                    "block_id": f"page-{page_no}",
                    "source_role": "explanatory_body",
                    "page_no": page_no,
                    "raw_start_offset": 0,
                    "text": "示例医学期刊 第 10 卷\n" + ("无关正文" if page_no < 3 else "华法林治疗期间应监测 INR"),
                }
            )
        packet = json.dumps({"blocks": blocks}, ensure_ascii=False)
        (self.run_dir / "structural_packet.json").write_text(packet, encoding="utf-8")
        (self.run_dir / "structure_map.json").write_text(
            json.dumps({"nodes": [{"structure_node_id": "node-1", "structural_block_ids": [row["block_id"] for row in blocks]}]}),
            encoding="utf-8",
        )
        before = (self.run_dir / "structural_packet.json").read_bytes()
        matches = search_run_structural_blocks(self.run_dir, "华法林需要监测 INR 吗？")
        after = (self.run_dir / "structural_packet.json").read_bytes()
        self.assertEqual(before, after)
        self.assertEqual(matches[0]["block_id"], "page-3")
        self.assertIn("masked_repeated_header", matches[0]["masked_margin_roles"])

    def test_raw_candidate_requires_a_matched_topic_facet(self) -> None:
        blocks = [
            {
                "block_id": "asm-dose",
                "source_role": "recommendation",
                "page_no": 4,
                "raw_start_offset": 0,
                "text": "抗癫痫药治疗方案需要依据病情调整药物剂量。",
            },
            {
                "block_id": "neuro-dose",
                "source_role": "recommendation",
                "page_no": 5,
                "raw_start_offset": 0,
                "text": "快速加量可能增加神经精神不良反应，应降低加量速度。",
            },
        ]
        (self.run_dir / "structural_packet.json").write_text(
            json.dumps({"blocks": blocks}, ensure_ascii=False), encoding="utf-8"
        )
        (self.run_dir / "structure_map.json").write_text(
            json.dumps({"nodes": [{"structure_node_id": "node-1", "structural_block_ids": ["asm-dose", "neuro-dose"]}]}),
            encoding="utf-8",
        )
        self.assertEqual(search_run_structural_blocks(self.run_dir, "肿瘤化疗方案剂量如何调整？"), [])
        matches = search_run_structural_blocks(self.run_dir, "快速加量会增加哪些神经精神不良反应？")
        self.assertEqual(matches[0]["block_id"], "neuro-dose")
        self.assertTrue({"神经", "精神", "神经精神"} & set(matches[0]["match_strength"]["matched_topic_facets"]))

    def test_raw_candidate_requires_compatible_disease_context(self) -> None:
        blocks = [{
            "block_id": "asm-heart",
            "source_role": "recommendation",
            "page_no": 6,
            "raw_start_offset": 0,
            "text": "抗癫痫药治疗期间应监测心脏不良反应并评估心电图。",
        }]
        (self.run_dir / "structural_packet.json").write_text(
            json.dumps({"blocks": blocks}, ensure_ascii=False), encoding="utf-8"
        )
        (self.run_dir / "structure_map.json").write_text(
            json.dumps({"nodes": [{"structure_node_id": "node-1", "structural_block_ids": ["asm-heart"]}]}),
            encoding="utf-8",
        )
        self.assertEqual(
            search_run_structural_blocks(self.run_dir, "乳腺癌化疗期间需要监测哪些心脏不良反应？"),
            [],
        )
        matches = search_run_structural_blocks(self.run_dir, "抗癫痫药治疗期间需要监测哪些心脏不良反应？")
        self.assertEqual(matches[0]["block_id"], "asm-heart")
        self.assertEqual(matches[0]["locator_quality"], "direct")
        self.assertEqual(matches[0]["match_strength"]["required_context_coverage"], 1.0)

    def test_anti_seizure_drug_alias_matches_asm_source_text(self) -> None:
        (self.run_dir / "structural_packet.json").write_text(
            json.dumps(
                {
                    "blocks": [{
                        "block_id": "block-1",
                        "source_role": "recommendation",
                        "page_no": 7,
                        "text": "推荐意见：妊娠期妇女应用 ASM 时，应根据风险选择合适品种。",
                    }]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        matches = search_run_structural_blocks(self.run_dir, "妊娠期抗癫痫药如何选择？")
        self.assertEqual(len(matches), 1)

    def test_covered_answer_uses_only_approved_candidates(self) -> None:
        approved = {
            "item_id": "item-1",
            "text": "妊娠期应监测血药浓度。",
            "evidence_tier": "approved_knowledge",
            "source_refs": [{"quote_hash": "sha256:q", "quote_text": "妊娠期服药时需监测血药浓度。", "page_no": 7}],
        }
        with patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
            return_value={"answer_status": "answered", "answerability": "direct", "answer_text": "妊娠期应监测血药浓度。", "evidence_tier": "approved_knowledge", "selected_candidates": [approved], "retrieval_mode": "hybrid", "reranker_applied": True},
        ), patch("app.services.document_grounded_chat_service.ensure_document_source_index", return_value={"retrieval_mode": "unavailable"}):
            answer = build_document_grounded_answer(
                _trusted_chat_conn(),
                {"collection_id": "c1"},
                "妊娠期如何监测",
                self.run_dir,
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )
        self.assertEqual(answer["answer_status"], "answered")
        self.assertEqual(answer["knowledge_citations"][0]["review_status"], "approved")
        self.assertIn("妊娠期应监测血药浓度", answer["answer_markdown"])
        self.assertEqual(answer["raw_block_matches"], [])

    def test_document_source_qa_skips_cpu_reranker(self) -> None:
        result = {
            "answer_status": "answered",
            "answerability": "direct",
            "answer_text": "原文回答。",
            "evidence_tier": "source_document",
            "selected_candidates": [],
            "retrieval_mode": "hybrid",
            "reranker_applied": False,
        }
        with patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
            return_value=result,
        ) as mock_run:
            build_document_grounded_answer(
                _trusted_chat_conn(),
                {"context_type": "document_source_qa", "collection_id": "c1"},
                "文档问题",
                self.run_dir,
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )

        self.assertIs(mock_run.call_args.kwargs["rerank_fn"], keep_retrieval_order)

    def test_raw_only_match_is_a_gap_not_an_answer(self) -> None:
        source = {"candidate_id": "source-1", "text": "妊娠期使用抗癫痫药物时应监测血药浓度。", "evidence_tier": "source_document", "page_no": 7, "paragraph_id": "block:block-1:window:1", "source_type": "paragraph"}
        with patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
            return_value={"answer_status": "possible_distillation_gap", "answerability": "direct", "answer_text": "妊娠期应监测血药浓度。", "evidence_tier": "source_document", "selected_candidates": [source], "retrieval_mode": "hybrid", "reranker_applied": True},
        ), patch("app.services.document_grounded_chat_service.ensure_document_source_index", return_value={"retrieval_mode": "hybrid"}):
            answer = build_document_grounded_answer(
                _trusted_chat_conn(),
                {"collection_id": "c1"},
                "妊娠期血药浓度",
                self.run_dir,
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )
        self.assertEqual(answer["answer_status"], "possible_distillation_gap")
        self.assertFalse(answer["knowledge_citations"])
        self.assertEqual(answer["raw_block_matches"][0]["block_id"], "block-1")
        self.assertRegex(answer["raw_block_matches"][0]["source_key"], r"^raw_[0-9a-f]{32}$")

    def test_approved_source_detail_is_bound_to_message_key_and_hash(self) -> None:
        block_text = "推荐意见：妊娠期使用抗癫痫药物时应监测血药浓度。"
        raw_hash = "sha256:" + hashlib.sha256(block_text.encode("utf-8")).hexdigest()
        (self.run_dir / "structural_packet.json").write_text(
            json.dumps({"blocks": [{
                "block_id": "block-1",
                "source_role": "recommendation",
                "page_no": 7,
                "paragraph_id": "p-7",
                "locator": "page:7",
                "raw_text_hash": raw_hash,
                "text": block_text,
            }]}, ensure_ascii=False),
            encoding="utf-8",
        )
        approved = [{
            "item_id": "item-1",
            "claim_text": "妊娠期应监测血药浓度。",
            "review_status": "approved",
            "source_refs": [{
                "source_chunk_id": "block-1",
                "quote_text": "妊娠期使用抗癫痫药物时应监测血药浓度。",
                "quote_hash": quote_hash("妊娠期使用抗癫痫药物时应监测血药浓度。"),
                "page_no": 7,
            }],
        }]
        selected = {"item_id": "item-1", "text": "妊娠期应监测血药浓度。", "evidence_tier": "approved_knowledge", "source_refs": approved[0]["source_refs"]}
        with patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
            return_value={"answer_status": "answered", "answerability": "direct", "answer_text": "妊娠期应监测血药浓度。", "evidence_tier": "approved_knowledge", "selected_candidates": [selected], "retrieval_mode": "hybrid", "reranker_applied": True},
        ), patch("app.services.document_grounded_chat_service.ensure_document_source_index", return_value={"retrieval_mode": "unavailable"}):
            answer = build_document_grounded_answer(
                _trusted_chat_conn(),
                {"collection_id": "c1"},
                "妊娠期如何监测",
                self.run_dir,
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )
        ref = answer["knowledge_citations"][0]["source_refs"][0]
        self.assertRegex(ref["source_key"], r"^approved_[0-9a-f]{32}$")
        legacy_answer = json.loads(json.dumps(answer, ensure_ascii=False))
        legacy_answer["knowledge_citations"][0]["source_refs"][0].pop("source_key")
        with patch(
            "app.services.document_grounded_chat_service.fetch_one",
            return_value={"artifact_json": json.dumps({"document_grounded_answer": legacy_answer}, ensure_ascii=False)},
        ):
            detail = load_document_answer_source(
                object(),
                session_id="session-1",
                message_id="message-1",
                source_key=ref["source_key"],
                run_dir=self.run_dir,
            )
        self.assertEqual(detail["source_kind"], "approved_evidence")
        self.assertTrue(detail["complete_block_available"])
        self.assertEqual(detail["source_text"], block_text)

    def test_raw_source_detail_rejects_hash_drift(self) -> None:
        block_text = "妊娠期使用抗癫痫药物时应监测血药浓度。"
        raw_hash = "sha256:" + hashlib.sha256(block_text.encode("utf-8")).hexdigest()
        packet = {
            "blocks": [{
                "block_id": "block-1",
                "source_role": "recommendation",
                "page_no": 7,
                "raw_text_hash": raw_hash,
                "text": block_text,
            }]
        }
        (self.run_dir / "structural_packet.json").write_text(json.dumps(packet, ensure_ascii=False), encoding="utf-8")
        source = {"candidate_id": "source-1", "text": block_text, "evidence_tier": "source_document", "page_no": 7, "paragraph_id": "block:block-1:window:1", "source_type": "paragraph"}
        with patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
            return_value={"answer_status": "possible_distillation_gap", "answerability": "direct", "answer_text": block_text, "evidence_tier": "source_document", "selected_candidates": [source], "retrieval_mode": "hybrid", "reranker_applied": True},
        ), patch("app.services.document_grounded_chat_service.ensure_document_source_index", return_value={"retrieval_mode": "hybrid"}):
            answer = build_document_grounded_answer(
                _trusted_chat_conn(),
                {"collection_id": "c1"},
                "妊娠期血药浓度",
                self.run_dir,
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )
        source_key = answer["raw_block_matches"][0]["source_key"]
        packet["blocks"][0]["text"] = block_text + "篡改"
        (self.run_dir / "structural_packet.json").write_text(json.dumps(packet, ensure_ascii=False), encoding="utf-8")
        with patch(
            "app.services.document_grounded_chat_service.fetch_one",
            return_value={"artifact_json": json.dumps({"document_grounded_answer": answer}, ensure_ascii=False)},
        ):
            with self.assertRaisesRegex(ValueError, "document_source_hash_mismatch"):
                load_document_answer_source(
                    object(),
                    session_id="session-1",
                    message_id="message-1",
                    source_key=source_key,
                    run_dir=self.run_dir,
                )

    def test_bibliography_and_unrelated_text_do_not_answer(self) -> None:
        self.assertEqual(search_run_structural_blocks(self.run_dir, "参考文献列表"), [])
        with patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
            return_value={"answer_status": "not_found_in_document", "answerability": "none", "answer_text": "", "evidence_tier": "none", "selected_candidates": [], "retrieval_mode": "hybrid", "reranker_applied": True},
        ), patch("app.services.document_grounded_chat_service.ensure_document_source_index", return_value={"retrieval_mode": "unavailable"}):
            answer = build_document_grounded_answer(
                _trusted_chat_conn(),
                {"collection_id": "c1"},
                "肿瘤化疗方案",
                self.run_dir,
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )
        self.assertEqual(answer["answer_status"], "not_found_in_document")
        self.assertIs(answer["absence_proven"], False)
        self.assertEqual(answer["answer_interpretation"], "selected_evidence_only")
        self.assertIn("不代表文档一定没有", answer["answer_markdown"])

    def test_enabled_preview_is_attached_only_after_final_prose_route(self) -> None:
        candidate = _preview_test_candidate()

        def run_rag(_conn, **kwargs):
            kwargs["related_evidence_context"].update({
                "winning_candidates": [candidate],
                "resolved_claim_count": 0,
            })
            return _v2_result(answerability="none")

        with patch(
            "app.services.document_grounded_chat_service.get_settings",
            return_value=_preview_test_settings(True),
        ), patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
            side_effect=run_rag,
        ), patch(
            "app.services.document_grounded_chat_service.resolve_structural_question",
            return_value=None,
        ), patch(
            "app.services.document_grounded_chat_service.resolve_visual_page_question",
            return_value=None,
        ), patch(
            "app.services.document_grounded_chat_service._attach_related_evidence_preview_to_public_answer",
            wraps=_attach_related_evidence_preview_to_public_answer,
        ) as overlay:
            answer = build_document_grounded_answer(
                _trusted_chat_conn(),
                {"collection_id": "c1"},
                "普通正文问题",
                self.run_dir,
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )

        self.assertEqual(answer["routing_trace"]["final_route"], "prose_rag")
        formal_answer = overlay.call_args.args[0]
        self.assertEqual(formal_answer["contract_version"], "default_agent_kb_decision_v2")
        self.assertEqual(formal_answer["routing_trace"]["final_route"], "prose_rag")
        self.assertNotIn("candidate_records", formal_answer)
        self.assertNotIn("related_evidence", formal_answer)
        self.assertEqual(answer["related_evidence"]["status"], "available")
        self.assertEqual(
            answer["related_evidence"]["items"][0]["candidate_id"],
            "candidate-preview",
        )
        self.assertLessEqual(_v2_answer_byte_size(answer), V2_ANSWER_MAX_BYTES)

    def test_single_evidence_review_publishes_preview_without_formal_evidence(self) -> None:
        candidate = _preview_test_candidate()

        def run_rag(_conn, **kwargs):
            kwargs["related_evidence_context"].update(
                {"winning_candidates": [candidate], "resolved_claim_count": 0}
            )
            return _evidence_review_result()

        with patch(
            "app.services.document_grounded_chat_service.get_settings",
            return_value=_preview_test_settings(True),
        ), patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
            side_effect=run_rag,
        ), patch(
            "app.services.document_grounded_chat_service.resolve_authoritative_retrieval_provenance"
        ), patch(
            "app.services.document_grounded_chat_service.resolve_structural_question",
            return_value=None,
        ), patch(
            "app.services.document_grounded_chat_service.resolve_visual_page_question",
            return_value=None,
        ) as visual:
            answer = build_document_grounded_answer(
                _trusted_chat_conn(),
                {"collection_id": "c1"},
                "普通正文问题",
                self.run_dir,
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )

        visual.assert_not_called()
        self.assertEqual(answer["answer_status"], "evidence_review_required")
        self.assertEqual(answer["answerability"], "none")
        self.assertEqual(answer["answer_text"], "")
        self.assertEqual(answer["answer_markdown"], "")
        self.assertEqual(answer["knowledge_citations"], [])
        self.assertEqual(answer["raw_block_matches"], [])
        self.assertEqual(answer["related_evidence"]["status"], "available")
        self.assertEqual(len(answer["related_evidence"]["items"]), 1)
        identity = answer["related_evidence"]["items"][0]["source_identity"]
        self.assertEqual(set(identity), {"doc_id", "file_id", "page_no"})
        self.assertNotIn("active_parse_run_id", repr(answer["related_evidence"]))
        self.assertNotIn("active_projection_id", repr(answer["related_evidence"]))
        trace = answer["routing_trace"]
        self.assertEqual(trace["prose_response_mode"], "evidence_only")
        self.assertFalse(trace["answerability_model_attempted"])
        self.assertEqual(trace["answerability_call_count"], 0)
        self.assertEqual(trace["structured_retry_count"], 0)
        self.assertEqual(trace["preview_status"], "available")
        self.assertFalse(trace["target_rescue_attempted"])
        self.assertLessEqual(_v2_answer_byte_size(answer), V2_ANSWER_MAX_BYTES)

    def test_evidence_review_finalizer_drops_trace_then_whole_preview(self) -> None:
        candidate = _preview_test_candidate()
        formal = {
            **_evidence_review_result(),
            "knowledge_citations": [],
            "raw_block_matches": [],
            "related_evidence": {
                "status": "available",
                "message": "内部消息",
                "items": [
                    {
                        "candidate_id": candidate["candidate_id"],
                        "exact_excerpt": candidate["text"],
                        "excerpt_truncated": False,
                        "doc_id": candidate["doc_id"],
                        "doc_title": candidate["doc_title"],
                        "page_no": candidate["page_no"],
                        "source_type": "prose",
                        "source_identity": {
                            "doc_id": candidate["doc_id"],
                            "file_id": candidate["file_id"],
                            "page_no": candidate["page_no"],
                            "active_parse_run_id": "must-drop",
                            "active_projection_id": "must-drop",
                        },
                        "evidence_text_hash": "sha256:evidence",
                    }
                ],
            },
        }
        formal["retrieval_meta"] = {"padding": ""}
        routing_updates = {
            "final_route": "prose_rag",
            "retrieval_elapsed_ms": 4.0,
            "total_elapsed_ms": 5.0,
        }
        baseline = _finalize_evidence_review_answer(
            copy.deepcopy(formal),
            routing_updates=routing_updates,
        )
        remaining = V2_ANSWER_MAX_BYTES - _v2_answer_byte_size(baseline)
        self.assertGreater(remaining, 1)

        exact = copy.deepcopy(formal)
        exact["retrieval_meta"]["padding"] = "x" * remaining
        exact_result = _finalize_evidence_review_answer(
            exact,
            routing_updates=routing_updates,
        )
        self.assertEqual(_v2_answer_byte_size(exact_result), V2_ANSWER_MAX_BYTES)
        self.assertIn("routing_trace", exact_result)
        self.assertIn("related_evidence", exact_result)

        trace_overflow = copy.deepcopy(formal)
        trace_overflow["retrieval_meta"]["padding"] = "x" * (remaining + 1)
        trace_dropped = _finalize_evidence_review_answer(
            trace_overflow,
            routing_updates=routing_updates,
        )
        self.assertNotIn("routing_trace", trace_dropped)
        self.assertIn("related_evidence", trace_dropped)
        self.assertEqual(trace_dropped["answer_status"], "evidence_review_required")

        projected = _project_evidence_review_preview(copy.deepcopy(formal))
        projected.pop("routing_trace", None)
        no_trace_size = _v2_answer_byte_size(projected)
        preview_overflow = copy.deepcopy(formal)
        preview_overflow["retrieval_meta"]["padding"] = "x" * (
            V2_ANSWER_MAX_BYTES - no_trace_size + 1
        )
        preview_dropped = _finalize_evidence_review_answer(
            preview_overflow,
            routing_updates=routing_updates,
        )
        self.assertNotIn("routing_trace", preview_dropped)
        self.assertNotIn("related_evidence", preview_dropped)
        self.assertEqual(preview_dropped["answer_status"], "evidence_review_required")
        self.assertEqual(preview_dropped["answer_text"], "")
        self.assertLessEqual(
            _v2_answer_byte_size(preview_dropped), V2_ANSWER_MAX_BYTES
        )

    def test_single_document_v2_toggle_isolation_with_available_preview(self) -> None:
        candidate = _preview_test_candidate()

        def execute(enabled: bool) -> dict[str, object]:
            def run_rag(_conn, **kwargs):
                runtime_context = kwargs.get("related_evidence_context")
                if runtime_context is not None:
                    runtime_context.update({
                        "winning_candidates": [candidate],
                        "resolved_claim_count": 0,
                    })
                elif enabled:
                    self.fail("enabled Preview must receive its runtime context")
                return _v2_result(answerability="none")

            with patch(
                "app.services.document_grounded_chat_service.get_settings",
                return_value=_preview_test_settings(enabled),
            ), patch(
                "app.services.document_grounded_chat_service.run_dual_layer_rag",
                side_effect=run_rag,
            ), patch(
                "app.services.document_grounded_chat_service.resolve_structural_question",
                return_value=None,
            ), patch(
                "app.services.document_grounded_chat_service.resolve_visual_page_question",
                return_value=None,
            ):
                return build_document_grounded_answer(
                    _trusted_chat_conn(),
                    {"collection_id": "c1"},
                    "普通正文问题",
                    self.run_dir,
                    actor_user_id=_TEST_ACTOR_USER_ID,
                    session_id=_TEST_SESSION_ID,
                )

        disabled = execute(False)
        enabled = execute(True)
        self.assertEqual(enabled["related_evidence"]["status"], "available")
        self.assertLessEqual(_v2_answer_byte_size(enabled), V2_ANSWER_MAX_BYTES)

        stripped = copy.deepcopy(enabled)
        stripped.pop("related_evidence")
        stripped["retrieval_meta"].pop("related_evidence_preview")  # type: ignore[index]
        canonical = lambda value: json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        self.assertEqual(canonical(stripped), canonical(disabled))

    def test_single_document_v2_toggle_isolation_near_payload_limit(self) -> None:
        candidate = _preview_test_candidate()

        def execute(*, enabled: bool, padding: int) -> dict[str, object]:
            rag_result = _v2_result(answerability="none")
            rag_result["retrieval_meta"]["padding"] = "x" * padding

            def run_rag(_conn, **kwargs):
                runtime_context = kwargs.get("related_evidence_context")
                if runtime_context is not None:
                    runtime_context.update({
                        "winning_candidates": [candidate],
                        "resolved_claim_count": 0,
                    })
                elif enabled:
                    self.fail("enabled Preview must receive its runtime context")
                return copy.deepcopy(rag_result)

            with patch(
                "app.services.document_grounded_chat_service.get_settings",
                return_value=_preview_test_settings(enabled),
            ), patch(
                "app.services.document_grounded_chat_service.run_dual_layer_rag",
                side_effect=run_rag,
            ), patch(
                "app.services.document_grounded_chat_service.resolve_structural_question",
                return_value=None,
            ), patch(
                "app.services.document_grounded_chat_service.resolve_visual_page_question",
                return_value=None,
            ):
                return build_document_grounded_answer(
                    _trusted_chat_conn(),
                    {"collection_id": "c1"},
                    "普通正文问题",
                    self.run_dir,
                    actor_user_id=_TEST_ACTOR_USER_ID,
                    session_id=_TEST_SESSION_ID,
                )

        small_disabled = execute(enabled=False, padding=0)
        remaining = V2_ANSWER_MAX_BYTES - _v2_answer_byte_size(small_disabled)
        self.assertGreater(remaining, 1)
        padding = remaining - 1

        disabled = execute(enabled=False, padding=padding)
        enabled = execute(enabled=True, padding=padding)

        self.assertEqual(_v2_answer_byte_size(disabled), V2_ANSWER_MAX_BYTES - 1)
        self.assertEqual(enabled, disabled)
        self.assertEqual(enabled["answer_status"], "not_found_in_document")
        self.assertEqual(enabled["answerability"], "none")
        self.assertEqual(enabled["answer_text"], "")
        self.assertNotIn("document_view_payload_too_large", repr(enabled))
        self.assertNotIn("related_evidence", enabled)
        self.assertNotIn(
            "related_evidence_preview",
            enabled.get("retrieval_meta") or {},
        )

    def test_answerability_runtime_legacy_overlay_is_byte_identical(self) -> None:
        formal = _format_dual_layer_answer(
            _v2_result(
                resolved=[_approved_claim()],
                candidates=[_approved_candidate()],
            ),
            document_contexts=[APPROVED_CONTEXT],
        )
        before = json.dumps(
            formal,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")

        result = _attach_answerability_runtime_telemetry_to_public_answer(
            formal,
            runtime_context={"mode": "legacy", "profile_status": "not_required"},
        )

        after = json.dumps(
            result,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        self.assertIs(result, formal)
        self.assertEqual(after, before)
        self.assertNotIn("answerability_runtime", result["retrieval_meta"])

    def test_answerability_runtime_overlay_is_nested_and_non_semantic(self) -> None:
        formal = _format_dual_layer_answer(
            _v2_result(
                resolved=[_approved_claim()],
                candidates=[_approved_candidate()],
            ),
            document_contexts=[APPROVED_CONTEXT],
        )
        formal_copy = copy.deepcopy(formal)

        result = _attach_answerability_runtime_telemetry_to_public_answer(
            formal,
            runtime_context={
                "mode": "enforce",
                "profile_status": "qualified",
                "schema_success": True,
                "host_validation_success": True,
                "internal": {"must_not_leak": "secret"},
            },
        )

        self.assertIsNot(result, formal)
        self.assertEqual(formal, formal_copy)
        self.assertEqual(
            result["retrieval_meta"]["answerability_runtime"]["mode"],
            "enforce",
        )
        self.assertNotIn(
            "internal",
            result["retrieval_meta"]["answerability_runtime"],
        )
        for field in (
            "answerability",
            "answer_status",
            "answer_text",
            "knowledge_citations",
            "raw_block_matches",
        ):
            self.assertEqual(result[field], formal[field])

    def test_answerability_runtime_overlay_accepts_exact_limit_and_drops_plus_one(self) -> None:
        runtime_context = {
            "mode": "enforce",
            "profile_status": "qualified",
            "schema_success": True,
            "host_validation_success": True,
        }
        base = _format_dual_layer_answer(
            _v2_result(
                resolved=[_approved_claim()],
                candidates=[_approved_candidate()],
            ),
            document_contexts=[APPROVED_CONTEXT],
        )
        base = copy.deepcopy(base)
        base["retrieval_meta"]["padding"] = ""
        small = _attach_answerability_runtime_telemetry_to_public_answer(
            base,
            runtime_context=runtime_context,
        )
        remaining = V2_ANSWER_MAX_BYTES - _v2_answer_byte_size(small)
        self.assertGreater(remaining, 1)

        exact_formal = copy.deepcopy(base)
        exact_formal["retrieval_meta"]["padding"] = "x" * remaining
        exact = _attach_answerability_runtime_telemetry_to_public_answer(
            exact_formal,
            runtime_context=runtime_context,
        )
        self.assertEqual(_v2_answer_byte_size(exact), V2_ANSWER_MAX_BYTES)
        self.assertIn("answerability_runtime", exact["retrieval_meta"])

        overflow_formal = copy.deepcopy(exact_formal)
        overflow_formal["retrieval_meta"]["padding"] += "x"
        overflow = _attach_answerability_runtime_telemetry_to_public_answer(
            overflow_formal,
            runtime_context=runtime_context,
        )
        self.assertIs(overflow, overflow_formal)
        self.assertNotIn("answerability_runtime", overflow["retrieval_meta"])
        self.assertEqual(overflow["answerability"], "direct")
        self.assertEqual(overflow["answer_status"], "answered")
        self.assertEqual(len(overflow["knowledge_citations"]), 1)

    def test_full_path_legacy_limit_is_preserved_and_fallback_overlay_is_discardable(self) -> None:
        def execute(mode: str, padding: int) -> tuple[dict, dict]:
            result = _v2_result(
                resolved=[_approved_claim()],
                candidates=[_approved_candidate()],
            )
            result["retrieval_meta"]["padding"] = "x" * padding

            def run_rag(_conn, **kwargs):
                kwargs["answerability_runtime_context"].update(
                    {
                        "mode": mode,
                        "profile_status": (
                            "not_required" if mode == "legacy" else "unavailable"
                        ),
                        "fallback_reason": (
                            None
                            if mode == "legacy"
                            else "qualified_profile_unavailable"
                        ),
                    }
                )
                return copy.deepcopy(result)

            with patch(
                "app.services.document_grounded_chat_service.get_settings",
                return_value=_preview_test_settings(False),
            ), patch(
                "app.services.document_grounded_chat_service.run_dual_layer_rag",
                side_effect=run_rag,
            ), patch(
                "app.services.document_grounded_chat_service.resolve_structural_question",
                return_value=None,
            ), patch(
                "app.services.document_grounded_chat_service.resolve_visual_page_question",
                return_value=None,
            ), patch(
                "app.services.document_grounded_chat_service._attach_answerability_runtime_telemetry_to_public_answer",
                wraps=_attach_answerability_runtime_telemetry_to_public_answer,
            ) as overlay:
                answer = build_document_grounded_answer(
                    _trusted_chat_conn(),
                    APPROVED_CONTEXT,
                    "伏立康唑是否为首选药物？",
                    self.run_dir,
                    actor_user_id=_TEST_ACTOR_USER_ID,
                    session_id=_TEST_SESSION_ID,
                )
            return answer, overlay.call_args.args[0]

        small, _ = execute("legacy", 0)
        remaining = V2_ANSWER_MAX_BYTES - _v2_answer_byte_size(small)
        self.assertGreater(remaining, 1)

        legacy, formal_legacy = execute("legacy", remaining)
        self.assertIs(legacy, formal_legacy)
        self.assertEqual(_v2_answer_byte_size(legacy), V2_ANSWER_MAX_BYTES)
        self.assertEqual(legacy["answerability"], "direct")
        self.assertEqual(legacy["answer_status"], "answered")
        self.assertEqual(len(legacy["knowledge_citations"]), 1)
        self.assertNotIn("answerability_runtime", legacy["retrieval_meta"])
        self.assertNotIn("document_view_payload_too_large", repr(legacy))

        fallback, formal_fallback = execute("qualified_fallback", remaining)
        self.assertIs(fallback, formal_fallback)
        self.assertEqual(fallback, legacy)
        self.assertEqual(fallback["answerability"], "direct")
        self.assertEqual(len(fallback["knowledge_citations"]), 1)
        self.assertNotIn("answerability_runtime", fallback["retrieval_meta"])

    def test_host_validation_generation_error_never_builds_related_preview(self) -> None:
        def run_rag(_conn, **kwargs):
            kwargs["related_evidence_context"].update(
                {
                    "winning_candidates": [],
                    "resolved_claim_count": 0,
                    "skip_preview": True,
                }
            )
            kwargs["answerability_runtime_context"].update(
                {
                    "mode": "enforce",
                    "profile_status": "qualified",
                    "schema_success": True,
                    "host_validation_success": False,
                    "failure_kind": "host_validation",
                    "call_count": 2,
                    "retry_count": 0,
                    "attempts": [
                        {
                            "stage": "initial",
                            "attempt_index": 0,
                            "interface_retry": False,
                            "status": "success",
                            "schema_success": True,
                        },
                        {
                            "stage": "target_rescue",
                            "attempt_index": 0,
                            "interface_retry": False,
                            "status": "success",
                            "schema_success": True,
                        },
                    ],
                }
            )
            rescue_state = {
                "target_rescue_attempted": True,
                "target_rescue_applied": False,
                "target_rescue_added_count": 1,
                "target_rescue_skip_reason": (
                    "target_rescue_host_validation_failed"
                ),
            }
            return {
                "decision_status": "model_error",
                "answer_status": "generation_error",
                "answerability": "none",
                "answer_text": "",
                "selected_candidates": [],
                "retrieval_meta": dict(rescue_state),
                "routing_trace": {
                    "support_outcome": "generation_error",
                    **rescue_state,
                },
            }

        with patch(
            "app.services.document_grounded_chat_service.get_settings",
            return_value=_preview_test_settings(True),
        ), patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
            side_effect=run_rag,
        ), patch(
            "app.services.document_grounded_chat_service.resolve_structural_question",
            return_value=None,
        ), patch(
            "app.services.document_grounded_chat_service.resolve_visual_page_question",
            return_value=None,
        ), patch(
            "app.services.document_grounded_chat_service.build_related_evidence_preview",
        ) as build_preview:
            answer = build_document_grounded_answer(
                _trusted_chat_conn(),
                {"collection_id": "c1"},
                "普通正文问题",
                self.run_dir,
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )

        build_preview.assert_not_called()
        self.assertEqual(answer["answer_status"], "generation_error")
        self.assertEqual(answer["answerability"], "none")
        self.assertEqual(answer["knowledge_citations"], [])
        self.assertEqual(answer["raw_block_matches"], [])
        self.assertNotIn("related_evidence", answer)
        runtime_audit = answer["retrieval_meta"]["answerability_runtime"]
        self.assertEqual(runtime_audit["failure_kind"], "host_validation")
        self.assertEqual(runtime_audit["call_count"], 2)
        self.assertEqual(runtime_audit["retry_count"], 0)
        self.assertEqual(
            [attempt["stage"] for attempt in runtime_audit["attempts"]],
            ["initial", "target_rescue"],
        )
        self.assertNotIn("related_evidence", answer)
        self.assertEqual(
            answer["retrieval_meta"]["answerability_runtime"]["failure_kind"],
            "host_validation",
        )

    def test_multi_document_v2_preview_overflow_preserves_formal_answer(self) -> None:
        candidate = _preview_test_candidate()
        context = {
            "context_type": "distilled_document_set_qa",
            "documents": [
                {
                    "document_id": "doc-a",
                    "source_document_id": "doc-a",
                    "parse_run_id": "parse-a",
                },
                {
                    "document_id": "doc-b",
                    "source_document_id": "doc-b",
                    "parse_run_id": "parse-b",
                },
            ],
        }

        def execute(*, enabled: bool, padding: int) -> dict[str, object]:
            rag_result = _v2_result(answerability="none")
            rag_result["retrieval_meta"]["padding"] = "x" * padding

            def run_rag(_conn, **kwargs):
                runtime_context = kwargs.get("related_evidence_context")
                if runtime_context is not None:
                    runtime_context.update({
                        "winning_candidates": [candidate],
                        "resolved_claim_count": 0,
                    })
                elif enabled:
                    self.fail("enabled Preview must receive its runtime context")
                return copy.deepcopy(rag_result)

            with patch(
                "app.services.document_grounded_chat_service.get_settings",
                return_value=_preview_test_settings(enabled),
            ), patch(
                "app.services.document_grounded_chat_service.run_dual_layer_rag",
                side_effect=run_rag,
            ):
                return build_multi_document_grounded_answer(
                    _trusted_chat_conn(),
                    context,
                    "跨文档普通正文问题",
                    actor_user_id=_TEST_ACTOR_USER_ID,
                    session_id=_TEST_SESSION_ID,
                )

        small_disabled = execute(enabled=False, padding=0)
        remaining = V2_ANSWER_MAX_BYTES - _v2_answer_byte_size(small_disabled)
        self.assertGreater(remaining, 1)
        padding = remaining - 1

        disabled = execute(enabled=False, padding=padding)
        enabled = execute(enabled=True, padding=padding)

        self.assertEqual(_v2_answer_byte_size(disabled), V2_ANSWER_MAX_BYTES - 1)
        self.assertEqual(enabled, disabled)
        self.assertEqual(enabled["answer_status"], "not_found_in_selected_documents")
        self.assertNotIn("related_evidence", enabled)
        self.assertNotIn(
            "related_evidence_preview",
            enabled.get("retrieval_meta") or {},
        )

    def test_multi_document_evidence_review_keeps_sources_separate(self) -> None:
        candidates: list[dict[str, object]] = []
        for suffix, page in (("a", 2), ("b", 4)):
            candidate = copy.deepcopy(_preview_test_candidate())
            candidate["candidate_id"] = f"candidate-{suffix}"
            candidate["doc_id"] = f"doc-{suffix}"
            candidate["file_id"] = f"file-{suffix}"
            candidate["page_no"] = page
            candidate["projection_id"] = f"projection-{suffix}"
            candidate["doc_title"] = f"文档{suffix.upper()}"
            candidate["text"] = f"文档{suffix.upper()}中的独立普通正文节选。"
            scope = {
                "doc_id": f"doc-{suffix}",
                "active_parse_run_id": f"parse-{suffix}",
                "active_projection_id": f"projection-{suffix}",
                "retrieval_tier": "canonical",
            }
            candidate["exact_evidence_scope"] = scope
            candidate["source_identity"] = {
                "doc_id": f"doc-{suffix}",
                "file_id": f"file-{suffix}",
                "page_no": page,
                "exact_evidence_scope": scope,
            }
            candidates.append(candidate)
        context = {
            "context_type": "distilled_document_set_qa",
            "documents": [
                {
                    "document_id": "doc-a",
                    "source_document_id": "doc-a",
                    "parse_run_id": "parse-a",
                },
                {
                    "document_id": "doc-b",
                    "source_document_id": "doc-b",
                    "parse_run_id": "parse-b",
                },
            ],
        }

        def run_rag(_conn, **kwargs):
            kwargs["related_evidence_context"].update(
                {"winning_candidates": candidates, "resolved_claim_count": 0}
            )
            result = _evidence_review_result()
            result["routing_trace"]["retrieved_candidate_count"] = 2
            return result

        with patch(
            "app.services.document_grounded_chat_service.get_settings",
            return_value=_preview_test_settings(True),
        ), patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
            side_effect=run_rag,
        ), patch(
            "app.services.document_grounded_chat_service.resolve_authoritative_retrieval_provenance"
        ):
            answer = build_multi_document_grounded_answer(
                _trusted_chat_conn(),
                context,
                "跨文档普通正文问题",
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )

        self.assertEqual(answer["answer_status"], "evidence_review_required")
        self.assertEqual(answer["answer_text"], "")
        self.assertEqual(answer["knowledge_citations"], [])
        items = answer["related_evidence"]["items"]
        self.assertEqual(len(items), 2)
        self.assertEqual({item["doc_id"] for item in items}, {"doc-a", "doc-b"})
        self.assertEqual(
            {item["source_identity"]["file_id"] for item in items},
            {"file-a", "file-b"},
        )
        self.assertEqual(answer["routing_trace"]["preview_status"], "available")
        self.assertNotIn("active_parse_run_id", repr(items))
        self.assertNotIn("active_projection_id", repr(items))

    def test_visual_fallback_never_inherits_prose_preview(self) -> None:
        settings = SimpleNamespace(
            document_rag_related_evidence_preview_enabled=True,
            document_rag_related_evidence_preview_max_items=3,
            document_rag_related_evidence_preview_max_chars=600,
        )

        def run_rag(_conn, **kwargs):
            kwargs["related_evidence_context"].update({
                "winning_candidates": [{"candidate_id": "must-not-leak"}],
                "resolved_claim_count": 0,
            })
            return {
                "answer_status": "not_found_in_document",
                "answerability": "none",
                "answer_text": "",
                "evidence_tier": "none",
                "selected_candidates": [],
                "retrieval_mode": "lexical_only",
                "reranker_applied": False,
            }

        visual_answer = {
            "answer_status": "answered",
            "answerability": "direct",
            "answer_text": "由原始页面视觉路径回答。",
            "knowledge_citations": [],
            "raw_block_matches": [],
        }
        with patch(
            "app.services.document_grounded_chat_service.get_settings",
            return_value=settings,
        ), patch(
            "app.services.document_grounded_chat_service.is_flow_visual_question",
            return_value=False,
        ), patch(
            "app.services.document_grounded_chat_service.resolve_structural_question",
            return_value=None,
        ), patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
            side_effect=run_rag,
        ), patch(
            "app.services.document_grounded_chat_service.resolve_visual_page_question",
            return_value=visual_answer,
        ):
            answer = build_document_grounded_answer(
                _trusted_chat_conn(),
                {"collection_id": "c1"},
                "普通问题",
                self.run_dir,
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )

        self.assertEqual(answer["routing_trace"]["final_route"], "flow_visual")
        self.assertNotIn("related_evidence", answer)
        self.assertNotIn("must-not-leak", repr(answer))

    def test_contract_invalid_is_not_rendered_as_document_not_found(self) -> None:
        with patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
            return_value={
                "contract_version": "default_agent_kb_decision_v2",
                "decision_status": "contract_invalid",
                "answerability": None,
                "audit": {
                    "validation_status": "contract_invalid",
                    "validation_error_kind": "quote_not_relevant_to_question_unit",
                },
                "candidate_records": [{"candidate_id": "candidate-1"}],
            },
        ):
            answer = build_document_grounded_answer(
                _trusted_chat_conn(),
                {"collection_id": "c1"},
                "颅内曲霉菌病相关的诊断内容",
                self.run_dir,
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )

        self.assertEqual(answer["answer_status"], "evidence_validation_failed")
        self.assertEqual(answer["decision_status"], "contract_invalid")
        self.assertIn("证据引用校验未通过", answer["answer_markdown"])
        self.assertNotIn("未检索到足够依据", answer["answer_markdown"])

    def test_multi_document_answer_uses_one_joint_dual_layer_decision(self) -> None:
        approved = {
            "candidate_id": "approved-a",
            "item_id": "item-a",
            "text": "文档 A 的已审核结论。",
            "evidence_tier": "approved_knowledge",
            "source_refs": [{
                "source_chunk_id": "chunk-a",
                "quote_text": "文档 A 的已验证原文。",
                "quote_hash": quote_hash("文档 A 的已验证原文。"),
                "page_no": 2,
            }],
        }
        source = {
            "candidate_id": "source-b",
            "text": "文档 B 的直接原文依据。",
            "evidence_tier": "source_document",
            "run_id": "run-b",
            "file_id": "file-b",
            "page_no": 4,
            "paragraph_id": "block:block-b:window:0",
        }
        context = {
            "context_type": "distilled_document_set_qa",
            "documents": [
                {"document_id": "doc-a", "run_id": "run-a", "kb_doc_id": "kb-a", "collection_id": "collection-a"},
                {"document_id": "doc-b", "run_id": "run-b", "kb_doc_id": "kb-b", "collection_id": "collection-b"},
            ],
        }
        with patch(
            "app.services.document_grounded_chat_service._workbench_run_dir",
            side_effect=[Path("/tmp/run-a"), Path("/tmp/run-b")],
        ), patch(
            "app.services.document_retrieval_gateway.authorize_document_source_index_runs",
            return_value=("run-a", "run-b"),
        ), patch(
            "app.services.document_grounded_chat_service.ensure_document_source_index",
            return_value={"retrieval_mode": "hybrid"},
        ), patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
            return_value={
                "answer_status": "answered",
                "answerability": "direct",
                "answer_text": "两份文档共同支持该结论。",
                "evidence_tier": "mixed",
                "selected_candidates": [approved, source],
                "retrieval_mode": "hybrid",
                "reranker_applied": True,
            },
        ) as rag:
            answer = build_multi_document_grounded_answer(
                _no_canonical_conn(),
                context,
                "同一问题",
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )
        self.assertEqual("answered", answer["answer_status"])
        self.assertEqual("两份文档共同支持该结论。", answer["answer_markdown"])
        self.assertEqual("item-a", answer["knowledge_citations"][0]["item_id"])
        self.assertEqual("run-b", answer["raw_block_matches"][0]["run_id"])
        rag.assert_called_once()
        scope = rag.call_args.kwargs["scope"]
        self.assertEqual(["kb-a", "kb-b"], scope["distilled_kb_doc_ids"])
        self.assertEqual(["run-a", "run-b"], scope["document_source_run_ids"])
        self.assertTrue(scope["exclude_raw_structural_candidates"])
        self.assertNotIn("use_v2", rag.call_args.kwargs)

    def test_single_document_structural_adapter_short_circuits_prose_rag(self) -> None:
        structural = _valid_table_lookup_structural_answer()
        context = {"source_document_id": "doc-1", "parse_run_id": "parse-1"}
        with patch(
            "app.services.document_grounded_chat_service.resolve_structural_question",
            return_value=structural,
        ), patch(
            "app.services.document_grounded_chat_service._validate_structural_answer_for_admission",
            return_value={
                "status": "admitted_terminal",
                "validation_status": "valid",
                "disposition": "terminal",
                "reason": "explicit_table_scalar_receipt_bound",
                "answer": structural,
            },
        ), patch("app.services.document_grounded_chat_service.run_dual_layer_rag") as rag:
            answer = build_document_grounded_answer(
                _trusted_chat_conn(),
                context,
                "表格中对象A行的属性B列单元格是什么？",
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )
        self.assertEqual("direct", answer["answerability"])
        self.assertEqual("terminal", answer["routing_trace"]["structural_disposition"])
        self.assertNotIn("structural_binding", repr(answer))
        rag.assert_not_called()

    def test_implicit_table_slot_does_not_short_circuit_open_enumeration(self) -> None:
        structural = {
            "contract_version": "document_structure_answer/v1",
            "answer_status": "answered",
            "answerability": "direct",
            "answer_text": "表5：并发症 × 流感 = 多见。",
            "answer_markdown": "表5：并发症 × 流感 = 多见。",
            "retrieval_path": "table_deterministic_adapter",
            "raw_block_matches": [{"source_key": "table-slot", "unit_kind": "table_slot"}],
        }
        source = {
            "candidate_id": "section-3.3",
            "evidence_tier": "source_document",
            "text": "流感的并发症包括呼吸系统、中枢神经系统、肌肉骨骼、心血管系统、耳鼻喉和其他系统并发症。",
            "page_no": 4,
            "paragraph_id": "block:section-3.3:window:1",
            "source_type": "paragraph",
        }
        rag_result = {
            "answer_status": "answered",
            "answerability": "direct",
            "answer_text": "流感并发症分为六类：呼吸系统、中枢神经系统、肌肉骨骼、心血管系统、耳鼻喉和其他系统。",
            "evidence_tier": "source_document",
            "selected_candidates": [source],
            "retrieval_mode": "lexical_only",
            "reranker_applied": False,
            "retrieval_meta": {
                "retrieved_candidate_count": 8,
                "visible_candidate_count": 8,
                "support_reason_codes": [],
                "target_rescue_applied": False,
            },
        }
        context = {"source_document_id": "doc-1", "parse_run_id": "parse-1"}
        with patch(
            "app.services.document_grounded_chat_service.resolve_structural_question",
            return_value=structural,
        ), patch(
            "app.services.document_grounded_chat_service._validate_structural_answer_for_admission",
            return_value={
                "status": "rejected",
                "validation_status": "valid",
                "disposition": "rejected",
                "reason": "implicit_structural_direct_not_terminal",
                "answer": structural,
            },
        ), patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
            return_value=rag_result,
        ) as rag, patch(
            "app.services.document_grounded_chat_service.resolve_visual_page_question",
        ) as visual:
            answer = build_document_grounded_answer(
                _trusted_chat_conn(),
                context,
                "流感的并发症有哪些？",
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )

        rag.assert_called_once()
        visual.assert_not_called()
        self.assertEqual(answer["answerability"], "direct")
        self.assertIn("六类", answer["answer_text"])
        self.assertEqual(answer["routing_trace"]["structural_disposition"], "rejected")
        self.assertEqual(
            answer["routing_trace"]["structural_reason"],
            "implicit_structural_direct_not_terminal",
        )
        self.assertEqual(answer["routing_trace"]["final_route"], "prose_rag")

    def test_implicit_scalar_table_slot_cannot_short_circuit_prose(self) -> None:
        structural = {
            "contract_version": "document_structure_answer/v1",
            "answer_status": "answered",
            "answerability": "direct",
            "answer_text": "奥美拉唑 × GERD = +。",
            "retrieval_path": "table_deterministic_adapter",
            "raw_block_matches": [{"source_key": "table-slot", "unit_kind": "table_slot"}],
        }
        with patch(
            "app.services.document_grounded_chat_service.resolve_structural_question",
            return_value=structural,
        ), patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
            return_value={
                "answer_status": "not_found_in_document",
                "answerability": "none",
                "answer_text": "",
                "selected_candidates": [],
                "retrieval_mode": "lexical_only",
                "reranker_applied": False,
            },
        ) as rag, patch(
            "app.services.document_grounded_chat_service.resolve_visual_page_question",
            return_value=None,
        ):
            answer = build_document_grounded_answer(
                _trusted_chat_conn(),
                {"source_document_id": "doc-1", "parse_run_id": "parse-1"},
                "奥美拉唑用于GERD吗？",
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )

        rag.assert_called_once()
        self.assertEqual(answer["answerability"], "none")
        self.assertEqual(answer["routing_trace"]["structural_disposition"], "rejected")
        self.assertEqual(answer["routing_trace"]["final_route"], "prose_rag")
        self.assertEqual(answer.get("raw_block_matches"), [])

    def test_rejected_implicit_table_never_becomes_partial_when_prose_is_none(self) -> None:
        structural = {
            "contract_version": "document_structure_answer/v1",
            "answer_status": "answered",
            "answerability": "direct",
            "answer_text": "表5：并发症 × 流感 = 多见。",
            "answer_markdown": "表5：并发症 × 流感 = 多见。",
            "retrieval_path": "table_deterministic_adapter",
            "raw_block_matches": [{"source_key": "table-slot", "unit_kind": "table_slot"}],
        }
        with patch(
            "app.services.document_grounded_chat_service.resolve_structural_question",
            return_value=structural,
        ), patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
            return_value={
                "answer_status": "not_found_in_document",
                "answerability": "none",
                "answer_text": "",
                "selected_candidates": [],
                "retrieval_mode": "lexical_only",
                "reranker_applied": False,
                "retrieval_meta": {
                    "retrieved_candidate_count": 8,
                    "visible_candidate_count": 8,
                    "support_reason_codes": ["model_returned_no_support"],
                },
            },
        ), patch(
            "app.services.document_grounded_chat_service.resolve_visual_page_question",
            return_value=None,
        ) as visual:
            answer = build_document_grounded_answer(
                _trusted_chat_conn(),
                {"source_document_id": "doc-1", "parse_run_id": "parse-1"},
                "流感的并发症有哪些？",
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )

        visual.assert_called_once()
        self.assertEqual(answer["answerability"], "none")
        self.assertNotEqual(answer["answer_status"], "partial")
        self.assertEqual(answer.get("raw_block_matches"), [])
        self.assertEqual(answer["routing_trace"]["final_route"], "prose_rag")

    def test_flow_question_reads_original_page_before_graph_execution(self) -> None:
        visual = {
            "contract_version": "document_visual_page_qa/v1",
            "answer_status": "answered",
            "answerability": "direct",
            "answer_text": "原页视觉回答",
            "raw_block_matches": [{"source_key": "visual-1"}],
        }
        context = {"source_document_id": "doc-1", "parse_run_id": "parse-1"}
        with patch(
            "app.services.document_grounded_chat_service.resolve_visual_page_question",
            return_value=visual,
        ) as visual_call, patch(
            "app.services.document_grounded_chat_service.resolve_structural_question"
        ) as structural, patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag"
        ) as rag:
            answer = build_document_grounded_answer(
                _trusted_chat_conn(),
                context,
                "咽喉反流相关症状患者就诊后，诊疗流程的第一步是什么？",
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )
        self.assertIs(visual, answer)
        self.assertEqual("flow", visual_call.call_args.kwargs["kind"])
        structural.assert_not_called()
        rag.assert_not_called()

    def test_disabled_visual_route_preserves_structural_flow_answer(self) -> None:
        structural = _valid_flow_root_structural_answer()
        context = {"source_document_id": "doc-1", "parse_run_id": "parse-1"}
        with patch(
            "app.services.document_grounded_chat_service.resolve_visual_page_question",
            return_value=None,
        ) as visual_call, patch(
            "app.services.document_grounded_chat_service.resolve_structural_question",
            return_value=structural,
        ) as structural_call, patch(
            "app.services.document_grounded_chat_service._validate_structural_answer_for_admission",
            return_value={
                "status": "admitted_terminal",
                "validation_status": "valid",
                "disposition": "terminal",
                "reason": "explicit_flow_root_receipt_bound",
                "answer": structural,
            },
        ), patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
        ) as rag:
            answer = build_document_grounded_answer(
                _trusted_chat_conn(),
                context,
                "诊疗流程的第一步是什么？",
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )

        self.assertEqual("direct", answer["answerability"])
        self.assertEqual("terminal", answer["routing_trace"]["structural_disposition"])
        self.assertNotIn("structural_binding", repr(answer))
        visual_call.assert_called_once()
        structural_call.assert_called_once()
        rag.assert_not_called()

    def test_untrusted_table_falls_back_to_original_page(self) -> None:
        structural = {
            "contract_version": "document_structure_answer/v1",
            "answer_status": "needs_clarification",
            "answerability": "needs_clarification",
            "retrieval_path": "table_structural_fail_closed",
        }
        visual = {
            "contract_version": "document_visual_page_qa/v1",
            "answer_status": "answered",
            "answerability": "direct",
            "answer_text": "原页表格回答",
            "raw_block_matches": [{"source_key": "visual-1"}],
        }
        context = {"source_document_id": "doc-1", "parse_run_id": "parse-1"}
        with patch(
            "app.services.document_grounded_chat_service.resolve_structural_question",
            return_value=structural,
        ), patch(
            "app.services.document_grounded_chat_service.resolve_visual_page_question",
            return_value=visual,
        ) as visual_call, patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag"
        ) as rag:
            answer = build_document_grounded_answer(
                _trusted_chat_conn(),
                context,
                "表2中奥美拉唑对应的适应证是什么？",
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )
        self.assertIs(visual, answer)
        self.assertEqual("table", visual_call.call_args.kwargs["kind"])
        rag.assert_not_called()

    def test_structurally_detected_flow_without_flow_keywords_does_not_trigger_visual(self) -> None:
        structural = {
            "contract_version": "document_structure_answer/v1",
            "answer_status": "needs_clarification",
            "answerability": "needs_clarification",
            "retrieval_path": "flow_structural_fail_closed",
        }
        visual = {
            "contract_version": "document_visual_page_qa/v1",
            "answer_status": "answered",
            "answerability": "direct",
            "answer_text": "正常与异常分别处理",
            "raw_block_matches": [{"source_key": "visual-1"}],
        }
        context = {"source_document_id": "doc-1", "parse_run_id": "parse-1"}
        with patch(
            "app.services.document_grounded_chat_service.resolve_structural_question",
            return_value=structural,
        ), patch(
            "app.services.document_grounded_chat_service.resolve_visual_page_question",
            return_value=visual,
        ) as visual_call, patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag"
        ) as rag:
            answer = build_document_grounded_answer(
                _trusted_chat_conn(),
                context,
                "进一步进行24小时MII-pH监测后，结果正常和异常分别如何处理？",
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )
        self.assertEqual("needs_clarification", answer["answerability"])
        visual_call.assert_not_called()
        rag.assert_not_called()

    def test_deterministic_flow_answer_is_rechecked_from_original_page(self) -> None:
        structural = {
            "contract_version": "document_structure_answer/v1",
            "answer_status": "answered",
            "answerability": "direct",
            "retrieval_path": "flow_deterministic_adapter",
            "answer_text": "旧图结构回答",
        }
        visual = {
            "contract_version": "document_visual_page_qa/v1",
            "answer_status": "answered",
            "answerability": "direct",
            "answer_text": "原图回答",
            "raw_block_matches": [{"source_key": "visual-1"}],
        }
        context = {"source_document_id": "doc-1", "parse_run_id": "parse-1"}
        with patch(
            "app.services.document_grounded_chat_service.resolve_structural_question",
            return_value=structural,
        ), patch(
            "app.services.document_grounded_chat_service.resolve_visual_page_question",
            return_value=visual,
        ) as visual_call, patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
            return_value={
                "answer_status": "not_found_in_document",
                "answerability": "none",
                "answer_text": "",
                "selected_candidates": [],
                "retrieval_mode": "lexical_only",
                "reranker_applied": False,
            },
        ):
            answer = build_document_grounded_answer(
                _trusted_chat_conn(),
                context,
                "RSI 大于13分和/或 RFS 大于7分时，下一步是什么？",
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )
        self.assertIs(visual, answer)
        self.assertEqual("flow", visual_call.call_args.kwargs["kind"])

    def test_generic_next_step_does_not_force_an_unrelated_visual_page(self) -> None:
        with patch(
            "app.services.document_grounded_chat_service.resolve_structural_question",
            return_value=None,
        ), patch(
            "app.services.document_grounded_chat_service.resolve_visual_page_question",
            side_effect=[None, None],
        ) as visual_call, patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
            return_value={
                "answer_status": "not_found_in_document",
                "answerability": "none",
                "answer_text": "",
                "selected_candidates": [],
                "retrieval_mode": "hybrid",
                "reranker_applied": False,
            },
        ):
            build_document_grounded_answer(
                _trusted_chat_conn(),
                {"source_document_id": "doc-1", "parse_run_id": "parse-1"},
                "这个患者下一步应该怎么处理？",
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )
        self.assertEqual(1, visual_call.call_count)
        self.assertEqual(
            [("flow", True)],
            [
                (item.kwargs["kind"], item.kwargs["require_anchor"])
                for item in visual_call.call_args_list
            ],
        )

    def test_prose_none_never_attempts_table_visual_from_a_generic_column_anchor(self) -> None:
        with patch(
            "app.services.document_grounded_chat_service.resolve_structural_question",
            return_value=None,
        ), patch(
            "app.services.document_grounded_chat_service.resolve_visual_page_question",
            side_effect=lambda _conn, _context, _question, *, kind, **_kwargs: (
                {"answerability": "direct", "answer_text": "错误第6页答案"}
                if kind == "table"
                else None
            ),
        ) as visual_call, patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
            return_value={
                "answer_status": "not_found_in_document",
                "answerability": "none",
                "answer_text": "",
                "selected_candidates": [],
                "retrieval_mode": "lexical_only",
                "reranker_applied": False,
                "retrieval_meta": {
                    "retrieved_candidate_count": 8,
                    "visible_candidate_count": 8,
                },
            },
        ):
            answer = build_document_grounded_answer(
                _trusted_chat_conn(),
                {"source_document_id": "doc-1", "parse_run_id": "parse-1"},
                "能否联合使用抗IFV药物治疗儿童流感？",
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )

        self.assertEqual([item.kwargs["kind"] for item in visual_call.call_args_list], ["flow"])
        self.assertEqual(answer["answerability"], "none")
        self.assertNotEqual(answer.get("answer_text"), "错误第6页答案")

    def test_rag_none_retries_strict_visual_for_numeric_flow_anchor(self) -> None:
        visual = {
            "contract_version": "document_visual_page_qa/v1",
            "answer_status": "answered",
            "answerability": "direct",
            "answer_text": "RSI＞20满足RSI＞13，应进行客观检查。",
            "raw_block_matches": [{"source_key": "visual-1"}],
        }
        with patch(
            "app.services.document_grounded_chat_service.resolve_structural_question",
            return_value=None,
        ), patch(
            "app.services.document_grounded_chat_service.resolve_visual_page_question",
            return_value=visual,
        ) as visual_call, patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
            return_value={
                "answer_status": "not_found_in_document",
                "answerability": "none",
                "answer_text": "",
                "selected_candidates": [],
                "retrieval_mode": "hybrid",
                "reranker_applied": False,
            },
        ):
            answer = build_document_grounded_answer(
                _trusted_chat_conn(),
                {"source_document_id": "doc-1", "parse_run_id": "parse-1"},
                "当患者 RSI＞20分时，下一步应进行什么检查？",
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )

        self.assertIs(visual, answer)
        self.assertEqual("flow", visual_call.call_args.kwargs["kind"])
        self.assertTrue(visual_call.call_args.kwargs["require_anchor"])

    def test_rag_contract_failure_does_not_trigger_visual_fallback(self) -> None:
        with patch(
            "app.services.document_grounded_chat_service.resolve_structural_question",
            return_value=None,
        ), patch(
            "app.services.document_grounded_chat_service.resolve_visual_page_question",
        ) as visual_call, patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
            return_value={
                "contract_version": "default_agent_kb_decision_v2",
                "decision_status": "contract_invalid",
                "answerability": "none",
                "resolved_claims": [],
                "candidate_records": [],
            },
        ):
            answer = build_document_grounded_answer(
                _trusted_chat_conn(),
                {"source_document_id": "doc-1", "parse_run_id": "parse-1"},
                "当患者 RSI＞20分时，下一步应进行什么检查？",
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )

        visual_call.assert_not_called()
        self.assertEqual("evidence_validation_failed", answer["answer_status"])

    def test_prose_rag_cannot_publish_table_row_as_direct_answer(self) -> None:
        source = {
            "candidate_id": "table-row-1",
            "text": "奥美拉唑 | GERD | +",
            "evidence_tier": "source_document",
            "page_no": 2,
            "paragraph_id": "table:table-1:row:2",
            "source_type": "table_row",
        }
        with patch(
            "app.services.document_grounded_chat_service.resolve_structural_question",
            return_value=None,
        ), patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
            return_value={
                "answer_status": "answered", "answerability": "direct", "answer_text": "可以。",
                "evidence_tier": "source_document", "selected_candidates": [source],
                "retrieval_mode": "hybrid", "reranker_applied": True,
            },
        ):
            answer = build_document_grounded_answer(
                _trusted_chat_conn(),
                {"collection_id": "c1"},
                "奥美拉唑用于GERD吗？",
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )
        self.assertEqual("structural_prose_fallback_blocked", answer["missing_information"])
        self.assertEqual([], answer["raw_block_matches"])

    def test_multi_document_structure_wording_uses_filtered_rag_not_keyword_rejection(self) -> None:
        context = {
            "context_type": "distilled_document_set_qa",
            "documents": [
                {
                    "document_id": "doc-a",
                    "source_document_id": "source-a",
                    "parse_run_id": "parse-a",
                },
                {
                    "document_id": "doc-b",
                    "source_document_id": "source-b",
                    "parse_run_id": "parse-b",
                },
            ],
        }
        with patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
            return_value={
                "answerability": "none",
                "selected_candidates": [],
                "retrieval_mode": "lexical_only",
                "reranker_applied": False,
            },
        ) as rag:
            answer = build_multi_document_grounded_answer(
                _trusted_chat_conn(),
                context,
                "比较两份文档表格中的GERD列",
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )
        self.assertEqual("none", answer["answerability"])
        rag.assert_called_once()
        self.assertTrue(
            rag.call_args.kwargs["scope"]["exclude_raw_structural_candidates"]
        )

    def test_multi_document_turn_keeps_original_timeout_for_legacy_source_backfill(self) -> None:
        run_id = "legacy-run"
        session = {"document_context_json": {
            "context_type": "distilled_document_set_qa",
            "documents": [{"document_id": "doc-a", "run_id": run_id}],
        }}
        settings = SimpleNamespace(
            vector_backend="qdrant",
            qdrant_url="https://qdrant.example",
            qdrant_collection="chunks",
            embedding_model_name="test-embedding",
            embedding_model_revision="test-revision",
            embedding_api_base="https://embedding.example/v1",
            embedding_api_key="test-key",
            embedding_timeout_seconds=30,
            embedding_dim=2,
        )

        async def collect_turn():
            return [event async for event in chat_api._handle_multi_document_grounded_turn(
                session_id=_TEST_SESSION_ID,
                session=session,
                user_message="问题",
                user_id=_TEST_ACTOR_USER_ID,
            )]

        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / run_id
            run_dir.mkdir()
            (run_dir / "source_manifest.json").write_text('{"document_id": "doc-a"}', encoding="utf-8")
            (run_dir / "document_ir.json").write_text(json.dumps({"blocks": [
                {"block_id": "b1", "text": "First paragraph."},
                {"block_id": "b2", "text": "Second paragraph."},
            ]}), encoding="utf-8")
            with (
                patch.object(chat_api, "get_conn", return_value=nullcontext(_trusted_chat_conn())),
                patch.object(chat_api, "_require_session_owner", return_value=session),
                patch.object(chat_api, "append_message", return_value={"message_id": "assistant-1"}),
                patch("app.services.document_distillation_lifecycle_service.validate_document_set_context"),
                patch("app.services.document_retrieval_gateway.authorize_document_source_index_runs", return_value=(run_id,)),
                patch("app.services.document_grounded_chat_service._workbench_run_dir", return_value=run_dir),
                patch("app.services.document_grounded_chat_service.run_dual_layer_rag", return_value={
                    "answerability": "none", "selected_candidates": [], "retrieval_mode": "lexical_only",
                }) as rag,
                patch("app.services.document_source_retrieval_service.replace_retrieval_chunks_by_run", return_value=2),
                patch("app.services.document_source_retrieval_service.delete_qdrant_by_run"),
                patch("app.retrieval.vector_qdrant.get_settings", return_value=settings),
                patch("app.retrieval.vector_qdrant._ensure_qdrant_collection", return_value=True),
                patch("app.retrieval.vector_qdrant._qdrant_request") as vector_write,
                patch("app.llm.embedding.get_settings", return_value=settings),
                patch("app.llm.embedding._post", side_effect=httpx.ReadTimeout("simulated timeout")) as post,
            ):
                events = asyncio.run(collect_turn())
            receipt = json.loads((run_dir / "document_source_index_receipt.json").read_text(encoding="utf-8"))

        post.assert_called_once()
        self.assertEqual(["First paragraph.", "Second paragraph."], post.call_args.args[1]["input"])
        self.assertEqual(30, post.call_args.args[3])
        vector_write.assert_not_called()
        self.assertEqual("lexical_only", receipt["retrieval_mode"])
        self.assertEqual("timeout", receipt["embedding_status"])
        self.assertEqual([run_id], rag.call_args.kwargs["scope"]["document_source_run_ids"])
        self.assertEqual(chat_api.format_finish(finish_reason="stop"), events[-1])

    def test_multi_document_revoked_legacy_acl_stops_before_all_index_side_effects(
        self,
    ) -> None:
        context = {
            "context_type": "distilled_document_set_qa",
            "documents": [
                {
                    "document_id": "doc-revoked",
                    "run_id": "legacy-run-revoked",
                    "kb_doc_id": "kb-revoked",
                    "collection_id": "collection-revoked",
                }
            ],
        }
        with patch(
            "app.services.document_retrieval_gateway.resolve_retrieval_scope",
            return_value=SimpleNamespace(document_source_scopes=()),
        ) as resolve_scope, patch(
            "app.services.document_grounded_chat_service._workbench_run_dir",
        ) as workbench, patch(
            "app.services.document_grounded_chat_service.ensure_document_source_index",
        ) as ensure, patch(
            "pathlib.Path.read_text",
        ) as artifact_reader, patch(
            "app.services.document_distillation_ir_service.build_document_ir",
        ) as ir_builder, patch(
            "app.services.document_source_retrieval_service.replace_retrieval_chunks_by_run",
        ) as pg_writer, patch(
            "app.services.document_source_retrieval_service.delete_qdrant_by_run",
        ) as qdrant_delete, patch(
            "app.services.document_source_retrieval_service.upsert_document_source_semantic_chunks",
        ) as qdrant_upsert, patch(
            "app.retrieval.vector_qdrant.embed_texts_with_status",
        ) as embedding, patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
        ) as rag:
            with self.assertRaisesRegex(
                ValueError,
                "document_source_index_authorization_required",
            ):
                build_multi_document_grounded_answer(
                    _trusted_chat_conn(),
                    context,
                    "问题",
                    actor_user_id=_TEST_ACTOR_USER_ID,
                    session_id=_TEST_SESSION_ID,
                )

        resolve_scope.assert_called_once()
        workbench.assert_not_called()
        ensure.assert_not_called()
        artifact_reader.assert_not_called()
        ir_builder.assert_not_called()
        embedding.assert_not_called()
        pg_writer.assert_not_called()
        qdrant_delete.assert_not_called()
        qdrant_upsert.assert_not_called()
        rag.assert_not_called()

    def test_direct_source_acl_requires_readable_active_pair(self) -> None:
        authorization = SimpleNamespace(kind="user_chat")
        resolved = SimpleNamespace(
            canonical_scopes=(
                SimpleNamespace(
                    doc_id="doc-1",
                    active_parse_run_id="parse-active",
                    active_projection_id="projection-active",
                ),
            ),
            approved_derived_scopes=(),
            seed_scopes=(),
            document_source_scopes=(),
        )
        with patch(
            "app.services.document_retrieval_gateway.resolve_retrieval_scope",
            return_value=resolved,
        ):
            _require_direct_document_access(
                object(),
                authorization_context=authorization,
                requested_doc_ids=["doc-1"],
                requested_source_run_ids=[],
                pinned_doc_pairs=[("doc-1", "parse-active")],
            )
            with self.assertRaisesRegex(
                ValueError, "document_retrieval_authorization_required"
            ):
                _require_direct_document_access(
                    object(),
                    authorization_context=authorization,
                    requested_doc_ids=["doc-1"],
                    requested_source_run_ids=[],
                    pinned_doc_pairs=[("doc-1", "parse-superseded")],
                )

    def test_rebuilt_document_answers_from_canonical_kb_not_document_source(self) -> None:
        """D10: once a document is rebuilt there is no second source index.

        The rebuilt document moves to the canonical KB layer; the one still
        awaiting rebuild keeps its `document_source` run, so no question loses
        its source layer mid-migration.
        """
        from app.services.document_grounded_chat_service import resolve_canonical_source_scope

        class _Cursor:
            def fetchall(self):
                # Only `run-a` has been rebuilt and is the *active* version.
                # `run-c` has a canonical parse run that is no longer active,
                # so it must stay on its legacy source index.
                return [
                    {
                        "distillation_run_id": "run-a",
                        "parse_run_id": "prun-a",
                        "source_document_id": "kbdoc-a",
                        "active_parse_run_id": "prun-a",
                    },
                    {
                        "distillation_run_id": "run-c",
                        "parse_run_id": "prun-c-old",
                        "source_document_id": "kbdoc-c",
                        "active_parse_run_id": "prun-c-new",
                    },
                ]

            def fetchone(self):
                return None

        class _Conn:
            def execute(self, query, params=None):
                return _Cursor()

        canonical, remaining = resolve_canonical_source_scope(
            _Conn(), ["run-a", "run-b", "run-c"]
        )

        self.assertEqual(["kbdoc-a"], canonical)
        self.assertEqual(["run-b", "run-c"], remaining)

    def test_multi_document_no_hit_is_not_document_absence(self) -> None:
        context = {
            "context_type": "distilled_document_set_qa",
            "documents": [{"document_id": "doc-a", "run_id": "run-a", "kb_doc_id": "kb-a", "collection_id": "collection-a"}],
        }
        with patch(
            "app.services.document_grounded_chat_service._workbench_run_dir",
            return_value=Path("/tmp/run-a"),
        ), patch(
            "app.services.document_retrieval_gateway.authorize_document_source_index_runs",
            return_value=("run-a",),
        ), patch(
            "app.services.document_grounded_chat_service.ensure_document_source_index",
            return_value={"retrieval_mode": "lexical_only"},
        ), patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
            return_value={"answer_status": "not_found_in_document", "answerability": "none", "answer_text": "", "evidence_tier": "none", "selected_candidates": [], "retrieval_mode": "hybrid", "reranker_applied": True},
        ):
            answer = build_multi_document_grounded_answer(
                _no_canonical_conn(),
                context,
                "未覆盖的问题",
                actor_user_id=_TEST_ACTOR_USER_ID,
                session_id=_TEST_SESSION_ID,
            )
        self.assertEqual("not_found_in_selected_documents", answer["answer_status"])
        self.assertIs(answer["absence_proven"], False)
        self.assertEqual([], answer["knowledge_citations"])
        self.assertNotIn("文档没有", answer["answer_markdown"])

    def test_document_context_has_one_specialized_owner_and_conflicts_fail_closed(self) -> None:
        document = {
            "runtime_kind": "legacy",
            "session_type": "chat",
            "document_context_json": json.dumps({
                "context_type": "document_source_qa",
                "source_document_id": "doc-1",
            }),
        }
        self.assertEqual(chat_api._classify_chat_message_ingress(document), "document")
        self.assertEqual(
            chat_api._classify_chat_message_ingress({
                **document,
                "session_type": "pinned_skill",
                "pinned_skill_id": "skill-1",
            }),
            "unsupported",
        )
        self.assertEqual(
            chat_api._classify_chat_message_ingress({**document, "runtime_kind": "pi_v1"}),
            "unsupported",
        )

    def test_multi_document_context_has_an_independent_handler_and_no_feedback_gate(self) -> None:
        self.assertIsNone(chat_api._document_context({"document_context_json": json.dumps({"context_type": "distilled_document_set_qa"})}))
        self.assertIsNotNone(chat_api._document_set_context({"document_context_json": json.dumps({"context_type": "distilled_document_set_qa", "documents": []})}))
        source = inspect.getsource(chat_api._handle_multi_document_grounded_turn)
        self.assertIn("build_multi_document_grounded_answer", source)
        self.assertNotIn("_document_run_dir", source)
        self.assertNotIn("set_document_message_feedback", source)
        history_source = inspect.getsource(chat_api.api_get_session)
        self.assertIn("document_feedback_user_id=current_user.user_id", history_source)

    def test_document_feedback_and_source_routes_use_owner_or_admin_access(self) -> None:
        self.assertFalse(hasattr(chat_api, "api_document_feedback"))
        feedback_source = inspect.getsource(chat_api.api_set_document_feedback)
        source_detail_source = inspect.getsource(chat_api.api_get_document_answer_source)
        visual_source = inspect.getsource(chat_api.api_document_citation_original)
        validator = inspect.getsource(chat_api._validated_document_answer_source)
        self.assertIn("_require_session_access", feedback_source)
        self.assertIn("current_user.role", feedback_source)
        self.assertIn("_validated_document_answer_source", source_detail_source)
        self.assertIn("_validated_document_answer_source", visual_source)
        self.assertIn("_require_session_access", validator)
        self.assertIn("current_user.role", validator)

    def test_validation_session_is_admin_only_while_document_set_session_is_member(self) -> None:
        validation_source = inspect.getsource(document_distillation_api.api_create_current_document_chat)
        set_source = inspect.getsource(document_distillation_api.api_create_document_set_chat)
        self.assertIn('require_role("admin")', validation_source)
        self.assertIn('require_role("member")', set_source)
        self.assertIn("resolve_document_set_chat_context", set_source)
        with self.assertRaises(ValidationError):
            document_distillation_api.CreateDocumentSetChatRequest(
                document_ids=["doc-a"],
                version_id="client-forged-version",
            )
        self.assertEqual(
            ["doc-a", "doc-b", "doc-c", "doc-d", "doc-e"],
            document_distillation_api.CreateDocumentSetChatRequest(
                document_ids=["doc-a", "doc-b", "doc-c", "doc-d", "doc-e"]
            ).document_ids,
        )
        with self.assertRaises(ValidationError):
            document_distillation_api.CreateDocumentSetChatRequest(
                document_ids=["doc-a", "doc-b", "doc-c", "doc-d", "doc-e", "doc-f"]
            )

    def test_remediation_capture_does_not_mutate_knowledge(self) -> None:
        message = {
            "content": "answer",
            "artifact_json": json.dumps(
                {
                    "document_grounded_answer": {
                        "answer_status": "possible_distillation_gap",
                        "knowledge_citations": [],
                        "raw_block_matches": [{"block_id": "block-1"}],
                    }
                }
            ),
        }
        with patch("app.services.document_grounded_chat_service.fetch_one", return_value=message), patch(
            "app.services.document_grounded_chat_service.execute"
        ) as execute_mock:
            case = create_remediation_case(
                object(),
                context={"run_id": "run-1", "collection_id": "collection-1"},
                session_id="session-1",
                message_id="message-1",
                case_type="missing_knowledge",
                note="missing",
                reported_by="doctor-1",
            )
        self.assertEqual(case["status"], "reported")
        sql = " ".join(str(call.args[1]) for call in execute_mock.call_args_list)
        self.assertIn("document_distillation_remediation_cases", sql)
        self.assertNotIn("knowledge_items", sql)
        self.assertNotIn("evidence_capsules", sql)


SOURCE_CONTEXT = {
    "context_type": "document_source_qa",
    "document_id": "doc-source",
    "document_title": "源文档",
    "source_title": "源文档",
    "retrieval_mode": "document_source",
    "source_run_id": "distill-run-source",
    "parse_run_id": "parse-run-source",
    "source_document_id": None,
    "document_ir_hash": "sha256:ir-source",
    "source_file_id": "file-source",
    "source_file_sha256": "sha256:file-source",
    "parse_status": "success",
    "source_index_status": "ready",
    "source_chunk_count": 12,
}
CANONICAL_CONTEXT = {
    **SOURCE_CONTEXT,
    "document_id": "doc-canonical",
    "document_title": "已重建文档",
    "source_run_id": "distill-run-canonical",
    "parse_run_id": "parse-run-canonical",
    "source_document_id": "kbdoc-canonical",
    "retrieval_projection_id": "projection-canonical",
}
APPROVED_CONTEXT = {
    "context_type": "distilled_document_validation",
    "document_id": "doc-approved",
    "document_title": "已审核文档",
    "source_title": "已审核文档",
    "version_id": "version-approved",
    "version_number": 3,
    "run_id": "workbench-run-approved",
    "collection_id": "collection-approved",
    "source_manifest_id": "manifest-approved",
    "collection_content_hash": "sha256:collection-approved",
    "kb_doc_id": "distilled_kb_doc_approved",
    "retrieval_mode": "explicit_document_exact_kb_v2",
}

RAW_TEXT = "颅内曲霉菌病又称中枢神经系统曲霉菌病，是一种侵袭性真菌病。"
RAW_EXCERPT = "颅内曲霉菌病又称中枢神经系统曲霉菌病"
APPROVED_QUOTE = "伏立康唑是治疗 ICA 的首选药物。"
APPROVED_EXCERPT = "伏立康唑是治疗 ICA 的首选药物"


def _raw_candidate(**overrides: Any) -> dict[str, Any]:
    candidate = {
        "candidate_id": "cand-raw",
        "evidence_tier": "source_document",
        "source_bucket": "document_source",
        "run_id": SOURCE_CONTEXT["source_run_id"],
        "file_id": "file-source",
        "chunk_id": "docsrc_1",
        "doc_title": "源文档",
        "page_no": 1,
        "paragraph_id": "block:blk-1:window:0",
        "source_type": "paragraph",
        "text": RAW_TEXT,
    }
    candidate.update(overrides)
    return candidate


def _canonical_candidate(**overrides: Any) -> dict[str, Any]:
    exact_scope = {
        "doc_id": CANONICAL_CONTEXT["source_document_id"],
        "active_parse_run_id": CANONICAL_CONTEXT["parse_run_id"],
        "active_projection_id": CANONICAL_CONTEXT["retrieval_projection_id"],
        "retrieval_tier": "canonical",
    }
    child_id = "kbchunk-1"
    parent_id = "parent-1"
    source_unit_id = "source-unit-1"
    evidence_text_hash = (
        "sha256:" + hashlib.sha256(RAW_TEXT.encode("utf-8")).hexdigest()
    )
    candidate = {
        "candidate_id": "cand-canonical",
        "evidence_tier": "source_document",
        "source_bucket": "ordinary_kb",
        "retrieval_tier": "canonical",
        "doc_id": CANONICAL_CONTEXT["source_document_id"],
        # Exact-clause gateway rows intentionally carry parse_run_id, not the
        # legacy hit.run_id alias.  This mirrors the production candidate that
        # exposed the document-view owner bug.
        "run_id": None,
        "parse_run_id": CANONICAL_CONTEXT["parse_run_id"],
        "projection_id": CANONICAL_CONTEXT["retrieval_projection_id"],
        "chunk_id": child_id,
        "child_id": child_id,
        "semantic_parent_id": parent_id,
        "child_order_in_parent": 0,
        "source_unit_id": source_unit_id,
        "evidence_text_hash": evidence_text_hash,
        "doc_title": "已重建文档",
        "page_no": 2,
        "paragraph_id": "paragraph-1",
        "source_type": "paragraph",
        "text": RAW_TEXT,
        "exact_evidence_scope": exact_scope,
        "child_identity": {
            "child_id": child_id,
            "semantic_parent_id": parent_id,
            "child_order_in_parent": 0,
        },
        "source_identity": {
            "doc_id": CANONICAL_CONTEXT["source_document_id"],
            "source_unit_id": source_unit_id,
            "page_no": 2,
            "paragraph_id": "paragraph-1",
            "evidence_text_hash": evidence_text_hash,
            "exact_evidence_scope": dict(exact_scope),
        },
    }
    candidate.update(overrides)
    return candidate


def _approved_candidate(**overrides: Any) -> dict[str, Any]:
    exact_evidence_scope = {
        "doc_id": APPROVED_CONTEXT["kb_doc_id"],
        "active_parse_run_id": "parse-approved",
        "active_projection_id": "projection-approved",
        "retrieval_tier": "approved_derived",
    }
    candidate = {
        "candidate_id": "cand-approved",
        "chunk_id": "chunk-approved",
        "exact_evidence_scope": exact_evidence_scope,
        "evidence_tier": "approved_knowledge",
        "source_bucket": "approved_knowledge",
        "version_id": APPROVED_CONTEXT["version_id"],
        "doc_id": APPROVED_CONTEXT["kb_doc_id"],
        "item_id": "item-approved",
        "page_no": 5,
        "text": "伏立康唑是首选药物。",
        "source_refs": [{
            "source_chunk_id": "chunk-approved",
            "quote_text": APPROVED_QUOTE,
            "quote_hash": quote_hash(APPROVED_QUOTE),
            "page_no": 5,
            "section": "治疗",
        }],
    }
    candidate.update(overrides)
    return candidate


def _v2_result(
    *,
    answerability: str = "direct",
    resolved: list[dict[str, Any]] | None = None,
    unresolved: list[dict[str, Any]] | None = None,
    candidates: list[dict[str, Any]] | None = None,
    decision_status: str = "ok",
    clarifying_question: str = "",
) -> dict[str, Any]:
    return {
        "contract_version": "default_agent_kb_decision_v2",
        "decision_status": decision_status,
        "answerability": answerability,
        "resolved_claims": resolved or [],
        "unresolved_claims": unresolved or [],
        "clarifying_question": clarifying_question,
        "audit": {
            "task": "document_rag_answerability",
            "model_name": "qwen3.6-27b",
            "prompt_hash": "hash",
            "llm_mode": "remote",
            "validation_status": "valid",
            "validation_error_kind": "",
        },
        "candidate_records": candidates or [],
        "conflict_candidates": [],
        "checked_candidate_ids": ["cand-raw"],
        "fast_checked_candidate_ids": ["cand-raw"],
        "deep_checked_candidate_ids": [],
        "checked_candidate_count": 1,
        "omitted_candidate_count": 0,
        "retrieval_path": "fast",
        "retrieval_mode": "hybrid",
        "reranker_applied": False,
        "retrieval_meta": {"answerability_call_count": 1},
        "timings_ms": {"hybrid_retrieval_total": 10},
    }


def _raw_claim(unit_id: str = "q1", candidate_id: str = "cand-raw") -> dict[str, Any]:
    return {
        "question_unit_id": unit_id,
        "text": RAW_EXCERPT,
        "supports": [{"candidate_id": candidate_id, "exact_quote": RAW_EXCERPT}],
    }


def _approved_claim(unit_id: str = "q1") -> dict[str, Any]:
    return {
        "question_unit_id": unit_id,
        "text": APPROVED_EXCERPT,
        "supports": [{"candidate_id": "cand-approved", "exact_quote": APPROVED_EXCERPT}],
    }


def _provenance_hash(payload: Any) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return "sha256:" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _v2_receipt_chain_meta(
    *,
    selected_candidates: list[dict[str, Any]] | None = None,
    padding_chars: int = 0,
) -> dict[str, Any]:
    selected = list(selected_candidates or [_approved_candidate()])
    initial_payload = {
        "contract_version": "document_retrieval_receipt/v1",
        "authorization_scope_hash": "sha256:scope",
        "query_hash": "sha256:initial-query",
        "candidate_ids": ["initial-chunk"],
        "candidate_scope_hashes": [_provenance_hash({"stage": "initial"})],
    }
    initial_receipt = {
        **initial_payload,
        "receipt_hash": _provenance_hash(initial_payload),
    }
    rescue_payload = {
        "contract_version": "document_retrieval_receipt/v1",
        "authorization_scope_hash": "sha256:scope",
        "query_hash": "sha256:rescue-query",
        "candidate_ids": [str(candidate["chunk_id"]) for candidate in selected],
        "candidate_scope_hashes": [
            _provenance_hash(candidate["exact_evidence_scope"])
            for candidate in selected
        ],
        "limitations": ["x" * max(0, int(padding_chars))],
    }
    rescue_receipt = {
        **rescue_payload,
        "receipt_hash": _provenance_hash(rescue_payload),
    }
    chain = {
        "mode": "receipt_chain",
        "authorization_scope_hash": "sha256:scope",
        "receipts": [
            {"retrieval_stage": "initial", "receipt": initial_receipt},
            {"retrieval_stage": "target_rescue", "receipt": rescue_receipt},
        ],
        "selected_candidate_coverage": [
            {
                "candidate_id": str(candidate["candidate_id"]),
                "retrieval_candidate_id": str(candidate["chunk_id"]),
                "candidate_scope_hash": _provenance_hash(
                    candidate["exact_evidence_scope"]
                ),
                "receipt_hash": rescue_receipt["receipt_hash"],
                "retrieval_stage": "target_rescue",
            }
            for candidate in selected
        ],
    }
    return {
        "retrieval_receipt": initial_receipt,
        "retrieval_provenance_mode": "receipt_chain",
        "retrieval_receipt_role": "initial_stage",
        "retrieval_receipt_chain": chain,
    }


class DocumentViewV2ProjectionTests(unittest.TestCase):
    """§4.1–4.4: a validated V2 decision becomes a bound, bounded answer view."""

    def _project(self, result, contexts):
        from app.services.document_grounded_chat_service import project_v2_document_answer

        return project_v2_document_answer(result, document_contexts=contexts)

    def test_direct_source_only_answer_is_visible_and_source_bound(self) -> None:
        answer = self._project(
            _v2_result(resolved=[_raw_claim()], candidates=[_raw_candidate()]),
            [SOURCE_CONTEXT],
        )
        self.assertEqual(answer["answer_status"], "possible_distillation_gap")
        self.assertEqual(answer["evidence_tier"], "source_document")
        self.assertEqual(answer["answer_text"], RAW_EXCERPT)
        self.assertEqual(answer["answer_markdown"], RAW_EXCERPT)
        self.assertIs(answer["absence_proven"], False)
        match = answer["raw_block_matches"][0]
        # The immutable snapshot and its hash stay the source identity; only
        # `matched_excerpt` previews the validated support.
        self.assertEqual(match["quote_text"], RAW_TEXT)
        self.assertEqual(match["matched_excerpt"], RAW_EXCERPT)
        self.assertEqual(
            match["raw_text_hash"],
            "sha256:" + hashlib.sha256(RAW_TEXT.encode("utf-8")).hexdigest(),
        )
        self.assertEqual(match["document_id"], SOURCE_CONTEXT["document_id"])
        self.assertEqual(match["block_id"], "blk-1")
        self.assertRegex(match["source_key"], r"^raw_[0-9a-f]{32}$")
        self.assertEqual(answer["knowledge_citations"], [])

    def test_approved_and_mixed_supports_are_answered_not_gap(self) -> None:
        approved = self._project(
            _v2_result(resolved=[_approved_claim()], candidates=[_approved_candidate()]),
            [APPROVED_CONTEXT],
        )
        self.assertEqual(approved["answer_status"], "answered")
        self.assertEqual(approved["evidence_tier"], "approved_knowledge")
        ref = approved["knowledge_citations"][0]["source_refs"][0]
        self.assertEqual(ref["quote_text"], APPROVED_QUOTE)
        self.assertEqual(ref["quote_hash"], quote_hash(APPROVED_QUOTE))
        self.assertEqual(ref["matched_excerpt"], APPROVED_EXCERPT)
        self.assertEqual(ref["document_id"], APPROVED_CONTEXT["document_id"])
        self.assertRegex(ref["source_key"], r"^approved_[0-9a-f]{32}$")

        mixed = self._project(
            _v2_result(
                resolved=[_approved_claim("q1"), _raw_claim("q2", "cand-raw")],
                candidates=[
                    _approved_candidate(),
                    _raw_candidate(run_id=APPROVED_CONTEXT["run_id"]),
                ],
            ),
            [{**APPROVED_CONTEXT, "source_run_id": APPROVED_CONTEXT["run_id"]}],
        )
        self.assertEqual(mixed["answer_status"], "answered")
        self.assertEqual(mixed["evidence_tier"], "mixed")
        self.assertEqual(
            mixed["answer_text"],
            f"1. {APPROVED_EXCERPT}\n2. {RAW_EXCERPT}",
        )

    def test_partial_keeps_resolved_answer_and_names_unresolved_units(self) -> None:
        answer = self._project(
            _v2_result(
                answerability="partial",
                resolved=[_raw_claim("q1")],
                unresolved=[{
                    "question_unit_id": "q2",
                    "text": "ICA 的首选药物是什么",
                    "reason": "not_found",
                }],
                candidates=[_raw_candidate()],
            ),
            [SOURCE_CONTEXT],
        )
        self.assertEqual(answer["answer_status"], "partial")
        self.assertEqual(answer["answer_text"], RAW_EXCERPT)
        self.assertEqual(answer["missing_information"], "ICA 的首选药物是什么")
        self.assertIn("尚不能确定", answer["answer_markdown"])
        # No internal reason code may reach the user-visible view.
        self.assertNotIn("not_found", answer["missing_information"])

    def test_non_conclusive_states_never_carry_citations(self) -> None:
        clarification = self._project(
            _v2_result(
                answerability="needs_clarification",
                clarifying_question="请把各个问题分开提问。",
                candidates=[_raw_candidate()],
            ),
            [SOURCE_CONTEXT],
        )
        self.assertEqual(clarification["answer_status"], "needs_clarification")
        self.assertEqual(clarification["answer_markdown"], "请把各个问题分开提问。")
        self.assertEqual(clarification["knowledge_citations"], [])

        conflict = self._project(
            _v2_result(answerability="conflict", candidates=[_raw_candidate()]),
            [SOURCE_CONTEXT],
        )
        self.assertEqual(conflict["answer_status"], "evidence_conflict")
        self.assertEqual(conflict["raw_block_matches"], [])
        self.assertIn("冲突", conflict["answer_markdown"])

        single_none = self._project(_v2_result(answerability="none"), [SOURCE_CONTEXT])
        self.assertEqual(single_none["answer_status"], "not_found_in_document")
        multi_none = self._project(
            _v2_result(answerability="none"), [SOURCE_CONTEXT, APPROVED_CONTEXT]
        )
        self.assertEqual(
            multi_none["answer_status"], "not_found_in_selected_documents"
        )

    def test_every_error_decision_is_a_validation_failure_with_visible_text(self) -> None:
        for status in ("schema_invalid", "model_error", "contract_invalid"):
            with self.subTest(status=status):
                answer = self._project(
                    _v2_result(
                        answerability=None,
                        decision_status=status,
                        candidates=[_raw_candidate()],
                    ),
                    [SOURCE_CONTEXT],
                )
                self.assertEqual(answer["answer_status"], "evidence_validation_failed")
                self.assertTrue(answer["answer_text"].strip())
                self.assertIn("证据引用校验未通过", answer["answer_markdown"])
                self.assertNotIn("未检索到足够依据", answer["answer_markdown"])
                self.assertEqual(answer["knowledge_citations"], [])
                self.assertEqual(answer["raw_block_matches"], [])

    def test_unbindable_support_fails_closed_without_citations(self) -> None:
        from app.services.document_grounded_chat_service import (
            project_v2_document_answer,
        )

        cases = {
            "document_view_candidate_unknown": (
                _v2_result(
                    resolved=[_raw_claim(candidate_id="ghost")],
                    candidates=[_raw_candidate()],
                ),
                [SOURCE_CONTEXT],
            ),
            "document_view_source_owner_invalid": (
                _v2_result(
                    resolved=[_raw_claim()],
                    candidates=[_raw_candidate(run_id="other-run")],
                ),
                [SOURCE_CONTEXT],
            ),
            "document_view_raw_excerpt_invalid": (
                _v2_result(
                    resolved=[{
                        "question_unit_id": "q1",
                        "text": "不在候选内的文字",
                        "supports": [{
                            "candidate_id": "cand-raw",
                            "exact_quote": "不在候选内的文字",
                        }],
                    }],
                    candidates=[_raw_candidate()],
                ),
                [SOURCE_CONTEXT],
            ),
            "document_view_approved_ref_invalid": (
                _v2_result(
                    resolved=[_approved_claim()],
                    candidates=[_approved_candidate(source_refs=[{
                        "source_chunk_id": "chunk-approved",
                        "quote_text": APPROVED_QUOTE,
                        "quote_hash": "sha256:tampered",
                        "page_no": 5,
                    }])],
                ),
                [APPROVED_CONTEXT],
            ),
        }
        for kind, (result, contexts) in cases.items():
            with self.subTest(kind=kind):
                answer = project_v2_document_answer(result, document_contexts=contexts)
                self.assertEqual(answer["answer_status"], "evidence_validation_failed")
                self.assertEqual(answer["audit"]["validation_error_kind"], kind)
                self.assertEqual(answer["knowledge_citations"], [])
                self.assertEqual(answer["raw_block_matches"], [])
                self.assertTrue(answer["answer_text"].strip())

    def test_ambiguous_owner_is_rejected_even_across_valid_documents(self) -> None:
        duplicate_owner = {**APPROVED_CONTEXT, "document_id": "doc-approved-twin"}
        answer = self._project(
            _v2_result(resolved=[_approved_claim()], candidates=[_approved_candidate()]),
            [APPROVED_CONTEXT, duplicate_owner],
        )
        self.assertEqual(answer["answer_status"], "evidence_validation_failed")
        self.assertEqual(
            answer["audit"]["validation_error_kind"],
            "document_view_source_owner_invalid",
        )

    def test_a_source_only_context_can_never_own_approved_evidence(self) -> None:
        forged = _approved_candidate(
            collection_id="collection-approved", version_id="", doc_id=""
        )
        answer = self._project(
            _v2_result(resolved=[_approved_claim()], candidates=[forged]),
            [{**SOURCE_CONTEXT, "collection_id": "collection-approved"}],
        )
        self.assertEqual(answer["answer_status"], "evidence_validation_failed")
        self.assertEqual(
            answer["audit"]["validation_error_kind"],
            "document_view_source_owner_invalid",
        )

    def test_legacy_collection_and_canonical_raw_bind_to_their_own_owner(self) -> None:
        legacy = self._project(
            _v2_result(
                resolved=[_approved_claim()],
                candidates=[_approved_candidate(
                    version_id="", doc_id="", collection_id="collection-approved"
                )],
            ),
            [APPROVED_CONTEXT],
        )
        self.assertEqual(legacy["answer_status"], "answered")
        self.assertEqual(
            legacy["knowledge_citations"][0]["source_refs"][0]["document_id"],
            APPROVED_CONTEXT["document_id"],
        )

        canonical = self._project(
            _v2_result(
                resolved=[_raw_claim(candidate_id="cand-canonical")],
                candidates=[_canonical_candidate()],
            ),
            [CANONICAL_CONTEXT],
        )
        self.assertEqual(canonical["answer_status"], "possible_distillation_gap")
        self.assertEqual(
            canonical["raw_block_matches"][0]["document_id"],
            CANONICAL_CONTEXT["document_id"],
        )
        canonical_source = canonical["raw_block_matches"][0]
        self.assertEqual(canonical_source["source_bucket"], "ordinary_kb")
        self.assertEqual(
            canonical_source["run_id"], CANONICAL_CONTEXT["parse_run_id"]
        )
        self.assertEqual(
            canonical_source["projection_id"],
            CANONICAL_CONTEXT["retrieval_projection_id"],
        )

        drifted = self._project(
            _v2_result(
                resolved=[_raw_claim(candidate_id="cand-canonical")],
                candidates=[
                    _canonical_candidate(parse_run_id="superseded-parse-run")
                ],
            ),
            [CANONICAL_CONTEXT],
        )
        self.assertEqual(drifted["answer_status"], "evidence_validation_failed")

    def test_canonical_gateway_identity_tampering_is_rejected(self) -> None:
        cases = {
            "scope": _canonical_candidate(
                exact_evidence_scope={
                    **_canonical_candidate()["exact_evidence_scope"],
                    "active_projection_id": "forged-projection",
                }
            ),
            "nested_source_scope": _canonical_candidate(
                source_identity={
                    **_canonical_candidate()["source_identity"],
                    "exact_evidence_scope": {
                        **_canonical_candidate()["exact_evidence_scope"],
                        "active_parse_run_id": "forged-parse",
                    },
                }
            ),
            "child": _canonical_candidate(
                child_identity={
                    **_canonical_candidate()["child_identity"],
                    "child_id": "forged-child",
                }
            ),
            "text": _canonical_candidate(text=RAW_TEXT + "篡改"),
        }
        for name, candidate in cases.items():
            with self.subTest(name=name):
                answer = self._project(
                    _v2_result(
                        resolved=[_raw_claim(candidate_id="cand-canonical")],
                        candidates=[candidate],
                    ),
                    [CANONICAL_CONTEXT],
                )
                self.assertEqual(
                    answer["answer_status"], "evidence_validation_failed"
                )
                self.assertEqual(
                    answer["audit"]["validation_error_kind"],
                    "document_view_source_owner_invalid",
                )
                self.assertEqual(answer["raw_block_matches"], [])

    def test_multi_document_groups_by_exact_owner_and_dedupes_sources(self) -> None:
        answer = self._project(
            _v2_result(
                resolved=[
                    _approved_claim("q1"),
                    _raw_claim("q2"),
                    # Same source identity as q2 with a different claim text.
                    {
                        "question_unit_id": "q3",
                        "text": RAW_EXCERPT,
                        "supports": [{
                            "candidate_id": "cand-raw",
                            "exact_quote": RAW_EXCERPT,
                        }],
                    },
                ],
                candidates=[_approved_candidate(), _raw_candidate()],
            ),
            [APPROVED_CONTEXT, SOURCE_CONTEXT],
        )
        self.assertEqual(answer["answer_status"], "answered")
        self.assertEqual(answer["evidence_tier"], "mixed")
        # Three claims are kept in question-unit order; the repeated source
        # identity is emitted once.
        self.assertEqual(
            answer["answer_text"],
            f"1. {APPROVED_EXCERPT}\n2. {RAW_EXCERPT}\n3. {RAW_EXCERPT}",
        )
        self.assertEqual(len(answer["raw_block_matches"]), 1)
        groups = answer["document_groups"]
        self.assertEqual([group["document_id"] for group in groups], ["doc-approved"])
        self.assertEqual(groups[0]["version_id"], APPROVED_CONTEXT["version_id"])
        self.assertEqual(
            answer["raw_block_matches"][0]["document_id"], SOURCE_CONTEXT["document_id"]
        )

    def test_public_payload_is_an_allowlist_bounded_at_128_kib(self) -> None:
        from app.services.document_grounded_chat_service import (
            V2_PUBLIC_ANSWER_FIELDS,
        )

        result = _v2_result(resolved=[_raw_claim()], candidates=[_raw_candidate()])
        result["routing_trace"] = {
            "retrieved_candidate_count": 12,
            "visible_candidate_count": 8,
            "support_outcome": "direct",
            "support_reason_codes": [],
            "final_route": "prose_rag",
        }
        answer = self._project(
            result,
            [SOURCE_CONTEXT],
        )
        self.assertLessEqual(set(answer), set(V2_PUBLIC_ANSWER_FIELDS))
        self.assertNotIn("candidate_records", answer)
        self.assertNotIn("conflict_candidates", answer)
        self.assertNotIn("resolved_claims", answer)
        self.assertNotIn("unresolved_claims", answer)
        self.assertEqual(answer["retrieval_meta"]["answerability_call_count"], 1)
        self.assertEqual(answer["routing_trace"]["final_route"], "prose_rag")

        # Worst case within the bound: 12 distinct supports still project.
        big_candidates = []
        big_claims = []
        for index in range(12):
            text = f"第{index}段：颅内曲霉菌病又称中枢神经系统曲霉菌病，是一种侵袭性真菌病。"
            big_candidates.append(_raw_candidate(
                candidate_id=f"cand-{index}",
                chunk_id=f"docsrc_{index}",
                paragraph_id=f"block:blk-{index}:window:0",
                text=text,
            ))
            big_claims.append({
                "question_unit_id": f"q{index}",
                "text": text,
                "supports": [{"candidate_id": f"cand-{index}", "exact_quote": text}],
            })
        bounded = self._project(
            _v2_result(resolved=big_claims, candidates=big_candidates),
            [SOURCE_CONTEXT],
        )
        self.assertEqual(bounded["answer_status"], "possible_distillation_gap")
        self.assertEqual(len(bounded["raw_block_matches"]), 12)

    def test_rescue_receipt_chain_is_authoritative_in_v2_public_projection(self) -> None:
        from app.services.document_dual_layer_rag_service import (
            resolve_authoritative_retrieval_provenance,
        )

        result = _v2_result(
            resolved=[_approved_claim()],
            candidates=[_approved_candidate(chunk_id="chunk-approved")],
        )
        result["retrieval_meta"] = _v2_receipt_chain_meta()

        answer = self._project(result, [APPROVED_CONTEXT])

        self.assertEqual(answer["answerability"], "direct")
        self.assertEqual(answer["answer_status"], "answered")
        self.assertEqual(len(answer["knowledge_citations"]), 1)
        self.assertEqual(
            answer["retrieval_meta"]["retrieval_provenance_mode"],
            "receipt_chain",
        )
        self.assertEqual(
            answer["retrieval_meta"]["retrieval_receipt_role"],
            "initial_stage",
        )
        self.assertEqual(
            resolve_authoritative_retrieval_provenance(
                answer["retrieval_meta"],
                selected_candidates=[_approved_candidate()],
            ),
            answer["retrieval_meta"]["retrieval_receipt_chain"],
        )
        serialized = json.dumps(answer["retrieval_meta"], ensure_ascii=False)
        self.assertNotIn("原始问题", serialized)
        self.assertNotIn("api_key", serialized)
        self.assertNotIn("endpoint", serialized)

    def test_rescue_receipt_chain_preserves_partial_answer_and_citation(self) -> None:
        candidate = _approved_candidate()
        result = _v2_result(
            answerability="partial",
            resolved=[_approved_claim()],
            unresolved=[{"question_unit_id": "q2", "text": "尚缺少剂量证据"}],
            candidates=[candidate],
        )
        result["retrieval_meta"] = _v2_receipt_chain_meta(
            selected_candidates=[candidate]
        )

        answer = self._project(result, [APPROVED_CONTEXT])

        self.assertEqual(answer["answerability"], "partial")
        self.assertEqual(answer["answer_status"], "partial")
        self.assertEqual(len(answer["knowledge_citations"]), 1)

    def test_v2_receipt_chain_coverage_must_exactly_match_final_supports(self) -> None:
        first = _approved_candidate()
        second = _approved_candidate(
            candidate_id="cand-approved-2",
            chunk_id="chunk-approved-2",
            exact_evidence_scope={
                "doc_id": APPROVED_CONTEXT["kb_doc_id"],
                "active_parse_run_id": "parse-approved",
                "active_projection_id": "projection-approved",
                "retrieval_tier": "approved_derived:second",
            },
            item_id="item-approved-2",
        )
        second_claim = {
            "question_unit_id": "q2",
            "text": "第二条已审核结论",
            "supports": [{
                "candidate_id": second["candidate_id"],
                "exact_quote": APPROVED_EXCERPT,
            }],
        }

        empty = _v2_result(
            resolved=[_approved_claim()],
            candidates=[first],
        )
        empty["retrieval_meta"] = _v2_receipt_chain_meta(
            selected_candidates=[first]
        )
        empty["retrieval_meta"]["retrieval_receipt_chain"][
            "selected_candidate_coverage"
        ] = []

        wrong_candidate = _v2_result(
            resolved=[_approved_claim()],
            candidates=[first],
        )
        wrong_candidate["retrieval_meta"] = _v2_receipt_chain_meta(
            selected_candidates=[first]
        )
        wrong_candidate["retrieval_meta"]["retrieval_receipt_chain"][
            "selected_candidate_coverage"
        ][0]["candidate_id"] = "not-selected"

        missing_support = _v2_result(
            resolved=[_approved_claim(), second_claim],
            candidates=[first, second],
        )
        missing_support["retrieval_meta"] = _v2_receipt_chain_meta(
            selected_candidates=[first]
        )

        extra_unselected = _v2_result(
            resolved=[_approved_claim()],
            candidates=[first, second],
        )
        extra_unselected["retrieval_meta"] = _v2_receipt_chain_meta(
            selected_candidates=[first, second]
        )

        no_final_evidence = _v2_result(
            answerability="none",
            resolved=[],
            candidates=[first],
        )
        no_final_evidence["retrieval_meta"] = _v2_receipt_chain_meta(
            selected_candidates=[first]
        )

        for name, result in {
            "empty_coverage": empty,
            "wrong_candidate": wrong_candidate,
            "missing_final_support": missing_support,
            "extra_unselected_candidate": extra_unselected,
            "chain_without_final_selected_evidence": no_final_evidence,
        }.items():
            with self.subTest(case=name):
                answer = self._project(result, [APPROVED_CONTEXT])
                self.assertEqual(answer["answerability"], "none")
                self.assertEqual(
                    answer["answer_status"],
                    "evidence_validation_failed",
                )
                self.assertEqual(answer["knowledge_citations"], [])
                self.assertEqual(answer["raw_block_matches"], [])
                self.assertEqual(
                    answer["audit"]["validation_error_kind"],
                    "document_retrieval_provenance_invalid",
                )

    def test_v2_dedupes_one_candidate_supporting_multiple_claims_for_coverage(self) -> None:
        candidate = _approved_candidate()
        result = _v2_result(
            resolved=[_approved_claim("q1"), _approved_claim("q2")],
            candidates=[candidate],
        )
        result["retrieval_meta"] = _v2_receipt_chain_meta(
            selected_candidates=[candidate]
        )

        answer = self._project(result, [APPROVED_CONTEXT])

        self.assertEqual(answer["answerability"], "direct")
        self.assertEqual(answer["answer_status"], "answered")
        self.assertEqual(len(answer["knowledge_citations"]), 1)
        self.assertEqual(
            len(
                answer["retrieval_meta"]["retrieval_receipt_chain"][
                    "selected_candidate_coverage"
                ]
            ),
            1,
        )

    def test_v2_accepts_complete_receipt_chain_at_exact_payload_limit(self) -> None:
        from app.services.document_grounded_chat_service import (
            V2_ANSWER_MAX_BYTES,
            _v2_answer_byte_size,
        )

        def project(padding_chars: int) -> dict[str, Any]:
            result = _v2_result(
                resolved=[_approved_claim()],
                candidates=[_approved_candidate(chunk_id="chunk-approved")],
            )
            result["retrieval_meta"] = _v2_receipt_chain_meta(
                padding_chars=padding_chars
            )
            return self._project(result, [APPROVED_CONTEXT])

        small = project(0)
        remaining = V2_ANSWER_MAX_BYTES - _v2_answer_byte_size(small)
        exact = project(remaining)

        self.assertEqual(_v2_answer_byte_size(exact), V2_ANSWER_MAX_BYTES)
        self.assertEqual(exact["answerability"], "direct")
        self.assertEqual(exact["answer_status"], "answered")
        self.assertEqual(len(exact["knowledge_citations"]), 1)
        self.assertIn("retrieval_receipt_chain", exact["retrieval_meta"])

    def test_v2_fails_closed_when_receipt_chain_exceeds_limit_by_one_byte(self) -> None:
        from app.services.document_grounded_chat_service import (
            V2_ANSWER_MAX_BYTES,
            _v2_answer_byte_size,
        )

        def project(padding_chars: int) -> dict[str, Any]:
            result = _v2_result(
                resolved=[_approved_claim()],
                candidates=[_approved_candidate(chunk_id="chunk-approved")],
            )
            result["retrieval_meta"] = _v2_receipt_chain_meta(
                padding_chars=padding_chars
            )
            return self._project(result, [APPROVED_CONTEXT])

        small = project(0)
        remaining = V2_ANSWER_MAX_BYTES - _v2_answer_byte_size(small)
        answer = project(remaining + 1)

        self.assertEqual(answer["answerability"], "none")
        self.assertEqual(answer["answer_status"], "evidence_validation_failed")
        self.assertEqual(
            answer["audit"]["validation_error_kind"],
            "document_view_payload_too_large",
        )
        self.assertEqual(answer["knowledge_citations"], [])
        self.assertEqual(answer["raw_block_matches"], [])
        retrieval_meta = answer.get("retrieval_meta")
        if isinstance(retrieval_meta, dict):
            self.assertEqual(
                retrieval_meta.get("retrieval_provenance_mode"),
                "receipt_chain",
            )
            self.assertIn("retrieval_receipt_chain", retrieval_meta)

    def test_v2_chain_mode_without_chain_fails_closed(self) -> None:
        result = _v2_result(
            resolved=[_approved_claim()],
            candidates=[_approved_candidate(chunk_id="chunk-approved")],
        )
        result["retrieval_meta"] = _v2_receipt_chain_meta()
        result["retrieval_meta"].pop("retrieval_receipt_chain")

        answer = self._project(result, [APPROVED_CONTEXT])

        self.assertEqual(answer["answerability"], "none")
        self.assertEqual(answer["answer_status"], "evidence_validation_failed")
        self.assertEqual(answer["knowledge_citations"], [])
        self.assertEqual(
            answer["audit"]["validation_error_kind"],
            "document_retrieval_provenance_invalid",
        )

    def test_v2_chain_mode_with_wrong_initial_receipt_role_fails_closed(self) -> None:
        result = _v2_result(
            resolved=[_approved_claim()],
            candidates=[_approved_candidate(chunk_id="chunk-approved")],
        )
        result["retrieval_meta"] = _v2_receipt_chain_meta()
        result["retrieval_meta"]["retrieval_receipt_role"] = "complete_final"

        answer = self._project(result, [APPROVED_CONTEXT])

        self.assertEqual(answer["answerability"], "none")
        self.assertEqual(answer["answer_status"], "evidence_validation_failed")
        self.assertEqual(answer["knowledge_citations"], [])
        self.assertEqual(
            answer["audit"]["validation_error_kind"],
            "document_retrieval_provenance_invalid",
        )

    def test_oversize_projection_fails_closed_without_leaking_candidate_text(self) -> None:
        # Artificial: a real candidate snapshot is bounded far below this.
        secret = "机密候选正文" * 10000
        candidate = _raw_candidate(text=secret + RAW_EXCERPT)
        answer = self._project(
            _v2_result(
                resolved=[_raw_claim()],
                candidates=[candidate],
            ),
            [SOURCE_CONTEXT],
        )
        self.assertEqual(answer["answer_status"], "evidence_validation_failed")
        self.assertEqual(
            answer["audit"]["validation_error_kind"],
            "document_view_payload_too_large",
        )
        self.assertEqual(answer["knowledge_citations"], [])
        self.assertEqual(answer["raw_block_matches"], [])
        self.assertNotIn(
            "机密候选正文",
            json.dumps(answer, ensure_ascii=False),
        )

    def test_the_fail_closed_envelope_itself_always_fits_the_bound(self) -> None:
        from app.services.document_grounded_chat_service import (
            V2_ANSWER_MAX_BYTES,
            _v2_answer_byte_size,
        )

        bloated = _v2_result(
            answerability=None,
            decision_status="contract_invalid",
            candidates=[_raw_candidate()],
        )
        bloated["retrieval_meta"] = {"noise": "x" * 200_000}
        bloated["checked_candidate_ids"] = [f"cand-{index}" for index in range(20_000)]

        answer = self._project(bloated, [SOURCE_CONTEXT])

        self.assertEqual(answer["answer_status"], "evidence_validation_failed")
        self.assertTrue(answer["answer_text"].strip())
        self.assertLessEqual(_v2_answer_byte_size(answer), V2_ANSWER_MAX_BYTES)


class DocumentViewV2SourceDetailTests(unittest.TestCase):
    """§4.2: a rehydrated source key reopens inside its own pinned owner."""

    def setUp(self) -> None:
        from app.services.document_grounded_chat_service import (
            project_v2_document_answer,
        )

        self.raw_answer = project_v2_document_answer(
            _v2_result(resolved=[_raw_claim()], candidates=[_raw_candidate()]),
            document_contexts=[SOURCE_CONTEXT],
        )
        self.canonical_answer = project_v2_document_answer(
            _v2_result(
                resolved=[_raw_claim(candidate_id="cand-canonical")],
                candidates=[_canonical_candidate()],
            ),
            document_contexts=[CANONICAL_CONTEXT],
        )
        self.approved_answer = project_v2_document_answer(
            _v2_result(resolved=[_approved_claim()], candidates=[_approved_candidate()]),
            document_contexts=[APPROVED_CONTEXT],
        )

    def _load(self, answer, source_key, contexts, *, record=None):
        message = {"artifact_json": json.dumps(
            {"document_grounded_answer": answer}, ensure_ascii=False
        )}
        with patch(
            "app.services.document_grounded_chat_service.fetch_one",
            side_effect=lambda *args, **kwargs: (
                message if "chat_messages" in str(args[1]) else record
            ),
        ):
            return load_document_answer_source(
                object(),
                session_id="session-1",
                message_id="message-1",
                source_key=source_key,
                run_dir=None,
                document_contexts=contexts,
            )

    def test_legacy_raw_source_returns_the_complete_verified_chunk(self) -> None:
        key = self.raw_answer["raw_block_matches"][0]["source_key"]
        detail = self._load(
            self.raw_answer,
            key,
            [SOURCE_CONTEXT],
            record={"text": RAW_TEXT, "page_no": 1, "paragraph_id": "block:blk-1:window:0"},
        )
        self.assertEqual(detail["source_kind"], "raw_locator")
        self.assertEqual(detail["source_text"], RAW_TEXT)
        self.assertEqual(detail["matched_excerpt"], RAW_EXCERPT)
        self.assertIn(detail["matched_excerpt"], detail["source_text"])
        self.assertEqual(detail["document_id"], SOURCE_CONTEXT["document_id"])

    def test_canonical_raw_source_requires_the_exact_active_chunk(self) -> None:
        key = self.canonical_answer["raw_block_matches"][0]["source_key"]
        detail = self._load(
            self.canonical_answer,
            key,
            [CANONICAL_CONTEXT],
            record={
                "text": RAW_TEXT,
                "page_no": 2,
                "paragraph_id": "paragraph-1",
                "projection_id": CANONICAL_CONTEXT["retrieval_projection_id"],
            },
        )
        self.assertEqual(detail["source_text"], RAW_TEXT)
        with self.assertRaisesRegex(ValueError, "document_source_not_found"):
            self._load(self.canonical_answer, key, [CANONICAL_CONTEXT], record=None)

    def test_approved_source_keeps_the_immutable_quote_and_its_excerpt(self) -> None:
        key = self.approved_answer["knowledge_citations"][0]["source_refs"][0]["source_key"]
        detail = self._load(self.approved_answer, key, [APPROVED_CONTEXT])
        self.assertEqual(detail["source_kind"], "approved_evidence")
        self.assertEqual(detail["source_text"], APPROVED_QUOTE)
        self.assertEqual(detail["matched_excerpt"], APPROVED_EXCERPT)
        self.assertEqual(detail["quote_hash"], quote_hash(APPROVED_QUOTE))

    def test_a_source_key_cannot_be_opened_from_another_document(self) -> None:
        key = self.raw_answer["raw_block_matches"][0]["source_key"]
        with self.assertRaisesRegex(ValueError, "document_source_identity_mismatch"):
            self._load(self.raw_answer, key, [APPROVED_CONTEXT], record={"text": RAW_TEXT})

    def test_snapshot_hash_and_excerpt_drift_fail_closed(self) -> None:
        key = self.raw_answer["raw_block_matches"][0]["source_key"]
        with self.assertRaisesRegex(ValueError, "document_source_hash_mismatch"):
            self._load(
                self.raw_answer,
                key,
                [SOURCE_CONTEXT],
                record={"text": RAW_TEXT + "篡改", "page_no": 1},
            )
        tampered = json.loads(json.dumps(self.raw_answer, ensure_ascii=False))
        tampered["raw_block_matches"][0]["quote_text"] = RAW_TEXT + "篡改"
        with self.assertRaisesRegex(ValueError, "document_source_hash_mismatch"):
            self._load(tampered, key, [SOURCE_CONTEXT], record={"text": RAW_TEXT})

    def test_a_forged_source_key_payload_is_rejected(self) -> None:
        key = self.raw_answer["raw_block_matches"][0]["source_key"]
        forged = json.loads(json.dumps(self.raw_answer, ensure_ascii=False))
        forged["raw_block_matches"][0]["page_no"] = 99
        with self.assertRaisesRegex(ValueError, "document_source_identity_mismatch"):
            self._load(forged, key, [SOURCE_CONTEXT], record={"text": RAW_TEXT})


class DocumentViewLegacyCompatibilityTests(unittest.TestCase):
    """T1.6: results without the V2 contract keep every baseline field."""

    LEGACY_APPROVED_REF = {
        "source_chunk_id": "block-1",
        "quote_text": "妊娠期使用抗癫痫药物时应监测血药浓度。",
        "quote_hash": quote_hash("妊娠期使用抗癫痫药物时应监测血药浓度。"),
        "page_no": 7,
    }

    def _legacy(self, **overrides: Any) -> dict[str, Any]:
        base = {
            "answer_status": "answered",
            "answerability": "direct",
            "answer_text": "妊娠期应监测血药浓度。",
            "clarifying_question": "",
            "missing_information": "",
            "evidence_tier": "approved_knowledge",
            "selected_candidates": [{
                "item_id": "item-1",
                "text": "妊娠期应监测血药浓度。",
                "evidence_tier": "approved_knowledge",
                "source_refs": [self.LEGACY_APPROVED_REF],
            }],
            "retrieval_mode": "hybrid",
            "reranker_applied": True,
        }
        base.update(overrides)
        return base

    def test_legacy_results_are_byte_identical_on_the_legacy_branch(self) -> None:
        from app.services.document_grounded_chat_service import (
            _format_dual_layer_answer,
            _format_legacy_dual_layer_answer,
        )

        raw_candidate = {
            "candidate_id": "source-1",
            "text": "妊娠期使用抗癫痫药物时应监测血药浓度。",
            "evidence_tier": "source_document",
            "run_id": "run-legacy",
            "file_id": "file-legacy",
            "page_no": 7,
            "paragraph_id": "block:block-1:window:1",
        }
        fixtures = {
            "legacy_approved": self._legacy(),
            "legacy_raw": self._legacy(
                answer_status="possible_distillation_gap",
                evidence_tier="source_document",
                selected_candidates=[raw_candidate],
            ),
            "direct": self._legacy(),
            "partial": self._legacy(
                answer_status="partial",
                answerability="partial",
                missing_information="仍需明确剂量",
            ),
            "clarification": self._legacy(
                answer_status="needs_clarification",
                answerability="needs_clarification",
                answer_text="",
                clarifying_question="请明确具体药物。",
                selected_candidates=[],
                evidence_tier="none",
            ),
            "conflict": self._legacy(
                answer_status="evidence_conflict",
                answerability="conflict",
                answer_text="",
                selected_candidates=[],
                evidence_tier="none",
            ),
            "single_none": self._legacy(
                answer_status="not_found_in_document",
                answerability="none",
                answer_text="",
                selected_candidates=[],
                evidence_tier="none",
            ),
        }
        compared_fields = (
            "answer_status",
            "answer_markdown",
            "answer_text",
            "evidence_tier",
            "knowledge_citations",
            "raw_block_matches",
            "document_groups",
        )
        for name, result in fixtures.items():
            with self.subTest(fixture=name):
                dispatched = _format_dual_layer_answer(
                    result, document_contexts=[SOURCE_CONTEXT]
                )
                baseline = _format_legacy_dual_layer_answer(result)
                for field in compared_fields:
                    self.assertEqual(
                        dispatched.get(field), baseline.get(field), f"{name}.{field}"
                    )
                self.assertEqual(
                    [
                        ref.get("source_key")
                        for citation in dispatched.get("knowledge_citations") or []
                        for ref in citation.get("source_refs") or []
                    ],
                    [
                        ref.get("source_key")
                        for citation in baseline.get("knowledge_citations") or []
                        for ref in citation.get("source_refs") or []
                    ],
                    name,
                )
                self.assertEqual(
                    [match.get("source_key") for match in dispatched.get("raw_block_matches") or []],
                    [match.get("source_key") for match in baseline.get("raw_block_matches") or []],
                    name,
                )

    def test_multi_document_none_keeps_the_selected_document_wording(self) -> None:
        from app.services.document_grounded_chat_service import (
            _format_dual_layer_answer,
            _format_legacy_dual_layer_answer,
        )

        result = self._legacy(
            answer_status="not_found_in_document",
            answerability="none",
            answer_text="",
            selected_candidates=[],
            evidence_tier="none",
        )
        dispatched = _format_dual_layer_answer(
            result, selected_document_count=2, document_contexts=[SOURCE_CONTEXT]
        )
        baseline = _format_legacy_dual_layer_answer(result, selected_document_count=2)
        self.assertEqual(dispatched["answer_status"], "not_found_in_selected_documents")
        self.assertEqual(dispatched["answer_markdown"], baseline["answer_markdown"])

    def test_legacy_source_keys_survive_the_reload_helper_unchanged(self) -> None:
        from app.services.document_grounded_chat_service import (
            _format_legacy_dual_layer_answer,
            attach_document_answer_source_keys,
        )

        legacy = _format_legacy_dual_layer_answer(self._legacy())
        self.assertEqual(
            attach_document_answer_source_keys(legacy)["knowledge_citations"],
            legacy["knowledge_citations"],
        )

    def test_v2_source_keys_are_not_rewritten_by_the_reload_helper(self) -> None:
        from app.services.document_grounded_chat_service import (
            attach_document_answer_source_keys,
            project_v2_document_answer,
        )

        answer = project_v2_document_answer(
            _v2_result(resolved=[_raw_claim()], candidates=[_raw_candidate()]),
            document_contexts=[SOURCE_CONTEXT],
        )
        self.assertEqual(attach_document_answer_source_keys(answer), answer)

    def test_legacy_receipt_chain_publishes_only_exact_coverage(self) -> None:
        from app.services.document_grounded_chat_service import (
            _format_legacy_dual_layer_answer,
        )

        candidate = _approved_candidate()
        result = self._legacy(
            selected_candidates=[candidate],
            retrieval_meta=_v2_receipt_chain_meta(
                selected_candidates=[candidate]
            ),
        )

        answer = _format_legacy_dual_layer_answer(result)

        self.assertEqual(answer["answerability"], "direct")
        self.assertEqual(answer["answer_status"], "answered")
        self.assertEqual(len(answer["knowledge_citations"]), 1)

    def test_legacy_receipt_chain_fails_closed_for_coverage_mismatch(self) -> None:
        from app.services.document_grounded_chat_service import (
            _format_legacy_dual_layer_answer,
        )

        first = _approved_candidate()
        second = _approved_candidate(
            candidate_id="cand-approved-2",
            chunk_id="chunk-approved-2",
            exact_evidence_scope={
                "doc_id": APPROVED_CONTEXT["kb_doc_id"],
                "active_parse_run_id": "parse-approved",
                "active_projection_id": "projection-approved",
                "retrieval_tier": "approved_derived:second",
            },
            item_id="item-approved-2",
        )

        empty = self._legacy(
            selected_candidates=[first],
            retrieval_meta=_v2_receipt_chain_meta(
                selected_candidates=[first]
            ),
        )
        empty["retrieval_meta"]["retrieval_receipt_chain"][
            "selected_candidate_coverage"
        ] = []

        wrong_candidate = self._legacy(
            selected_candidates=[first],
            retrieval_meta=_v2_receipt_chain_meta(
                selected_candidates=[first]
            ),
        )
        wrong_candidate["retrieval_meta"]["retrieval_receipt_chain"][
            "selected_candidate_coverage"
        ][0]["candidate_id"] = "not-selected"

        missing_candidate = self._legacy(
            selected_candidates=[first, second],
            retrieval_meta=_v2_receipt_chain_meta(
                selected_candidates=[first]
            ),
        )

        extra_candidate = self._legacy(
            selected_candidates=[first],
            retrieval_meta=_v2_receipt_chain_meta(
                selected_candidates=[first, second]
            ),
        )

        no_final_evidence = self._legacy(
            answer_status="not_found_in_document",
            answerability="none",
            answer_text="",
            selected_candidates=[],
            evidence_tier="none",
            retrieval_meta=_v2_receipt_chain_meta(
                selected_candidates=[first]
            ),
        )

        for name, result in {
            "empty_coverage": empty,
            "wrong_candidate": wrong_candidate,
            "missing_final_candidate": missing_candidate,
            "extra_unselected_candidate": extra_candidate,
            "chain_without_final_selected_evidence": no_final_evidence,
        }.items():
            with self.subTest(case=name):
                answer = _format_legacy_dual_layer_answer(result)
                self.assertEqual(answer["answerability"], "none")
                self.assertEqual(
                    answer["answer_status"],
                    "evidence_validation_failed",
                )
                self.assertEqual(answer["knowledge_citations"], [])
                self.assertEqual(answer["raw_block_matches"], [])
                self.assertEqual(
                    answer["audit"]["validation_error_kind"],
                    "document_retrieval_provenance_invalid",
                )


def _retrieval_chunk_columns() -> set[str]:
    """Column names retrieval_chunks actually has, read from its own DDL.

    Derived rather than hardcoded so the guard tracks the schema instead of a
    copy of it: `CREATE TABLE` columns plus every idempotent `ADD COLUMN`.
    """
    import inspect

    from app.retrieval import pg_fts

    source = inspect.getsource(pg_fts)
    create = re.search(
        r"CREATE TABLE IF NOT EXISTS \{table_name\} \((.*?)\n    \);",
        source,
        re.DOTALL,
    )
    columns = {
        match.group(1)
        for match in re.finditer(
            r"^\s{6}([a-z_]+)\s+\S", create.group(1), re.MULTILINE
        )
    } if create else set()
    columns.update(
        re.findall(r"ADD COLUMN IF NOT EXISTS ([a-z_]+)", source)
    )
    return columns


class _SchemaCheckedConnection:
    """Fails a SELECT exactly the way PostgreSQL fails an unknown column.

    No database, no model call: the stub resolves the select list against the
    real DDL column set and returns rows keyed by the *output* names, so an
    aliased projection and a plain column behave differently — which is what
    the regression turns on.
    """

    def __init__(self, columns: set[str], stored_row: dict[str, Any]) -> None:
        self._columns = columns
        self._stored_row = stored_row
        self.selected: list[list[str]] = []
        self.selected_params: list[tuple[Any, ...]] = []

    def fetch_one(self, sql: str, params: tuple[Any, ...]) -> dict[str, Any] | None:
        select_list = re.search(r"SELECT\s+(.*?)\s+FROM", sql, re.DOTALL | re.IGNORECASE)
        if not select_list:
            raise AssertionError(f"unparsable SELECT: {sql}")
        row: dict[str, Any] = {}
        chosen: list[str] = []
        for item in select_list.group(1).split(","):
            item = item.strip()
            alias_match = re.match(r"^(\S+)\s+AS\s+(\S+)$", item, re.IGNORECASE)
            qualified_column, qualified_output = (
                (alias_match.group(1), alias_match.group(2))
                if alias_match
                else (item, item)
            )
            column = qualified_column.rsplit(".", 1)[-1]
            output = qualified_output.rsplit(".", 1)[-1]
            if column not in self._columns:
                raise ValueError(
                    f'UndefinedColumn: column "{column}" does not exist'
                )
            chosen.append(column)
            row[output] = self._stored_row.get(column)
        self.selected.append(chosen)
        self.selected_params.append(params)
        return row


class RetrievalChunkColumnContractTests(unittest.TestCase):
    """The stored column is `chunk_text`; the record contract is `text`.

    Selecting a bare `text` column raised `UndefinedColumn` in PostgreSQL and
    surfaced as HTTP 500 from the document-source route on an otherwise valid
    answer.
    """

    CHUNK_TEXT = "颅内曲霉菌病又称中枢神经系统曲霉菌病，是一种侵袭性真菌病。"

    def setUp(self) -> None:
        self.columns = _retrieval_chunk_columns()
        self.assertIn("chunk_text", self.columns)
        self.assertNotIn(
            "text", self.columns, "retrieval_chunks has no bare `text` column"
        )
        self.conn = _SchemaCheckedConnection(
            self.columns,
            {
                "chunk_id": "docsrc_1",
                "doc_id": "kbdoc-canonical",
                "run_id": "parse-run-canonical",
                "projection_id": "projection-canonical",
                "file_id": "file-source",
                "page_no": 1,
                "paragraph_id": "block:blk-1:window:0",
                "chunk_text": self.CHUNK_TEXT,
            },
        )

    def _patched_fetch_one(self):
        return patch(
            "app.services.document_grounded_chat_service.fetch_one",
            side_effect=lambda _conn, sql, params: self.conn.fetch_one(sql, params),
        )

    def test_legacy_source_record_selects_chunk_text_and_returns_text(self) -> None:
        from app.services.document_grounded_chat_service import (
            _document_source_record,
        )

        with self._patched_fetch_one():
            record = _document_source_record(
                object(),
                source_run_id="distill-run-source",
                paragraph_id="block:blk-1:window:0",
                run_dir=None,
            )

        self.assertIsNotNone(record)
        self.assertEqual(record["text"], self.CHUNK_TEXT)
        self.assertIn("chunk_text", self.conn.selected[0])
        self.assertNotIn("text", self.conn.selected[0])

    def test_canonical_source_chunk_selects_chunk_text_and_returns_text(self) -> None:
        from app.services.document_grounded_chat_service import (
            _canonical_source_chunk,
        )

        with self._patched_fetch_one():
            record = _canonical_source_chunk(
                object(),
                doc_id="kbdoc-canonical",
                run_id="parse-run-canonical",
                projection_id="projection-canonical",
                chunk_id="docsrc_1",
            )

        self.assertIsNotNone(record)
        self.assertEqual(record["text"], self.CHUNK_TEXT)
        self.assertIn("chunk_text", self.conn.selected[0])
        self.assertNotIn("text", self.conn.selected[0])
        self.assertEqual(
            self.conn.selected_params[0],
            (
                "kbdoc-canonical",
                "parse-run-canonical",
                "projection-canonical",
                "docsrc_1",
            ),
        )

    def test_a_bare_text_projection_would_be_rejected_by_the_schema(self) -> None:
        # Pins the stub itself: it must reproduce the PostgreSQL failure that
        # caused the HTTP 500, otherwise the two tests above prove nothing.
        with self.assertRaisesRegex(ValueError, "UndefinedColumn"):
            self.conn.fetch_one(
                "SELECT run_id,file_id,page_no,paragraph_id,text FROM t WHERE x=%s",
                ("x",),
            )

    def test_opening_a_raw_source_key_returns_the_complete_chunk(self) -> None:
        """End-to-end reproduction of the reported 500 on a valid answer."""
        from app.services.document_grounded_chat_service import (
            load_document_answer_source,
            project_v2_document_answer,
        )

        candidate = _raw_candidate(text=self.CHUNK_TEXT)
        answer = project_v2_document_answer(
            _v2_result(
                resolved=[{
                    "question_unit_id": "q1",
                    "text": self.CHUNK_TEXT,
                    "supports": [{
                        "candidate_id": "cand-raw",
                        "exact_quote": self.CHUNK_TEXT,
                    }],
                }],
                candidates=[candidate],
            ),
            document_contexts=[SOURCE_CONTEXT],
        )
        source_key = answer["raw_block_matches"][0]["source_key"]
        message = {"artifact_json": json.dumps(
            {"document_grounded_answer": answer}, ensure_ascii=False
        )}

        def fetch_one_router(_conn, sql, params):
            if "chat_messages" in sql:
                return message
            return self.conn.fetch_one(sql, params)

        with patch(
            "app.services.document_grounded_chat_service.fetch_one",
            side_effect=fetch_one_router,
        ):
            detail = load_document_answer_source(
                object(),
                session_id="session-1",
                message_id="message-1",
                source_key=source_key,
                run_dir=None,
                document_contexts=[SOURCE_CONTEXT],
            )

        self.assertEqual(detail["source_kind"], "raw_locator")
        self.assertEqual(detail["source_text"], self.CHUNK_TEXT)
        self.assertTrue(detail["complete_block_available"])


class DocumentModelGeneralAnswerTests(unittest.TestCase):
    def test_document_answer_context_does_not_read_prior_model_general_messages(self) -> None:
        for builder in (
            build_document_grounded_answer,
            build_multi_document_grounded_answer,
        ):
            source = inspect.getsource(builder)
            self.assertNotIn("get_session_messages", source)
            self.assertNotIn("build_core_messages_for_llm", source)
            self.assertIn("question=question", source)

    def test_model_general_mode_is_rejected_outside_document_ingress(self) -> None:
        for owner in ("pi_ordinary", "pinned", "legacy_ordinary"):
            with self.subTest(owner=owner), self.assertRaises(Exception) as captured:
                chat_api._validate_document_answer_mode(owner, "model_general")
            self.assertEqual(captured.exception.status_code, 422)
        chat_api._validate_document_answer_mode("document", "model_general")
        chat_api._validate_document_answer_mode("document_set", "model_general")

    def test_model_general_answer_is_uncited_and_persistently_labelled(self) -> None:
        client = SimpleNamespace(call_structured=lambda **_kwargs: (
            {"answer_text": "这是模型通用知识回答。", "uncertainty_note": "需结合具体条件。"},
            {
                "model_name": "qwen3.6-27b",
                "model_id": "model-1",
                "prompt_hash": "sha256:test",
                "llm_mode": "remote",
            },
        ))
        with patch(
            "app.services.document_grounded_chat_service.get_llm_client",
            return_value=client,
        ), patch(
            "app.services.document_grounded_chat_service.resolve_task_model",
            return_value="qwen3.6-27b",
        ):
            answer = build_document_model_general_answer(
                "问题",
                actor_user_id="user-1",
                source_user_message_id="message-user-1",
            )

        self.assertEqual(answer["answer_status"], "model_general_answer")
        self.assertEqual(answer["answer_origin"], "model_general_knowledge")
        self.assertEqual(answer["knowledge_citations"], [])
        self.assertEqual(answer["raw_block_matches"], [])
        self.assertIn("未经当前文献验证", answer["answer_markdown"])
        self.assertEqual(answer["audit"]["source_user_message_id"], "message-user-1")


if __name__ == "__main__":
    unittest.main()
