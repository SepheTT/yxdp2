from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services.document_structural_qa_adapter import select_structural_visual_page
from app.services.document_visual_qa_service import (
    VISUAL_PAGE_QA_CONTRACT,
    resolve_visual_page_question,
    validate_visual_page_source,
)


def _ir() -> dict:
    return {
        "schema_version": "document_ir/v3",
        "source_id": "doc-1",
        "parse_run_id": "parse-1",
        "ir_hash": "sha256:ir",
        "tables": [
            {
                "table_id": "table-1",
                "page_no": 2,
                "caption": ["表1 不同质子泵抑制剂的适应证"],
                "slot_map": [],
            }
        ],
        "figures": [
            {
                "figure_id": "figure-1",
                "page_no": 9,
                "caption": ["咽喉反流性疾病诊疗流程"],
                "graph_review_status": "unreviewed",
            }
        ],
        "figure_nodes": [
            {
                "figure_id": "figure-1",
                "node_id": "node-1",
                "text": "咽喉反流相关症状就诊",
            }
        ],
    }


def _loaded() -> dict:
    return {
        "source_document_id": "doc-1",
        "parse_run_id": "parse-1",
        "document_ir": _ir(),
    }


class DocumentVisualQaServiceTests(unittest.TestCase):
    def test_flow_page_selection_does_not_require_an_accepted_graph(self) -> None:
        selected = select_structural_visual_page(
            _ir(),
            "咽喉反流相关症状患者就诊后，诊疗流程的第一步是什么？",
            kind="flow",
        )
        self.assertEqual(
            {"kind": "flow", "page_no": 9, "source_unit_id": "figure-1"},
            selected,
        )

    def test_strict_flow_selection_accepts_numeric_threshold_variant(self) -> None:
        ir = _ir()
        ir["figure_nodes"].append(
            {
                "figure_id": "figure-1",
                "node_id": "node-2",
                "text": "RSI＞13分和/或RFS＞7分",
            }
        )

        selected = select_structural_visual_page(
            ir,
            "当患者 RSI＞20分时，下一步应进行什么检查？",
            kind="flow",
            require_anchor=True,
        )

        self.assertEqual(
            {"kind": "flow", "page_no": 9, "source_unit_id": "figure-1"},
            selected,
        )

    def test_strict_selection_rejects_unrelated_single_figure_and_table(self) -> None:
        for kind in ("flow", "table"):
            with self.subTest(kind=kind):
                self.assertIsNone(
                    select_structural_visual_page(
                        _ir(),
                        "今天天气怎么样？",
                        kind=kind,
                        require_anchor=True,
                    )
                )

    def test_explicit_table_number_outranks_an_unrelated_gerd_caption(self) -> None:
        ir = _ir()
        ir["tables"].append(
            {
                "table_id": "table-2",
                "page_no": 7,
                "caption": ["表4-2 儿童GERD用药推荐剂量"],
                "slot_map": [],
            }
        )
        selected = select_structural_visual_page(
            ir,
            "在表1-1中，GERD列对应的单元格是什么？",
            kind="table",
        )
        self.assertEqual(2, selected["page_no"])
        self.assertEqual("table-1", selected["source_unit_id"])

    @patch("app.services.document_visual_qa_service._source_file_row")
    @patch("app.services.document_visual_qa_service.load_document_ir")
    def test_strict_unrelated_question_stops_before_render_or_vlm(
        self,
        load_ir,
        source_row,
    ) -> None:
        load_ir.return_value = _loaded()
        client = MagicMock()

        answer = resolve_visual_page_question(
            object(),
            {"source_document_id": "doc-1", "parse_run_id": "parse-1"},
            "今天天气怎么样？",
            kind="flow",
            require_anchor=True,
            client=client,
        )

        self.assertIsNone(answer)
        source_row.assert_not_called()
        client.call_structured_multimodal_exact.assert_not_called()

    @patch("app.services.document_visual_qa_service._source_file_row")
    @patch("app.services.document_visual_qa_service.load_document_ir")
    def test_disabled_visual_policy_preserves_existing_answer_path(
        self,
        load_ir,
        source_row,
    ) -> None:
        load_ir.return_value = _loaded()
        client = MagicMock()

        answer = resolve_visual_page_question(
            object(),
            {"source_document_id": "doc-1", "parse_run_id": "parse-1"},
            "诊疗流程的第一步是什么？",
            kind="flow",
            settings=SimpleNamespace(knowledge_document_visual_policy="disabled"),
            client=client,
        )

        self.assertIsNone(answer)
        source_row.assert_not_called()
        client.call_structured_multimodal_exact.assert_not_called()

    @patch("app.services.document_visual_qa_service.resolve_provider_for_exact_task_route")
    @patch("app.services.document_visual_qa_service.render_pdf_page")
    @patch("app.services.document_visual_qa_service.require_local_path")
    @patch("app.services.document_visual_qa_service._source_file_row")
    @patch("app.services.document_visual_qa_service.load_document_ir")
    def test_visual_answer_receives_only_question_and_original_full_page(
        self,
        load_ir,
        source_row,
        require_path,
        render_page,
        resolve_route,
    ) -> None:
        load_ir.return_value = _loaded()
        source_row.return_value = {"file_id": "file-1"}
        require_path.return_value = Path("/tmp/source.pdf")
        render_page.return_value = (b"page-image", "sha256:page")
        resolve_route.return_value = SimpleNamespace(
            task_name="document_visual_page_qa_v1",
            capability="vision",
            api_base="http://127.0.0.1:9000/v1",
        )
        client = MagicMock()
        client.call_structured_multimodal_exact.return_value = (
            {
                "contract_version": VISUAL_PAGE_QA_CONTRACT,
                "answerability": "direct",
                "answer_text": "第一步是排除器质性疾病。",
                "evidence_texts": ["排除器质性疾病"],
                "uncertainty_reason": "",
            },
            {
                "task": "document_visual_page_qa_v1",
                "model_name": "vision-model",
                "asset_hash": "sha256:page",
                "llm_mode": "remote_exact_multimodal",
            },
        )

        answer = resolve_visual_page_question(
            object(),
            {
                "source_document_id": "doc-1",
                "parse_run_id": "parse-1",
                "document_title": "咽喉反流性疾病诊断与治疗专家共识.pdf",
            },
            "咽喉反流相关症状患者就诊后，诊疗流程的第一步是什么？",
            kind="flow",
            settings=SimpleNamespace(knowledge_document_visual_policy="local_trusted"),
            client=client,
        )

        self.assertEqual("answered", answer["answer_status"])
        self.assertEqual(9, answer["raw_block_matches"][0]["page_no"])
        kwargs = client.call_structured_multimodal_exact.call_args.kwargs
        self.assertEqual(b"page-image", kwargs["image_bytes"])
        self.assertEqual(9, kwargs["context"]["page_no"])
        self.assertEqual(
            "submit_document_visual_page_qa_v1",
            kwargs["structured_tool_name"],
        )
        self.assertNotIn("figure_nodes", kwargs["context"])
        self.assertNotIn("tables", kwargs["context"])
        self.assertNotIn("description", kwargs["context"])

    @patch("app.services.document_visual_qa_service.resolve_provider_for_exact_task_route")
    @patch("app.services.document_visual_qa_service.render_pdf_page")
    @patch("app.services.document_visual_qa_service.require_local_path")
    @patch("app.services.document_visual_qa_service._source_file_row")
    @patch("app.services.document_visual_qa_service.load_document_ir")
    def test_insufficient_visual_reading_fails_closed(
        self,
        load_ir,
        source_row,
        require_path,
        render_page,
        resolve_route,
    ) -> None:
        load_ir.return_value = _loaded()
        source_row.return_value = {"file_id": "file-1"}
        require_path.return_value = Path("/tmp/source.pdf")
        render_page.return_value = (b"page-image", "sha256:page")
        resolve_route.return_value = SimpleNamespace(
            task_name="document_visual_page_qa_v1",
            capability="vision",
            api_base="http://127.0.0.1:9000/v1",
        )
        client = MagicMock()
        client.call_structured_multimodal_exact.return_value = (
            {
                "contract_version": VISUAL_PAGE_QA_CONTRACT,
                "answerability": "insufficient",
                "answer_text": "",
                "evidence_texts": [],
                "uncertainty_reason": "箭头方向不清楚",
            },
            {"asset_hash": "sha256:page"},
        )
        answer = resolve_visual_page_question(
            object(),
            {"source_document_id": "doc-1", "parse_run_id": "parse-1"},
            "诊疗流程的下一步是什么？",
            kind="flow",
            settings=SimpleNamespace(knowledge_document_visual_policy="local_trusted"),
            client=client,
        )
        self.assertEqual("needs_clarification", answer["answer_status"])
        self.assertEqual("visual_evidence_insufficient", answer["missing_information"])
        self.assertEqual([], answer["raw_block_matches"])

    @patch("app.services.document_visual_qa_service.render_pdf_page")
    @patch("app.services.document_visual_qa_service.require_local_path")
    @patch("app.services.document_visual_qa_service._source_file_row")
    @patch("app.services.document_visual_qa_service.load_document_ir")
    def test_source_detail_rehashes_the_original_page(
        self,
        load_ir,
        source_row,
        require_path,
        render_page,
    ) -> None:
        load_ir.return_value = _loaded()
        source_row.return_value = {"file_id": "file-1"}
        require_path.return_value = Path("/tmp/source.pdf")
        render_page.return_value = (b"page-image", "sha256:page")
        with patch("app.services.document_visual_qa_service.resolve_provider_for_exact_task_route") as route:
            route.return_value = SimpleNamespace(
                task_name="document_visual_page_qa_v1",
                capability="vision",
                api_base="http://127.0.0.1:9000/v1",
            )
            client = MagicMock()
            client.call_structured_multimodal_exact.return_value = (
                {
                    "contract_version": VISUAL_PAGE_QA_CONTRACT,
                    "answerability": "direct",
                    "answer_text": "答案",
                    "evidence_texts": ["可见文字"],
                    "uncertainty_reason": "",
                },
                {"asset_hash": "sha256:page"},
            )
            answer = resolve_visual_page_question(
                object(),
                {"source_document_id": "doc-1", "parse_run_id": "parse-1"},
                "诊疗流程第一步是什么？",
                kind="flow",
                settings=SimpleNamespace(knowledge_document_visual_policy="local_trusted"),
                client=client,
            )

        source = answer["raw_block_matches"][0]
        detail = validate_visual_page_source(
            object(),
            source=source,
            document_contexts=[
                {"source_document_id": "doc-1", "parse_run_id": "parse-1"}
            ],
        )
        self.assertEqual("原始页面视觉证据", detail["trust_label"])
        self.assertEqual("sha256:page", detail["asset_hash"])
        self.assertEqual("file-1", detail["source_file_id"])
        self.assertEqual(source["asset_kind"], detail["asset_kind"])
        self.assertEqual(source["source_unit_id"], detail["source_unit_id"])


if __name__ == "__main__":
    unittest.main()
