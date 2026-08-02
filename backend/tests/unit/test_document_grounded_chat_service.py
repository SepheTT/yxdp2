from __future__ import annotations

import json
import inspect
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from pydantic import ValidationError

from app.services.document_grounded_chat_service import (
    build_document_grounded_answer,
    build_multi_document_grounded_answer,
    create_remediation_case,
    load_document_answer_source,
    search_run_structural_blocks,
)
from app.skills_runtime.structured_asset_provenance import quote_hash
from app.services.knowledge_item_service import (
    _source_grounding_score,
    analyze_source_grounding_text,
    source_grounding_query_units,
)
from app.api.v1 import chat as chat_api
from app.api.v1 import document_distillation as document_distillation_api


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
            return None

    class _Conn:
        def execute(self, query, params=None):
            return _Cursor()

    return _Conn()


class DocumentGroundedChatServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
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
            answer = build_document_grounded_answer(object(), {"collection_id": "c1"}, "妊娠期如何监测", self.run_dir)
        self.assertEqual(answer["answer_status"], "answered")
        self.assertEqual(answer["knowledge_citations"][0]["review_status"], "approved")
        self.assertIn("妊娠期应监测血药浓度", answer["answer_markdown"])
        self.assertEqual(answer["raw_block_matches"], [])

    def test_raw_only_match_is_a_gap_not_an_answer(self) -> None:
        source = {"candidate_id": "source-1", "text": "妊娠期使用抗癫痫药物时应监测血药浓度。", "evidence_tier": "source_document", "page_no": 7, "paragraph_id": "block:block-1:window:1", "source_type": "paragraph"}
        with patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
            return_value={"answer_status": "possible_distillation_gap", "answerability": "direct", "answer_text": "妊娠期应监测血药浓度。", "evidence_tier": "source_document", "selected_candidates": [source], "retrieval_mode": "hybrid", "reranker_applied": True},
        ), patch("app.services.document_grounded_chat_service.ensure_document_source_index", return_value={"retrieval_mode": "hybrid"}):
            answer = build_document_grounded_answer(object(), {"collection_id": "c1"}, "妊娠期血药浓度", self.run_dir)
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
            answer = build_document_grounded_answer(object(), {"collection_id": "c1"}, "妊娠期如何监测", self.run_dir)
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
            answer = build_document_grounded_answer(object(), {"collection_id": "c1"}, "妊娠期血药浓度", self.run_dir)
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
            answer = build_document_grounded_answer(object(), {"collection_id": "c1"}, "肿瘤化疗方案", self.run_dir)
        self.assertEqual(answer["answer_status"], "not_found_in_document")
        self.assertIs(answer["absence_proven"], False)
        self.assertEqual(answer["answer_interpretation"], "selected_evidence_only")
        self.assertIn("不代表文档一定没有", answer["answer_markdown"])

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
                object(),
                {"collection_id": "c1"},
                "颅内曲霉菌病相关的诊断内容",
                self.run_dir,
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
            answer = build_multi_document_grounded_answer(_no_canonical_conn(), context, "同一问题")
        self.assertEqual("answered", answer["answer_status"])
        self.assertEqual("两份文档共同支持该结论。", answer["answer_markdown"])
        self.assertEqual("item-a", answer["knowledge_citations"][0]["item_id"])
        self.assertEqual("run-b", answer["raw_block_matches"][0]["run_id"])
        rag.assert_called_once()
        scope = rag.call_args.kwargs["scope"]
        self.assertEqual(["kb-a", "kb-b"], scope["distilled_kb_doc_ids"])
        self.assertEqual(["run-a", "run-b"], scope["document_source_run_ids"])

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
            "app.services.document_grounded_chat_service.ensure_document_source_index",
            return_value={"retrieval_mode": "lexical_only"},
        ), patch(
            "app.services.document_grounded_chat_service.run_dual_layer_rag",
            return_value={"answer_status": "not_found_in_document", "answerability": "none", "answer_text": "", "evidence_tier": "none", "selected_candidates": [], "retrieval_mode": "hybrid", "reranker_applied": True},
        ):
            answer = build_multi_document_grounded_answer(_no_canonical_conn(), context, "未覆盖的问题")
        self.assertEqual("not_found_in_selected_documents", answer["answer_status"])
        self.assertIs(answer["absence_proven"], False)
        self.assertEqual([], answer["knowledge_citations"])
        self.assertNotIn("文档没有", answer["answer_markdown"])

    def test_document_context_branch_precedes_pinned_and_default_agent_routes(self) -> None:
        source = inspect.getsource(chat_api.api_send_message)
        document_branch = source.index("if document_context:")
        pinned_branch = source.index('session.get("session_type") == "pinned_skill"', document_branch + 1)
        default_branch = source.index("_handle_default_agent_turn", pinned_branch + 1)
        self.assertLess(document_branch, pinned_branch)
        self.assertLess(document_branch, default_branch)

    def test_multi_document_context_has_an_independent_handler_and_no_feedback_gate(self) -> None:
        self.assertIsNone(chat_api._document_context({"document_context_json": json.dumps({"context_type": "distilled_document_set_qa"})}))
        self.assertIsNotNone(chat_api._document_set_context({"document_context_json": json.dumps({"context_type": "distilled_document_set_qa", "documents": []})}))
        source = inspect.getsource(chat_api._handle_multi_document_grounded_turn)
        self.assertIn("build_multi_document_grounded_answer", source)
        self.assertNotIn("_document_run_dir", source)
        self.assertNotIn("set_document_message_feedback", source)
        history_source = inspect.getsource(chat_api.api_get_session)
        self.assertIn("if _document_context(session) else None", history_source)

    def test_document_feedback_and_source_routes_use_owner_or_admin_access(self) -> None:
        self.assertFalse(hasattr(chat_api, "api_document_feedback"))
        feedback_source = inspect.getsource(chat_api.api_set_document_feedback)
        source_detail_source = inspect.getsource(chat_api.api_get_document_answer_source)
        self.assertIn("_require_session_access", feedback_source)
        self.assertIn("current_user.role", feedback_source)
        self.assertIn("_require_session_access", source_detail_source)
        self.assertIn("current_user.role", source_detail_source)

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


if __name__ == "__main__":
    unittest.main()
