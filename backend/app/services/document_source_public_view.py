"""Shared allowlisted reader/model projection. Host authorities remain private."""

from copy import deepcopy
import json
from pathlib import Path

_RULES = json.loads((Path(__file__).parents[1] / "contracts/agent-runtime/v1/recognition-view.json").read_text())

NOTICE = _RULES["notice"]
FIGURE_NOTICE = _RULES["figure_notice"]
BODY_KEYS = {
    "figure_text",
    "unit_ref",
    "citation",
    "document_ref",
    "document_id",
    "document_title",
    "document_version",
    "usage",
    "evidence_role",
    "page_no",
    "locator",
    "source_type",
    "text",
    "reading_status",
    "section_context",
    "section",
    "evidence_recognition",
    "recognition_policy",
    "source_metadata",
    "structural_ref",
    "read_ref",
    "window_read_ref",
    "_whole_document_context",
    "_whole_table_key",
    "table_header_context",
    "system_annotations",
    "handwriting_notice",
    "usage_restrictions",
    "reading_group",
}
STRUCTURAL_KEYS = {
    "unit_kind",
    "block_id",
    "block_kind",
    "page_no",
    "page_order_index",
    "char_start",
    "char_end",
    "window_index",
    "window_count",
    "window_policy",
    "locator",
    "bbox",
    "source_unit_id",
    "projection_id",
}


def recognition_view(value, *, figure=False, table=False):
    if not isinstance(value, dict):
        return value
    if any(k in value for k in _RULES["record_keys"]):
        # Patient-record OCR has its own existing contract and limitations.
        return {k: deepcopy(value[k]) for k in _RULES["record_keys"] if k in value}
    allowed = set(_RULES["keys"])
    if table:
        allowed |= set(_RULES["table_keys"])
    result = {k: deepcopy(value[k]) for k in allowed if k in value}
    result["notice"] = FIGURE_NOTICE if figure else NOTICE
    # Ordinary snapshots already carry original OCR limitations as issue codes.
    issues = set(result.get("issue_codes") or [])
    if issues:
        result["issue_codes"] = sorted(issues)
    return result


def source_view(source):
    table = source.get("source_type") == "table_row" or "table_semantics" in source
    result = {k: deepcopy(v) for k, v in source.items() if table or k in BODY_KEYS}
    if "evidence_recognition" in result:
        result["evidence_recognition"] = recognition_view(
            result["evidence_recognition"], figure=source.get("source_type") == "figure_text", table=table
        )
    if isinstance(result.get("structural_ref"), dict) and not table and source.get("source_type") != "figure_text":
        result["structural_ref"] = {k: deepcopy(v) for k, v in result["structural_ref"].items() if k in STRUCTURAL_KEYS}
    return result


def display_status(status):
    schema = status.get("schema_version")
    kind = (
        "figure_text"
        if schema == "document-figure-text-recognition/v1"
        else "table" if schema == "document-evidence-recognition/v1" else "body"
    )
    result = recognition_view(status, figure=kind == "figure_text", table=kind == "table")
    result = {k: v for k, v in result.items() if k not in {"origin", "human_review"}}
    return {"schema_version": "document-evidence-display/v1", "kind": kind, "issue_codes": [], **result}


def publication_view(publication):
    """Display DTO only, after Host validation of the unchanged publication."""
    result = deepcopy(publication)
    result["evidence_status_by_source_ref"] = {
        ref: display_status(status) for ref, status in publication["evidence_status_by_source_ref"].items()
    }
    for excerpt in result.get("excerpts") or []:
        if excerpt.get("source_type") not in {"table_row", "figure_text"} and isinstance(
            excerpt.get("structural_ref"), dict
        ):
            excerpt["structural_ref"] = {k: v for k, v in excerpt["structural_ref"].items() if k in STRUCTURAL_KEYS}
    return result


def neutral_note(statuses, excerpts=None):
    lines = [NOTICE]
    pending, empty = [], []
    refs = (
        [u["source_ref"] for u in excerpts if u["source_ref"] in statuses] if excerpts is not None else sorted(statuses)
    )
    for index, ref in enumerate(refs, 1):
        s = (
            statuses[ref]
            if statuses[ref].get("schema_version") == "document-evidence-display/v1"
            else display_status(statuses[ref])
        )
        if s["kind"] == "figure_text":
            lines.append(f"引用 {index}：{FIGURE_NOTICE}")
        elif s["kind"] == "body":
            if s["issue_codes"]:
                lines.append(f"引用 {index}：PDF 文字层核对未确认一致，本次采用 MinerU 识别结果。")
        else:
            if (
                s.get("issue_codes")
                or s.get("matrix_status") in {"untrusted", "unknown"}
                or s.get("structure_status") == "needs_human_review"
            ):
                pending.append(str(index))
            if s.get("empty_cell_ids"):
                empty.append(str(index))
    if pending:
        lines.append(f"表格引用 {'、'.join(pending)}：结构待核验；表头或行列关系以程序识别为准，不代表已人工确认。")
    if empty:
        lines.append(f"表格引用 {'、'.join(empty)}：存在空单元格，不能据此补齐符号或推断否定结论。")
    return "\n\n" + "\n".join(lines)
