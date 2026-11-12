from __future__ import annotations

import unittest

from app.services.document_structure_serialization_service import (
    linearize_figure_edge,
    linearize_figure_graph,
    render_figure_mermaid,
    render_table_html,
)


class DocumentStructureSerializationTests(unittest.TestCase):
    def test_blank_node_labels_are_readable_without_losing_paths(self) -> None:
        figure = {"figure_id": "f1"}
        kinds = ("start", "terminal", "decision", "process", "annotation", "unknown")
        for kind in kinds:
            for text in ("", " \t\n"):
                with self.subTest(kind=kind, text=text):
                    nodes = [
                        {"figure_id": "f1", "node_id": "a", "node_kind": kind, "text": text},
                        {"figure_id": "f1", "node_id": "b", "node_kind": "process", "text": "下一步"},
                    ]
                    edges = [
                        {"figure_id": "f1", "from_node_id": "a", "to_node_id": "b", "condition_label": "分支"},
                        {"figure_id": "f1", "from_node_id": "b", "to_node_id": "a", "condition_label": ""},
                    ]
                    mermaid = render_figure_mermaid(figure, nodes, edges)
                    if kind in {"start", "terminal"}:
                        self.assertIn('n1(["（文字缺失）"])', mermaid)
                    elif kind == "decision":
                        self.assertIn('n1{"（文字缺失）"}', mermaid)
                    else:
                        self.assertIn('n1["（文字缺失）"]', mermaid)
                    self.assertIn("n1 -->|分支| n2", mermaid)
                    self.assertIn("n2 --> n1", mermaid)
                    self.assertEqual(linearize_figure_graph(figure, nodes, edges), [
                        "流程图路径：从“（文字缺失）”在“分支”条件下进入“下一步”。",
                        "流程图路径：从“下一步”进入“（文字缺失）”。",
                    ])
                    self.assertEqual(nodes[0]["text"], text)

    def test_table_html_preserves_spans_and_escapes_source_text(self) -> None:
        table = {
            "table_id": "t1",
            "caption": ["表1 A<B"],
            "footnote": ["注：空腹≥8 h"],
            "row_count": 3,
            "column_count": 2,
        }
        cells = [
            {"table_id": "t1", "row_index": 1, "column_index": 1, "text": "诊断", "is_header": True},
            {"table_id": "t1", "row_index": 1, "column_index": 2, "text": "阈值", "is_header": True},
            {"table_id": "t1", "row_index": 2, "column_index": 1, "text": "症状", "rowspan": 2},
            {"table_id": "t1", "row_index": 2, "column_index": 2, "text": "≥11.1 mmol/L"},
            {"table_id": "t1", "row_index": 3, "column_index": 2, "text": "≥7.0 mmol/L"},
        ]

        rendered = render_table_html(table, cells)

        self.assertIn("<caption>表1 A&lt;B</caption>", rendered)
        self.assertIn('<td rowspan="2">症状</td>', rendered)
        self.assertIn('<td colspan="2">注：空腹≥8 h</td>', rendered)

    def test_table_html_rejects_cells_that_would_be_silently_dropped(self) -> None:
        table = {"table_id": "t1", "row_count": 2, "column_count": 2}
        with self.assertRaisesRegex(ValueError, "table_html_cell_out_of_bounds"):
            render_table_html(
                table,
                [{"table_id": "t1", "row_index": 3, "column_index": 1, "text": "丢失"}],
            )
        with self.assertRaisesRegex(ValueError, "table_html_cell_overlap"):
            render_table_html(
                table,
                [
                    {"table_id": "t1", "row_index": 1, "column_index": 1, "rowspan": 2, "text": "A"},
                    {"table_id": "t1", "row_index": 2, "column_index": 1, "text": "B"},
                ],
            )

    def test_table_html_preserves_explicit_empty_review_state(self) -> None:
        self.assertEqual(
            render_table_html(
                {
                    "table_id": "t1",
                    "row_count": 0,
                    "column_count": 0,
                    "structure_status": "needs_human_review",
                },
                [],
            ),
            '<table data-structure-status="needs_human_review"></table>',
        )
        with self.assertRaisesRegex(ValueError, "table_html_dimensions_invalid"):
            render_table_html(
                {
                    "table_id": "t1",
                    "row_count": 0,
                    "column_count": 0,
                    "structure_status": "structured",
                },
                [],
            )

    def test_mermaid_and_natural_language_share_the_same_edges(self) -> None:
        figure = {"figure_id": "f1"}
        nodes = [
            {"figure_id": "f1", "node_id": "a", "node_kind": "decision", "text": "检验值异常?"},
            {"figure_id": "f1", "node_id": "b", "node_kind": "terminal", "text": "停药"},
        ]
        edges = [
            {"figure_id": "f1", "from_node_id": "a", "to_node_id": "b", "condition_label": "是"},
        ]

        mermaid = render_figure_mermaid(figure, nodes, edges)
        prose = linearize_figure_graph(figure, nodes, edges)

        self.assertIn('n1{"检验值异常?"}', mermaid)
        self.assertIn("n1 -->|是| n2", mermaid)
        self.assertEqual(prose, ["流程图路径：从“检验值异常?”在“是”条件下进入“停药”。"])

    def test_mermaid_escapes_pipe_and_each_edge_linearizes_by_identity(self) -> None:
        figure = {"figure_id": "f1"}
        nodes = [
            {"figure_id": "f1", "node_id": "a", "node_kind": "decision", "text": "A"},
            {"figure_id": "f1", "node_id": "b", "node_kind": "terminal", "text": "B"},
        ]
        invalid = {"figure_id": "f1", "edge_id": "bad", "from_node_id": "missing", "to_node_id": "b"}
        valid = {
            "figure_id": "f1",
            "edge_id": "good",
            "from_node_id": "a",
            "to_node_id": "b",
            "condition_label": "是|紧急",
        }

        self.assertEqual("", linearize_figure_edge(figure, nodes, invalid))
        self.assertIn("是|紧急", linearize_figure_edge(figure, nodes, valid))
        self.assertIn("-->|是&#124;紧急|", render_figure_mermaid(figure, nodes, [valid]))


if __name__ == "__main__":
    unittest.main()
