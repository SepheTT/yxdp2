from __future__ import annotations

import json
import inspect
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.services.document_grounded_chat_service import build_document_grounded_answer, create_remediation_case, search_run_structural_blocks
from app.services.knowledge_item_service import _source_grounding_score, source_grounding_query_units
from app.api.v1 import chat as chat_api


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
        approved = [
            {
                "item_id": "item-1",
                "claim_text": "妊娠期应监测血药浓度。",
                "review_status": "approved",
                "source_refs": [{"quote_hash": "sha256:q", "quote_text": "妊娠期服药时需监测血药浓度。", "page_no": 7}],
            }
        ]
        with patch(
            "app.services.document_grounded_chat_service.build_approved_source_grounding_candidates",
            return_value=approved,
        ):
            answer = build_document_grounded_answer(object(), {"collection_id": "c1"}, "妊娠期如何监测", self.run_dir)
        self.assertEqual(answer["answer_status"], "covered_by_approved_knowledge")
        self.assertEqual(answer["knowledge_citations"][0]["review_status"], "approved")
        self.assertIn("原文（第 7 页）", answer["answer_markdown"])
        self.assertEqual(answer["raw_block_matches"], [])

    def test_raw_only_match_is_a_gap_not_an_answer(self) -> None:
        with patch(
            "app.services.document_grounded_chat_service.build_approved_source_grounding_candidates",
            return_value=[],
        ):
            answer = build_document_grounded_answer(object(), {"collection_id": "c1"}, "妊娠期血药浓度", self.run_dir)
        self.assertEqual(answer["answer_status"], "possible_distillation_gap")
        self.assertFalse(answer["knowledge_citations"])
        self.assertEqual(answer["raw_block_matches"][0]["block_id"], "block-1")

    def test_bibliography_and_unrelated_text_do_not_answer(self) -> None:
        self.assertEqual(search_run_structural_blocks(self.run_dir, "参考文献列表"), [])
        with patch(
            "app.services.document_grounded_chat_service.build_approved_source_grounding_candidates",
            return_value=[],
        ):
            answer = build_document_grounded_answer(object(), {"collection_id": "c1"}, "肿瘤化疗方案", self.run_dir)
        self.assertEqual(answer["answer_status"], "not_found_in_document")

    def test_document_context_branch_precedes_pinned_and_default_agent_routes(self) -> None:
        source = inspect.getsource(chat_api.api_send_message)
        document_branch = source.index("if document_context:")
        pinned_branch = source.index('session.get("session_type") == "pinned_skill"', document_branch + 1)
        default_branch = source.index("_handle_default_agent_turn", pinned_branch + 1)
        self.assertLess(document_branch, pinned_branch)
        self.assertLess(document_branch, default_branch)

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
