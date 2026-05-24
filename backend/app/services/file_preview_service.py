"""Read file headers + sample rows for AI Create context injection."""
from __future__ import annotations

import csv
import logging
from pathlib import Path
from typing import Any

from app.core.storage import resolve_file_reference_path

logger = logging.getLogger(__name__)

MAX_SAMPLE_ROWS = 3
MAX_CELL_LEN = 100
MAX_UNSTRUCTURED_CHARS = 6000
TOTAL_TEXT_BUDGET = 12000


def _read_document_text(path: Path, *, max_chars: int = MAX_UNSTRUCTURED_CHARS) -> str:
    """Extract plain text from PDF/Word/TXT using the current parser stack.

    PDFs use the routed PDF parser; non-PDF files use non_pdf_parser.
    Returns plain text truncated to max_chars. Never raises.
    """
    try:
        if path.suffix.lower() == ".pdf":
            from app.parsing.pdf_router import parse_pdf_routed
            result = parse_pdf_routed(
                path,
                parse_strategy="force_vlm_ocr",
                vlm_page_limit_mode="truncate",
            )
        else:
            from app.parsing.non_pdf_parser import parse_non_pdf_document
            result = parse_non_pdf_document(path)
        text = result.text or ""
        return text[:max_chars].strip()
    except Exception:
        logger.warning("Failed to extract text from %s", path, exc_info=True)
        return ""


def _resolve_preview_path(file_ref: str | dict[str, Any]) -> Path:
    return resolve_file_reference_path(file_ref)


def read_file_structure(file_ref: str | dict[str, Any], *, max_sample_rows: int = MAX_SAMPLE_ROWS) -> dict[str, Any]:
    """Read headers + sample rows from CSV/TSV/Excel files.

    For unstructured files (PDF/Word/TXT), extracts a text excerpt instead.

    Returns:
        {
            "file_type": "csv" | "xlsx" | "tsv" | "pdf" | ...,
            "sheets": [...],
            "text_excerpt": "..."  # only for unstructured files
        }
    """
    p = _resolve_preview_path(file_ref)
    suffix = p.suffix.lower()

    if suffix in (".csv", ".tsv"):
        return _read_csv(p, delimiter="\t" if suffix == ".tsv" else ",", max_rows=max_sample_rows)
    elif suffix == ".xlsx":
        return _read_xlsx(p, max_rows=max_sample_rows)
    else:
        # PDF/Word/TXT/.xls/other: extract text excerpt
        text = _read_document_text(p)
        file_type = suffix.lstrip(".") if suffix else "unknown"
        return {
            "file_type": file_type,
            "sheets": [],
            "text_excerpt": text,
        }


def _truncate(val: Any) -> str:
    s = str(val).strip() if val is not None else ""
    return s[:MAX_CELL_LEN] + "…" if len(s) > MAX_CELL_LEN else s


def _read_csv(path: Path, *, delimiter: str = ",", max_rows: int = MAX_SAMPLE_ROWS) -> dict:
    file_type = "tsv" if delimiter == "\t" else "csv"
    try:
        with open(path, newline="", encoding="utf-8-sig") as f:
            reader = csv.reader(f, delimiter=delimiter)
            header = next(reader, None)
            if not header:
                return {"file_type": file_type, "sheets": []}

            columns = [_truncate(h) for h in header]
            sample_rows = []
            total = 0
            for row in reader:
                total += 1
                if len(sample_rows) < max_rows:
                    sample_rows.append([_truncate(c) for c in row[:len(columns)]])

            return {
                "file_type": file_type,
                "sheets": [{
                    "name": "data",
                    "columns": columns,
                    "sample_rows": sample_rows,
                    "total_rows": total,
                }],
            }
    except Exception:
        logger.warning("Failed to read CSV %s", path, exc_info=True)
        return {"file_type": file_type, "sheets": []}


def _read_xlsx(path: Path, *, max_rows: int = MAX_SAMPLE_ROWS) -> dict:
    try:
        from openpyxl import load_workbook
        wb = load_workbook(str(path), read_only=True, data_only=True)
        sheets = []
        for ws in wb.worksheets:
            rows_iter = ws.iter_rows(values_only=True)
            header_row = next(rows_iter, None)
            if not header_row:
                continue
            columns = [_truncate(h) for h in header_row]
            sample_rows = []
            total = 0
            for row in rows_iter:
                total += 1
                if len(sample_rows) < max_rows:
                    sample_rows.append([_truncate(c) for c in row[:len(columns)]])
            sheets.append({
                "name": ws.title,
                "columns": columns,
                "sample_rows": sample_rows,
                "total_rows": total,
            })
        wb.close()
        return {"file_type": "xlsx", "sheets": sheets}
    except Exception:
        logger.warning("Failed to read XLSX %s", path, exc_info=True)
        return {"file_type": "xlsx", "sheets": []}


_STRUCTURED_TYPES = {"csv", "tsv", "xlsx"}


def format_file_context(file_structures: list[dict]) -> str:
    """Format file structures into a neutral markdown section for the system prompt.

    All role pre-judgment is removed — the LLM will ask the user to confirm
    each file's role (reference/data_source/sample) during the conversation.
    """
    if not file_structures:
        return ""

    structured = [fs for fs in file_structures if fs.get("file_type") in _STRUCTURED_TYPES]
    unstructured = [fs for fs in file_structures if fs.get("file_type") not in _STRUCTURED_TYPES]

    lines: list[str] = []

    # ── Structured data files (CSV/Excel) — neutral, no role pre-judgment ──
    if structured:
        lines.append("## 用户已选择的结构化数据文件\n")
        lines.append("以下文件的角色尚未确定。请在对话中引导用户确认每个文件是"
                      "「运行时数据源 data_source」还是「处理样例 sample」。\n")

        for i, fs in enumerate(structured, 1):
            file_id = fs.get("file_id", "unknown")
            name = fs.get("original_name", "未知文件")
            lines.append(f"### 数据文件 {i}: {name} (id: {file_id})\n")

            for sheet in fs.get("sheets", []):
                sheet_name = sheet.get("name", "data")
                columns = sheet.get("columns", [])
                sample_rows = sheet.get("sample_rows", [])
                total_rows = sheet.get("total_rows", 0)

                lines.append(f"**{sheet_name}**（{total_rows} 行）\n")
                if columns:
                    lines.append("列名: " + ", ".join(columns) + "\n")
                if sample_rows:
                    lines.append("示例数据（前 3 行）:\n```")
                    lines.append(" | ".join(columns))
                    lines.append("-|-".join(["---"] * len(columns)))
                    for row in sample_rows[:3]:
                        lines.append(" | ".join(str(v) for v in row))
                    lines.append("```\n")
        lines.append("")

    # ── Unstructured files (PDF/Word/TXT) — neutral, no role pre-judgment ──
    if unstructured:
        per_file_budget = min(MAX_UNSTRUCTURED_CHARS,
                              TOTAL_TEXT_BUDGET // max(len(unstructured), 1))

        lines.append("## 用户已选择的文档文件\n")
        lines.append("以下文件的角色尚未确定。请在对话中引导用户确认每个文件是"
                      "「参考依据 reference」还是「处理样例 sample」。")
        lines.append("**请仔细阅读文件内容摘要，帮助你理解文件内容并引导用户。**\n")

        for i, fs in enumerate(unstructured, 1):
            file_id = fs.get("file_id", "unknown")
            name = fs.get("original_name", "未知文件")
            excerpt = fs.get("text_excerpt", "")
            lines.append(f"### 文档 {i}: {name} (id: {file_id})\n")
            if excerpt:
                display_text = excerpt[:per_file_budget]
                if len(excerpt) > per_file_budget:
                    last_nl = display_text.rfind("\n")
                    if last_nl > per_file_budget * 0.5:
                        display_text = display_text[:last_nl]
                    display_text += "\n\n（…后续内容已截断…）"
                lines.append(f"```text\n{display_text}\n```\n")
            else:
                lines.append("（未能提取文本内容）\n")

        lines.append("")

    return "\n".join(lines)
