"""Deterministic table/flow execution over one pinned Document IR.

The adapter is intentionally narrower than prose RAG.  It answers only when a
question can be reduced to exact matrix coordinates or accepted graph edges.
Every public claim carries an immutable parse/IR/slot-or-edge identity; unknown
cells and unreviewed graphs remain fail-closed.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import unicodedata
from collections import OrderedDict, deque
from pathlib import Path
from typing import Any

from app.core.database import fetch_all
from app.services.document_ir_repository_service import DocumentIrRepositoryError, load_document_ir
from app.services.document_structure_contract import (
    CELL_MERGED_INHERITED,
    CELL_PARSE_UNKNOWN,
    CELL_SOURCE_BLANK,
    CELL_SOURCE_VALUE,
    TABLE_MATRIX_SAFE,
)


STRUCTURAL_ANSWER_CONTRACT = "document_structure_answer/v1"
_TABLE_EXPLICIT_RE = re.compile(
    r"表格|表中|表内|第\s*[一二三四五六七八九十0-9-]+\s*表|表\s*\d+(?:\s*[-－]\s*\d+)?|"
    r"单元格|行列|哪一列|哪一行|源表.*空白|空白格|矩阵"
)
_FLOW_EXPLICIT_RE = re.compile(
    r"流程图|箭头|分支|路径|节点|流转|决策框|如果.*(?:然后|下一步)|先.*再.*(?:处理|进入)"
)
_REVERSE_RE = re.compile(r"哪些|哪几|全部|所有|列出|分别有|有哪")
_COMPARE_RE = re.compile(r"比较|对比|区别|分别|口服.*注射|注射.*口服")
_NEXT_RE = re.compile(r"下一步|之后|后续|分支|流向|走向|箭头")
_PATH_RE = re.compile(r"路径|从.+到|如何到达|经过哪些")
_PUNCT_RE = re.compile(r"[\s，,。．；;：:？?！!、（）()\[\]{}<>《》「」『』\"'“”‘’/\\|*_—-]+")
_CAPTION_STOP_PHRASES = (
    "不同质子泵抑制剂",
    "质子泵抑制剂",
    "不同",
    "适应证",
    "的",
)
_IR_CACHE_MAXSIZE = 8
_IR_CACHE_LOCK = threading.Lock()
_IR_CACHE: OrderedDict[str, tuple[tuple[str, int, int], dict[str, Any]]] = OrderedDict()


def _normalize(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return _PUNCT_RE.sub("", text)


def _raw_hash(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def _source_key(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "structure_" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _mentioned(question: str, value: Any) -> bool:
    needle = _normalize(value)
    return len(needle) >= 2 and needle in question


def _limitation(code: str, message: str, *, kind: str) -> dict[str, Any]:
    return {
        "contract_version": STRUCTURAL_ANSWER_CONTRACT,
        "answer_status": "needs_clarification",
        "answerability": "needs_clarification",
        "answer_text": "",
        "answer_markdown": message,
        "evidence_tier": "none",
        "clarifying_question": message,
        "missing_information": code,
        "knowledge_citations": [],
        "raw_block_matches": [],
        "absence_proven": False,
        "answer_interpretation": "structural_evidence_required",
        "limitations": ["document_scope_only", code],
        "safe_actions": ["open_parsed_content", "clarify_question"],
        "retrieval_path": f"{kind}_structural_fail_closed",
        "retrieval_mode": "not_called",
        "reranker_applied": False,
    }


def build_structural_limitation(code: str, message: str, *, kind: str = "unknown") -> dict[str, Any]:
    return _limitation(code, message, kind=kind)


def _direct(answer_text: str, sources: list[dict[str, Any]], *, kind: str) -> dict[str, Any]:
    return {
        "contract_version": STRUCTURAL_ANSWER_CONTRACT,
        "answer_status": "answered",
        "answerability": "direct",
        "answer_text": answer_text,
        "answer_markdown": answer_text,
        "evidence_tier": "source_document",
        "clarifying_question": "",
        "missing_information": "",
        "knowledge_citations": [],
        "raw_block_matches": sources,
        "absence_proven": False,
        "answer_interpretation": "deterministic_structural_execution",
        "limitations": ["document_scope_only"],
        "safe_actions": ["open_parsed_content", "report_possible_omission"],
        "retrieval_path": f"{kind}_deterministic_adapter",
        "retrieval_mode": "not_called",
        "reranker_applied": False,
    }


def _load_exact_ir(conn: Any, context: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    source_document_id = str(context.get("source_document_id") or "").strip()
    parse_run_id = str(context.get("parse_run_id") or "").strip()
    if not source_document_id or not parse_run_id:
        return None, _limitation(
            "structural_source_identity_missing",
            "当前会话没有绑定到同一活动解析版本，不能安全执行结构问答。",
            kind="unknown",
        )
    try:
        loaded = _load_document_ir_cached(conn, parse_run_id)
    except DocumentIrRepositoryError:
        return None, _limitation(
            "structural_source_unavailable",
            "当前活动解析产物不可读取，不能安全执行结构问答。",
            kind="unknown",
        )
    ir = loaded.get("document_ir") or {}
    if (
        str(loaded.get("source_document_id") or "") != source_document_id
        or str(ir.get("parse_run_id") or parse_run_id) != parse_run_id
    ):
        return None, _limitation(
            "structural_source_version_mismatch",
            "活动解析版本已经变化，不能使用旧结构证据回答。",
            kind="unknown",
        )
    return ir, None


def _load_document_ir_cached(conn: Any, parse_run_id: str) -> dict[str, Any]:
    """Cache one verified immutable IR while still detecting artifact changes."""
    with _IR_CACHE_LOCK:
        cached = _IR_CACHE.get(parse_run_id)
    if cached is not None:
        signature, loaded = cached
        try:
            stat = Path(signature[0]).stat()
            current = (signature[0], int(stat.st_mtime_ns), int(stat.st_size))
        except OSError:
            current = ("", -1, -1)
        if current == signature:
            with _IR_CACHE_LOCK:
                _IR_CACHE.move_to_end(parse_run_id)
            return loaded
        with _IR_CACHE_LOCK:
            _IR_CACHE.pop(parse_run_id, None)

    loaded = load_document_ir(conn, parse_run_id)
    files = ((loaded.get("artifact_paths") or {}).get("files") or {})
    document_ir_path = str(files.get("document_ir.json") or "")
    if document_ir_path:
        try:
            stat = Path(document_ir_path).stat()
        except OSError:
            return loaded
        signature = (document_ir_path, int(stat.st_mtime_ns), int(stat.st_size))
        with _IR_CACHE_LOCK:
            _IR_CACHE[parse_run_id] = (signature, loaded)
            _IR_CACHE.move_to_end(parse_run_id)
            while len(_IR_CACHE) > _IR_CACHE_MAXSIZE:
                _IR_CACHE.popitem(last=False)
    return loaded


def _caption_text(table: dict[str, Any]) -> str:
    return "；".join(str(value).strip() for value in table.get("caption") or [] if str(value).strip())


def _caption_qualifiers(table: dict[str, Any]) -> list[str]:
    caption = _caption_text(table)
    values: list[str] = []
    values.extend(re.findall(r"表\s*\d+(?:\s*[-－]\s*\d+)?", caption, flags=re.IGNORECASE))
    reduced = caption
    for phrase in _CAPTION_STOP_PHRASES:
        reduced = reduced.replace(phrase, " ")
    values.extend(re.findall(r"[A-Za-z0-9.]+|[\u4e00-\u9fff]{2,8}", reduced))
    return [value for value in dict.fromkeys(values) if len(_normalize(value)) >= 2]


def _resolved_slot(table: dict[str, Any], slot: dict[str, Any]) -> dict[str, Any]:
    """Dereference one merged coordinate without losing its selected slot ID."""
    if str(slot.get("cell_value_state") or "") != CELL_MERGED_INHERITED:
        return dict(slot)
    origin_cell_id = str(slot.get("origin_cell_id") or "")
    origin = next(
        (
            candidate
            for candidate in table.get("slot_map") or []
            if isinstance(candidate, dict)
            and str(candidate.get("origin_cell_id") or "") == origin_cell_id
            and str(candidate.get("slot_kind") or "") == "origin"
        ),
        None,
    )
    resolved = dict(slot)
    resolved["matrix_slot_state"] = CELL_MERGED_INHERITED
    if not origin or str(origin.get("cell_value_state") or "") not in {CELL_SOURCE_VALUE, CELL_SOURCE_BLANK}:
        resolved.update({"cell_value_state": CELL_PARSE_UNKNOWN, "text": ""})
        return resolved
    resolved.update(
        {
            "cell_value_state": origin.get("cell_value_state"),
            "text": str(origin.get("text") or ""),
            "inherited_from_slot_id": origin.get("slot_id"),
        }
    )
    return resolved


def _table_axes(table: dict[str, Any]) -> tuple[dict[int, dict[str, Any]], dict[int, dict[str, Any]]]:
    slots = [slot for slot in table.get("slot_map") or [] if isinstance(slot, dict)]
    header_rows = {
        int(value) for value in table.get("header_rows_json") or []
        if isinstance(value, int) and not isinstance(value, bool) and value > 0
    } or {1}
    row_labels: dict[int, dict[str, Any]] = {}
    column_labels: dict[int, dict[str, Any]] = {}
    for raw_slot in slots:
        slot = _resolved_slot(table, raw_slot)
        row = int(slot.get("row_index") or 0)
        column = int(slot.get("column_index") or 0)
        if not row or not column or not str(slot.get("text") or "").strip():
            continue
        if row in header_rows:
            previous = column_labels.get(column)
            if previous:
                previous["text"] = f"{previous['text']} / {slot['text']}"
            else:
                column_labels[column] = dict(slot)
        elif column == 1:
            row_labels[row] = dict(slot)
    return row_labels, column_labels


def _slot_by_coordinate(table: dict[str, Any]) -> dict[tuple[int, int], dict[str, Any]]:
    return {
        (int(slot.get("row_index") or 0), int(slot.get("column_index") or 0)): slot
        for slot in table.get("slot_map") or []
        if isinstance(slot, dict) and int(slot.get("row_index") or 0) > 0 and int(slot.get("column_index") or 0) > 0
    }


def _table_match(table: dict[str, Any], question: str) -> dict[str, Any]:
    row_labels, column_labels = _table_axes(table)
    rows = [row for row, slot in row_labels.items() if _mentioned(question, slot.get("text"))]
    columns = [column for column, slot in column_labels.items() if _mentioned(question, slot.get("text"))]
    qualifiers = [value for value in _caption_qualifiers(table) if _mentioned(question, value)]
    score = len(rows) * 4 + len(columns) * 4 + len(qualifiers) * 6
    return {
        "table": table,
        "row_labels": row_labels,
        "column_labels": column_labels,
        "rows": rows,
        "columns": columns,
        "qualifiers": qualifiers,
        "score": score,
    }


def _table_source(
    *,
    ir: dict[str, Any],
    table: dict[str, Any],
    row_label: str,
    column_label: str,
    slot: dict[str, Any],
    claim_kind: str,
) -> dict[str, Any]:
    state = str(slot.get("cell_value_state") or CELL_PARSE_UNKNOWN)
    value = str(slot.get("text") or "")
    shown_value = value if state == CELL_SOURCE_VALUE else "[源表为空/未标示]"
    caption = _caption_text(table)
    footnote = "；".join(str(item).strip() for item in table.get("footnote") or [] if str(item).strip())
    source_text = f"表题：{caption}\n行：{row_label}\n列：{column_label}\n单元格：{shown_value}"
    if footnote:
        source_text += f"\n表注：{footnote}"
    identity = {
        "source_document_id": ir.get("source_id"),
        "parse_run_id": ir.get("parse_run_id"),
        "document_ir_hash": ir.get("ir_hash"),
        "unit_kind": "table_slot",
        "table_id": table.get("table_id"),
        "slot_id": slot.get("slot_id"),
        "origin_cell_id": slot.get("origin_cell_id"),
        "slot_map_hash": table.get("slot_map_hash"),
    }
    return {
        "source_key": _source_key(identity),
        **identity,
        "claim_kind": claim_kind,
        "source_bucket": "document_structure",
        "source_role": "table_matrix",
        "page_no": table.get("page_no"),
        "bbox": table.get("bbox"),
        "paragraph_id": f"table:{table.get('table_id')}:slot:{slot.get('slot_id')}",
        "locator": f"table:{table.get('table_id')}:slot:{slot.get('slot_id')}",
        "quote_text": source_text,
        "matched_excerpt": source_text,
        "raw_text_hash": _raw_hash(source_text),
        "cell_value_state": state,
        "matrix_slot_state": slot.get("matrix_slot_state") or slot.get("cell_value_state"),
        "inherited_from_slot_id": slot.get("inherited_from_slot_id"),
    }


def _answer_table(ir: dict[str, Any], question_text: str) -> dict[str, Any] | None:
    question = _normalize(question_text)
    tables = [table for table in ir.get("tables") or [] if isinstance(table, dict)]
    if not tables:
        return None
    matches = [_table_match(table, question) for table in tables]
    explicit = bool(_TABLE_EXPLICIT_RE.search(question_text))
    implicit = any(match["rows"] and match["columns"] for match in matches)
    if not explicit and not implicit:
        return None
    relevant = [match for match in matches if match["score"] > 0]
    if not relevant:
        return _limitation(
            "table_target_ambiguous",
            "问题依赖表格，但尚不能唯一定位到具体表、行和列；请补充表号、药物或列名。",
            kind="table",
        )
    trusted = [match for match in relevant if str(match["table"].get("matrix_status") or "") == TABLE_MATRIX_SAFE]
    if not trusted:
        return _limitation(
            "table_structure_untrusted",
            "相关表格尚未通过完整矩阵校验；本次不把普通行文本改写成表格结论。",
            kind="table",
        )

    comparison = bool(_COMPARE_RE.search(question_text))
    trusted.sort(key=lambda item: (-int(item["score"]), str(item["table"].get("table_id") or "")))
    top_score = int(trusted[0]["score"])
    selected = [item for item in trusted if int(item["score"]) == top_score]
    if comparison:
        selected = [item for item in trusted if item["rows"] and item["columns"] and (item["qualifiers"] or len(trusted) == 1)] or selected
    elif len(selected) > 1:
        captions = "、".join(_caption_text(item["table"]) or str(item["table"].get("table_id")) for item in selected)
        return _limitation(
            "table_target_ambiguous",
            f"同一问题可对应多张表（{captions}）；请明确表号或剂型。",
            kind="table",
        )
    else:
        selected = selected[:1]

    answers: list[str] = []
    sources: list[dict[str, Any]] = []
    reverse = bool(_REVERSE_RE.search(question_text))
    for match in selected:
        table = match["table"]
        row_labels = match["row_labels"]
        column_labels = match["column_labels"]
        slots = _slot_by_coordinate(table)
        caption = _caption_text(table) or str(table.get("table_id") or "表格")
        row_coordinates = list(match["rows"])
        column_coordinates = list(match["columns"])

        if reverse and column_coordinates and not row_coordinates:
            for column in column_coordinates:
                positive: list[str] = []
                column_label = str(column_labels[column].get("text") or "")
                for row, row_slot in sorted(row_labels.items()):
                    slot = slots.get((row, column))
                    if not slot:
                        return _limitation("table_matrix_drift", "表格槽位在读取时不完整，不能回答。", kind="table")
                    slot = _resolved_slot(table, slot)
                    state = str(slot.get("cell_value_state") or CELL_PARSE_UNKNOWN)
                    if state == CELL_PARSE_UNKNOWN:
                        return _limitation("table_cell_unknown", "相关单元格解析状态未知，不能把它当作空白或否定。", kind="table")
                    if state in {CELL_SOURCE_VALUE, CELL_MERGED_INHERITED} and str(slot.get("text") or "").strip():
                        row_label = str(row_slot.get("text") or "")
                        positive.append(row_label)
                        sources.append(
                            _table_source(
                                ir=ir,
                                table=table,
                                row_label=row_label,
                                column_label=column_label,
                                slot=slot,
                                claim_kind="table_comparison",
                            )
                        )
                answers.append(f"{caption}中，{column_label}列有明确标示的项目：{'、'.join(positive) if positive else '没有源值标示'}。")
            continue

        if not row_coordinates or not column_coordinates:
            return _limitation(
                "table_coordinate_ambiguous",
                "已定位到相关表格，但还缺少可唯一确定的行或列；请补充药物、项目或列名。",
                kind="table",
            )
        for row in row_coordinates:
            for column in column_coordinates:
                slot = slots.get((row, column))
                if not slot:
                    return _limitation("table_matrix_drift", "表格槽位在读取时不完整，不能回答。", kind="table")
                slot = _resolved_slot(table, slot)
                state = str(slot.get("cell_value_state") or CELL_PARSE_UNKNOWN)
                if state == CELL_PARSE_UNKNOWN:
                    return _limitation("table_cell_unknown", "相关单元格解析状态未知，不能把它当作空白或否定。", kind="table")
                row_label = str(row_labels[row].get("text") or "")
                column_label = str(column_labels[column].get("text") or "")
                if state == CELL_SOURCE_BLANK:
                    statement = f"{caption}：{row_label} × {column_label} 的源表单元格为空/未标示；这不等于禁忌或不适用。"
                    claim_kind = "table_blank"
                else:
                    statement = f"{caption}：{row_label} × {column_label} = {str(slot.get('text') or '')}。"
                    claim_kind = "table_value"
                answers.append(statement)
                sources.append(
                    _table_source(
                        ir=ir,
                        table=table,
                        row_label=row_label,
                        column_label=column_label,
                        slot=slot,
                        claim_kind=claim_kind,
                    )
                )
    if not answers or not sources:
        return _limitation("table_evidence_missing", "没有形成可核验的表格槽位证据。", kind="table")
    return _direct("\n".join(answers), sources, kind="table")


def _latest_graph_reviews(conn: Any, parse_run_id: str, figure_ids: list[str]) -> dict[str, dict[str, Any]]:
    if not figure_ids:
        return {}
    try:
        rows = fetch_all(
            conn,
            """SELECT review_id,figure_id,graph_hash,decision,reviewer_user_id,reviewed_at
                 FROM document_figure_structure_reviews
                WHERE parse_run_id=%s AND figure_id = ANY(%s)
                ORDER BY reviewed_at DESC,review_id DESC""",
            (parse_run_id, figure_ids),
        )
    except Exception:  # noqa: BLE001 - missing review projection is fail-closed
        return {}
    latest: dict[str, dict[str, Any]] = {}
    for row in rows:
        figure_id = str(row.get("figure_id") or "")
        if figure_id and figure_id not in latest:
            latest[figure_id] = dict(row)
    return latest


def _find_paths(adjacency: dict[str, list[tuple[str, dict[str, Any]]]], start: str, end: str, limit: int = 5) -> list[list[dict[str, Any]]]:
    paths: list[list[dict[str, Any]]] = []
    queue: deque[tuple[str, list[dict[str, Any]], set[str]]] = deque([(start, [], {start})])
    while queue and len(paths) < limit:
        node_id, edges, seen = queue.popleft()
        if node_id == end and edges:
            paths.append(edges)
            continue
        for next_id, edge in adjacency.get(node_id, []):
            if next_id in seen:
                continue
            queue.append((next_id, [*edges, edge], {*seen, next_id}))
    return paths


def _flow_source(
    *,
    ir: dict[str, Any],
    figure: dict[str, Any],
    edge: dict[str, Any],
    nodes: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    source_node = nodes[str(edge.get("from_node_id") or "")]
    target_node = nodes[str(edge.get("to_node_id") or "")]
    condition = str(edge.get("condition_label") or "").strip()
    source_text = f"{source_node.get('text') or source_node.get('node_id')}"
    if condition:
        source_text += f" --[{condition}]--> "
    else:
        source_text += " --> "
    source_text += str(target_node.get("text") or target_node.get("node_id"))
    identity = {
        "source_document_id": ir.get("source_id"),
        "parse_run_id": ir.get("parse_run_id"),
        "document_ir_hash": ir.get("ir_hash"),
        "unit_kind": "figure_edge",
        "figure_id": figure.get("figure_id"),
        "graph_hash": figure.get("graph_hash"),
        "edge_id": edge.get("edge_id"),
        "from_node_id": edge.get("from_node_id"),
        "to_node_id": edge.get("to_node_id"),
    }
    return {
        "source_key": _source_key(identity),
        **identity,
        "claim_kind": "flow_relation",
        "source_bucket": "document_structure",
        "source_role": "flow_graph",
        "page_no": figure.get("page_no"),
        "bbox": figure.get("bbox"),
        "paragraph_id": f"figure:{figure.get('figure_id')}:edge:{edge.get('edge_id')}",
        "locator": f"figure:{figure.get('figure_id')}:edge:{edge.get('edge_id')}",
        "quote_text": source_text,
        "matched_excerpt": source_text,
        "raw_text_hash": _raw_hash(source_text),
    }


def _answer_flow(conn: Any, ir: dict[str, Any], question_text: str) -> dict[str, Any] | None:
    question = _normalize(question_text)
    figures = [figure for figure in ir.get("figures") or [] if isinstance(figure, dict)]
    if not figures:
        return None
    nodes_all = [node for node in ir.get("figure_nodes") or [] if isinstance(node, dict)]
    explicit = bool(_FLOW_EXPLICIT_RE.search(question_text))
    implicit = any(_mentioned(question, node.get("text")) for node in nodes_all)
    if not explicit and not implicit:
        return None
    reviews = _latest_graph_reviews(
        conn,
        str(ir.get("parse_run_id") or ""),
        [str(figure.get("figure_id") or "") for figure in figures],
    )
    eligible = [
        figure for figure in figures
        if str(figure.get("graph_extraction_status") or "") == "structured"
        and str(figure.get("graph_hash") or "")
        and str((reviews.get(str(figure.get("figure_id") or "")) or {}).get("decision") or "") == "accepted"
        and str((reviews.get(str(figure.get("figure_id") or "")) or {}).get("graph_hash") or "") == str(figure.get("graph_hash") or "")
    ]
    if not eligible:
        return _limitation(
            "figure_structure_unavailable",
            "当前流程图尚未完成节点、连线和整图复核；本次不根据附近文字猜测路径或分支。",
            kind="flow",
        )
    matching_figures: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    for figure in eligible:
        figure_nodes = [node for node in nodes_all if str(node.get("figure_id") or "") == str(figure.get("figure_id") or "")]
        mentioned = [node for node in figure_nodes if _mentioned(question, node.get("text"))]
        mentioned.sort(
            key=lambda node: (
                question.find(_normalize(node.get("text")))
                if question.find(_normalize(node.get("text"))) >= 0
                else len(question),
                -len(_normalize(node.get("text"))),
                str(node.get("node_id") or ""),
            )
        )
        if mentioned:
            matching_figures.append((figure, mentioned))
    if len(matching_figures) != 1:
        return _limitation(
            "flow_node_ambiguous",
            "已找到可核验流程图，但问题尚不能唯一定位到一个起点/终点节点；请引用图中的节点文字。",
            kind="flow",
        )
    figure, mentioned_nodes = matching_figures[0]
    nodes = {
        str(node.get("node_id") or ""): node
        for node in nodes_all
        if str(node.get("figure_id") or "") == str(figure.get("figure_id") or "") and str(node.get("node_id") or "")
    }
    edges = [
        edge for edge in ir.get("figure_edges") or []
        if isinstance(edge, dict) and str(edge.get("figure_id") or "") == str(figure.get("figure_id") or "")
    ]
    adjacency: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for edge in edges:
        adjacency.setdefault(str(edge.get("from_node_id") or ""), []).append((str(edge.get("to_node_id") or ""), edge))

    selected_edges: list[dict[str, Any]] = []
    answer_text = ""
    if _PATH_RE.search(question_text) and len(mentioned_nodes) >= 2:
        start = str(mentioned_nodes[0].get("node_id") or "")
        end = str(mentioned_nodes[-1].get("node_id") or "")
        paths = _find_paths(adjacency, start, end)
        if not paths:
            return _limitation("flow_path_not_found", "已核对的流程图中没有找到题述的有向路径。", kind="flow")
        if len(paths) > 1:
            return _limitation("flow_path_ambiguous", "已核对的流程图中存在多条路径；请补充分支条件。", kind="flow")
        selected_edges = paths[0]
        parts = [str(nodes[start].get("text") or start)]
        for edge in selected_edges:
            condition = str(edge.get("condition_label") or "").strip()
            target = nodes[str(edge.get("to_node_id") or "")]
            parts.append((f"--[{condition}]--> " if condition else "--> ") + str(target.get("text") or target.get("node_id")))
        answer_text = "流程图中的已核对路径：" + " ".join(parts) + "。"
    elif _NEXT_RE.search(question_text) and len(mentioned_nodes) == 1:
        start = str(mentioned_nodes[0].get("node_id") or "")
        selected_edges = [edge for _, edge in adjacency.get(start, [])]
        if not selected_edges:
            return _limitation("flow_outgoing_edge_missing", "该节点在已核对图中没有可引用的后续连线。", kind="flow")
        pieces: list[str] = []
        for edge in selected_edges:
            condition = str(edge.get("condition_label") or "").strip()
            target = nodes[str(edge.get("to_node_id") or "")]
            pieces.append((f"{condition} → " if condition else "") + str(target.get("text") or target.get("node_id")))
        answer_text = f"“{nodes[start].get('text') or start}”的下一步/分支：" + "；".join(pieces) + "。"
    else:
        return _limitation(
            "flow_question_ambiguous",
            "请明确要查询的起点节点、终点节点或“下一步”节点。",
            kind="flow",
        )
    sources = [_flow_source(ir=ir, figure=figure, edge=edge, nodes=nodes) for edge in selected_edges]
    return _direct(answer_text, sources, kind="flow")


def resolve_structural_question(conn: Any, context: dict[str, Any], question: str) -> dict[str, Any] | None:
    """Return a deterministic structural answer/limitation, else ``None`` for prose."""
    ir, error = _load_exact_ir(conn, context)
    if error is not None:
        # A canonical pinned run that became unreadable must fail closed.  A
        # legacy context has no structural owner to begin with; its raw
        # table/figure candidates are filtered later, so keyword matching alone
        # must not turn ordinary prose questions into an identity error.
        if (
            str(context.get("source_document_id") or "").strip()
            and str(context.get("parse_run_id") or "").strip()
            and (_TABLE_EXPLICIT_RE.search(str(question or "")) or _FLOW_EXPLICIT_RE.search(str(question or "")))
        ):
            return error
        return None
    assert ir is not None
    table = _answer_table(ir, question)
    if table is not None:
        return table
    return _answer_flow(conn, ir, question)


def fail_closed_if_prose_used_structure(answer: dict[str, Any]) -> dict[str, Any]:
    """Second safety boundary: prose RAG may not publish raw table/figure claims."""
    if str(answer.get("answerability") or "") not in {"direct", "partial"}:
        return answer
    raw = [item for item in answer.get("raw_block_matches") or [] if isinstance(item, dict)]
    structural = [
        item for item in raw
        if str(item.get("paragraph_id") or "").startswith(("table:", "figure:"))
        or str(item.get("source_type") or "") in {"table", "table_row", "figure", "flowchart"}
    ]
    if not structural:
        return answer
    return _limitation(
        "structural_prose_fallback_blocked",
        "候选内容来自表格或图形投影，但本次没有通过逐槽/逐边结构执行；已停止生成结构性结论。",
        kind="unknown",
    )


def validate_structural_source(
    conn: Any,
    *,
    source: dict[str, Any],
    document_contexts: list[dict[str, Any]],
) -> dict[str, Any]:
    """Reload one structural source from its exact immutable owner."""
    identity_keys = (
        "source_document_id",
        "parse_run_id",
        "document_ir_hash",
        "unit_kind",
        "table_id",
        "slot_id",
        "origin_cell_id",
        "slot_map_hash",
        "figure_id",
        "graph_hash",
        "edge_id",
        "from_node_id",
        "to_node_id",
    )
    identity = {key: source.get(key) for key in identity_keys if source.get(key) not in {None, ""}}
    if _source_key(identity) != str(source.get("source_key") or ""):
        raise ValueError("document_source_identity_mismatch")
    source_document_id = str(source.get("source_document_id") or "")
    parse_run_id = str(source.get("parse_run_id") or "")
    owners = [
        context for context in document_contexts
        if isinstance(context, dict)
        and str(context.get("source_document_id") or "") == source_document_id
        and str(context.get("parse_run_id") or "") == parse_run_id
    ]
    if len(owners) != 1:
        raise ValueError("document_source_identity_mismatch")
    loaded = load_document_ir(conn, parse_run_id)
    ir = loaded.get("document_ir") or {}
    if (
        str(loaded.get("source_document_id") or "") != source_document_id
        or str(ir.get("ir_hash") or "") != str(source.get("document_ir_hash") or "")
    ):
        raise ValueError("document_source_hash_mismatch")
    source_text = str(source.get("quote_text") or "")
    if not source_text or _raw_hash(source_text) != str(source.get("raw_text_hash") or ""):
        raise ValueError("document_source_hash_mismatch")
    if str(source.get("unit_kind") or "") == "table_slot":
        table = next(
            (item for item in ir.get("tables") or [] if str(item.get("table_id") or "") == str(source.get("table_id") or "")),
            None,
        )
        slot = next(
            (item for item in (table or {}).get("slot_map") or [] if str(item.get("slot_id") or "") == str(source.get("slot_id") or "")),
            None,
        )
        if (
            not table
            or not slot
            or str(table.get("matrix_status") or "") != TABLE_MATRIX_SAFE
            or str(table.get("slot_map_hash") or "") != str(source.get("slot_map_hash") or "")
            or str(slot.get("origin_cell_id") or "") != str(source.get("origin_cell_id") or "")
        ):
            raise ValueError("document_source_hash_mismatch")
        row_labels, column_labels = _table_axes(table)
        row = int(slot.get("row_index") or 0)
        column = int(slot.get("column_index") or 0)
        if row not in row_labels or column not in column_labels:
            raise ValueError("document_source_hash_mismatch")
        resolved = _resolved_slot(table, slot)
        claim_kind = str(source.get("claim_kind") or "")
        state = str(resolved.get("cell_value_state") or CELL_PARSE_UNKNOWN)
        if (
            claim_kind not in {"table_value", "table_blank", "table_comparison"}
            or state == CELL_PARSE_UNKNOWN
            or (claim_kind == "table_blank" and state != CELL_SOURCE_BLANK)
            or (claim_kind == "table_value" and state != CELL_SOURCE_VALUE)
        ):
            raise ValueError("document_source_hash_mismatch")
        reconstructed = _table_source(
            ir=ir,
            table=table,
            row_label=str(row_labels[row].get("text") or ""),
            column_label=str(column_labels[column].get("text") or ""),
            slot=resolved,
            claim_kind=claim_kind,
        )
    elif str(source.get("unit_kind") or "") == "figure_edge":
        figure = next(
            (item for item in ir.get("figures") or [] if str(item.get("figure_id") or "") == str(source.get("figure_id") or "")),
            None,
        )
        edge = next(
            (
                item for item in ir.get("figure_edges") or []
                if str(item.get("figure_id") or "") == str(source.get("figure_id") or "")
                and str(item.get("edge_id") or "") == str(source.get("edge_id") or "")
            ),
            None,
        )
        if (
            not figure
            or not edge
            or str(figure.get("graph_extraction_status") or "") != "structured"
            or str(figure.get("graph_hash") or "") != str(source.get("graph_hash") or "")
            or str(edge.get("from_node_id") or "") != str(source.get("from_node_id") or "")
            or str(edge.get("to_node_id") or "") != str(source.get("to_node_id") or "")
        ):
            raise ValueError("document_source_hash_mismatch")
        reviews = _latest_graph_reviews(conn, parse_run_id, [str(source.get("figure_id") or "")])
        review = reviews.get(str(source.get("figure_id") or "")) or {}
        if str(review.get("decision") or "") != "accepted" or str(review.get("graph_hash") or "") != str(source.get("graph_hash") or ""):
            raise ValueError("document_source_hash_mismatch")
        nodes = {
            str(node.get("node_id") or ""): node
            for node in ir.get("figure_nodes") or []
            if str(node.get("figure_id") or "") == str(source.get("figure_id") or "")
        }
        if str(edge.get("from_node_id") or "") not in nodes or str(edge.get("to_node_id") or "") not in nodes:
            raise ValueError("document_source_hash_mismatch")
        reconstructed = _flow_source(ir=ir, figure=figure, edge=edge, nodes=nodes)
    else:
        raise ValueError("document_source_identity_mismatch")
    for key in ("source_key", "quote_text", "raw_text_hash", "locator", "paragraph_id", "claim_kind"):
        if reconstructed.get(key) != source.get(key):
            raise ValueError("document_source_hash_mismatch")
    return {
        "source_key": source.get("source_key"),
        "source_kind": "document_structure",
        "trust_label": "已校验结构证据",
        "source_text": source_text,
        "complete_block_available": True,
        "page_no": source.get("page_no"),
        "locator": source.get("locator"),
        "source_role": source.get("source_role"),
        "raw_text_hash": source.get("raw_text_hash"),
        "matched_excerpt": source.get("matched_excerpt"),
    }


__all__ = [
    "STRUCTURAL_ANSWER_CONTRACT",
    "build_structural_limitation",
    "fail_closed_if_prose_used_structure",
    "resolve_structural_question",
    "validate_structural_source",
]
