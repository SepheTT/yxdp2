from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.services.document_structural_qa_adapter import (
    fail_closed_if_prose_used_structure,
    resolve_structural_question,
    validate_structural_source,
)
from app.services.document_structure_contract import apply_table_matrix_contract


def _table_ir(*, trusted: bool = True) -> dict:
    table = {
        "table_id": "table-1",
        "page_no": 2,
        "bbox": [100, 200, 900, 800],
        "caption": ["表1-1 不同质子泵抑制剂口服剂的适应证"],
        "footnote": ["空白仅表示源表未标示"],
        "header_rows_json": [1],
        "row_count": 3,
        "column_count": 3,
        "structure_status": "structured" if trusted else "needs_human_review",
        "matrix_source_version": "v3" if trusted else "v2",
    }
    cells = [
        {"table_id": "table-1", "cell_id": "c11", "row_index": 1, "column_index": 1, "text": "药物\\适应证", "cell_value_state": "source_value"},
        {"table_id": "table-1", "cell_id": "c12", "row_index": 1, "column_index": 2, "text": "GERD", "cell_value_state": "source_value"},
        {"table_id": "table-1", "cell_id": "c13", "row_index": 1, "column_index": 3, "text": "NSAIDs相关性溃疡", "cell_value_state": "source_value"},
        {"table_id": "table-1", "cell_id": "c21", "row_index": 2, "column_index": 1, "text": "奥美拉唑", "cell_value_state": "source_value"},
        {"table_id": "table-1", "cell_id": "c22", "row_index": 2, "column_index": 2, "text": "+", "cell_value_state": "source_value"},
        {"table_id": "table-1", "cell_id": "c23", "row_index": 2, "column_index": 3, "text": "+", "cell_value_state": "source_value"},
        {"table_id": "table-1", "cell_id": "c31", "row_index": 3, "column_index": 1, "text": "兰索拉唑", "cell_value_state": "source_value"},
        {"table_id": "table-1", "cell_id": "c32", "row_index": 3, "column_index": 2, "text": "+", "cell_value_state": "source_value"},
        {"table_id": "table-1", "cell_id": "c33", "row_index": 3, "column_index": 3, "text": "", "cell_value_state": "source_blank" if trusted else None},
    ]
    apply_table_matrix_contract(table, cells)
    return {
        "schema_version": "document_ir/v3",
        "source_id": "doc-1",
        "parse_run_id": "run-1",
        "ir_hash": "sha256:ir",
        "tables": [table],
        "table_cells": cells,
        "figures": [],
        "figure_nodes": [],
        "figure_edges": [],
    }


def _flow_ir() -> dict:
    return {
        "schema_version": "document_ir/v3",
        "source_id": "doc-1",
        "parse_run_id": "run-1",
        "ir_hash": "sha256:ir",
        "tables": [],
        "figures": [{
            "figure_id": "fig-1",
            "page_no": 9,
            "bbox": [100, 100, 900, 900],
            "graph_extraction_status": "structured",
            "graph_hash": "sha256:graph",
        }],
        "figure_nodes": [
            {"figure_id": "fig-1", "node_id": "n1", "text": "量表评估"},
            {"figure_id": "fig-1", "node_id": "n2", "text": "客观检查"},
            {"figure_id": "fig-1", "node_id": "n3", "text": "治疗后再评估"},
        ],
        "figure_edges": [
            {"figure_id": "fig-1", "edge_id": "e1", "from_node_id": "n1", "to_node_id": "n2", "condition_label": "阳性"},
            {"figure_id": "fig-1", "edge_id": "e2", "from_node_id": "n2", "to_node_id": "n3", "condition_label": "完成治疗"},
        ],
    }


def _merged_table_ir() -> dict:
    table = {
        "table_id": "table-merged",
        "page_no": 2,
        "bbox": [100, 200, 900, 800],
        "caption": ["表2 合并单元格示例"],
        "footnote": [],
        "header_rows_json": [1],
        "row_count": 2,
        "column_count": 3,
        "structure_status": "structured",
        "matrix_source_version": "v3",
    }
    cells = [
        {"table_id": "table-merged", "cell_id": "m11", "row_index": 1, "column_index": 1, "text": "药物", "cell_value_state": "source_value"},
        {"table_id": "table-merged", "cell_id": "m12", "row_index": 1, "column_index": 2, "text": "GERD", "cell_value_state": "source_value"},
        {"table_id": "table-merged", "cell_id": "m13", "row_index": 1, "column_index": 3, "text": "NSAIDs相关性溃疡", "cell_value_state": "source_value"},
        {"table_id": "table-merged", "cell_id": "m21", "row_index": 2, "column_index": 1, "text": "奥美拉唑", "cell_value_state": "source_value"},
        {"table_id": "table-merged", "cell_id": "m22", "row_index": 2, "column_index": 2, "colspan": 2, "text": "+", "cell_value_state": "source_value"},
    ]
    apply_table_matrix_contract(table, cells)
    return {
        "schema_version": "document_ir/v3",
        "source_id": "doc-1",
        "parse_run_id": "run-1",
        "ir_hash": "sha256:ir-merged",
        "tables": [table],
        "table_cells": cells,
        "figures": [],
        "figure_nodes": [],
        "figure_edges": [],
    }


def _loaded(ir: dict) -> dict:
    return {"source_document_id": "doc-1", "document_ir": ir}


class DocumentStructuralQaAdapterTests(unittest.TestCase):
    context = {"source_document_id": "doc-1", "parse_run_id": "run-1", "document_id": "view-1"}

    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_generic_next_step_question_without_matching_node_returns_to_prose(self, load_ir) -> None:
        load_ir.return_value = _loaded(_flow_ir())
        result = resolve_structural_question(object(), self.context, "这个病人下一步该怎么处理？")
        self.assertIsNone(result)

    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_structural_keyword_does_not_invent_a_missing_table_or_figure(self, load_ir) -> None:
        load_ir.return_value = _loaded({
            "source_id": "doc-1",
            "parse_run_id": "run-1",
            "ir_hash": "sha256:plain",
            "tables": [],
            "figures": [],
            "figure_nodes": [],
            "figure_edges": [],
        })
        self.assertIsNone(resolve_structural_question(object(), self.context, "表格中有哪些内容？"))
        self.assertIsNone(resolve_structural_question(object(), self.context, "流程图有哪些节点？"))

    def test_legacy_context_with_path_word_returns_to_filtered_prose(self) -> None:
        self.assertIsNone(
            resolve_structural_question(
                object(),
                {"document_id": "legacy-1", "source_run_id": "legacy-run"},
                "这份指南的临床路径是什么？",
            )
        )

    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_canonical_unreadable_ir_keeps_explicit_structure_question_fail_closed(self, load_ir) -> None:
        from app.services.document_ir_repository_service import DocumentIrRepositoryError

        load_ir.side_effect = DocumentIrRepositoryError("artifact_hash_mismatch:document_ir.json")
        result = resolve_structural_question(object(), self.context, "流程图有哪些节点？")
        self.assertEqual("structural_source_unavailable", result["missing_information"])
        self.assertEqual("needs_clarification", result["answerability"])

    def test_verified_immutable_ir_is_cached_until_artifact_changes(self) -> None:
        from app.services import document_structural_qa_adapter as adapter

        with tempfile.TemporaryDirectory() as temp_dir:
            ir_path = Path(temp_dir) / "document_ir.json"
            ir_path.write_text(json.dumps(_table_ir(), ensure_ascii=False), encoding="utf-8")
            loaded = {
                **_loaded(_table_ir()),
                "artifact_paths": {"files": {"document_ir.json": str(ir_path)}},
            }
            with adapter._IR_CACHE_LOCK:
                adapter._IR_CACHE.clear()
            with patch(
                "app.services.document_structural_qa_adapter.load_document_ir",
                return_value=loaded,
            ) as load_ir:
                first = resolve_structural_question(object(), self.context, "奥美拉唑用于 GERD 吗？")
                second = resolve_structural_question(object(), self.context, "奥美拉唑用于 GERD 吗？")

        self.assertEqual("answered", first["answer_status"])
        self.assertEqual("answered", second["answer_status"])
        load_ir.assert_called_once()

    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_implicit_table_lookup_uses_exact_slot(self, load_ir) -> None:
        load_ir.return_value = _loaded(_table_ir())
        result = resolve_structural_question(object(), self.context, "奥美拉唑用于 GERD 吗？")
        self.assertEqual(result["answer_status"], "answered")
        self.assertIn("奥美拉唑 × GERD = +", result["answer_text"])
        source = result["raw_block_matches"][0]
        self.assertEqual(source["claim_kind"], "table_value")
        self.assertEqual(source["origin_cell_id"], "c22")

    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_source_blank_is_not_upgraded_to_negative(self, load_ir) -> None:
        load_ir.return_value = _loaded(_table_ir())
        result = resolve_structural_question(object(), self.context, "表1-1中兰索拉唑对NSAIDs相关性溃疡是什么？")
        self.assertEqual(result["answer_status"], "answered")
        self.assertIn("为空/未标示", result["answer_text"])
        self.assertIn("不等于禁忌或不适用", result["answer_text"])
        self.assertEqual(result["raw_block_matches"][0]["claim_kind"], "table_blank")

    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_reverse_lookup_reads_every_row_in_one_column(self, load_ir) -> None:
        load_ir.return_value = _loaded(_table_ir())
        result = resolve_structural_question(object(), self.context, "表1-1中NSAIDs相关性溃疡列哪些药物有明确标示？")
        self.assertEqual(result["answer_status"], "answered")
        self.assertIn("奥美拉唑", result["answer_text"])
        self.assertNotIn("兰索拉唑", result["answer_text"])

    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_merged_inherited_slot_reads_origin_value(self, load_ir) -> None:
        load_ir.return_value = _loaded(_merged_table_ir())
        result = resolve_structural_question(object(), self.context, "奥美拉唑用于NSAIDs相关性溃疡吗？")
        self.assertEqual("answered", result["answer_status"])
        self.assertIn("奥美拉唑 × NSAIDs相关性溃疡 = +", result["answer_text"])
        source = result["raw_block_matches"][0]
        self.assertEqual("m22", source["origin_cell_id"])
        self.assertEqual("merged_inherited", source["matrix_slot_state"])
        self.assertIn("单元格：+", source["quote_text"])

    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_untrusted_matrix_fails_closed(self, load_ir) -> None:
        load_ir.return_value = _loaded(_table_ir(trusted=False))
        result = resolve_structural_question(object(), self.context, "奥美拉唑用于 GERD 吗？")
        self.assertEqual(result["missing_information"], "table_structure_untrusted")

    @patch("app.services.document_structural_qa_adapter.fetch_all")
    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_accepted_graph_executes_outgoing_edges(self, load_ir, fetch_reviews) -> None:
        load_ir.return_value = _loaded(_flow_ir())
        fetch_reviews.return_value = [{
            "review_id": "review-1",
            "figure_id": "fig-1",
            "graph_hash": "sha256:graph",
            "decision": "accepted",
            "reviewer_user_id": "admin-1",
            "reviewed_at": "2026-08-14T00:00:00Z",
        }]
        result = resolve_structural_question(object(), self.context, "流程图中量表评估下一步走哪个分支？")
        self.assertEqual(result["answer_status"], "answered")
        self.assertIn("阳性 → 客观检查", result["answer_text"])
        self.assertEqual(result["raw_block_matches"][0]["edge_id"], "e1")

    @patch("app.services.document_structural_qa_adapter.fetch_all")
    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_flow_path_uses_question_order_not_ir_order(self, load_ir, fetch_reviews) -> None:
        load_ir.return_value = _loaded(_flow_ir())
        fetch_reviews.return_value = [{
            "review_id": "review-1", "figure_id": "fig-1", "graph_hash": "sha256:graph",
            "decision": "accepted", "reviewer_user_id": "admin-1", "reviewed_at": "2026-08-14T00:00:00Z",
        }]
        forward = resolve_structural_question(object(), self.context, "从量表评估到治疗后再评估的路径是什么？")
        self.assertEqual("answered", forward["answer_status"])
        self.assertEqual(["e1", "e2"], [item["edge_id"] for item in forward["raw_block_matches"]])
        reverse = resolve_structural_question(object(), self.context, "从治疗后再评估到量表评估的路径是什么？")
        self.assertEqual("flow_path_not_found", reverse["missing_information"])

    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_structural_source_reloads_exact_slot(self, load_ir) -> None:
        ir = _table_ir()
        load_ir.return_value = _loaded(ir)
        answer = resolve_structural_question(object(), self.context, "奥美拉唑用于 GERD 吗？")
        detail = validate_structural_source(
            object(),
            source=answer["raw_block_matches"][0],
            document_contexts=[self.context],
        )
        self.assertEqual(detail["trust_label"], "已校验结构证据")
        self.assertIn("单元格：+", detail["source_text"])

    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_structural_source_reconstructs_text_instead_of_trusting_hash_pair(self, load_ir) -> None:
        ir = _table_ir()
        load_ir.return_value = _loaded(ir)
        answer = resolve_structural_question(object(), self.context, "奥美拉唑用于 GERD 吗？")
        source = dict(answer["raw_block_matches"][0])
        source["quote_text"] = "伪造的表格结论"
        source["raw_text_hash"] = "sha256:" + hashlib.sha256(source["quote_text"].encode("utf-8")).hexdigest()
        with self.assertRaisesRegex(ValueError, "document_source_hash_mismatch"):
            validate_structural_source(object(), source=source, document_contexts=[self.context])

    def test_prose_answer_using_table_candidate_is_rejected(self) -> None:
        result = fail_closed_if_prose_used_structure({
            "answerability": "direct",
            "answer_status": "answered",
            "raw_block_matches": [{"paragraph_id": "table:t1:row:r1"}],
        })
        self.assertEqual(result["missing_information"], "structural_prose_fallback_blocked")


if __name__ == "__main__":
    unittest.main()
