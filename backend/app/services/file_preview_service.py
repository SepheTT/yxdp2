"""Read file headers + sample rows for AI Create context injection."""
from __future__ import annotations

import csv
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

MAX_SAMPLE_ROWS = 3
MAX_CELL_LEN = 100


def read_file_structure(stored_path: str, *, max_sample_rows: int = MAX_SAMPLE_ROWS) -> dict[str, Any]:
    """Read headers + sample rows from CSV/TSV/Excel files.

    Returns:
        {
            "file_type": "csv" | "xlsx" | "tsv" | "unknown",
            "sheets": [
                {
                    "name": "data",
                    "columns": ["col1", "col2"],
                    "sample_rows": [["val1", "val2"], ...],
                    "total_rows": 1234,
                }
            ]
        }
    """
    p = Path(stored_path)
    suffix = p.suffix.lower()

    if suffix in (".csv", ".tsv"):
        return _read_csv(p, delimiter="\t" if suffix == ".tsv" else ",", max_rows=max_sample_rows)
    elif suffix in (".xlsx", ".xls"):
        return _read_xlsx(p, max_rows=max_sample_rows)
    else:
        return {"file_type": "unknown", "sheets": []}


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
    """Format file structures into a markdown section for the system prompt."""
    if not file_structures:
        return ""

    structured = [fs for fs in file_structures if fs.get("file_type") in _STRUCTURED_TYPES]
    unstructured = [fs for fs in file_structures if fs.get("file_type") not in _STRUCTURED_TYPES]

    lines: list[str] = []

    # ── Structured data files (CSV/Excel) → deep_agent /input ────
    if structured:
        lines.append("## 用户已选择的数据文件\n")
        lines.append("以下结构化文件创建技能后将绑定到 deep_agent 沙箱的 /input/ 目录。")
        lines.append("**请在编写 prompt 时使用这些真实的列名和文件路径。**\n")

        for i, fs in enumerate(structured, 1):
            name = fs.get("original_name", "未知文件")
            ftype = fs.get("file_type", "unknown")
            lines.append(f"### 数据文件 {i}: {name} (类型: {ftype})")

            for sheet in fs.get("sheets", []):
                cols = sheet.get("columns", [])
                samples = sheet.get("sample_rows", [])
                total = sheet.get("total_rows", 0)
                sheet_name = sheet.get("name", "data")

                if len(fs.get("sheets", [])) > 1:
                    lines.append(f"\n**Sheet: {sheet_name}**")

                lines.append(f"- 列名: {', '.join(cols)}")
                lines.append(f"- 数据行数: ~{total}")

                if samples:
                    lines.append("- 示例数据:")
                    lines.append(f"  | {' | '.join(cols)} |")
                    lines.append(f"  | {' | '.join(['---'] * len(cols))} |")
                    for row in samples[:2]:
                        padded = row + [""] * (len(cols) - len(row))
                        lines.append(f"  | {' | '.join(padded)} |")
            lines.append("")

    # ── Unstructured files (Word/PDF/etc.) → KB vector retrieval ──
    if unstructured:
        lines.append("## 用户已选择的知识库文件\n")
        lines.append("以下文件为非结构化文档（Word/PDF 等），已通过知识库索引。")
        lines.append("运行时通过**向量检索**获取相关段落，不会挂载到 /input/ 目录。")
        lines.append("这类文件适合 default 模式（直接 LLM 问答 + 知识库检索），**不需要 deep_agent**。\n")
        for fs in unstructured:
            name = fs.get("original_name", "未知文件")
            lines.append(f"- {name}")
        lines.append("")

    return "\n".join(lines)
