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
    resolve_structural_question_v3,
    validate_structural_source,
    wrap_structural_answer_result,
)
from app.services.document_structure_contract import apply_table_matrix_contract, validate_figure_graph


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


def _matrix_table(
    table_id: str,
    caption: str,
    matrix: list[list[str]],
    *,
    footnote: list[str] | None = None,
) -> tuple[dict, list[dict]]:
    table = {
        "table_id": table_id,
        "page_no": 2,
        "bbox": [100, 200, 900, 800],
        "caption": [caption],
        "footnote": footnote or [],
        "header_rows_json": [1],
        "row_count": len(matrix),
        "column_count": len(matrix[0]),
        "structure_status": "structured",
        "matrix_source_version": "v3",
    }
    cells: list[dict] = []
    for row_index, row in enumerate(matrix, start=1):
        for column_index, text in enumerate(row, start=1):
            cells.append({
                "table_id": table_id,
                "cell_id": f"{table_id}-r{row_index}-c{column_index}",
                "row_index": row_index,
                "column_index": column_index,
                "text": text,
                "cell_value_state": "source_value" if text else "source_blank",
            })
    apply_table_matrix_contract(table, cells)
    return table, cells


def _table_only_ir(*tables_and_cells: tuple[dict, list[dict]]) -> dict:
    return {
        "schema_version": "document_ir/v3",
        "source_id": "doc-1",
        "parse_run_id": "run-1",
        "ir_hash": "sha256:ir-generic-tables",
        "tables": [item[0] for item in tables_and_cells],
        "table_cells": [cell for item in tables_and_cells for cell in item[1]],
        "figures": [],
        "figure_nodes": [],
        "figure_edges": [],
    }


def _flow_ir() -> dict:
    ir = {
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
            "graph_hash": "",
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
    ir["figures"][0]["graph_hash"] = validate_figure_graph(
        ir["figures"][0],
        ir["figure_nodes"],
        ir["figure_edges"],
    )["graph_hash"]
    return ir


def _laryngopharyngeal_reflux_flow_ir() -> dict:
    ir = _flow_ir()
    ir["source_title"] = "咽喉反流性疾病诊断与治疗专家共识.pdf"
    ir["figure_nodes"] = [
        {"figure_id": "fig-1", "node_id": "n1", "text": "咽喉反流相关症状就诊,排除器质性疾病"},
        {"figure_id": "fig-1", "node_id": "n2", "text": "详细病史及喉镜检查疑似咽喉反流性疾病,应用 RSI和 RFS 量表评估"},
        {"figure_id": "fig-1", "node_id": "n3", "text": "RSI >13分和/或RFS >7分"},
        {"figure_id": "fig-1", "node_id": "n4", "text": "客观检查 (pH监测、胃蛋白酶检测)"},
        {"figure_id": "fig-1", "node_id": "n5", "text": "生活习惯改善、PPI或P-CAB 试验性治疗8~12周"},
        {"figure_id": "fig-1", "node_id": "n6", "text": "症状未改善"},
        {"figure_id": "fig-1", "node_id": "n7", "text": "症状改善"},
        {"figure_id": "fig-1", "node_id": "n8", "text": "异常"},
        {"figure_id": "fig-1", "node_id": "n9", "text": "正常"},
        {"figure_id": "fig-1", "node_id": "n10", "text": "进一步评估 (24小时MII-pH)"},
        {"figure_id": "fig-1", "node_id": "n11", "text": "正常"},
        {"figure_id": "fig-1", "node_id": "n12", "text": "异常"},
    ]
    ir["figure_edges"] = [
        {"figure_id": "fig-1", "edge_id": "e1", "from_node_id": "n1", "to_node_id": "n2", "condition_label": ""},
        {"figure_id": "fig-1", "edge_id": "e2", "from_node_id": "n2", "to_node_id": "n3", "condition_label": ""},
        {"figure_id": "fig-1", "edge_id": "e3", "from_node_id": "n3", "to_node_id": "n4", "condition_label": ""},
        {"figure_id": "fig-1", "edge_id": "e4", "from_node_id": "n3", "to_node_id": "n5", "condition_label": ""},
        {"figure_id": "fig-1", "edge_id": "e5", "from_node_id": "n5", "to_node_id": "n6", "condition_label": ""},
        {"figure_id": "fig-1", "edge_id": "e6", "from_node_id": "n5", "to_node_id": "n7", "condition_label": ""},
        {"figure_id": "fig-1", "edge_id": "e7", "from_node_id": "n4", "to_node_id": "n8", "condition_label": ""},
        {"figure_id": "fig-1", "edge_id": "e8", "from_node_id": "n4", "to_node_id": "n9", "condition_label": ""},
        {"figure_id": "fig-1", "edge_id": "e9", "from_node_id": "n6", "to_node_id": "n10", "condition_label": ""},
        {"figure_id": "fig-1", "edge_id": "e10", "from_node_id": "n10", "to_node_id": "n11", "condition_label": ""},
        {"figure_id": "fig-1", "edge_id": "e11", "from_node_id": "n10", "to_node_id": "n12", "condition_label": ""},
    ]
    ir["figures"][0]["graph_hash"] = validate_figure_graph(
        ir["figures"][0],
        ir["figure_nodes"],
        ir["figure_edges"],
    )["graph_hash"]
    return ir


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

    @staticmethod
    def _receipt_scope(ir_hash: str = "sha256:ir") -> dict:
        return {
            "source_document_id": "doc-1",
            "parse_run_id": "run-1",
            "document_ir_hash": ir_hash,
            "structure_annotation_id": "annotation-1",
            "annotation_hash": "sha256:annotation",
            "projection_id": "projection-1",
        }

    @patch("app.services.document_structural_qa_adapter.load_retrieval_projection")
    @patch("app.services.document_structural_qa_adapter.load_structure_annotation")
    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    @patch("app.services.document_structural_qa_adapter.fetch_one")
    def test_v3_section_entry_uses_exact_active_artifact_scope(
        self,
        fetch_active,
        load_ir,
        load_annotation,
        load_projection,
    ) -> None:
        from backend.tests.unit.test_document_rag_vnext_builders import (
            _annotation,
            _document_ir,
            _projection,
        )

        ir = _document_ir()
        annotation = _annotation(ir)
        projection = _projection(ir, annotation)
        fetch_active.return_value = {
            "source_document_id": "doc-1",
            "parse_run_id": "prun-1",
            "projection_id": projection["projection_id"],
            "document_ir_hash": ir["ir_hash"],
            "structure_annotation_id": annotation["annotation_id"],
            "projection_hash": projection["projection_hash"],
            "projection_artifact_path": "/verified/projection.json",
            "annotation_hash": annotation["annotation_hash"],
            "annotation_artifact_path": "/verified/annotation.json",
        }
        load_ir.return_value = {"source_document_id": "doc-1", "document_ir": ir}
        load_annotation.return_value = annotation
        load_projection.return_value = projection

        answer = resolve_structural_question_v3(
            object(),
            {"source_document_id": "doc-1", "parse_run_id": "prun-1"},
            "请列出适应症章节的全部内容",
        )

        self.assertEqual(answer["answer_status"], "answered")
        self.assertTrue(answer["complete"])
        self.assertEqual(
            answer["structural_receipt"]["projection_id"],
            projection["projection_id"],
        )
        self.assertEqual(answer["structural_receipt"]["receipt_mode"], "exhaustive")
        self.assertIn("全部原文片段", answer["answer_text"])
        list_answer = resolve_structural_question_v3(
            object(),
            {"source_document_id": "doc-1", "parse_run_id": "prun-1"},
            "适应症有哪些条目？",
        )
        self.assertEqual(list_answer["answer_status"], "answered")
        self.assertTrue(list_answer["complete"])
        self.assertEqual(list_answer["structural_receipt"]["traversal_kind"], "list")
        self.assertEqual(len(list_answer["raw_block_matches"]), 2)
        sql = " ".join(str(fetch_active.call_args.args[1]).split())
        self.assertIn("p.status='active'", sql)
        self.assertIn("a.status='verified'", sql)
        self.assertEqual(fetch_active.call_args.args[2], ("doc-1", "prun-1"))
        source = answer["raw_block_matches"][0]
        reopened = validate_structural_source(
            object(),
            source=source,
            document_contexts=[
                {"source_document_id": "doc-1", "parse_run_id": "prun-1"}
            ],
        )
        self.assertEqual(reopened["source_text"], source["evidence_text"])
        with self.assertRaisesRegex(ValueError, "document_source_identity_mismatch"):
            validate_structural_source(
                object(),
                source={**source, "projection_id": "projection-tampered"},
                document_contexts=[
                    {"source_document_id": "doc-1", "parse_run_id": "prun-1"}
                ],
            )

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

        wrapped = wrap_structural_answer_result(
            result,
            exact_document_scope=self._receipt_scope(),
        )
        self.assertEqual(wrapped["contract_version"], "document_structural_result/v1")
        self.assertTrue(wrapped["complete"])
        self.assertEqual(wrapped["receipt"]["receipt_mode"], "exhaustive")
        self.assertEqual(len(wrapped["receipt"]["expected_unit_ids"]), 2)
        self.assertEqual(len(wrapped["receipt"]["empty_observed_unit_ids"]), 1)
        self.assertEqual(len(wrapped["records"]), 2)

    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_natural_indication_question_scans_each_matching_row_across_tables(self, load_ir) -> None:
        oral = _matrix_table(
            "table-oral",
            "Tab 1 Indications of oral PPIs",
            [
                ["药物名称", "消化性溃疡", "吻合口溃疡", "GERD"],
                ["奥美拉唑", "+", "-", "$+^b$"],
            ],
            footnote=["^{b}仅限于反流性食管炎的维持治疗"],
        )
        injection = _matrix_table(
            "table-injection",
            "Tab 2 Indications of PPIs for injection",
            [
                ["药物名称", "消化性溃疡", "上消化道出血"],
                ["奥美拉唑", "+", "+"],
            ],
        )
        preparation = _matrix_table(
            "table-preparation",
            "表 7 不同 PPIs 静脉配制方法",
            [
                ["药物名称", "给药方式", "配制方法"],
                ["奥美拉唑", "静脉滴注", "奥美拉唑专用溶媒"],
            ],
        )
        load_ir.return_value = _loaded(_table_only_ir(oral, injection, preparation))

        for question in (
            "奥美拉唑的适应症是什么？",
            "奥美拉唑有哪些适应证？",
            "奥美拉唑用于哪些疾病？",
        ):
            with self.subTest(question=question):
                result = resolve_structural_question(object(), self.context, question)
                self.assertEqual("answered", result["answer_status"])
                self.assertIn("Tab 1 Indications of oral PPIs", result["answer_text"])
                self.assertIn("Tab 2 Indications of PPIs for injection", result["answer_text"])
                self.assertIn("消化性溃疡", result["answer_text"])
                self.assertIn("上消化道出血", result["answer_text"])
                self.assertIn("GERD（源表标记：$+^b$）", result["answer_text"])
                self.assertIn("相关备注：b：仅限于反流性食管炎的维持治疗", result["answer_text"])
                self.assertNotIn("吻合口溃疡", result["answer_text"])
                self.assertNotIn("静脉滴注", result["answer_text"])
                execution = result["_structural_execution"]
                self.assertEqual("table_row_positive_column_scan", execution["predicate"]["operation"])
                self.assertEqual(5, len(execution["sources"]))
                self.assertEqual(4, len(result["raw_block_matches"]))

        oral_only = resolve_structural_question(object(), self.context, "奥美拉唑的口服适应症有哪些？")
        self.assertEqual("answered", oral_only["answer_status"])
        self.assertIn("口服制剂", oral_only["answer_text"])
        self.assertNotIn("Tab 2 Indications of PPIs for injection", oral_only["answer_text"])

        negative = resolve_structural_question(object(), self.context, "奥美拉唑用于吻合口溃疡吗？")
        self.assertEqual("answered", negative["answer_status"])
        self.assertIn("奥美拉唑 × 吻合口溃疡 = -", negative["answer_text"])

    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_indication_column_scan_excludes_explicit_negative_markers(self, load_ir) -> None:
        table = _matrix_table(
            "table-indications",
            "表1 药物适应证",
            [
                ["药物", "GERD"],
                ["药物甲", "+"],
                ["药物乙", "-"],
                ["药物丙", ""],
            ],
        )
        load_ir.return_value = _loaded(_table_only_ir(table))

        result = resolve_structural_question(object(), self.context, "哪些药物适用于GERD？")

        self.assertEqual("answered", result["answer_status"])
        self.assertIn("药物甲", result["answer_text"])
        self.assertNotIn("药物乙", result["answer_text"])
        self.assertNotIn("药物丙", result["answer_text"])
        self.assertEqual(3, len(result["_structural_execution"]["sources"]))

    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_indication_row_scan_fails_closed_on_unknown_marker_semantics(self, load_ir) -> None:
        table = _matrix_table(
            "table-indications",
            "表1 药物适应证",
            [
                ["药物", "适应证甲", "适应证乙"],
                ["药物甲", "+", "待定"],
            ],
        )
        load_ir.return_value = _loaded(_table_only_ir(table))

        result = resolve_structural_question(object(), self.context, "药物甲有哪些适应症？")

        self.assertEqual("needs_clarification", result["answer_status"])
        self.assertEqual("table_marker_semantics_unknown", result["missing_information"])
        self.assertIn("待定", result["clarifying_question"])

    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_untrusted_indication_tables_return_review_target_not_generic_prose_failure(self, load_ir) -> None:
        ir = _table_ir(trusted=False)
        load_ir.return_value = _loaded(ir)
        context = {**self.context, "library_file_id": "file-1"}

        result = resolve_structural_question(object(), context, "奥美拉唑的适应症是什么？")

        self.assertEqual("table_structure_untrusted", result["missing_information"])
        self.assertIn("表1-1 不同质子泵抑制剂口服剂的适应证", result["clarifying_question"])
        self.assertEqual(
            {"file_id": "file-1", "mode": "review", "target_kind": "table"},
            result["review_context"],
        )
        self.assertIn("review_document_structure", result["safe_actions"])

    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_mixed_trust_indication_tables_return_partial_with_explicit_gap(self, load_ir) -> None:
        oral = _matrix_table(
            "table-oral",
            "Tab 1 Indications of oral PPIs",
            [["药物", "GERD"], ["奥美拉唑", "+"]],
        )
        injection = _matrix_table(
            "table-injection",
            "Tab 2 Indications of PPIs for injection",
            [["药物", "上消化道出血"], ["奥美拉唑", "+"]],
        )
        injection[0]["matrix_status"] = "untrusted"
        load_ir.return_value = _loaded(_table_only_ir(oral, injection))
        context = {**self.context, "library_file_id": "file-1"}

        result = resolve_structural_question(object(), context, "奥美拉唑有哪些适应证？")

        self.assertEqual("partial", result["answer_status"])
        self.assertIn("GERD", result["answer_text"])
        self.assertNotIn("上消化道出血", result["answer_text"])
        self.assertEqual("table_structure_partially_untrusted", result["missing_information"])
        self.assertIn("Tab 2 Indications of PPIs for injection", result["clarifying_question"])
        self.assertEqual("file-1", result["review_context"]["file_id"])

    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_frozen_real_ppi_indication_shapes_cover_scalar_reverse_intersection_and_notes(self, load_ir) -> None:
        fixture_path = (
            Path(__file__).resolve().parents[1]
            / "fixtures"
            / "document_structural_qa"
            / "ppi_indications_real_shapes.json"
        )
        fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
        tables = [
            _matrix_table(
                item["table_id"],
                item["caption"],
                item["matrix"],
                footnote=item["footnote"],
            )
            for item in fixture["tables"]
        ]
        load_ir.return_value = _loaded(_table_only_ir(*tables))

        esomeprazole = resolve_structural_question(object(), self.context, "艾司奥美拉唑的适应症是什么？")
        self.assertEqual("answered", esomeprazole["answer_status"])
        self.assertIn("消化性溃疡（源表标记：$+^b$）", esomeprazole["answer_text"])
        self.assertIn("相关备注：b：仅限于H. pylori感染相关", esomeprazole["answer_text"])
        self.assertNotIn("中，奥美拉唑明确标示的适应证", esomeprazole["answer_text"])

        ilaprazole = resolve_structural_question(object(), self.context, "艾普拉唑的适应症是什么？")
        self.assertEqual("answered", ilaprazole["answer_status"])
        self.assertIn("消化性溃疡（源表标记：$+^c$）", ilaprazole["answer_text"])
        self.assertIn("相关备注：c：艾普拉唑说明书适应证仅含十二指肠溃疡", ilaprazole["answer_text"])

        reverse = resolve_structural_question(object(), self.context, "哪些药物适用于消化性溃疡？")
        self.assertEqual("answered", reverse["answer_status"])
        self.assertIn("艾司奥美拉唑", reverse["answer_text"])
        self.assertIn("泮托拉唑", reverse["answer_text"])

        intersection = resolve_structural_question(
            object(),
            self.context,
            "哪些药物同时适用于消化性溃疡和上消化道出血？",
        )
        self.assertEqual("answered", intersection["answer_status"])
        self.assertIn("奥美拉唑", intersection["answer_text"])
        self.assertIn("泮托拉唑", intersection["answer_text"])
        self.assertNotIn("兰索拉唑", intersection["answer_text"].split("项目：", 1)[-1])

        natural = resolve_structural_question(object(), self.context, "奥美拉唑可以用于酸性消化不良吗？")
        self.assertEqual("answered", natural["answer_status"])
        self.assertIn("奥美拉唑 × 酸性消化不良 = +", natural["answer_text"])
        self.assertNotIn("Tab 2", natural["answer_text"])

        exact_blank = resolve_structural_question(object(), self.context, "泮托拉唑的吻合口溃疡适应证是什么？")
        self.assertEqual("answered", exact_blank["answer_status"])
        self.assertIn("源表单元格为空/未标示", exact_blank["answer_text"])
        self.assertNotIn("上消化道出血", exact_blank["answer_text"])

        qualified = resolve_structural_question(object(), self.context, "Tab 1 中奥美拉唑的适应症是什么？")
        self.assertEqual("answered", qualified["answer_status"])
        self.assertIn("Tab 1 Indications of oral PPIs", qualified["answer_text"])
        self.assertNotIn("Tab 2 Indications of PPIs for injection", qualified["answer_text"])

        nested_multi_row = resolve_structural_question(
            object(),
            self.context,
            "奥美拉唑、艾司奥美拉唑和雷贝拉唑的适应证分别是什么？",
        )
        self.assertEqual("answered", nested_multi_row["answer_status"])
        self.assertIn("中，奥美拉唑明确标示的适应证", nested_multi_row["answer_text"])
        self.assertIn("中，艾司奥美拉唑明确标示的适应证", nested_multi_row["answer_text"])
        self.assertIn("中，雷贝拉唑明确标示的适应证", nested_multi_row["answer_text"])
        self.assertTrue(nested_multi_row["structural_execution"]["complete"])

        wrong_disease = resolve_structural_question(
            object(),
            self.context,
            "奥美拉唑可以用于功能性消化不良吗？",
        )
        self.assertIsNone(wrong_disease)

        stress_prevention = resolve_structural_question(
            object(),
            self.context,
            "奥美拉唑用于预防应激性胃黏膜损伤吗？",
        )
        self.assertEqual("answered", stress_prevention["answer_status"])
        self.assertIn("奥美拉唑 × 预防应激性胃黏膜损伤 = +", stress_prevention["answer_text"])
        self.assertNotIn("急性胃黏膜损伤", stress_prevention["answer_text"])
        self.assertNotIn("NSAIDs", stress_prevention["answer_text"])

        prefixed_natural = resolve_structural_question(
            object(),
            self.context,
            "服用奥美拉唑可以用于酸性消化不良吗？",
        )
        self.assertEqual("answered", prefixed_natural["answer_status"])
        self.assertIn("奥美拉唑 × 酸性消化不良 = +", prefixed_natural["answer_text"])
        self.assertNotIn("表 6", prefixed_natural["answer_text"])

        specific_gerd = resolve_structural_question(
            object(),
            self.context,
            "艾司奥美拉唑可以用于GERD症状控制吗？",
        )
        self.assertEqual("answered", specific_gerd["answer_status"])
        self.assertIn("艾司奥美拉唑 × GERD $^{a}$ 症状控制 = +", specific_gerd["answer_text"])
        self.assertNotIn("Tab 2", specific_gerd["answer_text"])

        nsaids_treatment = resolve_structural_question(
            object(),
            self.context,
            "艾司奥美拉唑可以用于NSAIDs引起的胃黏膜损伤吗？",
        )
        self.assertEqual("needs_clarification", nsaids_treatment["answer_status"])
        self.assertEqual("table_target_ambiguous", nsaids_treatment["missing_information"])

        oral_nsaids_treatment = resolve_structural_question(
            object(),
            self.context,
            "艾司奥美拉唑口服用于NSAIDs引起的胃黏膜损伤吗？",
        )
        self.assertEqual("answered", oral_nsaids_treatment["answer_status"])
        self.assertIn("NSAIDs $^{a}$ 引起的胃黏膜损伤 = +", oral_nsaids_treatment["answer_text"])
        self.assertNotIn("预防NSAIDs", oral_nsaids_treatment["answer_text"])

    @patch("app.services.document_structural_qa_adapter._load_active_structural_artifacts")
    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_v3_table_entry_publishes_unified_exhaustive_result(
        self,
        load_ir,
        load_active,
    ) -> None:
        load_ir.return_value = _loaded(_table_ir())
        load_active.return_value = (
            {"exact_document_scope": self._receipt_scope()},
            None,
        )
        answer = resolve_structural_question_v3(
            object(),
            self.context,
            "表1-1中NSAIDs相关性溃疡列哪些药物有明确标示？",
        )
        self.assertEqual(answer["answer_status"], "answered")
        self.assertEqual(
            answer["structural_result"]["contract_version"],
            "document_structural_result/v1",
        )
        self.assertTrue(answer["structural_result"]["complete"])
        self.assertEqual(answer["structural_receipt"]["traversal_kind"], "table")

    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_ordinary_table_lookup_receipt_is_replayable_but_not_complete(self, load_ir) -> None:
        load_ir.return_value = _loaded(_table_ir())
        answer = resolve_structural_question(
            object(), self.context, "表1-1中奥美拉唑对GERD是什么？"
        )
        wrapped = wrap_structural_answer_result(
            answer,
            exact_document_scope=self._receipt_scope(),
        )
        self.assertFalse(wrapped["complete"])
        self.assertEqual(wrapped["status"], "returned")
        self.assertEqual(wrapped["receipt"]["receipt_mode"], "lookup")
        self.assertFalse(wrapped["receipt"]["expected_set_enumerated"])

    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_top_left_axis_header_is_not_executed_as_a_data_column(self, load_ir) -> None:
        table = _matrix_table(
            "table-metabolism",
            "表3 代谢途径",
            [
                ["代谢途径", "药物甲", "药物乙"],
                ["主要", "CYP2C19", "CYP3A4"],
                ["次要", "CYP3A4", "CYP2C19"],
            ],
        )
        load_ir.return_value = _loaded(_table_only_ir(table))

        result = resolve_structural_question(
            object(), self.context, "表3中，药物乙的主要和次要代谢途径分别是什么？",
        )

        self.assertEqual("answered", result["answer_status"])
        self.assertIn("主要 × 药物乙 = CYP3A4", result["answer_text"])
        self.assertIn("次要 × 药物乙 = CYP2C19", result["answer_text"])
        self.assertNotIn("× 代谢途径", result["answer_text"])
        self.assertEqual(2, len(result["raw_block_matches"]))

    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_same_table_and_question_returns_set_intersection(self, load_ir) -> None:
        load_ir.return_value = _loaded(_table_ir())

        result = resolve_structural_question(
            object(),
            self.context,
            "表1-1中，哪些药物同时在GERD和NSAIDs相关性溃疡列有明确标示？",
        )

        self.assertEqual("answered", result["answer_status"])
        self.assertIn("同时在GERD、NSAIDs相关性溃疡列", result["answer_text"])
        self.assertIn("奥美拉唑", result["answer_text"])
        self.assertNotIn("兰索拉唑", result["answer_text"])
        self.assertEqual({"GERD", "NSAIDs相关性溃疡"}, {
            item["quote_text"].split("\n列：", 1)[1].split("\n", 1)[0]
            for item in result["raw_block_matches"]
        })

    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_cross_table_and_question_intersects_normalized_row_identities(self, load_ir) -> None:
        oral = _matrix_table(
            "table-oral",
            "表1 口服剂适应证",
            [
                ["药物", "GERD"],
                ["药物甲", "+"],
                ["药物乙", "+"],
                ["药物丙", "+"],
            ],
        )
        injection = _matrix_table(
            "table-injection",
            "表2 注射剂适应证",
            [
                ["药物", "GERD"],
                ["药物甲", "+"],
                ["药物乙", ""],
                ["药物丙", "+"],
            ],
        )
        load_ir.return_value = _loaded(_table_only_ir(oral, injection))

        result = resolve_structural_question(
            object(),
            self.context,
            "根据表1和表2，哪些药物的口服剂和注射剂都标注适用于GERD？",
        )

        self.assertEqual("answered", result["answer_status"])
        self.assertIn("同时满足", result["answer_text"])
        self.assertIn("药物甲", result["answer_text"])
        self.assertIn("药物丙", result["answer_text"])
        self.assertNotIn("药物乙", result["answer_text"])
        self.assertEqual({"table-oral", "table-injection"}, {
            item["table_id"] for item in result["raw_block_matches"]
        })

    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_cell_markers_resolve_to_matching_table_footnotes(self, load_ir) -> None:
        cases = [
            ("$+^*$", "*", "包括预防性使用"),
            ("$+^{**}$", "**", "参考附录二"),
            ("+†", "†", "仅限成人患者"),
        ]
        for cell_value, marker, explanation in cases:
            with self.subTest(marker=marker):
                table = _matrix_table(
                    "table-footnote",
                    "表9 通用适应证",
                    [
                        ["项目", "适应证乙"],
                        ["药物甲", cell_value],
                    ],
                    footnote=[f"备注：{marker}{explanation}"],
                )
                load_ir.return_value = _loaded(_table_only_ir(table))

                result = resolve_structural_question(
                    object(), self.context, "表9中，药物甲在适应证乙一栏的脚注标记表示什么？",
                )

                self.assertEqual("answered", result["answer_status"])
                self.assertIn(f"标记“{marker}”表示：{explanation}", result["answer_text"])
                self.assertEqual("table_footnote", result["raw_block_matches"][0]["claim_kind"])
                self.assertIn(f"{marker}{explanation}", result["raw_block_matches"][0]["quote_text"])
                validated = validate_structural_source(
                    object(),
                    source=result["raw_block_matches"][0],
                    document_contexts=[self.context],
                )
                self.assertEqual("已校验结构证据", validated["trust_label"])

    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_column_header_alpha_marker_resolves_its_table_note(self, load_ir) -> None:
        table = _matrix_table(
            "table-header-note",
            "表9 通用适应证",
            [["药物", "GERD $^{a}$"], ["药物甲", "+"]],
            footnote=["^{a}GERD：胃食管反流病"],
        )
        load_ir.return_value = _loaded(_table_only_ir(table))

        result = resolve_structural_question(
            object(),
            self.context,
            "表9中药物甲在GERD一栏的脚注标记表示什么？",
        )

        self.assertEqual("answered", result["answer_status"])
        self.assertIn("标记“a”表示：GERD：胃食管反流病", result["answer_text"])
        self.assertEqual("table_footnote", result["raw_block_matches"][0]["claim_kind"])

    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_top_left_axis_header_is_not_executed_as_a_data_column(self, load_ir) -> None:
        table = _matrix_table(
            "table-metabolism",
            "表3 代谢途径",
            [
                ["代谢途径", "药物甲", "药物乙"],
                ["主要", "CYP2C19", "CYP3A4"],
                ["次要", "CYP3A4", "CYP2C19"],
            ],
        )
        load_ir.return_value = _loaded(_table_only_ir(table))

        result = resolve_structural_question(
            object(), self.context, "表3中，药物乙的主要和次要代谢途径分别是什么？",
        )

        self.assertEqual("answered", result["answer_status"])
        self.assertIn("主要 × 药物乙 = CYP3A4", result["answer_text"])
        self.assertIn("次要 × 药物乙 = CYP2C19", result["answer_text"])
        self.assertNotIn("× 代谢途径", result["answer_text"])
        self.assertEqual(2, len(result["raw_block_matches"]))

    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_same_table_and_question_returns_set_intersection(self, load_ir) -> None:
        load_ir.return_value = _loaded(_table_ir())

        result = resolve_structural_question(
            object(),
            self.context,
            "表1-1中，哪些药物同时在GERD和NSAIDs相关性溃疡列有明确标示？",
        )

        self.assertEqual("answered", result["answer_status"])
        self.assertIn("同时在GERD、NSAIDs相关性溃疡列", result["answer_text"])
        self.assertIn("奥美拉唑", result["answer_text"])
        self.assertNotIn("兰索拉唑", result["answer_text"])
        self.assertEqual({"GERD", "NSAIDs相关性溃疡"}, {
            item["quote_text"].split("\n列：", 1)[1].split("\n", 1)[0]
            for item in result["raw_block_matches"]
        })

    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_cross_table_and_question_intersects_normalized_row_identities(self, load_ir) -> None:
        oral = _matrix_table(
            "table-oral",
            "表1 口服剂适应证",
            [
                ["药物", "GERD"],
                ["药物甲", "+"],
                ["药物乙", "+"],
                ["药物丙", "+"],
            ],
        )
        injection = _matrix_table(
            "table-injection",
            "表2 注射剂适应证",
            [
                ["药物", "GERD"],
                ["药物甲", "+"],
                ["药物乙", ""],
                ["药物丙", "+"],
            ],
        )
        load_ir.return_value = _loaded(_table_only_ir(oral, injection))

        result = resolve_structural_question(
            object(),
            self.context,
            "根据表1和表2，哪些药物的口服剂和注射剂都标注适用于GERD？",
        )

        self.assertEqual("answered", result["answer_status"])
        self.assertIn("同时满足", result["answer_text"])
        self.assertIn("药物甲", result["answer_text"])
        self.assertIn("药物丙", result["answer_text"])
        self.assertNotIn("药物乙", result["answer_text"])
        self.assertEqual({"table-oral", "table-injection"}, {
            item["table_id"] for item in result["raw_block_matches"]
        })

    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_cell_markers_resolve_to_matching_table_footnotes(self, load_ir) -> None:
        cases = [
            ("$+^*$", "*", "包括预防性使用"),
            ("$+^{**}$", "**", "参考附录二"),
            ("+†", "†", "仅限成人患者"),
        ]
        for cell_value, marker, explanation in cases:
            with self.subTest(marker=marker):
                table = _matrix_table(
                    "table-footnote",
                    "表9 通用适应证",
                    [
                        ["项目", "适应证乙"],
                        ["药物甲", cell_value],
                    ],
                    footnote=[f"备注：{marker}{explanation}"],
                )
                load_ir.return_value = _loaded(_table_only_ir(table))

                result = resolve_structural_question(
                    object(), self.context, "表9中，药物甲在适应证乙一栏的脚注标记表示什么？",
                )

                self.assertEqual("answered", result["answer_status"])
                self.assertIn(f"标记“{marker}”表示：{explanation}", result["answer_text"])
                self.assertEqual("table_footnote", result["raw_block_matches"][0]["claim_kind"])
                self.assertIn(f"{marker}{explanation}", result["raw_block_matches"][0]["quote_text"])
                validated = validate_structural_source(
                    object(),
                    source=result["raw_block_matches"][0],
                    document_contexts=[self.context],
                )
                self.assertEqual("已校验结构证据", validated["trust_label"])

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
        ir = _flow_ir()
        load_ir.return_value = _loaded(ir)
        fetch_reviews.return_value = [{
            "review_id": "review-1",
            "figure_id": "fig-1",
            "graph_hash": ir["figures"][0]["graph_hash"],
            "decision": "accepted",
            "reviewer_user_id": "admin-1",
            "reviewed_at": "2026-08-14T00:00:00Z",
        }]
        result = resolve_structural_question(object(), self.context, "流程图中量表评估下一步走哪个分支？")
        self.assertEqual(result["answer_status"], "answered")
        self.assertIn("阳性 → 客观检查", result["answer_text"])
        self.assertEqual(result["raw_block_matches"][0]["edge_id"], "e1")
        wrapped = wrap_structural_answer_result(
            result,
            exact_document_scope=self._receipt_scope(),
        )
        self.assertTrue(wrapped["complete"])
        self.assertEqual(wrapped["kind"], "flow")
        self.assertEqual(
            wrapped["receipt"]["predicate"]["operation"],
            "accepted_graph_outgoing_edges",
        )

    @patch("app.services.document_structural_qa_adapter._load_active_structural_artifacts")
    @patch("app.services.document_structural_qa_adapter.fetch_all")
    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_v3_flow_entry_publishes_unified_accepted_graph_result(
        self,
        load_ir,
        fetch_reviews,
        load_active,
    ) -> None:
        ir = _flow_ir()
        load_ir.return_value = _loaded(ir)
        fetch_reviews.return_value = [{
            "review_id": "review-1",
            "figure_id": "fig-1",
            "graph_hash": ir["figures"][0]["graph_hash"],
            "decision": "accepted",
            "reviewer_user_id": "admin-1",
            "reviewed_at": "2026-08-14T00:00:00Z",
        }]
        load_active.return_value = (
            {"exact_document_scope": self._receipt_scope()},
            None,
        )
        answer = resolve_structural_question_v3(
            object(),
            self.context,
            "流程图中量表评估下一步走哪个分支？",
        )
        self.assertEqual(answer["answer_status"], "answered")
        self.assertTrue(answer["structural_result"]["complete"])
        self.assertEqual(answer["structural_receipt"]["traversal_kind"], "flow")

    @patch("app.services.document_structural_qa_adapter.fetch_all")
    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_natural_first_step_question_executes_accepted_flow_root(self, load_ir, fetch_reviews) -> None:
        ir = _laryngopharyngeal_reflux_flow_ir()
        load_ir.return_value = _loaded(ir)
        fetch_reviews.return_value = [{
            "review_id": "review-1", "figure_id": "fig-1", "graph_hash": ir["figures"][0]["graph_hash"],
            "decision": "accepted", "reviewer_user_id": "admin-1", "reviewed_at": "2026-08-14T00:00:00Z",
        }]

        result = resolve_structural_question(
            object(),
            self.context,
            "咽喉反流相关症状患者就诊后，诊疗流程的第一步是什么？",
        )

        self.assertEqual("answered", result["answer_status"])
        self.assertIn("咽喉反流相关症状就诊,排除器质性疾病", result["answer_text"])
        self.assertEqual("figure_root", result["raw_block_matches"][0]["unit_kind"])
        self.assertEqual("n1", result["raw_block_matches"][0]["root_node_id"])
        validated = validate_structural_source(
            object(),
            source=result["raw_block_matches"][0],
            document_contexts=[self.context],
        )
        self.assertEqual("已校验结构证据", validated["trust_label"])

    @patch("app.services.document_structural_qa_adapter.fetch_all")
    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_disease_topic_in_non_root_node_does_not_hijack_root_questions(self, load_ir, fetch_reviews) -> None:
        ir = _laryngopharyngeal_reflux_flow_ir()
        load_ir.return_value = _loaded(ir)
        fetch_reviews.return_value = [{
            "review_id": "review-1", "figure_id": "fig-1", "graph_hash": ir["figures"][0]["graph_hash"],
            "decision": "accepted", "reviewer_user_id": "admin-1", "reviewed_at": "2026-08-14T00:00:00Z",
        }]

        questions = [
            "咽喉反流性疾病诊疗流程图的起始步骤是什么？",
            "咽喉反流性疾病的诊疗流程第一步是什么？",
            "咽喉反流性疾病诊疗流程从哪里开始？",
            "咽喉反流性疾病临床路径的起始节点是什么？",
            "这张咽喉反流性疾病流程图的第一步是什么？",
        ]
        for question in questions:
            with self.subTest(question=question):
                result = resolve_structural_question(object(), self.context, question)
                self.assertEqual("answered", result["answer_status"])
                self.assertIn("咽喉反流相关症状就诊,排除器质性疾病", result["answer_text"])
                self.assertEqual("figure_root", result["raw_block_matches"][0]["unit_kind"])

    @patch("app.services.document_structural_qa_adapter.fetch_all")
    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_flow_scope_boundary_does_not_depend_on_source_title(self, load_ir, fetch_reviews) -> None:
        for source_title in (None, "", "咽喉反流.pdf", "LPRD诊治共识.pdf", "1.pdf", "扫描件.pdf"):
            with self.subTest(source_title=source_title):
                ir = _laryngopharyngeal_reflux_flow_ir()
                ir["source_title"] = source_title
                load_ir.return_value = _loaded(ir)
                fetch_reviews.return_value = [{
                    "review_id": "review-1", "figure_id": "fig-1", "graph_hash": ir["figures"][0]["graph_hash"],
                    "decision": "accepted", "reviewer_user_id": "admin-1", "reviewed_at": "2026-08-14T00:00:00Z",
                }]

                root = resolve_structural_question(
                    object(), self.context, "咽喉反流性疾病诊疗流程图的起始步骤是什么？",
                )
                next_step = resolve_structural_question(
                    object(), self.context, "咽喉反流性疾病诊疗流程中，客观检查之后的下一步是什么？",
                )

                self.assertEqual("figure_root", root["raw_block_matches"][0]["unit_kind"])
                self.assertIn("咽喉反流相关症状就诊,排除器质性疾病", root["answer_text"])
                self.assertIn("异常", next_step["answer_text"])
                self.assertNotIn("量表评估", next_step["answer_text"])

    @patch("app.services.document_structural_qa_adapter.fetch_all")
    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_natural_comparator_question_matches_symbolic_flow_node(self, load_ir, fetch_reviews) -> None:
        ir = _laryngopharyngeal_reflux_flow_ir()
        load_ir.return_value = _loaded(ir)
        fetch_reviews.return_value = [{
            "review_id": "review-1", "figure_id": "fig-1", "graph_hash": ir["figures"][0]["graph_hash"],
            "decision": "accepted", "reviewer_user_id": "admin-1", "reviewed_at": "2026-08-14T00:00:00Z",
        }]

        result = resolve_structural_question(
            object(),
            self.context,
            "RSI 大于 13 分和/或 RFS 大于 7 分时，下一步应该做什么？",
        )

        self.assertEqual("answered", result["answer_status"])
        self.assertIn("客观检查", result["answer_text"])
        self.assertIn("试验性治疗", result["answer_text"])
        self.assertEqual(["e3", "e4"], [item["edge_id"] for item in result["raw_block_matches"]])

    @patch("app.services.document_structural_qa_adapter.fetch_all")
    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_explicit_flow_comparator_mismatch_never_uses_lcs_fallback(self, load_ir, fetch_reviews) -> None:
        ir = _laryngopharyngeal_reflux_flow_ir()
        load_ir.return_value = _loaded(ir)
        fetch_reviews.return_value = [{
            "review_id": "review-1", "figure_id": "fig-1", "graph_hash": ir["figures"][0]["graph_hash"],
            "decision": "accepted", "reviewer_user_id": "admin-1", "reviewed_at": "2026-08-14T00:00:00Z",
        }]

        for question in (
            "流程图中，RSI 大于等于13分和/或 RFS 大于等于7分的下一步是什么？",
            "流程图中，RSI 不小于13分和 RFS 不小于7分的下一步是什么？",
            "临床路径中，RSI 至少13分和 RFS 至少7分的下一步是什么？",
        ):
            with self.subTest(question=question):
                result = resolve_structural_question(object(), self.context, question)
                self.assertEqual("needs_clarification", result["answer_status"])
                self.assertEqual("flow_node_ambiguous", result["missing_information"])
                self.assertNotIn("客观检查", result["answer_markdown"])
                self.assertNotIn("鉴别诊断", result["answer_markdown"])

    @patch("app.services.document_structural_qa_adapter.fetch_all")
    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_start_word_does_not_hijack_an_explicit_next_step_question(self, load_ir, fetch_reviews) -> None:
        ir = _laryngopharyngeal_reflux_flow_ir()
        load_ir.return_value = _loaded(ir)
        fetch_reviews.return_value = [{
            "review_id": "review-1", "figure_id": "fig-1", "graph_hash": ir["figures"][0]["graph_hash"],
            "decision": "accepted", "reviewer_user_id": "admin-1", "reviewed_at": "2026-08-14T00:00:00Z",
        }]

        result = resolve_structural_question(
            object(),
            self.context,
            "流程图中，从 RSI >13分和/或RFS >7分这个节点开始，下一步做什么？",
        )

        self.assertEqual("answered", result["answer_status"])
        self.assertIn("客观检查", result["answer_text"])
        self.assertNotIn("起始步骤", result["answer_text"])

    @patch("app.services.document_structural_qa_adapter.fetch_all")
    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_node_anchored_first_step_question_does_not_return_graph_root(self, load_ir, fetch_reviews) -> None:
        ir = _laryngopharyngeal_reflux_flow_ir()
        load_ir.return_value = _loaded(ir)
        fetch_reviews.return_value = [{
            "review_id": "review-1", "figure_id": "fig-1", "graph_hash": ir["figures"][0]["graph_hash"],
            "decision": "accepted", "reviewer_user_id": "admin-1", "reviewed_at": "2026-08-14T00:00:00Z",
        }]

        result = resolve_structural_question(
            object(),
            self.context,
            "流程图中 RSI >13分和/或RFS >7分 的第一步是什么？",
        )

        self.assertEqual("answered", result["answer_status"])
        self.assertIn("客观检查", result["answer_text"])
        self.assertIn("试验性治疗", result["answer_text"])
        self.assertNotIn("起始步骤", result["answer_text"])

    @patch("app.services.document_structural_qa_adapter.fetch_all")
    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_pre_scope_node_anchor_never_returns_graph_root(self, load_ir, fetch_reviews) -> None:
        ir = _laryngopharyngeal_reflux_flow_ir()
        load_ir.return_value = _loaded(ir)
        fetch_reviews.return_value = [{
            "review_id": "review-1", "figure_id": "fig-1", "graph_hash": ir["figures"][0]["graph_hash"],
            "decision": "accepted", "reviewer_user_id": "admin-1", "reviewed_at": "2026-08-14T00:00:00Z",
        }]

        questions = [
            "客观检查在咽喉反流性疾病诊疗流程图中的第一步是什么？",
            "咽喉反流性疾病患者，生活习惯改善在诊疗流程中的起始步骤是什么？",
            "咽喉反流性疾病，进一步评估在临床路径中的第一步是什么？",
        ]
        for question in questions:
            with self.subTest(question=question):
                result = resolve_structural_question(object(), self.context, question)
                self.assertEqual("needs_clarification", result["answer_status"])
                self.assertNotIn("起始步骤：", result["answer_markdown"])

    @patch("app.services.document_structural_qa_adapter.fetch_all")
    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_partial_long_node_anchors_never_fall_back_to_graph_root(self, load_ir, fetch_reviews) -> None:
        ir = _laryngopharyngeal_reflux_flow_ir()
        load_ir.return_value = _loaded(ir)
        fetch_reviews.return_value = [{
            "review_id": "review-1", "figure_id": "fig-1", "graph_hash": ir["figures"][0]["graph_hash"],
            "decision": "accepted", "reviewer_user_id": "admin-1", "reviewed_at": "2026-08-14T00:00:00Z",
        }]

        cases = [
            ("临床路径中，量表评估后的第一步是什么？", "RSI >13分"),
            ("诊疗流程中，试验性治疗8~12周后的第一步是什么？", "症状未改善"),
            ("流程图中，生活习惯改善的下一步是什么？", "症状未改善"),
            ("诊疗流程中，生活习惯改善、PPI或P-CAB的下一步是什么？", "症状改善"),
        ]
        for question, expected in cases:
            with self.subTest(question=question):
                result = resolve_structural_question(object(), self.context, question)
                self.assertEqual("answered", result["answer_status"])
                self.assertIn(expected, result["answer_text"])
                self.assertNotIn("起始步骤", result["answer_text"])

    @patch("app.services.document_structural_qa_adapter.fetch_all")
    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_next_step_synonym_without_deictic_words_still_binds_node(self, load_ir, fetch_reviews) -> None:
        ir = _laryngopharyngeal_reflux_flow_ir()
        load_ir.return_value = _loaded(ir)
        fetch_reviews.return_value = [{
            "review_id": "review-1", "figure_id": "fig-1", "graph_hash": ir["figures"][0]["graph_hash"],
            "decision": "accepted", "reviewer_user_id": "admin-1", "reviewed_at": "2026-08-14T00:00:00Z",
        }]

        cases = [
            ("诊疗流程中，客观检查的下一步是什么？", "异常"),
            ("临床路径中，量表评估的后续是什么？", "RSI >13分"),
            ("诊疗流程中，进一步评估的下一步是什么？", "正常"),
            ("咽喉反流性疾病诊疗流程中，客观检查的下一步是什么？", "异常"),
            ("咽喉反流性疾病诊疗流程中，进一步评估的下一步是什么？", "正常"),
        ]
        for question, expected in cases:
            with self.subTest(question=question):
                result = resolve_structural_question(object(), self.context, question)
                self.assertEqual("answered", result["answer_status"])
                self.assertIn(expected, result["answer_text"])

    @patch("app.services.document_structural_qa_adapter.fetch_all")
    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_generic_flow_words_do_not_bind_an_unrelated_single_graph(self, load_ir, fetch_reviews) -> None:
        ir = _flow_ir()
        ir["figure_nodes"] = [
            {"figure_id": "fig-1", "node_id": "n1", "text": "胃食管反流病初诊,评估诊疗流程"},
            {"figure_id": "fig-1", "node_id": "n2", "text": "抑酸治疗"},
        ]
        ir["figure_edges"] = [{
            "figure_id": "fig-1", "edge_id": "e1", "from_node_id": "n1", "to_node_id": "n2", "condition_label": "",
        }]
        ir["figures"][0]["graph_hash"] = validate_figure_graph(
            ir["figures"][0], ir["figure_nodes"], ir["figure_edges"],
        )["graph_hash"]
        load_ir.return_value = _loaded(ir)
        fetch_reviews.return_value = [{
            "review_id": "review-1", "figure_id": "fig-1", "graph_hash": ir["figures"][0]["graph_hash"],
            "decision": "accepted", "reviewer_user_id": "admin-1", "reviewed_at": "2026-08-14T00:00:00Z",
        }]

        result = resolve_structural_question(
            object(),
            self.context,
            "咽喉反流相关症状患者就诊后，诊疗流程的第一步是什么？",
        )

        self.assertEqual("flow_root_ambiguous", result["missing_information"])
        self.assertNotIn("胃食管反流病初诊", result["answer_markdown"])

    @patch("app.services.document_structural_qa_adapter.fetch_all")
    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_generic_visit_words_do_not_bind_an_unrelated_single_graph(self, load_ir, fetch_reviews) -> None:
        ir = _flow_ir()
        ir["figure_nodes"] = [
            {"figure_id": "fig-1", "node_id": "n1", "text": "高血压诊疗流程,患者就诊"},
            {"figure_id": "fig-1", "node_id": "n2", "text": "急性胰腺炎患者就诊后处理"},
        ]
        ir["figure_edges"] = [{
            "figure_id": "fig-1", "edge_id": "e1", "from_node_id": "n1", "to_node_id": "n2", "condition_label": "",
        }]
        ir["figures"][0]["graph_hash"] = validate_figure_graph(
            ir["figures"][0], ir["figure_nodes"], ir["figure_edges"],
        )["graph_hash"]
        load_ir.return_value = _loaded(ir)
        fetch_reviews.return_value = [{
            "review_id": "review-1", "figure_id": "fig-1", "graph_hash": ir["figures"][0]["graph_hash"],
            "decision": "accepted", "reviewer_user_id": "admin-1", "reviewed_at": "2026-08-14T00:00:00Z",
        }]

        result = resolve_structural_question(
            object(), self.context, "咽喉反流相关症状患者就诊后，诊疗流程的第一步是什么？",
        )

        self.assertEqual("flow_root_ambiguous", result["missing_information"])
        self.assertNotIn("高血压", result["answer_markdown"])

    @patch("app.services.document_structural_qa_adapter.fetch_all")
    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_exact_generic_node_does_not_override_conflicting_disease_context(self, load_ir, fetch_reviews) -> None:
        ir = _flow_ir()
        ir["figure_nodes"] = [
            {"figure_id": "fig-1", "node_id": "n1", "text": "抑酸治疗"},
            {"figure_id": "fig-1", "node_id": "n2", "text": "手术治疗"},
        ]
        ir["figure_edges"] = [{
            "figure_id": "fig-1", "edge_id": "e1", "from_node_id": "n1", "to_node_id": "n2", "condition_label": "",
        }]
        ir["figures"][0]["graph_hash"] = validate_figure_graph(
            ir["figures"][0], ir["figure_nodes"], ir["figure_edges"],
        )["graph_hash"]
        load_ir.return_value = _loaded(ir)
        fetch_reviews.return_value = [{
            "review_id": "review-1", "figure_id": "fig-1", "graph_hash": ir["figures"][0]["graph_hash"],
            "decision": "accepted", "reviewer_user_id": "admin-1", "reviewed_at": "2026-08-14T00:00:00Z",
        }]

        result = resolve_structural_question(
            object(), self.context, "咽喉反流患者抑酸治疗的下一步是什么？",
        )

        self.assertEqual("flow_node_ambiguous", result["missing_information"])
        self.assertNotIn("手术治疗", result["answer_markdown"])

    @patch("app.services.document_structural_qa_adapter.fetch_all")
    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_page_nineteen_does_not_bind_page_nine_graph(self, load_ir, fetch_reviews) -> None:
        ir = _flow_ir()
        load_ir.return_value = _loaded(ir)
        fetch_reviews.return_value = [{
            "review_id": "review-1", "figure_id": "fig-1", "graph_hash": ir["figures"][0]["graph_hash"],
            "decision": "accepted", "reviewer_user_id": "admin-1", "reviewed_at": "2026-08-14T00:00:00Z",
        }]

        result = resolve_structural_question(object(), self.context, "第19页流程图的第一步是什么？")

        self.assertEqual("flow_root_ambiguous", result["missing_information"])

    @patch("app.services.document_structural_qa_adapter.fetch_all")
    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_root_question_never_skips_a_relevant_multi_root_graph(self, load_ir, fetch_reviews) -> None:
        ir = _laryngopharyngeal_reflux_flow_ir()
        ir["figure_nodes"].append({
            "figure_id": "fig-1", "node_id": "legend-1", "text": "注：RSI为反流症状指数量表",
        })
        ir["figures"][0]["graph_hash"] = validate_figure_graph(
            ir["figures"][0],
            [node for node in ir["figure_nodes"] if node["figure_id"] == "fig-1"],
            [edge for edge in ir["figure_edges"] if edge["figure_id"] == "fig-1"],
        )["graph_hash"]
        other_figure = {
            "figure_id": "fig-2", "page_no": 12, "bbox": [100, 100, 900, 900],
            "graph_extraction_status": "structured", "graph_hash": "",
        }
        other_nodes = [
            {"figure_id": "fig-2", "node_id": "g1", "text": "胃食管反流病初诊"},
            {"figure_id": "fig-2", "node_id": "g2", "text": "抑酸治疗"},
        ]
        other_edges = [{
            "figure_id": "fig-2", "edge_id": "ge1", "from_node_id": "g1", "to_node_id": "g2", "condition_label": "",
        }]
        other_figure["graph_hash"] = validate_figure_graph(other_figure, other_nodes, other_edges)["graph_hash"]
        ir["figures"].append(other_figure)
        ir["figure_nodes"].extend(other_nodes)
        ir["figure_edges"].extend(other_edges)
        load_ir.return_value = _loaded(ir)
        fetch_reviews.return_value = [
            {
                "review_id": "review-1", "figure_id": "fig-1", "graph_hash": ir["figures"][0]["graph_hash"],
                "decision": "accepted", "reviewer_user_id": "admin-1", "reviewed_at": "2026-08-14T00:00:00Z",
            },
            {
                "review_id": "review-2", "figure_id": "fig-2", "graph_hash": other_figure["graph_hash"],
                "decision": "accepted", "reviewer_user_id": "admin-1", "reviewed_at": "2026-08-14T00:00:00Z",
            },
        ]

        result = resolve_structural_question(
            object(),
            self.context,
            "咽喉反流相关症状患者就诊后，诊疗流程的第一步是什么？",
        )

        self.assertEqual("flow_root_ambiguous", result["missing_information"])
        self.assertNotIn("胃食管反流病初诊", result["answer_markdown"])

    @patch("app.services.document_structural_qa_adapter.fetch_all")
    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_greater_than_question_does_not_match_greater_or_equal_node(self, load_ir, fetch_reviews) -> None:
        ir = _laryngopharyngeal_reflux_flow_ir()
        ir["figure_nodes"][2]["text"] = "RSI≥13分和/或RFS≥7分"
        ir["figures"][0]["graph_hash"] = validate_figure_graph(
            ir["figures"][0], ir["figure_nodes"], ir["figure_edges"],
        )["graph_hash"]
        load_ir.return_value = _loaded(ir)
        fetch_reviews.return_value = [{
            "review_id": "review-1", "figure_id": "fig-1", "graph_hash": ir["figures"][0]["graph_hash"],
            "decision": "accepted", "reviewer_user_id": "admin-1", "reviewed_at": "2026-08-14T00:00:00Z",
        }]

        result = resolve_structural_question(
            object(), self.context, "流程图中，RSI 大于 13 分和/或 RFS 大于 7 分时，下一步应该做什么？",
        )

        self.assertEqual("needs_clarification", result["answer_status"])
        self.assertEqual("flow_node_ambiguous", result["missing_information"])

    @patch("app.services.document_structural_qa_adapter.fetch_all")
    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_unsupported_graph_stays_unavailable_even_with_accepted_review(self, load_ir, fetch_reviews) -> None:
        ir = _flow_ir()
        ir["figures"][0]["graph_extraction_status"] = "unsupported"
        load_ir.return_value = _loaded(ir)
        fetch_reviews.return_value = [{
            "review_id": "review-1", "figure_id": "fig-1", "graph_hash": ir["figures"][0]["graph_hash"],
            "decision": "accepted", "reviewer_user_id": "admin-1", "reviewed_at": "2026-08-14T00:00:00Z",
        }]

        result = resolve_structural_question(object(), self.context, "流程图中量表评估下一步是什么？")

        self.assertEqual("figure_structure_unavailable", result["missing_information"])

    @patch("app.services.document_structural_qa_adapter.fetch_all")
    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_manual_repair_embedded_receipt_enables_flow_without_separate_review_row(self, load_ir, fetch_reviews) -> None:
        ir = _flow_ir()
        graph_hash = ir["figures"][0]["graph_hash"]
        ir["figures"][0]["structure_review"] = {
            "review_id": "repair-1",
            "graph_hash": graph_hash,
            "decision": "accepted",
            "reviewer_user_id": "admin-1",
            "reviewed_at": "2026-08-21T00:00:00Z",
        }
        load_ir.return_value = _loaded(ir)
        fetch_reviews.return_value = []

        result = resolve_structural_question(object(), self.context, "流程图中量表评估下一步是什么？")

        self.assertEqual("answered", result["answer_status"])

    @patch("app.services.document_structural_qa_adapter.fetch_all")
    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_persisted_rejection_overrides_manual_repair_embedded_receipt(self, load_ir, fetch_reviews) -> None:
        ir = _flow_ir()
        graph_hash = ir["figures"][0]["graph_hash"]
        ir["figures"][0]["structure_review"] = {
            "review_id": "repair-1",
            "graph_hash": graph_hash,
            "decision": "accepted",
            "reviewer_user_id": "admin-1",
            "reviewed_at": "2026-08-21T00:00:00Z",
        }
        load_ir.return_value = _loaded(ir)
        fetch_reviews.return_value = [{
            "review_id": "review-reject", "figure_id": "fig-1", "graph_hash": graph_hash,
            "decision": "rejected", "reviewer_user_id": "admin-2", "reviewed_at": "2026-08-21T01:00:00Z",
        }]

        result = resolve_structural_question(object(), self.context, "流程图中量表评估下一步是什么？")

        self.assertEqual("figure_structure_unavailable", result["missing_information"])

    @patch("app.services.document_structural_qa_adapter.fetch_all")
    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_review_query_failure_never_falls_back_to_embedded_acceptance(self, load_ir, fetch_reviews) -> None:
        ir = _flow_ir()
        graph_hash = ir["figures"][0]["graph_hash"]
        ir["figures"][0]["structure_review"] = {
            "review_id": "repair-1",
            "graph_hash": graph_hash,
            "decision": "accepted",
            "reviewer_user_id": "admin-1",
            "reviewed_at": "2026-08-21T00:00:00Z",
        }
        load_ir.return_value = _loaded(ir)
        fetch_reviews.side_effect = RuntimeError("review store unavailable")

        result = resolve_structural_question(object(), self.context, "流程图中量表评估下一步是什么？")

        self.assertEqual("figure_review_state_unavailable", result["missing_information"])

    @patch("app.services.document_structural_qa_adapter.fetch_all")
    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_embedded_repair_acceptance_cannot_cross_into_a_new_parse_run(self, load_ir, fetch_reviews) -> None:
        ir = _flow_ir()
        graph_hash = ir["figures"][0]["graph_hash"]
        ir["parse_run_id"] = "parse-2"
        ir["figures"][0]["parse_run_id"] = "parse-2"
        ir["figures"][0]["structure_review"] = {
            "review_id": "repair-1",
            "graph_hash": graph_hash,
            "decision": "accepted",
            "reviewer_user_id": "admin-1",
            "reviewed_at": "2026-08-21T00:00:00Z",
            "parse_run_id": "parse-1",
        }
        load_ir.return_value = _loaded(ir)
        fetch_reviews.return_value = []

        result = resolve_structural_question(
            object(),
            {**self.context, "parse_run_id": "parse-2"},
            "流程图中量表评估下一步是什么？",
        )

        self.assertEqual("figure_structure_unavailable", result["missing_information"])

    @patch("app.services.document_structural_qa_adapter.fetch_all")
    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_accepted_needs_review_graph_executes_only_after_exact_review(self, load_ir, fetch_reviews) -> None:
        ir = _flow_ir()
        ir["figures"][0]["graph_extraction_status"] = "needs_human_review"
        load_ir.return_value = _loaded(ir)
        fetch_reviews.return_value = [{
            "review_id": "review-1",
            "figure_id": "fig-1",
            "graph_hash": ir["figures"][0]["graph_hash"],
            "decision": "accepted",
            "reviewer_user_id": "admin-1",
            "reviewed_at": "2026-08-14T00:00:00Z",
        }]

        result = resolve_structural_question(
            object(),
            self.context,
            "流程图中量表评估下一步走哪个分支？",
        )

        self.assertEqual("answered", result["answer_status"])
        validated = validate_structural_source(
            object(),
            source=result["raw_block_matches"][0],
            document_contexts=[self.context],
        )
        self.assertEqual("已校验结构证据", validated["trust_label"])

    @patch("app.services.document_structural_qa_adapter.fetch_all")
    @patch("app.services.document_structural_qa_adapter.load_document_ir")
    def test_flow_path_uses_question_order_not_ir_order(self, load_ir, fetch_reviews) -> None:
        ir = _flow_ir()
        load_ir.return_value = _loaded(ir)
        fetch_reviews.return_value = [{
            "review_id": "review-1", "figure_id": "fig-1", "graph_hash": ir["figures"][0]["graph_hash"],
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
