"""Shared table-to-prescription owner; pure source material with explicit legacy replay."""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils.cell import column_index_from_string, get_column_letter

from app.services.ppi_review_content import identify_drug, load_content
from app.services.table_supply_days import compute_supply_days
from app.services.terminology_vocabulary import VocabularySnapshot, load_seed, validate_legacy_ref

PRESCRIPTION_FIELDS = {"serial", "prescription_id", "prescription_date", "patient_id",
                       "patient_name", "gender", "age", "department", "doctor_id", "diagnoses"}
MEDICATION_FIELDS = {"raw_name", "specification", "quantity", "packaging", "dose", "frequency",
                     "route", "amount", "antibiotic_level", "duration", "diluent",
                     "infusion_minutes", "reconstitution_elapsed_hours"}
MAX_ROWS = 5000
MAX_COLUMNS = 256
MAX_MEDICATIONS = 100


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
                                terminology_ref: dict | None = None,
                                terminology_snapshot: VocabularySnapshot | None = None,
                                generic: bool = False, group_key_field: str | None = None,
                                supply_days_mapping: dict[str,str] | None = None,
                                group_continuation: str | None = None,
                                tool_inputs: dict[str, dict[str, str | dict[str, str]]] | None = None,
                                tool_definitions: list[dict] | None = None) -> dict:
    legacy = terminology_ref is not None and terminology_ref.get('mode') == 'legacy'
    if legacy:
        if terminology_snapshot is not None:
            raise ValueError('terminology_legacy_snapshot_conflict')
        validate_legacy_ref(terminology_ref)
        snapshot = None
    elif terminology_snapshot is not None:
        snapshot = terminology_snapshot
        if terminology_ref is not None and terminology_ref != snapshot.ref:
            raise ValueError('terminology_ref_unavailable')
    else:
        snapshot = None if generic else load_seed(terminology_ref)
    path = Path(path)
    if not file_id or not sheet or not mapping_version:
        raise TableMaterialError("input_identity_required")
    if (len(header_rows) not in (1, 2) or any(type(r) is not int or r < 1 for r in header_rows)
            or header_rows != sorted(set(header_rows))
            or (len(header_rows) == 2 and header_rows[1] != header_rows[0] + 1)
            or type(data_start_row) is not int or data_start_row <= max(header_rows)):
        raise TableMaterialError("invalid_header_or_data_rows")
    columns = {}
    for field, letter in column_mapping.items():
        allowed = (isinstance(field, str) and bool(field.strip()) and len(field) <= 128) if generic else (field in PRESCRIPTION_FIELDS or (field.startswith("medications.")
                   and field.split(".", 1)[1] in MEDICATION_FIELDS))
        if not allowed or not isinstance(letter, str):
            raise TableMaterialError("invalid_mapping_field")
        try:
            columns[field] = column_index_from_string(letter.upper())
        except ValueError as exc:
            raise TableMaterialError("invalid_column_coordinate") from exc
    if len(set(columns.values())) != len(columns):
        raise TableMaterialError("mapping_column_conflict")
    if generic and (not columns or (group_key_field is not None and group_key_field not in columns)):
        raise TableMaterialError("required_columns_missing")
    if not generic and not {"prescription_id", "medications.raw_name"} <= columns.keys():
        raise TableMaterialError("required_columns_missing")
    file_hash = hashlib.sha256(path.read_bytes()).hexdigest()
    merges = {}
    workbook = None
    try:
        if path.suffix.lower() == ".xlsx":
            workbook = load_workbook(path, read_only=False, data_only=False)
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
                    raise TableMaterialError("formula_cell_requires_verified_value")
                return _string(cell.value, strip=legacy)
        elif path.suffix.lower() == ".csv":
            with path.open(encoding="utf-8-sig", newline="") as handle:
                matrix = list(csv.reader(handle))
            rows, width = len(matrix), max((len(r) for r in matrix), default=0)
            if rows - data_start_row + 1 > MAX_ROWS or width > MAX_COLUMNS:
                raise TableMaterialError("table_bounds_exceeded")

            def raw(row: int, col: int) -> str:
                value = matrix[row - 1][col - 1] if col <= len(matrix[row - 1]) else ""
                return value.strip() if legacy else value
        else:
            raise TableMaterialError("unsupported_table_format")
        if data_start_row > rows or max(columns.values()) > width:
            raise TableMaterialError("mapping_or_data_out_of_bounds")

        def resolved(row: int, col: int) -> tuple[str, dict]:
            area = merges.get((row, col), (row, col, row, col))
            anchor = f"{get_column_letter(area[1])}{area[0]}"
            coord = f"{get_column_letter(col)}{row}"
            ref_id = hashlib.sha256(json.dumps([file_id, file_hash, sheet, coord],
                                              ensure_ascii=False).encode()).hexdigest()
            raw_text = raw(area[0], area[1])
            value = raw_text.strip()
            return value, {"ref_id": ref_id, "file_id": file_id, "file_hash": file_hash,
                           "sheet": sheet, "coordinate": coord, "anchor": anchor,
                           "merged_range": f"{anchor}:{get_column_letter(area[3])}{area[2]}",
                           "value": value, **({"raw_text": raw_text} if not legacy else {})}

        headers = [{"column": get_column_letter(col),
                    "levels": [resolved(row, col)[0] for row in header_rows]}
                   for col in range(1, width + 1)]
        if generic:
            if group_continuation not in (None, 'previous'):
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
            if (not isinstance(calculation_mapping,dict) or set(calculation_mapping)-{'specification','quantity','dose','frequency','route','packaging','raw_name','dosage_form'}
                    or any(f not in columns for f in calculation_mapping.values())):
                raise TableMaterialError('calculation_mapping_invalid')
            objects, groups = [], {}
            previous_identity = None
            for row in range(data_start_row, rows + 1):
                cells = {field: resolved(row, col) for field, col in columns.items()}
                if not any(value for value, _ in cells.values()):
                    continue
                key = cells[group_key_field][0] if group_key_field else None
                identity = ('key', key) if key else ('row', row)
                if group_key_field and not key and group_continuation == 'previous' and previous_identity is not None:
                    identity = previous_identity
                if identity not in groups:
                    item_key = hashlib.sha256(json.dumps([file_id, file_hash, sheet, identity], ensure_ascii=False).encode()).hexdigest()
                    obj = dict(item_key=item_key, group_key=key, row_indices=[], rows=[], cell_refs={}, gaps=[])
                    if group_key_field and not key:
                        obj['gaps'].append({'reason': 'group_key_missing', 'row': row})
                    groups[identity] = obj
                    objects.append(obj)
                obj = groups[identity]
                previous_identity = identity
                obj['row_indices'].append(row)
                material_row={'row': row, 'fields': {f: v for f, (v, _) in cells.items()}}
                if calculation_mapping:
                    from app.services.table_supply_days import computed_daily_dose_mg
                    calculation_fields={f:cells[k][0] for f,k in calculation_mapping.items()}
                    calculation_refs={f:cells[k][1] for f,k in calculation_mapping.items()}
                    supply=compute_supply_days(calculation_fields,calculation_refs)
                    daily=computed_daily_dose_mg(calculation_fields,supply)
                    material_row['calculations']={'supply_days':supply,'daily_dose_mg':str(daily) if daily is not None else None}
                obj['rows'].append(material_row)
                for field, (_, ref) in cells.items():
                    obj['cell_refs'][ref['ref_id']] = dict(ref, field=field)
            return dict(schema_version='user-table-material/v1', file_id=file_id, file_hash=file_hash,
                        sheet=sheet, header_rows=header_rows, data_start_row=data_start_row,
                        column_mapping=column_mapping, mapping_version=mapping_version,
                        group_key_field=group_key_field, supply_days_mapping=calculation_mapping, headers=headers, objects=objects,
                        **({'group_continuation': group_continuation} if group_continuation is not None else {}),
                        **({'tool_inputs': tool_inputs} if tool_inputs is not None else {}),
                        structure_preview={'objects': len(objects), 'rows': sum(len(o['rows']) for o in objects),
                                           'missing_group_keys': sum(bool(o['gaps']) for o in objects)})
        content = load_content()
        prescriptions = []
        groups_by_business_key = {}
        current = None
        last_key = None
        for row in range(data_start_row, rows + 1):
            cells = {field: resolved(row, col) for field, col in columns.items()}
            all_cells = [resolved(row, col) for col in range(1, width + 1)]
            if not any(value for value, _ in all_cells):
                current, last_key = None, None
                continue
            business_key = cells["prescription_id"][0]
            key_area = merges.get((row, columns["prescription_id"]))
            group_key = ("merge", key_area) if key_area else ("key", business_key)
            if not business_key:
                group_key = ("orphan", row)
            if current is None or group_key != last_key:
                item_key = hashlib.sha256(json.dumps([file_id, file_hash, sheet, row],
                                                    ensure_ascii=False).encode()).hexdigest()
                current = {"item_key": item_key, "sheet": sheet, "row_indices": [],
                           "fields": {}, "cell_refs": {}, "medications": [],
                           "gaps": [], "status": "ready"}
                prescriptions.append(current)
                last_key = group_key
                if not business_key:
                    current["gaps"].append({"reason": "orphan_drug_row", "row": row})
                else:
                    previous = groups_by_business_key.get(business_key, [])
                    if previous:
                        current["gaps"].append({"reason": "repeated_prescription_key", "row": row})
                        for old in previous:
                            old["gaps"].append({"reason": "repeated_prescription_key", "row": row})
                    groups_by_business_key.setdefault(business_key, []).append(current)
            current["row_indices"].append(row)
            for field in PRESCRIPTION_FIELDS & columns.keys():
                value, ref = cells[field]
                current["cell_refs"][ref["ref_id"]] = dict(ref, field=field)
                if value:
                    if field in current["fields"] and current["fields"][field] != value:
                        current["gaps"].append({"reason": "prescription_field_conflict", "field": field, "row": row})
                    else:
                        current["fields"][field] = value
                area = merges.get((row, columns[field]))
                if key_area and area and (area[0] < key_area[0] or area[2] > key_area[2]):
                    current["gaps"].append({"reason": "prescription_merge_crosses_group", "field": field, "row": row})
            fields, refs = {}, {}
            for field in columns:
                if field.startswith("medications."):
                    value, ref = cells[field]
                    name = field.split(".", 1)[1]
                    fields[name] = value
                    refs[name] = dict(ref, field=field)
                    area = merges.get((row, columns[field]))
                    if area and area[2] > area[0]:
                        current["gaps"].append({"reason": "drug_field_spans_rows", "field": field, "row": row})
            if not fields.get("raw_name"):
                current["gaps"].append({"reason": "drug_name_missing", "row": row})
            medication = {"medication_id": f"{current['item_key']}:r{row}", "row": row,
                          "fields": fields, "cell_refs": refs,
                          "drug_identity": identify_drug(fields.get("raw_name", ""), content["vocabulary"]),
                          "supply_days": compute_supply_days(fields, refs, snapshot=snapshot, legacy=legacy),
                          "all_cells": [ref for _, ref in all_cells]}
            if medication["drug_identity"]["class"] == "ambiguous":
                current["gaps"].append({"reason": "ambiguous_drug_identity", "row": row})
            if (medication["drug_identity"]["class"] == "other"
                    and fields.get("raw_name", "").strip().casefold() in {"ppi", "p-cab", "质子泵抑制剂"}):
                current["gaps"].append({"reason": "drug_class_label_without_agent", "row": row})
            current["medications"].append(medication)
        for prescription in prescriptions:
            if not legacy:
                prescription['terminology_ref'] = snapshot.ref
            if len(prescription["medications"]) > MAX_MEDICATIONS:
                prescription["gaps"].append({"reason": "medication_count_exceeded"})
            if prescription["gaps"]:
                prescription["status"] = "blocked"
            prescription["ppi_medication_ids"] = [m["medication_id"] for m in prescription["medications"]
                                                    if m["drug_identity"]["class"] == "PPI"]
        result = {"schema_version": "table-prescription-material/v1", "file_id": file_id,
                  "file_hash": file_hash, "sheet": sheet, "header_rows": header_rows,
                  "data_start_row": data_start_row, "mapping_version": mapping_version,
                  "column_mapping": {k: get_column_letter(v) for k, v in columns.items()},
                  "vocabulary_version": content["vocabulary"]["version"],
                  "headers": headers, "prescriptions": prescriptions}
        if not legacy:
            result['terminology_ref'] = snapshot.ref
        result["structure_preview"] = structure_preview(result)
        return result
    finally:
        if workbook is not None:
            workbook.close()


def structure_preview(material: dict) -> dict:
    """Counts/coordinates only; no patient fields, titles or patient hashes."""
    prescriptions = material["prescriptions"]
    drugs = [drug for p in prescriptions for drug in p["medications"]]
    return {"prescriptions": len(prescriptions), "drug_lines": len(drugs),
            "ppi_prescriptions": sum(bool(p["ppi_medication_ids"]) for p in prescriptions),
            "ppi_lines": sum(m["drug_identity"]["class"] == "PPI" for m in drugs),
            "pcab_lines": sum(m["drug_identity"]["class"] == "P-CAB" for m in drugs),
            "supply_days_computed": sum(m["supply_days"]["status"] == "computed" for m in drugs),
            "supply_days_gaps": sum(m["supply_days"]["status"] == "gap" for m in drugs),
            "blocked_prescriptions": sum(p["status"] == "blocked" for p in prescriptions),
            "groups": [{"rows": p["row_indices"], "drug_lines": len(p["medications"]),
                        "status": p["status"], "gap_reasons": sorted({g["reason"] for g in p["gaps"]})}
                       for p in prescriptions]}
