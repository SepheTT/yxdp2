#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


SCHEMA_VERSION = "ppi_prescription_table_review_v3"
RULES_PATH = Path(__file__).resolve().parents[1] / "references" / "rules.json"
RX_FIELDS = ["序号", "处方日期", "处方号", "患者ID", "性别", "年龄", "科室", "医生工号", "诊断"]
DRUG_FIELDS = ["通用名称", "抗菌药等级", "规格", "数量", "包装", "剂量", "给药频次", "给药途径", "金额（元）"]

REQUIRED_RX_FIELDS = ["处方号", "性别", "年龄", "科室", "诊断"]
REQUIRED_DRUG_FIELDS = ["通用名称", "规格", "剂量", "给药频次", "给药途径"]
FLAT_RX_ALIASES = {
    "序号": ["序号"],
    "处方日期": ["处方日期", "开方日期"],
    "处方号": ["处方号"],
    "患者ID": ["患者ID"],
    "性别": ["性别"],
    "年龄": ["年龄"],
    "科室": ["科室"],
    "医生工号": ["医生工号", "医师", "医生", "开方医师"],
    "诊断": ["诊断", "疾病诊断"],
}
FLAT_DRUG_ALIASES = {
    "通用名称": ["通用名称", "药品名称"],
    "抗菌药等级": ["抗菌药等级"],
    "规格": ["规格"],
    "数量": ["数量"],
    "包装": ["包装"],
    "剂量": ["剂量"],
    "剂量单位": ["剂量单位"],
    "给药频次": ["给药频次", "频次"],
    "给药途径": ["给药途径"],
    "金额（元）": ["金额（元）", "金额"],
}
CLINICAL_DISCLAIMER = (
    "This output is a deterministic table-and-rule screening result only. Status "
    "values are not final clinical appropriateness judgments and must not be "
    "reported as prescription reasonableness conclusions. Suspected inappropriate "
    "flags require pharmacist confirmation before real prescription use."
)
STATUS_LEGEND = {
    "screen_clear": "No configured rule raised a concern. This is not a clinical approval.",
    "needs_review": "A heuristic, contextual guideline trigger, or missing-data condition needs pharmacist review.",
    "suspected_inappropriate": "A source-backed rule appears to be violated, but pharmacist confirmation is required.",
    "insufficient_info": "The uploaded table lacks enough structure or required fields for this parser.",
}
DIMENSION_ASSESSABILITY_LEGEND = {
    "assessable": "The uploaded table contains the data needed for this configured rule dimension.",
    "partial": "The uploaded table supports limited screening only; missing clinical data prevents complete assessment.",
    "not_assessable_from_table": "The uploaded table lacks the data needed for this dimension.",
}

def _clean(value: Any) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())


def _status_rank(status: str) -> int:
    return {
        "passed": 0,
        "screen_clear": 0,
        "needs_review": 1,
        "insufficient_info": 2,
        "suspected_inappropriate": 3,
    }.get(status, 1)


def _max_status(statuses: list[str]) -> str:
    return max(statuses or ["screen_clear"], key=_status_rank)


def _load_rules_config() -> tuple[dict[str, Any], list[str]]:
    warnings: list[str] = []
    try:
        rules_config = json.loads(RULES_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"rules": [], "dimension_assessability_defaults": {}}, [
            f"Rules file not found: {RULES_PATH}."
        ]
    except json.JSONDecodeError as exc:
        return {"rules": [], "dimension_assessability_defaults": {}}, [
            f"Rules file is not valid JSON: {exc}."
        ]
    if not isinstance(rules_config.get("rules"), list):
        warnings.append("Rules file does not contain a list at key 'rules'.")
        rules_config["rules"] = []
    if not isinstance(rules_config.get("drug_class_terms"), dict):
        warnings.append("Rules file does not contain a dict at key 'drug_class_terms'.")
        rules_config["drug_class_terms"] = {}
    return rules_config, warnings


def _terms_for_class(rules_config: dict[str, Any], class_name: str) -> list[str]:
    terms = rules_config.get("drug_class_terms", {}).get(class_name, [])
    return [str(term) for term in terms if str(term).strip()]


def _contains_any(text: str, terms: list[str]) -> bool:
    normalized = text.lower()
    return any(term.lower() in normalized for term in terms if term)


def _matched_terms(text: str, terms: list[str]) -> list[str]:
    normalized = text.lower()
    matched = {term for term in terms if term and term.lower() in normalized}
    # Prefer the most specific alias for a single drug name. For example,
    # "艾司奥美拉唑" contains "奥美拉唑" as a substring, but the prescription
    # only names the former.
    return sorted(
        term
        for term in matched
        if not any(term != other and term.lower() in other.lower() for other in matched)
    )


def _find_terms_in_rows(rows: list[dict[str, Any]], terms: list[str]) -> list[dict[str, Any]]:
    matches: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    for row in rows:
        drug_name = row.get("通用名称", "")
        for term in _matched_terms(drug_name, terms):
            key = (term, int(row["_row"]))
            if key in seen:
                continue
            seen.add(key)
            matches.append({"term": term, "row_number": int(row["_row"]), "drug_name": drug_name})
    return matches


def _find_class_in_rows(rows: list[dict[str, Any]], rules_config: dict[str, Any], class_name: str) -> list[dict[str, Any]]:
    return _find_terms_in_rows(rows, _terms_for_class(rules_config, class_name))


def _row_reference_for_matches(rows: list[dict[str, Any]], matches: list[dict[str, Any]]) -> dict[str, Any]:
    if matches:
        return {"source_type": "runtime_file_row", "row_number": min(match["row_number"] for match in matches)}
    return {"source_type": "runtime_file_row", "row_number": int(rows[0]["_row"])}


def _parse_age_years(age_text: str) -> float | None:
    text = _clean(age_text)
    if not text:
        return None
    year_match = re.search(r"(\d+(?:\.\d+)?)\s*岁", text)
    if year_match:
        return float(year_match.group(1))
    month_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:个月|月)", text)
    if month_match:
        return float(month_match.group(1)) / 12
    day_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:天|日)", text)
    if day_match:
        return float(day_match.group(1)) / 365
    plain_match = re.search(r"^\s*(\d+(?:\.\d+)?)\s*$", text)
    if plain_match:
        return float(plain_match.group(1))
    return None


def _format_reason(template: str, context: dict[str, Any]) -> str:
    class SafeDict(dict):
        def __missing__(self, key: str) -> str:
            return "{" + key + "}"

    return template.format_map(SafeDict(context))


def _legacy_xlsx_header_warnings(header_rows: list[tuple[Any, ...]]) -> list[str]:
    warnings: list[str] = []
    expected_headers = [(2, idx + 1, field) for idx, field in enumerate(RX_FIELDS)]
    expected_headers.extend((3, 10 + idx, field) for idx, field in enumerate(DRUG_FIELDS))
    for row_no, col_no, expected in expected_headers:
        actual = _clean(header_rows[row_no - 2][col_no - 1]) if len(header_rows) >= row_no - 1 else ""
        if actual != expected:
            warnings.append(
                f"Unexpected header at row {row_no} column {col_no}: expected {expected!r}, got {actual!r}."
            )
    return warnings


def _flat_header_index(headers: list[Any]) -> tuple[dict[str, int], list[str]]:
    normalized = {_clean(value): idx for idx, value in enumerate(headers) if _clean(value)}
    mapping: dict[str, int] = {}
    missing: list[str] = []
    for field, aliases in {**FLAT_RX_ALIASES, **FLAT_DRUG_ALIASES}.items():
        found = next((normalized[alias] for alias in aliases if alias in normalized), None)
        if found is not None:
            mapping[field] = found
        elif field in [*REQUIRED_RX_FIELDS, *REQUIRED_DRUG_FIELDS]:
            missing.append(field)
    return mapping, missing


def _flat_value(values: tuple[Any, ...], index: dict[str, int], field: str) -> str:
    idx = index.get(field)
    if idx is None or idx >= len(values):
        return ""
    return _clean(values[idx])


def _record_from_flat_values(values: tuple[Any, ...], index: dict[str, int], row_no: int) -> dict[str, Any] | None:
    rx_values = {field: _flat_value(values, index, field) for field in RX_FIELDS}
    drug_values = {field: _flat_value(values, index, field) for field in DRUG_FIELDS}
    unit = ""
    unit_idx = index.get("剂量单位")
    if unit_idx is not None and unit_idx < len(values):
        unit = _clean(values[unit_idx])
    if unit and drug_values.get("剂量") and unit not in drug_values["剂量"]:
        drug_values["剂量"] = f"{drug_values['剂量']} {unit}"
    if not any(rx_values.values()) and not any(drug_values.values()):
        return None
    return {**rx_values, **drug_values, "_row": row_no}


def _load_legacy_xlsx(sheet: Any, header_rows: list[tuple[Any, ...]]) -> tuple[list[dict[str, Any]], list[str]]:
    records: list[dict[str, Any]] = []
    warnings: list[str] = []
    current_rx: dict[str, str] = {}

    warnings.extend(_legacy_xlsx_header_warnings(header_rows))
    if warnings:
        return records, warnings

    for row_no, values in enumerate(sheet.iter_rows(min_row=4, max_col=18, values_only=True), start=4):
        rx_values = {field: _clean(values[idx]) for idx, field in enumerate(RX_FIELDS)}
        if any(rx_values.values()):
            current_rx = rx_values
        if not current_rx:
            continue

        drug_values = {field: _clean(values[9 + idx]) for idx, field in enumerate(DRUG_FIELDS)}
        if not any(drug_values.values()):
            continue

        record = {**current_rx, **drug_values, "_row": row_no}
        records.append(record)

    if not records:
        warnings.append("No medication rows were parsed from the first worksheet.")
    return records, warnings


def _load_flat_xlsx(sheet: Any) -> tuple[list[dict[str, Any]], list[str]]:
    records: list[dict[str, Any]] = []
    header_rows = list(sheet.iter_rows(min_row=1, max_row=1, max_col=sheet.max_column, values_only=True))
    headers = list(header_rows[0]) if header_rows else []
    index, missing = _flat_header_index(headers)
    if missing:
        return records, [f"Flat table is missing required header(s): {', '.join(missing)}."]
    for row_no, values in enumerate(
        sheet.iter_rows(min_row=2, max_col=len(headers), values_only=True),
        start=2,
    ):
        record = _record_from_flat_values(tuple(values), index, row_no)
        if record:
            records.append(record)
    if not records:
        return records, ["No medication rows were parsed from the flat worksheet."]
    return records, []


def _load_xlsx(path: Path) -> tuple[list[dict[str, Any]], list[str], str]:
    from openpyxl import load_workbook

    wb = load_workbook(path, data_only=True, read_only=True)
    sheet = wb.worksheets[0]
    header_rows = list(sheet.iter_rows(min_row=2, max_row=3, max_col=18, values_only=True))
    records, warnings = _load_legacy_xlsx(sheet, header_rows)
    if not warnings:
        return records, warnings, sheet.title

    flat_records, flat_warnings = _load_flat_xlsx(sheet)
    if not flat_warnings:
        return flat_records, [], sheet.title

    return records, warnings, sheet.title


def _load_csv(path: Path) -> tuple[list[dict[str, Any]], list[str], str | None]:
    warnings: list[str] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing_headers = [field for field in [*RX_FIELDS, *DRUG_FIELDS] if field not in (reader.fieldnames or [])]
        if missing_headers:
            index, flat_missing = _flat_header_index(list(reader.fieldnames or []))
            if flat_missing:
                warnings.append(f"CSV is missing required header(s): {', '.join(missing_headers)}.")
                return [], warnings, None
            records = []
            for idx, row in enumerate(reader, start=2):
                values = tuple(row.get(header) for header in (reader.fieldnames or []))
                record = _record_from_flat_values(values, index, idx)
                if record:
                    records.append(record)
            if not records:
                warnings.append("No medication rows were parsed from the flat CSV.")
            return records, warnings, None
        rows = list(reader)
    records = []
    current_rx: dict[str, str] = {}
    for idx, row in enumerate(rows, start=2):
        rx_values = {field: _clean(row.get(field)) for field in RX_FIELDS}
        if any(rx_values.values()):
            current_rx = rx_values
        drug_values = {field: _clean(row.get(field)) for field in DRUG_FIELDS}
        if not current_rx or not any(drug_values.values()):
            continue
        records.append({**current_rx, **drug_values, "_row": idx})
    if not records:
        warnings.append("No medication rows were parsed from the CSV.")
    return records, warnings, None


def _load_records(path: Path) -> tuple[list[dict[str, Any]], list[str], str | None]:
    suffix = path.suffix.lower()
    if suffix == ".xlsx":
        return _load_xlsx(path)
    if suffix == ".csv":
        return _load_csv(path)
    return [], [f"Unsupported file type: {suffix or '(none)'}."], None


def _group_prescriptions(records: list[dict[str, Any]]) -> list[tuple[str, list[dict[str, Any]]]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    order: list[str] = []
    for record in records:
        key = record.get("处方号") or f"row-{record['_row']}"
        if key not in grouped:
            order.append(key)
        grouped[key].append(record)
    return [(key, grouped[key]) for key in order]


def _flag(code: str, severity: str, message: str, *, row_number: int | None = None) -> dict[str, Any]:
    item = {"code": code, "severity": severity, "status": severity, "message": message}
    if row_number is not None:
        item["row_reference"] = {"source_type": "runtime_file_row", "row_number": row_number}
    return item


def _matches_rule(
    rule: dict[str, Any],
    rows: list[dict[str, Any]],
    rules_config: dict[str, Any],
    ppi_matches: list[dict[str, Any]],
) -> dict[str, Any] | None:
    match = rule.get("match", {})
    match_type = match.get("type")
    diagnosis = rows[0].get("诊断", "")

    if match_type == "duplicate_drug_class_or_combination":
        pcab_matches = _find_class_in_rows(rows, rules_config, "pcab")
        unique_ppi_row_count = len({item["row_number"] for item in ppi_matches})
        if unique_ppi_row_count >= int(match.get("ppi_minimum_count") or 999):
            return {"matches": ppi_matches, "matched_drugs": sorted({m["drug_name"] for m in ppi_matches})}
        if match.get("ppi_plus_pcab") and ppi_matches and pcab_matches:
            matches = [*ppi_matches, *pcab_matches]
            return {"matches": matches, "matched_drugs": sorted({m["drug_name"] for m in matches})}
        return None

    if match_type == "diagnosis_and_co_medication_heuristic":
        if not ppi_matches:
            return None
        if _contains_any(diagnosis, [str(item) for item in match.get("diagnosis_keywords_absent", [])]):
            return None
        for class_name in match.get("protective_context_drug_classes_absent", []):
            if _find_class_in_rows(rows, rules_config, str(class_name)):
                return None
        return {"matches": ppi_matches, "matched_drugs": sorted({m["drug_name"] for m in ppi_matches})}

    if match_type == "co_medication_context":
        if not ppi_matches:
            return None
        co_matches: list[dict[str, Any]] = []
        for class_name in match.get("any_drug_class_present", []):
            co_matches.extend(_find_class_in_rows(rows, rules_config, str(class_name)))
        if co_matches:
            matches = [*ppi_matches, *co_matches]
            return {"matches": matches, "matched_drugs": sorted({m["drug_name"] for m in matches})}
        return None

    if match_type in {"drug_pair", "drug_pair_with_unavailable_dose_intensity"}:
        if "left_drug_class" in match:
            left_matches = _find_class_in_rows(rows, rules_config, str(match["left_drug_class"]))
        else:
            left_matches = _find_terms_in_rows(rows, [str(item) for item in match.get("left_terms", [])])
        right_matches = _find_terms_in_rows(rows, [str(item) for item in match.get("right_terms", [])])
        if left_matches and right_matches:
            matches = [*left_matches, *right_matches]
            return {
                "matches": matches,
                "matched_drugs": sorted({m["drug_name"] for m in matches}),
                "matched_ppi": "、".join(sorted({m["term"] for m in left_matches})),
            }
        return None

    if match_type == "drug_class_pair":
        left_matches = _find_class_in_rows(rows, rules_config, str(match.get("left_drug_class")))
        right_matches: list[dict[str, Any]] = []
        if match.get("right_drug_class"):
            right_matches.extend(_find_class_in_rows(rows, rules_config, str(match["right_drug_class"])))
        for class_name in match.get("right_drug_classes_any", []):
            right_matches.extend(_find_class_in_rows(rows, rules_config, str(class_name)))
        if left_matches and right_matches:
            matches = [*left_matches, *right_matches]
            return {"matches": matches, "matched_drugs": sorted({m["drug_name"] for m in matches})}
        return None

    if match_type == "age_context":
        if not ppi_matches:
            return None
        age_years = _parse_age_years(rows[0].get("年龄", ""))
        threshold = match.get("age_text_under_years")
        if age_years is not None and threshold is not None and age_years < float(threshold):
            return {
                "matches": ppi_matches,
                "matched_drugs": sorted({m["drug_name"] for m in ppi_matches}),
                "age_years": age_years,
            }
        return None

    if match_type == "route_context_heuristic":
        route_terms = [str(item) for item in match.get("route_terms", [])]
        route_matches = [
            {**ppi_match, "route": row.get("给药途径", "")}
            for row in rows
            for ppi_match in _find_terms_in_rows([row], [m["term"] for m in ppi_matches])
            if _contains_any(row.get("给药途径", ""), route_terms)
        ]
        if not route_matches:
            return None
        if _contains_any(diagnosis, [str(item) for item in match.get("diagnosis_keywords_that_may_support_iv_context", [])]):
            return None
        return {"matches": route_matches, "matched_drugs": sorted({m["drug_name"] for m in route_matches})}

    if match_type == "diagnosis_context":
        if not ppi_matches:
            return None
        keywords = [str(item) for item in match.get("diagnosis_keywords_present", [])]
        if _contains_any(diagnosis, keywords):
            return {
                "matches": ppi_matches,
                "matched_drugs": sorted({m["drug_name"] for m in ppi_matches}),
                "matched_diagnosis_terms": _matched_terms(diagnosis, keywords),
            }
        return None

    return None


def _rule_finding(rule: dict[str, Any], rows: list[dict[str, Any]], match_info: dict[str, Any]) -> dict[str, Any]:
    status = str(rule.get("status_on_match") or "needs_review")
    reason = _format_reason(
        str(rule.get("reason_template") or rule.get("rule_id") or "Rule matched."),
        {
            "matched_drugs": "、".join(match_info.get("matched_drugs") or []),
            "matched_ppi": match_info.get("matched_ppi") or "",
        },
    )
    return {
        "code": rule["rule_id"],
        "rule_id": rule["rule_id"],
        "dimension": rule.get("dimension", "unknown"),
        "status": status,
        "severity": status,
        "reason": reason,
        "message": reason,
        "evidence_refs": rule.get("evidence_refs", []),
        "pharmacist_confirmation_required": True,
        "pharmacist_validation_status": rule.get("pharmacist_validation_status", "not_validated"),
        "real_use_requires_pharmacist_validation": bool(rule.get("real_use_requires_pharmacist_validation")),
        "data_requirements": rule.get("data_requirements", {}),
        "missing_data_behavior": rule.get("missing_data_behavior", ""),
        "matched_terms": match_info.get("matched_drugs", []),
        "row_reference": _row_reference_for_matches(rows, match_info.get("matches", [])),
    }


def _apply_rules(
    rows: list[dict[str, Any]],
    rules_config: dict[str, Any],
    ppi_matches: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for rule in rules_config.get("rules", []):
        if not isinstance(rule, dict) or not rule.get("rule_id"):
            continue
        match_info = _matches_rule(rule, rows, rules_config, ppi_matches)
        if match_info is None:
            continue
        findings.append(_rule_finding(rule, rows, match_info))
    return findings


def _dimension_assessability(rules_config: dict[str, Any]) -> dict[str, Any]:
    defaults = rules_config.get("dimension_assessability_defaults") or {}
    return {
        dimension: {
            "assessability": payload.get("assessability", "partial"),
            "reason": payload.get("reason", ""),
        }
        for dimension, payload in defaults.items()
        if isinstance(payload, dict)
    }


def _review_prescription(rows: list[dict[str, Any]], rules_config: dict[str, Any]) -> dict[str, Any]:
    first = rows[0]
    flags: list[dict[str, Any]] = []

    missing_rx = [field for field in REQUIRED_RX_FIELDS if not first.get(field)]
    if missing_rx:
        flags.append(
            _flag(
                "missing_required_prescription_field",
                "insufficient_info",
                f"Prescription is missing required field(s): {', '.join(missing_rx)}.",
                row_number=int(first["_row"]),
            )
        )

    ppi_matches = _find_class_in_rows(rows, rules_config, "ppi")
    ppi_rows = [row for row in rows if any(match["row_number"] == int(row["_row"]) for match in ppi_matches)]
    if not ppi_matches:
        flags.append(
            _flag(
                "no_ppi_drug_detected",
                "insufficient_info",
                "No PPI drug name was detected in this prescription table row group.",
                row_number=int(first["_row"]),
            )
        )

    for row in rows:
        missing_drug = [field for field in REQUIRED_DRUG_FIELDS if not row.get(field)]
        if missing_drug:
            flags.append(
                _flag(
                    "missing_required_drug_field",
                    "needs_review",
                    f"Medication row {row['_row']} is missing field(s): {', '.join(missing_drug)}.",
                    row_number=int(row["_row"]),
                )
            )

    diagnosis = first.get("诊断", "")
    rule_findings = _apply_rules(rows, rules_config, ppi_matches)
    flags.extend(rule_findings)

    status = _max_status([flag.get("status") or flag.get("severity", "needs_review") for flag in flags])
    return {
        "serial_no": first.get("序号", ""),
        "prescription_no": first.get("处方号", ""),
        "prescription_date": first.get("处方日期", ""),
        "gender": first.get("性别", ""),
        "age_text": first.get("年龄", ""),
        "department": first.get("科室", ""),
        "diagnosis": diagnosis,
        "medication_count": len(rows),
        "ppi_drugs": [row.get("通用名称", "") for row in ppi_rows],
        "dimension_assessability": _dimension_assessability(rules_config),
        "flags": flags,
        "status": status,
        "row_reference": {
            "source_type": "runtime_file_row",
            "first_row": min(int(row["_row"]) for row in rows),
            "last_row": max(int(row["_row"]) for row in rows),
        },
    }


def build_result(input_path: Path) -> dict[str, Any]:
    rules_config, rules_warnings = _load_rules_config()
    records, load_warnings, sheet_name = _load_records(input_path)
    prescriptions = [_review_prescription(rows, rules_config) for _, rows in _group_prescriptions(records)]
    status_counts = Counter(item["status"] for item in prescriptions)
    flag_counts = Counter(flag["code"] for item in prescriptions for flag in item["flags"])
    dimension_counts = Counter(
        flag.get("dimension", "structural")
        for item in prescriptions
        for flag in item["flags"]
    )
    rule_status_counts = Counter(
        flag.get("status") or flag.get("severity", "needs_review")
        for item in prescriptions
        for flag in item["flags"]
        if flag.get("rule_id")
    )
    ppi_terms = _terms_for_class(rules_config, "ppi")
    ppi_rows = [record for record in records if _contains_any(record.get("通用名称", ""), ppi_terms)]
    ppi_prescriptions = {
        record.get("处方号") or f"row-{record['_row']}"
        for record in ppi_rows
    }

    if not prescriptions:
        overall = "insufficient_info"
    else:
        overall = _max_status([item["status"] for item in prescriptions])

    return {
        "schema_version": SCHEMA_VERSION,
        "clinical_disclaimer": CLINICAL_DISCLAIMER,
        "status_legend": STATUS_LEGEND,
        "dimension_assessability_legend": DIMENSION_ASSESSABILITY_LEGEND,
        "rule_metadata": {
            "rules_schema_version": rules_config.get("schema_version", ""),
            "rules_draft_status": rules_config.get("draft_status", ""),
            "parser_loads_rules": True,
            "rule_count": len(rules_config.get("rules", [])),
            "suspected_inappropriate_rule_count": sum(
                1
                for rule in rules_config.get("rules", [])
                if rule.get("status_on_match") == "suspected_inappropriate"
            ),
            "real_use_guardrails": rules_config.get("real_use_guardrails", {}),
        },
        "input_file_summary": {
            "file_name": input_path.name,
            "sheet_name": sheet_name,
            "medication_row_count": len(records),
            "prescription_count": len(prescriptions),
            "ppi_medication_row_count": len(ppi_rows),
            "ppi_prescription_count": len(ppi_prescriptions),
        },
        "aggregate_counts": {
            "status_counts": dict(sorted(status_counts.items())),
            "flag_counts": dict(sorted(flag_counts.items())),
            "dimension_counts": dict(sorted(dimension_counts.items())),
            "rule_status_counts": dict(sorted(rule_status_counts.items())),
        },
        "prescriptions": prescriptions,
        "file_warnings": [
            *[{"code": "parse_warning", "message": warning} for warning in load_warnings],
            *[{"code": "rules_warning", "message": warning} for warning in rules_warnings],
        ],
        "overall_status": overall,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Parse and review a PPI prescription table.")
    parser.add_argument("--input", required=True, help="Path to an uploaded .xlsx or .csv file under /input")
    parser.add_argument("--output", required=True, help="Path for /output/result.json")
    args = parser.parse_args()

    input_path = Path(args.input)
    output_path = Path(args.output)
    result = build_result(input_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "ok": True,
                "output": str(output_path),
                "overall_status": result["overall_status"],
                "prescription_count": result["input_file_summary"]["prescription_count"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
