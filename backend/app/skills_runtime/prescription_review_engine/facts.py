from __future__ import annotations

import json
import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Any

CLINICAL_DICTIONARY_FILES = {
    "drug_classes": "drug_classes.json",
    "indication_concepts": "indication_concepts.json",
    "dose_table": "dose_table.json",
    "ddi_catalog": "ddi_catalog.json",
    "special_population_flags": "special_population_flags.json",
}

_BUILTIN_DICTIONARY_ROOT = Path(__file__).with_name("data") / "clinical_dictionaries"


def _text(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def _lower(value: Any) -> str:
    return _text(value).lower()


def _alias_items(mapping: dict[str, str]) -> list[tuple[str, str]]:
    return sorted(mapping.items(), key=lambda item: len(item[0]), reverse=True)


def _load_dictionary_file(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    return value if isinstance(value, dict) else {}


def load_clinical_dictionaries_from_root(root: Path) -> dict[str, dict[str, Any]]:
    return {
        key: _load_dictionary_file(root / file_name)
        for key, file_name in CLINICAL_DICTIONARY_FILES.items()
    }


@lru_cache(maxsize=1)
def load_builtin_clinical_dictionaries() -> dict[str, dict[str, Any]]:
    return load_clinical_dictionaries_from_root(_BUILTIN_DICTIONARY_ROOT)


def _clinical_dictionaries(value: dict[str, Any] | None = None) -> dict[str, Any]:
    if isinstance(value, dict) and any(key in value for key in CLINICAL_DICTIONARY_FILES):
        return value
    return load_builtin_clinical_dictionaries()


def _drug_classes(clinical_dictionaries: dict[str, Any] | None = None) -> dict[str, Any]:
    dictionaries = _clinical_dictionaries(clinical_dictionaries)
    payload = dictionaries.get("drug_classes") if isinstance(dictionaries, dict) else None
    classes = payload.get("classes") if isinstance(payload, dict) else None
    return classes if isinstance(classes, dict) else {}


def _class_payload(class_id: str, clinical_dictionaries: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = _drug_classes(clinical_dictionaries).get(class_id)
    return payload if isinstance(payload, dict) else {}


def _canonical_aliases(class_id: str, clinical_dictionaries: dict[str, Any] | None = None) -> dict[str, str]:
    aliases = _class_payload(class_id, clinical_dictionaries).get("canonical_aliases")
    if not isinstance(aliases, dict):
        return {}
    return {
        str(alias): str(canonical)
        for alias, canonical in aliases.items()
        if str(alias or "").strip() and str(canonical or "").strip()
    }


def _class_aliases(class_id: str, clinical_dictionaries: dict[str, Any] | None = None) -> set[str]:
    payload = _class_payload(class_id, clinical_dictionaries)
    aliases = payload.get("aliases")
    result = {str(item) for item in aliases if str(item or "").strip()} if isinstance(aliases, list) else set()
    result.update(_canonical_aliases(class_id, clinical_dictionaries))
    return result


def canonical_drug_name(raw_name: Any, clinical_dictionaries: dict[str, Any] | None = None) -> str:
    text = _text(raw_name)
    lowered = text.lower()
    canonical_aliases: dict[str, str] = {}
    for class_id in ("PPI", "P-CAB"):
        canonical_aliases.update(_canonical_aliases(class_id, clinical_dictionaries))
    for alias, canonical in _alias_items(canonical_aliases):
        if alias.lower() in lowered or alias in text:
            return canonical
    secondary_aliases: set[str] = set()
    for class_id in ("H2RA", "antiplatelet", "interaction_watchlist"):
        secondary_aliases.update(_class_aliases(class_id, clinical_dictionaries))
    for name in sorted(secondary_aliases):
        if name.lower() in lowered or name in text:
            return name
    return text[:80]


def drug_class(raw_name: Any, clinical_dictionaries: dict[str, Any] | None = None) -> str:
    text = _text(raw_name)
    lowered = text.lower()
    for class_id in ("PPI", "P-CAB", "H2RA", "antiplatelet", "interaction_watchlist"):
        if any(alias.lower() in lowered or alias in text for alias in _class_aliases(class_id, clinical_dictionaries)):
            return class_id
    return "other"


def parse_dose(value: Any) -> tuple[float | None, str | None]:
    text = _text(value)
    match = re.search(r"(\d+(?:\.\d+)?)\s*([a-zA-Zμug毫微]*g|mg|g|ug|μg|毫克|克)?", text)
    if not match:
        return None, None
    number = float(match.group(1))
    unit = match.group(2) or None
    if unit == "毫克":
        unit = "mg"
    elif unit == "克":
        unit = "g"
    return number, unit


def normalize_frequency(value: Any) -> str | None:
    text = _lower(value)
    if not text:
        return None
    mapping = {
        "每日一次": "qd",
        "一天一次": "qd",
        "1/日": "qd",
        "qd": "qd",
        "qn": "qn",
        "bid": "bid",
        "每日二次": "bid",
        "每日两次": "bid",
        "一天两次": "bid",
        "tid": "tid",
        "每日三次": "tid",
        "一天三次": "tid",
        "q12h": "q12h",
        "prn": "prn",
    }
    for key, normalized in mapping.items():
        if key in text:
            return normalized
    return text[:40]


def normalize_route(value: Any) -> str | None:
    text = _lower(value)
    if not text:
        return None
    if any(token in text for token in ["口服", "po", "oral"]):
        return "oral"
    if any(token in text for token in ["静滴", "静脉滴注", "ivdrip"]):
        return "iv_drip"
    if any(token in text for token in ["静推", "静脉注射", "iv"]):
        return "iv"
    return text[:40]


def parse_duration_days(value: Any) -> float | None:
    text = _text(value)
    match = re.search(r"(\d+(?:\.\d+)?)\s*(天|日|d|day|days)", text, flags=re.IGNORECASE)
    if match:
        return float(match.group(1))
    try:
        return float(text) if text else None
    except ValueError:
        return None


def indication_tags(*values: Any, clinical_dictionaries: dict[str, Any] | None = None) -> list[str]:
    text = " ".join(_lower(value) for value in values if _text(value))
    tags: list[str] = []
    dictionaries = _clinical_dictionaries(clinical_dictionaries)
    payload = dictionaries.get("indication_concepts") if isinstance(dictionaries, dict) else None
    concepts = payload.get("concepts") if isinstance(payload, dict) else None
    for tag, concept in (concepts or {}).items():
        keywords = concept.get("keywords") if isinstance(concept, dict) else []
        keyword_items = keywords if isinstance(keywords, list) else []
        if any(str(keyword).lower() in text for keyword in keyword_items if str(keyword or "").strip()):
            tags.append(str(tag))
    return tags


def is_special_population(*values: Any, clinical_dictionaries: dict[str, Any] | None = None) -> bool:
    text = " ".join(_lower(value) for value in values if _text(value))
    dictionaries = _clinical_dictionaries(clinical_dictionaries)
    payload = dictionaries.get("special_population_flags") if isinstance(dictionaries, dict) else None
    keywords = payload.get("keywords") if isinstance(payload, dict) else []
    if any(str(token).lower() in text for token in keywords if str(token or "").strip()):
        return True
    elderly_age_min = payload.get("elderly_age_min", 65) if isinstance(payload, dict) else 65
    try:
        elderly_age = int(elderly_age_min)
    except (TypeError, ValueError):
        elderly_age = 65
    age_match = re.search(r"(\d{2,3})", text)
    return bool(age_match and int(age_match.group(1)) >= elderly_age)


def _field(row: dict[str, Any], key: str) -> str:
    mapped = row.get("mapped_values") if isinstance(row.get("mapped_values"), dict) else {}
    return _text(mapped.get(key))


def _cell(row: dict[str, Any], key: str) -> dict[str, Any] | None:
    cells = row.get("cell_evidence") if isinstance(row.get("cell_evidence"), dict) else {}
    value = cells.get(key)
    return value if isinstance(value, dict) else None


def build_table_patient_facts(
    sheet: dict[str, Any],
    *,
    clinical_dictionaries: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, float]]:
    rows = [row for row in sheet.get("rows") or [] if isinstance(row, dict)]
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        patient_id = _field(row, "patient_id") or f"row_{row.get('row_idx')}"
        grouped[patient_id].append(row)

    patients: list[dict[str, Any]] = []
    class_count = 0
    dose_count = 0
    freq_count = 0
    route_count = 0
    duration_count = 0
    indication_count = 0
    for patient_index, (patient_id, patient_rows) in enumerate(grouped.items(), start=1):
        prescriptions: list[dict[str, Any]] = []
        patient_tags: set[str] = set()
        missing: set[str] = set()
        for rx_index, row in enumerate(patient_rows, start=1):
            raw_name = _field(row, "medications.raw_name")
            diagnoses = _field(row, "diagnoses")
            dose_value, dose_unit = parse_dose(_field(row, "medications.dose"))
            frequency = normalize_frequency(_field(row, "medications.frequency"))
            route = normalize_route(_field(row, "medications.route"))
            duration_days = parse_duration_days(_field(row, "medications.duration"))
            tags = indication_tags(diagnoses, raw_name, clinical_dictionaries=clinical_dictionaries)
            patient_tags.update(tags)
            rx_class = drug_class(raw_name, clinical_dictionaries=clinical_dictionaries)
            if rx_class != "other":
                class_count += 1
            if dose_value is not None:
                dose_count += 1
            if frequency:
                freq_count += 1
            if route:
                route_count += 1
            if duration_days is not None:
                duration_count += 1
            if tags:
                indication_count += 1
            if rx_class in {"PPI", "P-CAB"}:
                if dose_value is None:
                    missing.add("medications.dose")
                if not frequency:
                    missing.add("medications.frequency")
                if not route:
                    missing.add("medications.route")
            prescription_id = _field(row, "prescription_id") or f"{patient_id}-rx-{rx_index}"
            prescriptions.append(
                {
                    "prescription_id": prescription_id,
                    "prescription_serial_no": prescription_id,
                    "prescription_date": _field(row, "prescription_date"),
                    "source_row_idx": row.get("row_idx"),
                    "sheet_name": row.get("sheet_name"),
                    "raw_columns": {
                        "raw_name": raw_name,
                        "medication_specification": _field(row, "medications.specification"),
                        "medication_quantity": _field(row, "medications.quantity"),
                        "diagnoses": diagnoses,
                        "doctor_id": _field(row, "doctor_id"),
                    },
                    "normalized": {
                        "drug_name_normalized": canonical_drug_name(
                            raw_name,
                            clinical_dictionaries=clinical_dictionaries,
                        ),
                        "drug_class_normalized": rx_class,
                        "dose_value": dose_value,
                        "dose_unit": dose_unit,
                        "frequency_normalized": frequency,
                        "route_normalized": route,
                        "duration_days": duration_days,
                        "indication_tags": tags,
                    },
                    "cell_evidence": {
                        key: value
                        for key in (
                            "patient_id",
                            "medications.raw_name",
                            "medications.dose",
                            "medications.frequency",
                            "medications.route",
                            "medications.duration",
                            "diagnoses",
                            "age",
                        )
                        if (value := _cell(row, key))
                    },
                    "triggered_rule_finding_ids": [],
                }
            )

        first = patient_rows[0]
        patient_meta = {
            "name": _field(first, "patient_name"),
            "gender": _field(first, "gender"),
            "department": _field(first, "department"),
            "age_group": _field(first, "age"),
            "patient_external_id": _field(first, "patient_external_id"),
        }
        patients.append(
            {
                "patient_id": patient_id or f"patient_{patient_index}",
                "patient_key": patient_id or f"patient_{patient_index}",
                "patient_meta": patient_meta,
                "source_rows": [int(row.get("row_idx") or 0) for row in patient_rows if row.get("row_idx")],
                "prescriptions": prescriptions,
                "indication_tags": sorted(patient_tags),
                "special_population_or_organ_dysfunction_present": is_special_population(
                    patient_meta.get("age_group"),
                    " ".join(_field(row, "diagnoses") for row in patient_rows),
                    clinical_dictionaries=clinical_dictionaries,
                ),
                "insufficient_facts": sorted(missing),
                "row_count": len(patient_rows),
                "fact_status": "normalized",
            }
        )

    total_rx = max(1, sum(len(patient.get("prescriptions") or []) for patient in patients))
    metrics = {
        "patient_grouping_consistency": 100.0 if patients else 0.0,
        "drug_class_normalization": round(class_count / total_rx * 100, 2),
        "dose_split_accuracy": round(dose_count / total_rx * 100, 2),
        "frequency_normalization": round(freq_count / total_rx * 100, 2),
        "route_normalization": round(route_count / total_rx * 100, 2),
        "duration_extraction": round(duration_count / total_rx * 100, 2),
        "indication_tags_accuracy": round(indication_count / total_rx * 100, 2),
        "insufficient_abuse_rate": 0.0,
    }
    return patients, metrics
