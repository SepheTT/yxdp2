from __future__ import annotations

import base64
import csv
import re
from pathlib import Path
from typing import Any

from openpyxl.utils.cell import get_column_letter

MAX_DATA_ROWS = 5000
MAX_SHEETS = 5

DEFAULT_COLUMN_ALIASES: dict[str, list[str]] = {
    "patient_id": ["患者ID", "患者编号", "病人编号", "病案号", "住院号", "门诊号"],
    "patient_name": ["患者姓名", "姓名", "病人姓名"],
    "gender": ["性别"],
    "age": ["年龄", "岁"],
    "department": ["科室", "病区", "就诊科室"],
    "prescription_id": ["处方号", "医嘱编号", "处方编号", "医嘱ID"],
    "prescription_date": ["处方日期", "开嘱时间", "医嘱时间", "日期"],
    "medications.raw_name": ["药品名称", "药名", "通用名称", "项目名称", "医嘱名称"],
    "medications.dose": ["剂量", "单次剂量", "每次用量"],
    "medications.frequency": ["频次", "频率", "给药频次"],
    "medications.route": ["给药途径", "用药途径", "途径"],
    "medications.duration": ["疗程", "用药天数", "天数", "持续时间"],
    "medications.diluent": ["溶媒", "稀释液", "配伍溶媒", "输液溶媒"],
    "medications.infusion_minutes": ["滴注时间", "输注时间", "输液时间", "滴速时间"],
    "medications.reconstitution_elapsed_hours": ["复溶后时间", "配制后时间", "配制至使用时间", "复溶至使用时间"],
    "medications.quantity": ["数量", "药品数量"],
    "medications.specification": ["规格", "药品规格"],
    "diagnoses": ["诊断", "出院诊断", "入院诊断", "西医诊断", "疾病诊断"],
    "doctor_id": ["医生ID", "医生工号", "开嘱医生", "医师"],
}

REQUIRED_CANONICAL_COLUMNS = ("patient_id", "medications.raw_name")


def sheet_name_token(sheet_name: str) -> str:
    raw = str(sheet_name or "").encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _normalize_label(value: Any) -> str:
    text = str(value or "").strip().lower()
    return re.sub(r"[\s_\-:：/\\|（）()［\]\[\]【】]+", "", text)


def _stringify_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _alias_map(parser_preset: dict[str, Any]) -> dict[str, list[str]]:
    merged = {key: list(values) for key, values in DEFAULT_COLUMN_ALIASES.items()}
    raw = parser_preset.get("column_mapping") if isinstance(parser_preset, dict) else None
    if isinstance(raw, dict):
        for key, values in raw.items():
            canonical = str(key or "").strip()
            if not canonical:
                continue
            if isinstance(values, list):
                merged.setdefault(canonical, [])
                merged[canonical].extend(str(item) for item in values if str(item or "").strip())
            elif str(values or "").strip():
                merged.setdefault(canonical, []).append(str(values))
    return merged


def _detect_header_row(rows: list[list[str]], aliases: dict[str, list[str]], max_header_rows: int) -> int:
    alias_tokens = {
        _normalize_label(alias)
        for values in aliases.values()
        for alias in values
        if _normalize_label(alias)
    }
    best_index = 0
    best_score = -1
    scan_limit = min(len(rows), max(1, min(max_header_rows + 4, 10)))
    for idx in range(scan_limit):
        labels = [_normalize_label(cell) for cell in rows[idx]]
        score = 0
        for label in labels:
            if not label:
                continue
            if label in alias_tokens or any(token and token in label for token in alias_tokens):
                score += 1
        if score > best_score:
            best_score = score
            best_index = idx
    return best_index


def _map_columns(header: list[str], aliases: dict[str, list[str]]) -> dict[str, dict[str, Any]]:
    normalized_header = [_normalize_label(value) for value in header]
    mapped: dict[str, dict[str, Any]] = {}
    for canonical, alias_values in aliases.items():
        alias_tokens = [_normalize_label(alias) for alias in alias_values if _normalize_label(alias)]
        for idx, label in enumerate(normalized_header):
            if not label:
                continue
            if label in alias_tokens or any(token and (token in label or label in token) for token in alias_tokens):
                mapped[canonical] = {
                    "col_idx": idx + 1,
                    "col_letter": get_column_letter(idx + 1),
                    "col_name": header[idx],
                }
                break
    return mapped


def _source_id(file_id: str, sheet_name: str, coord: str) -> str:
    return f"{file_id}:{sheet_name_token(sheet_name)}:{coord}"


def _cell_evidence(
    *,
    file_id: str,
    sheet_name: str,
    row_idx: int,
    col_idx: int,
    col_name: str,
    raw_value: str,
    evidence_subtype: str = "primary",
    merged_from_coord: str = "",
) -> dict[str, Any]:
    coord = f"{get_column_letter(col_idx)}{row_idx}"
    provenance = {
        "row_idx": row_idx,
        "sheet_name": sheet_name,
        "col_letter": get_column_letter(col_idx),
        "col_name": col_name,
        "raw_value": raw_value,
        "evidence_subtype": evidence_subtype,
    }
    if merged_from_coord:
        provenance["merged_from_coord"] = merged_from_coord
    return {
        "source_kind": "table_cell",
        "_evidence_source": "table_cell",
        "source_scope": "case",
        "source_id": _source_id(file_id, sheet_name, coord),
        "quote_text": raw_value[:320],
        "provenance": provenance,
    }


def _build_rows_for_sheet(
    *,
    matrix: list[list[str]],
    merged_from: dict[tuple[int, int], str],
    file_id: str,
    sheet_name: str,
    parser_preset: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any], list[dict[str, Any]]]:
    aliases = _alias_map(parser_preset)
    max_header_rows = int(parser_preset.get("max_header_rows") or 3) if isinstance(parser_preset, dict) else 3
    header_idx = _detect_header_row(matrix, aliases, max_header_rows)
    header = matrix[header_idx] if header_idx < len(matrix) else []
    mapped = _map_columns(header, aliases)
    rows: list[dict[str, Any]] = []
    provenance_items: list[dict[str, Any]] = []
    for row_offset, values in enumerate(matrix[header_idx + 1 :], start=header_idx + 2):
        if len(rows) >= MAX_DATA_ROWS:
            break
        mapped_values: dict[str, str] = {}
        raw_columns: dict[str, str] = {}
        cell_evidence: dict[str, dict[str, Any]] = {}
        for canonical, meta in mapped.items():
            col_idx = int(meta["col_idx"])
            raw_value = values[col_idx - 1] if col_idx - 1 < len(values) else ""
            if not raw_value:
                continue
            mapped_values[canonical] = raw_value
            raw_columns[canonical] = raw_value
            merged_coord = merged_from.get((row_offset, col_idx), "")
            evidence = _cell_evidence(
                file_id=file_id,
                sheet_name=sheet_name,
                row_idx=row_offset,
                col_idx=col_idx,
                col_name=str(meta.get("col_name") or ""),
                raw_value=raw_value,
                evidence_subtype="fallback" if merged_coord else "primary",
                merged_from_coord=merged_coord,
            )
            cell_evidence[canonical] = evidence
            provenance_items.append(evidence["provenance"] | {"source_id": evidence["source_id"]})
        if not any(str(value or "").strip() for value in mapped_values.values()):
            continue
        rows.append(
            {
                "row_idx": row_offset,
                "sheet_name": sheet_name,
                "mapped_values": mapped_values,
                "raw_columns": raw_columns,
                "cell_evidence": cell_evidence,
            }
        )

    sheet_meta = {
        "name": sheet_name,
        "header_row_idx": header_idx + 1,
        "row_count": len(rows),
        "mapped_columns": {
            key: {
                "col_letter": str(value.get("col_letter") or ""),
                "col_name": str(value.get("col_name") or ""),
            }
            for key, value in mapped.items()
        },
    }
    return rows, sheet_meta, provenance_items


def _xlsx_matrix(path: Path, *, max_sheets: int = MAX_SHEETS) -> list[tuple[str, list[list[str]], dict[tuple[int, int], str]]]:
    from openpyxl import load_workbook

    workbook = load_workbook(str(path), read_only=False, data_only=True)
    try:
        result: list[tuple[str, list[list[str]], dict[tuple[int, int], str]]] = []
        for sheet_name in workbook.sheetnames[:max_sheets]:
            worksheet = workbook[sheet_name]
            merged_values: dict[tuple[int, int], tuple[str, str]] = {}
            for merged_range in worksheet.merged_cells.ranges:
                top = worksheet.cell(merged_range.min_row, merged_range.min_col)
                top_value = _stringify_cell(top.value)
                top_coord = top.coordinate
                for row in range(merged_range.min_row, merged_range.max_row + 1):
                    for col in range(merged_range.min_col, merged_range.max_col + 1):
                        if row == merged_range.min_row and col == merged_range.min_col:
                            continue
                        merged_values[(row, col)] = (top_value, top_coord)
            max_row = min(worksheet.max_row or 0, MAX_DATA_ROWS + 10)
            max_col = min(worksheet.max_column or 0, 256)
            matrix: list[list[str]] = []
            merged_from: dict[tuple[int, int], str] = {}
            for row in range(1, max_row + 1):
                values: list[str] = []
                for col in range(1, max_col + 1):
                    merged = merged_values.get((row, col))
                    if merged:
                        values.append(merged[0])
                        if merged[0]:
                            merged_from[(row, col)] = merged[1]
                    else:
                        values.append(_stringify_cell(worksheet.cell(row, col).value))
                if any(values):
                    matrix.append(values)
                else:
                    matrix.append(values)
            result.append((sheet_name, matrix, merged_from))
        return result
    finally:
        workbook.close()


def _csv_matrix(path: Path) -> list[tuple[str, list[list[str]], dict[tuple[int, int], str]]]:
    rows: list[list[str]] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        for idx, row in enumerate(reader):
            if idx > MAX_DATA_ROWS + 10:
                break
            rows.append([_stringify_cell(value) for value in row])
    return [("Sheet1", rows, {})]


def _xls_matrix(path: Path) -> list[tuple[str, list[list[str]], dict[tuple[int, int], str]]]:
    try:
        import xlrd  # type: ignore
    except ImportError as exc:  # pragma: no cover - covered by deployment dependency
        raise RuntimeError("table_batch_xls_dependency_missing") from exc

    workbook = xlrd.open_workbook(str(path))
    result: list[tuple[str, list[list[str]], dict[tuple[int, int], str]]] = []
    for sheet in workbook.sheets()[:MAX_SHEETS]:
        rows: list[list[str]] = []
        for row_idx in range(min(sheet.nrows, MAX_DATA_ROWS + 10)):
            rows.append([_stringify_cell(sheet.cell_value(row_idx, col_idx)) for col_idx in range(sheet.ncols)])
        result.append((sheet.name, rows, {}))
    return result


def parse_table_file(path: Path, *, file_id: str, file_name: str, parser_preset: dict[str, Any]) -> dict[str, Any]:
    suffix = path.suffix.lower()
    if suffix == ".csv":
        sheet_payloads = _csv_matrix(path)
    elif suffix == ".xls":
        sheet_payloads = _xls_matrix(path)
    else:
        sheet_payloads = _xlsx_matrix(path)
    parser_warnings: list[dict[str, Any]] = []
    selected_sheet_name = str(parser_preset.get("sheet_name") or "").strip() if isinstance(parser_preset, dict) else ""
    # CSV files do not have workbook sheets; "Sheet1" is only a synthetic label.
    if selected_sheet_name and suffix != ".csv":
        selected_payloads = [item for item in sheet_payloads if item[0] == selected_sheet_name]
        sheet_strategy = str(parser_preset.get("sheet_strategy") or "").strip() if isinstance(parser_preset, dict) else ""
        if selected_payloads or sheet_strategy != "first_non_empty":
            sheet_payloads = selected_payloads
        else:
            fallback_payloads = [
                item for item in sheet_payloads
                if any(any(str(cell or "").strip() for cell in row) for row in item[1])
            ]
            sheet_payloads = fallback_payloads[:1]
            if sheet_payloads:
                parser_warnings.append({
                    "code": "sheet_name_fallback",
                    "configured_sheet_name": selected_sheet_name,
                    "selected_sheet_name": sheet_payloads[0][0],
                    "sheet_strategy": sheet_strategy,
                })

    all_rows: list[dict[str, Any]] = []
    sheets: list[dict[str, Any]] = []
    provenance: list[dict[str, Any]] = []
    for sheet_name, matrix, merged_from in sheet_payloads:
        if not matrix:
            continue
        rows, sheet_meta, sheet_provenance = _build_rows_for_sheet(
            matrix=matrix,
            merged_from=merged_from,
            file_id=file_id,
            sheet_name=sheet_name,
            parser_preset=parser_preset,
        )
        sheets.append(sheet_meta)
        all_rows.extend(rows)
        provenance.extend(sheet_provenance)
        if len(all_rows) >= MAX_DATA_ROWS:
            all_rows = all_rows[:MAX_DATA_ROWS]
            break

    mapped_keys = {key for sheet in sheets for key in (sheet.get("mapped_columns") or {}).keys()}
    required_hit = sum(1 for key in REQUIRED_CANONICAL_COLUMNS if key in mapped_keys)
    mapped_hit = len(mapped_keys)
    total_alias_keys = len(_alias_map(parser_preset))
    return {
        "schema_version": "table_sheet_v1",
        "parser_version": "ppi_table_parser_v1",
        "source_file_id": file_id,
        "source_file_name": file_name,
        "sheet_count": len(sheets),
        "sheets": sheets,
        "rows": all_rows,
        "cell_provenance": provenance,
        "parse_layer_pass_rate": {
            "merged_cell_restoration": 100.0,
            "column_mapping_hit": round(mapped_hit / max(1, total_alias_keys) * 100, 2),
            "patient_grouping_consistency": 0.0,
            "drug_class_normalization": 0.0,
            "dose_split_accuracy": 0.0,
            "frequency_normalization": 0.0,
            "route_normalization": 0.0,
            "duration_extraction": 0.0,
            "indication_tags_accuracy": 0.0,
            "cell_provenance_completeness": 100.0 if provenance else 0.0,
            "insufficient_abuse_rate": 0.0,
        },
        "parser_diagnostics": {
            "required_column_hit_count": required_hit,
            "required_column_count": len(REQUIRED_CANONICAL_COLUMNS),
            "mapped_column_keys": sorted(mapped_keys),
            "warnings": parser_warnings,
        },
        "parser_warnings": parser_warnings,
    }
