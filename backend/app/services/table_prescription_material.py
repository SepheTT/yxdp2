"""Generic table material with source cell coordinates."""
from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils.cell import column_index_from_string, get_column_letter

from app.services.table_supply_days import compute_supply_days

MAX_ROWS = 5000
MAX_COLUMNS = 256
SOURCE_IDENTITY = ('file_id', 'file_hash', 'sheet', 'source_type')
FORMULA_GAP = 'formula_cell_requires_verified_value'


class TableMaterialError(ValueError):
    """Structural codes only; never include patient values in errors."""


def _string(value: object, *, strip: bool = True) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip() if strip else str(value)


def prepare_table_prescriptions(path: Path | str, *, file_id: str, sheet: str,
                                header_rows: list[int], data_start_row: int,
                                column_mapping: dict[str, str],
                                mapping_version: str = "coordinates/v1",
                                 group_key_field: str | None = None,
                                supply_days_mapping: dict[str,str] | None = None,
                                group_continuation: str | None = None,
                                tool_inputs: dict[str, dict[str, str | dict[str, str]]] | None = None,
                                tool_definitions: list[dict] | None = None,
                                allow_partial: bool = False) -> dict:
    path = Path(path)
    if not file_id or not sheet or not mapping_version:
        raise TableMaterialError("input_identity_required")
    if (len(header_rows) not in (1, 2) or any(type(r) is not int or r < 1 for r in header_rows)
            or header_rows != sorted(set(header_rows))
            or (len(header_rows) == 2 and header_rows[1] != header_rows[0] + 1)
            or type(data_start_row) is not int or data_start_row <= max(header_rows)):
        raise TableMaterialError("invalid_header_or_data_rows")
    columns = {}
    column_mapping = dict(column_mapping)
    entries = sorted(column_mapping.items()) if allow_partial else column_mapping.items()
    for field, letter in entries:
        allowed = isinstance(field, str) and bool(field.strip()) and len(field) <= 128
        if not allowed or not isinstance(letter, str):
            raise TableMaterialError("invalid_mapping_field")
        try:
            columns[field] = column_index_from_string(letter.upper())
            if allow_partial:
                column_mapping[field] = get_column_letter(columns[field])
        except ValueError as exc:
            raise TableMaterialError("invalid_column_coordinate") from exc
    if len(set(columns.values())) != len(columns):
        raise TableMaterialError("mapping_column_conflict")
    if (not columns or (group_key_field is not None and group_key_field not in columns)):
        raise TableMaterialError("required_columns_missing")
    source_bytes = path.read_bytes()
    file_hash = hashlib.sha256(source_bytes).hexdigest()
    source_identity = dict(file_id=file_id, file_hash=file_hash, sheet=sheet, source_type='spreadsheet')
    merges = {}
    workbook = None
    try:
        if path.suffix.lower() == ".xlsx":
            workbook = load_workbook(io.BytesIO(source_bytes), read_only=False, data_only=False)
            if sheet not in workbook.sheetnames:
                raise TableMaterialError("sheet_not_found")
            ws = workbook[sheet]
            rows, width = ws.max_row, ws.max_column
            if rows - data_start_row + 1 > MAX_ROWS or width > MAX_COLUMNS:
                raise TableMaterialError("table_bounds_exceeded")
            for area in ws.merged_cells.ranges:
                if area.min_row < data_start_row <= area.max_row:
                    raise TableMaterialError("merge_crosses_data_boundary")
                if area.min_row >= data_start_row and sum(
                        area.min_col <= col <= area.max_col for col in columns.values()) > 1:
                    raise TableMaterialError("data_merge_mapping_conflict")
                for row in range(area.min_row, area.max_row + 1):
                    for col in range(area.min_col, area.max_col + 1):
                        merges[row, col] = (area.min_row, area.min_col, area.max_row, area.max_col)

            def raw(row: int, col: int) -> str:
                cell = ws.cell(row, col)
                if cell.data_type == "f":
                    raise TableMaterialError(FORMULA_GAP)
                return _string(cell.value, strip=False)
        elif path.suffix.lower() == ".csv" or (allow_partial and path.suffix.lower() == ".tsv"):
            with io.TextIOWrapper(io.BytesIO(source_bytes), encoding="utf-8-sig", newline="") as handle:
                matrix = list(csv.reader(handle, delimiter='\t' if path.suffix.lower() == '.tsv' else ','))
            rows, width = len(matrix), max((len(r) for r in matrix), default=0)
            if rows - data_start_row + 1 > MAX_ROWS or width > MAX_COLUMNS:
                raise TableMaterialError("table_bounds_exceeded")

            def raw(row: int, col: int) -> str:
                value = matrix[row - 1][col - 1] if col <= len(matrix[row - 1]) else ""
                if allow_partial and value.startswith('='):
                    raise TableMaterialError(FORMULA_GAP)
                return value
        else:
            raise TableMaterialError("unsupported_table_format")
        if data_start_row > rows:
            raise TableMaterialError("empty_data_rows")
        if max(columns.values()) > width:
            raise TableMaterialError("mapping_or_data_out_of_bounds")

        def resolved(row: int, col: int, *, partial: bool = False) -> tuple[str | None, dict]:
            area = merges.get((row, col), (row, col, row, col))
            anchor = f"{get_column_letter(area[1])}{area[0]}"
            coord = f"{get_column_letter(col)}{row}"
            ref_id = hashlib.sha256(json.dumps([file_id, file_hash, sheet, coord],
                                              ensure_ascii=False).encode()).hexdigest()
            try:
                raw_text = raw(area[0], area[1])
            except TableMaterialError as exc:
                if not partial or str(exc) != FORMULA_GAP:
                    raise
                return None, dict(coordinate=coord, anchor=anchor, reason=FORMULA_GAP)
            value = raw_text.strip()
            return value, {"ref_id": ref_id, "file_id": file_id, "file_hash": file_hash,
                           "sheet": sheet, "coordinate": coord, "anchor": anchor,
                           "merged_range": f"{anchor}:{get_column_letter(area[3])}{area[2]}",
                           "value": value, "raw_text": raw_text}

        headers = [{"column": get_column_letter(col),
                    "levels": [resolved(row, col, partial=allow_partial)[0] or '' for row in header_rows]}
                   for col in range(1, width + 1)]
        if group_continuation not in ((None, 'previous', 'unconfirmed') if allow_partial else (None, 'previous')):
            raise TableMaterialError('group_continuation_invalid')
        bindings = {} if tool_inputs is None else tool_inputs
        definitions = {d['tool']: d['inputs'] for d in tool_definitions or []}
        if not isinstance(bindings, dict) or set(bindings) - definitions.keys():
            raise TableMaterialError('tool_inputs_invalid')
        from app.services.check_runner.model import binding_column
        extraction_columns = set()
        for tool, inputs in definitions.items():
            selected = bindings.get(tool, {})
            if not isinstance(selected, dict) or set(selected) - {i['key'] for i in inputs}:
                raise TableMaterialError('tool_inputs_invalid')
            for value in selected.values():
                if isinstance(value, str) and not value.strip():
                    continue  # an empty choice is "not selected"; the required check below reports it
                try:
                    column = binding_column(value)
                except ValueError as exc:
                    raise TableMaterialError('tool_inputs_invalid') from exc
                if column not in columns:
                    raise TableMaterialError('tool_inputs_invalid')
                if isinstance(value, dict):
                    extraction_columns.add(column)
            if any(i['required'] and not selected.get(i['key']) for i in inputs):
                raise TableMaterialError('tool_inputs_required')
        if len(extraction_columns) > 1:
            raise TableMaterialError('tool_inputs_split_columns_conflict')
        calculation_mapping = supply_days_mapping or {}
        if allow_partial and calculation_mapping:
            raise TableMaterialError('calculation_mapping_invalid')
        if (not isinstance(calculation_mapping,dict) or set(calculation_mapping)-{'specification','quantity','dose','frequency','route','packaging','raw_name','dosage_form'}
                or any(f not in columns for f in calculation_mapping.values())):
            raise TableMaterialError('calculation_mapping_invalid')
        objects, groups = [], {}
        previous_identity = None
        for row in range(data_start_row, rows + 1):
            cells = {field: resolved(row, col, partial=allow_partial) for field, col in columns.items()}
            if not any(value or value is None for value, _ in cells.values()):
                continue
            key = cells[group_key_field][0] if group_key_field else None
            identity = ('key', key) if key else ('row', row)
            if (group_key_field and not key and group_continuation == 'previous' and previous_identity is not None
                    and (not allow_partial or key == '')):
                identity = previous_identity
            unknown = allow_partial and bool(group_key_field) and identity == ('row', row)
            if identity not in groups:
                item_key = hashlib.sha256(json.dumps([file_id, file_hash, sheet, identity], ensure_ascii=False).encode()).hexdigest()
                obj = dict(item_key=item_key, group_key=key, row_indices=[], rows=[], cell_refs={}, gaps=[])
                if group_key_field and not key:
                    obj['gaps'].append({'reason': 'group_key_missing', 'row': row})
                if allow_partial:
                    obj.update(source_identity, unreadable_cells=[], group_unknown=unknown)
                groups[identity] = obj
                objects.append(obj)
            obj = groups[identity]
            previous_identity = None if unknown else identity
            obj['row_indices'].append(row)
            material_row={'row': row, 'fields': {f: v for f, (v, _) in cells.items() if v is not None}}
            if allow_partial:
                material_row['original_text'] = '；'.join(
                    f'{field}：{value}' for field, value in material_row['fields'].items())
            if calculation_mapping:
                from app.services.table_supply_days import computed_daily_dose_mg
                calculation_fields={f:cells[k][0] for f,k in calculation_mapping.items()}
                calculation_refs={f:cells[k][1] for f,k in calculation_mapping.items()}
                supply=compute_supply_days(calculation_fields,calculation_refs)
                daily=computed_daily_dose_mg(calculation_fields,supply)
                material_row['calculations']={'supply_days':supply,'daily_dose_mg':str(daily) if daily is not None else None}
            obj['rows'].append(material_row)
            for field, (value, ref) in cells.items():
                if value is None:
                    obj['unreadable_cells'].append(dict(ref, field=field))
                    obj['gaps'].append(dict(ref, field=field, row=row))
                else:
                    obj['cell_refs'][ref['ref_id']] = dict(ref, field=field)
        if not objects:
            raise TableMaterialError('empty_data_rows')
        return dict(schema_version='user-table-material/v1', file_id=file_id, file_hash=file_hash,
                    sheet=sheet, header_rows=header_rows, data_start_row=data_start_row,
                    column_mapping=column_mapping, mapping_version=mapping_version,
                    group_key_field=group_key_field, supply_days_mapping=calculation_mapping, headers=headers, objects=objects,
                    **({'group_continuation': group_continuation} if group_continuation is not None else {}),
                    **({'tool_inputs': tool_inputs} if tool_inputs is not None else {}),
                    structure_preview={'objects': len(objects), 'rows': sum(len(o['rows']) for o in objects),
                                       'missing_group_keys': sum(any(gap['reason'] == 'group_key_missing'
                                           for gap in o['gaps']) for o in objects)})
    finally:
        if workbook is not None:
            workbook.close()


def frozen_source_identity(obj):
    refs = obj.get('cell_refs', {}).values()
    identities = {(ref['file_id'], ref['file_hash'], ref['sheet']) for ref in refs}
    if 'unreadable_cells' in obj:
        identity = {key: obj[key] for key in SOURCE_IDENTITY}
        declared = tuple(identity[key] for key in SOURCE_IDENTITY[:3])
        if (all(declared) and identity['source_type'] == 'spreadsheet'
                and (not identities or identities == {declared})):
            return identity
    elif len(identities) == 1:
        file_id, file_hash, sheet = next(iter(identities))
        return dict(file_id=file_id, file_hash=file_hash, sheet=sheet, source_type='spreadsheet')
    raise TableMaterialError('check_items_table_file_invalid')
