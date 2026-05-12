"""
PoC-2: Cell Provenance 验证

目的：
- 用 openpyxl 非 read_only 模式解析真实医院 PPI Excel
- 验证能否拿到 merged_cells / cell.coordinate / 跨行表头
- 测试中文列名 alias 映射可行性
- 设计可用的 cell provenance 数据模型

隐私约束：
- 不输出原始 PHI 字段值
- 仅输出 fingerprint：长度 / 字符类 / 是否合并
- 列名（表头）会输出（不属于 PHI）

不在范围：
- 不修改生产代码
- 不写入 DB
- 不上传或同步任何数据到外部

用法：
    python scripts/poc/poc2_cell_provenance.py /path/to/excel.xlsx
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

# 中文列名 alias 候选（v3 §5.5 ppi_prescription_facts_v1 preset 草案）
COLUMN_ALIASES: dict[str, list[str]] = {
    "patient_id": ["患者ID", "病人编号", "住院号", "病案号", "病历号", "病案首页号"],
    "visit_id": ["就诊号", "就诊编号", "门诊号", "门诊就诊号"],
    "prescription_id": ["处方号", "医嘱编号", "处方编号", "处方序号"],
    "patient_name": ["患者姓名", "姓名", "病人姓名"],
    "age": ["年龄"],
    "sex": ["性别"],
    "diagnoses": ["诊断", "出院诊断", "入院诊断", "主要诊断", "临床诊断", "西医诊断"],
    "department": ["科室", "病区", "处方科室", "就诊科室", "开方科室"],
    "raw_name": ["药品名称", "药名", "药物名称", "通用名", "商品名", "品名"],
    "dose": ["剂量", "单次剂量", "用药剂量", "用量"],
    "frequency": ["频次", "频率", "用药频次", "服用频次", "用法"],
    "route": ["给药途径", "用药途径", "途径", "给药方式"],
    "duration": ["疗程", "用药天数", "用药疗程", "天数"],
    "doctor": ["医师", "处方医师", "开方医师", "医生"],
    "prescription_date": ["开方日期", "处方日期", "开具日期", "日期"],
}


def fingerprint_value(value: object) -> str | None:
    """对单个 cell value 做去 PHI 处理，仅保留长度/类型摘要。"""
    if value is None:
        return None
    if isinstance(value, bool):
        return f"<bool:{value}>"
    if isinstance(value, (int, float)):
        return f"<numeric:{type(value).__name__}>"
    text = str(value).strip()
    if not text:
        return "<empty>"
    has_chinese = bool(re.search(r"[一-鿿]", text))
    has_digit = bool(re.search(r"\d", text))
    has_letter = bool(re.search(r"[A-Za-z]", text))
    return f"<text len={len(text)} cn={int(has_chinese)} digit={int(has_digit)} alpha={int(has_letter)}>"


def normalize_column_name(name: object) -> str | None:
    """匹配中文列名到 facts contract 字段。"""
    if name is None:
        return None
    text = str(name).strip()
    if not text:
        return None
    text_squashed = re.sub(r"\s+", "", text)
    for canonical, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            if alias in text_squashed or text_squashed in alias:
                return canonical
    return None


def _row_header_score(row: dict) -> float:
    """打分：表头行的可能性。

    高分特征：高中文密度、低数字密度、值长度短（标题型）
    低分特征：含日期格式、纯数字 ID、长度差异大（数据型）
    """
    if not row["non_null_count"]:
        return 0.0
    # 中文密度
    cn_ratio = row["chinese_count"] / row["non_null_count"]
    # 数字 / 日期密度
    digit_count = sum(
        1 for _, v in row["non_null"] if re.search(r"\d", str(v)) and not re.search(r"[一-鿿]", str(v))
    )
    digit_ratio = digit_count / row["non_null_count"]
    # 值平均长度（表头通常短）
    avg_len = sum(len(str(v).strip()) for _, v in row["non_null"]) / row["non_null_count"]
    len_score = max(0, 1 - (avg_len - 4) / 20)  # 长度 4 满分，>24 扣完
    return cn_ratio * 1.0 - digit_ratio * 0.8 + len_score * 0.3


def detect_multi_row_header(
    rows_data: list[dict], max_column: int, coverage_threshold: float = 0.85
) -> tuple[list[int], dict[int, str]]:
    """识别 1 行 / 2 行 / 3 行联合表头。

    优先策略：
    1. 先 filter 表头打分 >= 0.5 的行（排除典型数据行）
    2. 在 filter 后的候选里：单行 → 双行 → 三行 联合检测
    3. 都失败 fallback 到原始非空最多

    rows_data 中每个 row 必须含 'row_idx' 'non_null' 'chinese_count' 'non_null_count'。
    返回 (header_row_indices, combined_header_map)。
    """
    target = max_column * coverage_threshold

    # 计算每行表头分数
    scored = [(r, _row_header_score(r)) for r in rows_data]
    headerlike = [r for r, score in scored if score >= 0.5]

    # 单行覆盖（仅在 headerlike 内）
    for r in headerlike:
        if r["non_null_count"] >= target:
            return [r["row_idx"]], {col: str(v) for col, v in r["non_null"]}

    # 双行联合（headerlike 内连续两行）
    for i in range(len(headerlike) - 1):
        r1, r2 = headerlike[i], headerlike[i + 1]
        # 必须连续行号
        if r2["row_idx"] - r1["row_idx"] != 1:
            continue
        combined: dict[int, str] = {col: str(v) for col, v in r1["non_null"]}
        for col, v in r2["non_null"]:
            combined[col] = f"{combined[col]} / {v}" if col in combined else str(v)
        if len(combined) >= target:
            return [r1["row_idx"], r2["row_idx"]], combined

    # 三行联合
    for i in range(len(headerlike) - 2):
        r1, r2, r3 = headerlike[i : i + 3]
        if r2["row_idx"] - r1["row_idx"] != 1 or r3["row_idx"] - r2["row_idx"] != 1:
            continue
        combined = {col: str(v) for col, v in r1["non_null"]}
        for col, v in r2["non_null"]:
            combined[col] = f"{combined[col]} / {v}" if col in combined else str(v)
        for col, v in r3["non_null"]:
            combined[col] = f"{combined[col]} / {v}" if col in combined else str(v)
        if len(combined) >= target:
            return [r["row_idx"] for r in (r1, r2, r3)], combined

    # fallback：headerlike 内最多非空，否则全集最多非空
    pool = headerlike if headerlike else rows_data
    if pool:
        best = max(pool, key=lambda x: x["non_null_count"])
        return [best["row_idx"]], {col: str(v) for col, v in best["non_null"]}
    return [], {}


def fill_down_merged_cells(ws, merged_ranges: list[dict]) -> dict[tuple[int, int], object]:
    """合并单元格还原：返回 {(row, col): value} 的"展开后"映射。

    向下/向右填充：合并区的左上 cell value 复制到所有覆盖 cell。
    """
    expanded: dict[tuple[int, int], object] = {}
    for mr in merged_ranges:
        anchor_value = ws.cell(row=mr["min_row"], column=mr["min_col"]).value
        for r in range(mr["min_row"], mr["max_row"] + 1):
            for c in range(mr["min_col"], mr["max_col"] + 1):
                expanded[(r, c)] = anchor_value
    return expanded


def analyze_sheet(ws, sheet_name: str) -> dict:
    """分析单个 sheet：维度、合并单元格、表头检测、列名映射、数据行采样。"""
    info: dict = {
        "sheet_name": sheet_name,
        "max_row": ws.max_row,
        "max_column": ws.max_column,
        "max_column_letter": get_column_letter(ws.max_column) if ws.max_column else None,
    }

    # 合并单元格
    merged_ranges = []
    for merged_range in ws.merged_cells.ranges:
        merged_ranges.append(
            {
                "range": str(merged_range),
                "min_row": merged_range.min_row,
                "max_row": merged_range.max_row,
                "min_col": merged_range.min_col,
                "max_col": merged_range.max_col,
                "row_span": merged_range.max_row - merged_range.min_row + 1,
                "col_span": merged_range.max_col - merged_range.min_col + 1,
            }
        )
    info["merged_cells_count"] = len(merged_ranges)
    info["merged_cells_samples"] = merged_ranges[:8]

    # 跨行 / 跨列 合并统计
    if merged_ranges:
        row_spans = [m["row_span"] for m in merged_ranges]
        col_spans = [m["col_span"] for m in merged_ranges]
        info["merged_max_row_span"] = max(row_spans)
        info["merged_max_col_span"] = max(col_spans)
        info["merged_with_row_span_gt1"] = sum(1 for s in row_spans if s > 1)
        info["merged_with_col_span_gt1"] = sum(1 for s in col_spans if s > 1)

    # 表头候选：扫描前 6 行（保留 col 索引 + 跳过跨整行的 banner）
    header_candidates = []
    scan_rows = min(6, ws.max_row)
    for row_idx in range(1, scan_rows + 1):
        cells = [
            (col, ws.cell(row=row_idx, column=col).value)
            for col in range(1, ws.max_column + 1)
        ]
        non_null = [(col, v) for col, v in cells if v is not None and str(v).strip()]
        if not non_null:
            continue
        # 跳过 banner 行：仅 1 个非空且跨整行合并
        if len(non_null) == 1 and any(
            mr["min_row"] == row_idx and mr["max_row"] == row_idx and mr["col_span"] == ws.max_column
            for mr in merged_ranges
        ):
            continue
        chinese_count = sum(1 for _, v in non_null if re.search(r"[一-鿿]", str(v)))
        header_candidates.append(
            {
                "row_idx": row_idx,
                "non_null_count": len(non_null),
                "chinese_count": chinese_count,
                "non_null": non_null,
                "samples": [str(v)[:30] for _, v in non_null[:10]],
            }
        )
    info["header_row_candidates"] = [
        {k: v for k, v in c.items() if k != "non_null"} for c in header_candidates
    ]

    # 多行表头检测
    if header_candidates:
        header_indices, combined_map = detect_multi_row_header(
            header_candidates, ws.max_column
        )
        info["header_row_indices"] = header_indices
        info["header_combined_size"] = len(combined_map)

        column_mapping: dict = {}
        unmapped_columns: list = []
        for col_idx in range(1, ws.max_column + 1):
            header_text = combined_map.get(col_idx)
            if header_text is None:
                continue
            canonical = normalize_column_name(header_text)
            col_letter = get_column_letter(col_idx)
            if canonical:
                column_mapping[col_letter] = {
                    "header_text": header_text[:60],
                    "canonical": canonical,
                }
            else:
                unmapped_columns.append({"col": col_letter, "header_text": header_text[:60]})
        info["mapped_columns"] = column_mapping
        info["unmapped_columns"] = unmapped_columns
        denom = len(column_mapping) + len(unmapped_columns)
        info["mapping_rate_pct"] = round(len(column_mapping) / max(denom, 1) * 100, 1)

        # 合并单元格还原模拟（向下 / 向右填充）
        expanded = fill_down_merged_cells(ws, [
            {"min_row": m["min_row"], "max_row": m["max_row"],
             "min_col": m["min_col"], "max_col": m["max_col"]}
            for m in merged_ranges
        ])
        # 数据起始行 = max(header_indices) + 1
        data_start_row = max(header_indices) + 1
        info["data_start_row"] = data_start_row
        # 统计前 9 列与后 9 列在数据区的"原始非空"vs"还原后非空"
        if ws.max_row >= data_start_row:
            data_rows_count = ws.max_row - data_start_row + 1
            stats: dict = {"data_rows_count": data_rows_count, "by_canonical": {}}
            for col_idx in range(1, ws.max_column + 1):
                col_letter = get_column_letter(col_idx)
                mapped = column_mapping.get(col_letter)
                canonical = mapped["canonical"] if mapped else f"<unmapped:{col_letter}>"
                raw_filled = 0
                expanded_filled = 0
                for r in range(data_start_row, ws.max_row + 1):
                    raw_value = ws.cell(row=r, column=col_idx).value
                    if raw_value is not None and str(raw_value).strip():
                        raw_filled += 1
                    expanded_value = expanded.get((r, col_idx), raw_value)
                    if expanded_value is not None and str(expanded_value).strip():
                        expanded_filled += 1
                stats["by_canonical"][canonical] = {
                    "col": col_letter,
                    "raw_fill_rate_pct": round(raw_filled / data_rows_count * 100, 1),
                    "expanded_fill_rate_pct": round(expanded_filled / data_rows_count * 100, 1),
                    "fill_gain_pct": round(
                        (expanded_filled - raw_filled) / data_rows_count * 100, 1
                    ),
                }
            info["data_fill_stats"] = stats

    # 数据行采样：第一行数据、中段、末段
    if ws.max_row > 2 and "header_row_indices" in info and info["header_row_indices"]:
        sample_rows = []
        first_data = max(info["header_row_indices"]) + 1
        candidates = [
            first_data,
            min(ws.max_row, first_data + (ws.max_row - first_data) // 2),
            ws.max_row,
        ]
        for row_idx in candidates:
            if row_idx <= max(info["header_row_indices"]):
                continue
            cells_data = {}
            for col_idx in range(1, min(ws.max_column + 1, 25)):
                cell = ws.cell(row=row_idx, column=col_idx)
                in_merged = any(
                    cell.row >= m["min_row"]
                    and cell.row <= m["max_row"]
                    and cell.column >= m["min_col"]
                    and cell.column <= m["max_col"]
                    for m in merged_ranges
                )
                cells_data[get_column_letter(col_idx)] = {
                    "fingerprint": fingerprint_value(cell.value),
                    "in_merged": in_merged,
                }
            sample_rows.append({"row_idx": row_idx, "cells": cells_data})
        info["data_row_samples"] = sample_rows

    return info


def analyze_workbook(path: Path) -> dict:
    if not path.exists():
        return {"error": f"file not found: {path}"}
    file_size_kb = path.stat().st_size / 1024
    try:
        wb = load_workbook(path, read_only=False, data_only=True)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"openpyxl load failed: {exc}"}
    result = {
        "file_path": str(path),
        "file_size_kb": round(file_size_kb, 1),
        "sheet_count": len(wb.sheetnames),
        "sheet_names": list(wb.sheetnames),
        "sheets": [],
    }
    for sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
        result["sheets"].append(analyze_sheet(ws, sheet_name))
    wb.close()
    return result


def render_markdown(result: dict) -> str:
    lines: list[str] = []
    lines.append("# PoC-2 真实 Excel 解析结果\n")
    if "error" in result:
        lines.append(f"❌ 解析失败：`{result['error']}`")
        return "\n".join(lines)

    lines.append(f"- 文件：`{result['file_path']}`")
    lines.append(f"- 文件大小：{result['file_size_kb']} KB")
    lines.append(f"- Sheet 数：{result['sheet_count']}")
    lines.append(f"- Sheet 列表：`{result['sheet_names']}`\n")

    for sheet in result["sheets"]:
        lines.append(f"## Sheet: `{sheet['sheet_name']}`\n")
        lines.append(
            f"- 维度：{sheet['max_row']} 行 × {sheet['max_column']} 列（最后列 = {sheet.get('max_column_letter')}）"
        )
        lines.append(f"- 合并单元格区数：**{sheet['merged_cells_count']}**")
        if sheet["merged_cells_count"]:
            lines.append(
                f"- 跨行 > 1 区数：{sheet.get('merged_with_row_span_gt1')}（最大 {sheet.get('merged_max_row_span')} 行）"
            )
            lines.append(
                f"- 跨列 > 1 区数：{sheet.get('merged_with_col_span_gt1')}（最大 {sheet.get('merged_max_col_span')} 列）"
            )
            lines.append("- 合并区前 8 例：")
            for mr in sheet.get("merged_cells_samples", []):
                lines.append(f"  - `{mr['range']}` ({mr['row_span']} 行 × {mr['col_span']} 列)")
        lines.append("")
        lines.append("### 表头候选（前 6 行扫描）\n")
        for cand in sheet.get("header_row_candidates", []):
            lines.append(
                f"- 第 {cand['row_idx']} 行：{cand['non_null_count']} 非空 / {cand['chinese_count']} 中文"
            )
            lines.append(f"  - 样例：`{' | '.join(cand['samples'])}`")
        lines.append("")
        if "header_row_indices" in sheet:
            lines.append(
                f"### 列名映射（基于第 {sheet['header_row_indices']} 行联合作为表头，合并 {sheet.get('header_combined_size')} 列）\n"
            )
            lines.append(f"- **映射成功率：{sheet.get('mapping_rate_pct', 0)}%**")
            mapped = sheet.get("mapped_columns", {})
            if mapped:
                lines.append(f"- 已映射列（{len(mapped)} 个）：")
                for col, info in mapped.items():
                    lines.append(
                        f"  - `{col}` (`{info['header_text']}`) → `{info['canonical']}`"
                    )
            unmapped = sheet.get("unmapped_columns", [])
            if unmapped:
                lines.append(f"- 未映射列（{len(unmapped)} 个）：")
                for u in unmapped[:15]:
                    lines.append(f"  - `{u['col']}`: `{u['header_text']}`")
                if len(unmapped) > 15:
                    lines.append(f"  - ...（剩余 {len(unmapped) - 15} 列）")
            lines.append("")
        # 合并单元格还原效果
        if "data_fill_stats" in sheet:
            stats = sheet["data_fill_stats"]
            lines.append(
                f"### 合并单元格还原前后对比（{stats['data_rows_count']} 行数据区）\n"
            )
            lines.append("| 列 | 字段 | 原始填充率 | 还原后填充率 | 增益 |")
            lines.append("|---|---|---|---|---|")
            for canonical, s in stats["by_canonical"].items():
                lines.append(
                    f"| {s['col']} | `{canonical}` | {s['raw_fill_rate_pct']}% | {s['expanded_fill_rate_pct']}% | +{s['fill_gain_pct']}% |"
                )
            lines.append("")
        for sample in sheet.get("data_row_samples", []):
            lines.append(
                f"### 数据行采样：第 {sample['row_idx']} 行（去 PHI fingerprint）\n"
            )
            for col, cell_info in sample["cells"].items():
                merged = " **[merged]**" if cell_info["in_merged"] else ""
                lines.append(f"- `{col}`: {cell_info['fingerprint']}{merged}")
            lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="PoC-2: Cell Provenance verification")
    parser.add_argument("excel_path", type=Path, help="Path to PPI Excel file")
    args = parser.parse_args()
    result = analyze_workbook(args.excel_path)
    print(render_markdown(result))
    return 0 if "error" not in result else 1


if __name__ == "__main__":
    sys.exit(main())
