from __future__ import annotations

import json
import re
from typing import Any

from app.skills_runtime.prescription_review_engine.table_parser import DEFAULT_COLUMN_ALIASES

PARSER_VERSION = "ppi_prescription_json_parser_v1"
SHEET_NAME = "JSON"
MAX_RECORDS = 500
MAX_DRUG_ROWS = 5000


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value).strip()


def _safe_token(value: Any, fallback: str) -> str:
    text = re.sub(r"[^A-Za-z0-9_.:-]+", "_", _text(value))
    return text.strip("_")[:80] or fallback


def _json_path(*parts: Any) -> str:
    path = "$"
    for part in parts:
        if isinstance(part, int):
            path += f"[{part}]"
        else:
            path += f".{part}"
    return path


def _load_payload(payload: Any) -> dict[str, Any] | list[Any]:
    if isinstance(payload, (dict, list)):
        return payload
    text = _text(payload)
    if not text:
        raise ValueError("prescription_json_payload_empty")
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"prescription_json_invalid: {exc.msg}") from exc
    if not isinstance(parsed, (dict, list)):
        raise ValueError("prescription_json_root_must_be_object_or_array")
    return parsed


def _records_from_payload(payload: dict[str, Any] | list[Any]) -> tuple[list[dict[str, Any]], str, list[dict[str, Any]]]:
    warnings: list[dict[str, Any]] = []
    if isinstance(payload, list):
        records = payload
        job_id = "inline-json"
    else:
        job_id = _text(payload.get("job_id")) or "inline-json"
        if isinstance(payload.get("records"), list):
            records = payload["records"]
        elif isinstance(payload.get("record"), list):
            records = payload["record"]
        elif isinstance(payload.get("record"), dict):
            records = [payload["record"]]
        else:
            raise ValueError("prescription_json_record_or_records_required")

    normalized = [record for record in records if isinstance(record, dict)]
    skipped = len(records) - len(normalized)
    if skipped:
        warnings.append({"code": "non_object_records_skipped", "count": skipped})
    if not normalized:
        raise ValueError("prescription_json_records_empty")
    if len(normalized) > MAX_RECORDS:
        raise ValueError("prescription_json_record_limit_exceeded")
    return normalized, job_id, warnings


def _record_key(record: dict[str, Any], record_index: int) -> str:
    patient = record.get("patient") if isinstance(record.get("patient"), dict) else {}
    return (
        _text(record.get("record_id"))
        or _text(record.get("prescription_no"))
        or _text(patient.get("id"))
        or f"record_{record_index + 1}"
    )


def _diagnosis_text(record: dict[str, Any]) -> str:
    raw = record.get("diagnosis")
    if isinstance(raw, list):
        # Use "、" (中文顿号) to match engine._diagnoses_text and record_findings projection
        # _record_diagnosis_text, keeping diagnosis joins consistent across runtime + output.
        return "、".join(_text(item) for item in raw if _text(item))
    return _text(raw)


def _duration_text(drug: dict[str, Any]) -> str:
    value = drug.get("days", drug.get("duration"))
    text = _text(value)
    if not text:
        return ""
    return text if re.search(r"(天|日|d|day|days)", text, flags=re.IGNORECASE) else f"{text}天"


def _dose_text(drug: dict[str, Any]) -> str:
    value = drug.get("dose")
    unit = _text(drug.get("dose_unit"))
    text = _text(value)
    if not text:
        return ""
    if unit and unit.lower() not in text.lower():
        return f"{text}{unit}"
    return text


def _frequency_text(drug: dict[str, Any]) -> str:
    frequency = _text(drug.get("frequency"))
    if frequency:
        return str(drug["frequency"])
    per_day = _text(drug.get("freq_per_day"))
    return f"{per_day}/day" if per_day else ""


def _drug_value(drug: dict[str, Any], key: str, raw_drug: dict[str, Any]) -> Any:
    if key in drug:
        return drug.get(key)
    return raw_drug.get(key)


def _row_mapped_values(record: dict[str, Any], drug: dict[str, Any], *, record_index: int) -> dict[str, str]:
    patient = record.get("patient") if isinstance(record.get("patient"), dict) else {}
    raw_drug = drug.get("raw_drug") if isinstance(drug.get("raw_drug"), dict) else {}
    record_key = _record_key(record, record_index)
    prescription_id = _text(record.get("prescription_no")) or _text(record.get("record_id")) or record_key
    values = {
        "patient_id": record_key,
        "patient_external_id": _text(patient.get("id")),
        "patient_name": _text(patient.get("name")),
        "gender": _text(patient.get("gender")),
        "age": _text(patient.get("age")),
        "department": _text(record.get("department")),
        "prescription_id": prescription_id,
        "doctor_id": _text(record.get("doctor_name") or record.get("doctor_id")),
        "diagnoses": _diagnosis_text(record),
        "medications.raw_name": _text(drug.get("drug_name") or drug.get("name") or drug.get("raw_name")),
        "medications.specification": _text(drug.get("spec") or drug.get("specification")),
        "medications.dose": _dose_text(drug),
        "medications.frequency": _frequency_text(drug),
        "medications.route": str(drug["route"]) if drug.get("route") is not None else "",
        "medications.duration": _duration_text(drug),
        "medications.quantity": _text(drug.get("quantity")),
        "medications.diluent": _text(_drug_value(drug, "diluent", raw_drug)),
        "medications.infusion_minutes": _text(_drug_value(drug, "infusion_minutes", raw_drug)),
        "medications.reconstitution_elapsed_hours": _text(
            _drug_value(drug, "reconstitution_elapsed_hours", raw_drug)
        ),
    }
    return {key: value for key, value in values.items() if _text(value)}


def _source_id(job_id: str, record_index: int, drug_index: int, canonical: str) -> str:
    return (
        f"{_safe_token(job_id, 'job')}:"
        f"record-{record_index + 1}:drug-{drug_index + 1}:"
        f"{_safe_token(canonical, 'field')}"
    )


def _cell_evidence(
    *,
    job_id: str,
    row_idx: int,
    record_index: int,
    drug_index: int,
    canonical: str,
    raw_value: str,
) -> dict[str, Any]:
    provenance = {
        "row_idx": row_idx,
        "sheet_name": SHEET_NAME,
        "col_letter": canonical,
        "col_name": canonical,
        "raw_value": raw_value,
        "evidence_subtype": "json_primary",
        "json_path": _json_path("records", record_index, "drugs", drug_index, canonical),
    }
    return {
        "source_kind": "table_cell",
        "_evidence_source": "table_cell",
        "source_scope": "case",
        "source_id": _source_id(job_id, record_index, drug_index, canonical),
        "quote_text": raw_value[:320],
        "provenance": provenance,
    }


def parse_prescription_json_payload(payload: Any) -> dict[str, Any]:
    """Convert PPI-Single JSON prescriptions into the table batch fact shape.

    The downstream PPI review engine is intentionally table-shape based. This
    adapter preserves one report unit per submitted prescription record by using
    ``record_id``/``prescription_no`` as the grouped ``patient_id`` key while
    keeping the actual patient ID in ``patient_external_id``.
    """
    parsed = _load_payload(payload)
    records, job_id, parser_warnings = _records_from_payload(parsed)
    original_records = (parsed if isinstance(parsed, list) else parsed.get("records")
                        if isinstance(parsed.get("records"), list) else parsed.get("record")
                        if isinstance(parsed.get("record"), list) else [parsed.get("record")])
    record_indices = [i for i, record in enumerate(original_records) if isinstance(record, dict)]

    rows: list[dict[str, Any]] = []
    provenance_items: list[dict[str, Any]] = []
    mapped_keys: set[str] = set()
    row_idx = 1
    for record_index, record in enumerate(records):
        drugs = record.get("drugs")
        drug_items = [drug for drug in drugs if isinstance(drug, dict)] if isinstance(drugs, list) else []
        if not drug_items:
            parser_warnings.append({
                "code": "record_without_drugs_skipped",
                "record_index": record_index + 1,
                "record_id": _text(record.get("record_id")),
            })
            continue
        for drug_index, drug in enumerate(drug_items):
            if len(rows) >= MAX_DRUG_ROWS:
                raise ValueError("prescription_json_drug_row_limit_exceeded")
            mapped_values = _row_mapped_values(record, drug, record_index=record_index)
            if not _text(mapped_values.get("medications.raw_name")):
                parser_warnings.append({
                    "code": "drug_without_name_skipped",
                    "record_index": record_index + 1,
                    "drug_index": drug_index + 1,
                })
                continue
            cell_evidence = {
                key: _cell_evidence(
                    job_id=job_id,
                    row_idx=row_idx,
                    record_index=record_index,
                    drug_index=drug_index,
                    canonical=key,
                    raw_value=value,
                )
                for key, value in mapped_values.items()
            }
            # N/day is a derived matcher input, not an original JSON spelling.
            # Retain the numeric value and its actual path as primary evidence.
            for dimension in ("frequency", "route"):
                evidence = cell_evidence.get(f"medications.{dimension}")
                if evidence is None:
                    continue
                source_key = dimension
                if dimension == "frequency" and not _text(drug.get("frequency")):
                    source_key = "freq_per_day"
                    evidence["provenance"]["derived_text"] = mapped_values["medications.frequency"]
                original = drug.get(source_key)
                if isinstance(parsed, list):
                    record_path = [record_indices[record_index]]
                elif isinstance(parsed.get("records"), list):
                    record_path = ["records", record_indices[record_index]]
                elif isinstance(parsed.get("record"), list):
                    record_path = ["record", record_indices[record_index]]
                else:
                    record_path = ["record"]
                evidence["provenance"].update(
                    json_path=_json_path(*record_path, "drugs", drug_index, source_key),
                    input_value=original,
                    raw_value=str(original),
                )
                evidence["quote_text"] = str(original)[:320]
            rows.append(
                {
                    "row_idx": row_idx,
                    "sheet_name": SHEET_NAME,
                    "mapped_values": mapped_values,
                    "raw_columns": dict(mapped_values),
                    "cell_evidence": cell_evidence,
                    "record_id": _text(record.get("record_id")),
                    "prescription_no": _text(record.get("prescription_no")),
                    "drug_id": _text(drug.get("drug_id")),
                }
            )
            for evidence in cell_evidence.values():
                provenance_items.append(evidence["provenance"] | {"source_id": evidence["source_id"]})
            mapped_keys.update(mapped_values)
            row_idx += 1

    if not rows:
        raise ValueError("prescription_json_no_drug_rows")

    required_hit = sum(1 for key in ("patient_id", "medications.raw_name") if key in mapped_keys)
    total_alias_keys = max(1, len(DEFAULT_COLUMN_ALIASES))
    return {
        "schema_version": "table_sheet_v1",
        "parser_version": PARSER_VERSION,
        "source_file_id": job_id,
        "source_file_name": "PPI-Single JSON",
        "source_file_size_bytes": len(json.dumps(parsed, ensure_ascii=False).encode("utf-8")),
        "sheet_count": 1,
        "sheets": [
            {
                "name": SHEET_NAME,
                "header_row_idx": 0,
                "row_count": len(rows),
                "mapped_columns": {
                    key: {"col_letter": key, "col_name": key}
                    for key in sorted(mapped_keys)
                },
            }
        ],
        "rows": rows,
        "cell_provenance": provenance_items,
        "parse_layer_pass_rate": {
            "merged_cell_restoration": 100.0,
            "column_mapping_hit": round(len(mapped_keys) / total_alias_keys * 100, 2),
            "patient_grouping_consistency": 100.0,
            "drug_class_normalization": 0.0,
            "dose_split_accuracy": 0.0,
            "frequency_normalization": 0.0,
            "route_normalization": 0.0,
            "duration_extraction": 0.0,
            "indication_tags_accuracy": 0.0,
            "cell_provenance_completeness": 100.0 if provenance_items else 0.0,
            "insufficient_abuse_rate": 0.0,
        },
        "parser_diagnostics": {
            "required_column_hit_count": required_hit,
            "required_column_count": 2,
            "mapped_column_keys": sorted(mapped_keys),
            "warnings": parser_warnings,
            "record_count": len(records),
            "drug_row_count": len(rows),
        },
        "parser_warnings": parser_warnings,
    }
