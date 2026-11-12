"""Deterministic display syntax plus embedding-friendly structure prose."""
from __future__ import annotations

import html
import re
from typing import Any


def render_table_html(table: dict[str, Any], cells: list[dict[str, Any]]) -> str:
    table_id = str(table.get("table_id") or "")
    row_count = int(table.get("row_count") or 0)
    column_count = int(table.get("column_count") or 0)
    if row_count < 1 or column_count < 1:
        structure_status = str(table.get("structure_status") or "")
        if (
            not [cell for cell in cells if str(cell.get("table_id") or "") == table_id]
            and structure_status in {"placeholder", "needs_human_review"}
        ):
            return f'<table data-structure-status="{structure_status}"></table>'
        raise ValueError("table_html_dimensions_invalid")
    origins = [cell for cell in cells if str(cell.get("table_id") or "") == table_id]
    by_row: dict[int, list[dict[str, Any]]] = {}
    occupied: set[tuple[int, int]] = set()
    for cell in origins:
        row_index = int(cell.get("row_index") or 0)
        column_index = int(cell.get("column_index") or 0)
        rowspan = max(1, int(cell.get("rowspan") or 1))
        colspan = max(1, int(cell.get("colspan") or 1))
        if (
            row_index < 1
            or column_index < 1
            or row_index + rowspan - 1 > row_count
            or column_index + colspan - 1 > column_count
        ):
            raise ValueError("table_html_cell_out_of_bounds")
        slots = {
            (row, column)
            for row in range(row_index, row_index + rowspan)
            for column in range(column_index, column_index + colspan)
        }
        if slots & occupied:
            raise ValueError("table_html_cell_overlap")
        occupied.update(slots)
        by_row.setdefault(row_index, []).append(cell)
    lines = ["<table>"]
    captions = [str(value).strip() for value in table.get("caption") or [] if str(value).strip()]
    if captions:
        lines.append(f"  <caption>{html.escape('；'.join(captions))}</caption>")
    for row_index in range(1, row_count + 1):
        lines.append("  <tr>")
        for cell in sorted(by_row.get(row_index, []), key=lambda item: int(item.get("column_index") or 0)):
            tag = "th" if bool(cell.get("is_header")) else "td"
            attrs = []
            rowspan = max(1, int(cell.get("rowspan") or 1))
            colspan = max(1, int(cell.get("colspan") or 1))
            if rowspan > 1:
                attrs.append(f'rowspan="{rowspan}"')
            if colspan > 1:
                attrs.append(f'colspan="{colspan}"')
            suffix = " " + " ".join(attrs) if attrs else ""
            lines.append(f"    <{tag}{suffix}>{html.escape(str(cell.get('text') or ''))}</{tag}>")
        lines.append("  </tr>")
    footnotes = [str(value).strip() for value in table.get("footnote") or [] if str(value).strip()]
    if footnotes:
        lines.append("  <tfoot>")
        lines.append(
            f'    <tr><td colspan="{column_count}">'
            f"{html.escape('；'.join(footnotes))}</td></tr>"
        )
        lines.append("  </tfoot>")
    lines.append("</table>")
    return "\n".join(lines)


def _mermaid_label(value: Any) -> str:
    text = re.sub(r"\s*\n\s*", "<br/>", str(value or "").strip())
    return text.replace("\\", "\\\\").replace('"', "&quot;").replace("|", "&#124;")


def render_figure_mermaid(
    figure: dict[str, Any],
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
) -> str:
    figure_id = str(figure.get("figure_id") or "")
    graph_nodes = [node for node in nodes if str(node.get("figure_id") or "") == figure_id]
    graph_edges = [edge for edge in edges if str(edge.get("figure_id") or "") == figure_id]
    alias_by_id = {str(node.get("node_id") or ""): f"n{index}" for index, node in enumerate(graph_nodes, start=1)}
    lines = ["flowchart TD"]
    for node in graph_nodes:
        alias = alias_by_id.get(str(node.get("node_id") or ""))
        if not alias:
            continue
        label = _mermaid_label(node.get("text")) or "（文字缺失）"
        kind = str(node.get("node_kind") or "")
        if kind in {"start", "terminal"}:
            lines.append(f'  {alias}(["{label}"])')
        elif kind == "decision":
            lines.append(f'  {alias}{{"{label}"}}')
        else:
            lines.append(f'  {alias}["{label}"]')
    for edge in graph_edges:
        source = alias_by_id.get(str(edge.get("from_node_id") or ""))
        target = alias_by_id.get(str(edge.get("to_node_id") or ""))
        if not source or not target:
            continue
        condition = _mermaid_label(edge.get("condition_label"))
        lines.append(f"  {source} -->|{condition}| {target}" if condition else f"  {source} --> {target}")
    return "\n".join(lines)


def _figure_node_text(figure: dict[str, Any], nodes: list[dict[str, Any]]) -> dict[str, str]:
    figure_id = str(figure.get("figure_id") or "")
    return {
        str(node.get("node_id") or ""): re.sub(r"\s+", " ", str(node.get("text") or "")).strip() or "（文字缺失）"
        for node in nodes
        if str(node.get("figure_id") or "") == figure_id
    }


def linearize_figure_edge(
    figure: dict[str, Any],
    nodes: list[dict[str, Any]],
    edge: dict[str, Any],
) -> str:
    figure_id = str(figure.get("figure_id") or "")
    if str(edge.get("figure_id") or "") != figure_id:
        return ""
    node_text = _figure_node_text(figure, nodes)
    source = node_text.get(str(edge.get("from_node_id") or ""), "")
    target = node_text.get(str(edge.get("to_node_id") or ""), "")
    if not source or not target:
        return ""
    condition = re.sub(r"\s+", " ", str(edge.get("condition_label") or "")).strip()
    if condition:
        return f"流程图路径：从“{source}”在“{condition}”条件下进入“{target}”。"
    return f"流程图路径：从“{source}”进入“{target}”。"


def linearize_figure_graph(
    figure: dict[str, Any],
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
) -> list[str]:
    sentences: list[str] = []
    for edge in edges:
        sentence = linearize_figure_edge(figure, nodes, edge)
        if sentence:
            sentences.append(sentence)
    return sentences


__all__ = ["linearize_figure_edge", "linearize_figure_graph", "render_figure_mermaid", "render_table_html"]
