from __future__ import annotations

import json
import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Any

CLINICAL_DICTIONARY_FILES = {
    "drug_classes": "drug_classes.json",
    "drug_master": "drug_master.json",
    "dose_regimens": "dose_regimens.json",
    "sup_risk_factors": "sup_risk_factors.json",
    "gastroprotection_risk_model": "gastroprotection_risk_model.json",
    "hp_eradication_regimens": "hp_eradication_regimens.json",
    "special_population_guidance": "special_population_guidance.json",
    "administration_constraints": "administration_constraints.json",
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


def _alias_in_text(alias: Any, text: str) -> bool:
    alias_text = _text(alias)
    if not alias_text:
        return False
    if re.search(r"[A-Za-z0-9]", alias_text):
        pattern = rf"(?<![A-Za-z0-9]){re.escape(alias_text)}(?![A-Za-z0-9])"
        return bool(re.search(pattern, text, flags=re.IGNORECASE))
    return alias_text in text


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


def _drug_master_entries(clinical_dictionaries: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    dictionaries = _clinical_dictionaries(clinical_dictionaries)
    payload = dictionaries.get("drug_master") if isinstance(dictionaries, dict) else None
    entries = payload.get("entries") if isinstance(payload, dict) else None
    return [entry for entry in entries if isinstance(entry, dict)] if isinstance(entries, list) else []


def _drug_master_entry_aliases(entry: dict[str, Any]) -> set[str]:
    aliases: set[str] = set()
    for key in ("canonical_name", "generic_name", "normalized_name", "drug"):
        value = str(entry.get(key) or "").strip()
        if value:
            aliases.add(value)
    for key in ("aliases", "brand_names", "product_names", "generic_aliases"):
        values = entry.get(key)
        if isinstance(values, list):
            aliases.update(str(item).strip() for item in values if str(item or "").strip())
    return aliases


def _drug_master_entry_class_ids(entry: dict[str, Any]) -> set[str]:
    class_ids: set[str] = set()
    value = str(entry.get("class_id") or "").strip()
    if value:
        class_ids.add(value)
    values = entry.get("class_ids")
    if isinstance(values, list):
        class_ids.update(str(item).strip() for item in values if str(item or "").strip())
    return class_ids


def _drug_master_aliases(
    class_id: str,
    clinical_dictionaries: dict[str, Any] | None = None,
) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for entry in _drug_master_entries(clinical_dictionaries):
        if class_id not in _drug_master_entry_class_ids(entry):
            continue
        canonical = str(
            entry.get("canonical_name")
            or entry.get("generic_name")
            or entry.get("normalized_name")
            or entry.get("drug")
            or ""
        ).strip()
        if not canonical:
            continue
        for alias in _drug_master_entry_aliases(entry):
            aliases[alias] = canonical
    return aliases


def _canonical_aliases(class_id: str, clinical_dictionaries: dict[str, Any] | None = None) -> dict[str, str]:
    aliases = _class_payload(class_id, clinical_dictionaries).get("canonical_aliases")
    result = {
        str(alias): str(canonical)
        for alias, canonical in (aliases.items() if isinstance(aliases, dict) else [])
        if str(alias or "").strip() and str(canonical or "").strip()
    }
    result.update(_drug_master_aliases(class_id, clinical_dictionaries))
    return result


def _class_aliases(class_id: str, clinical_dictionaries: dict[str, Any] | None = None) -> set[str]:
    payload = _class_payload(class_id, clinical_dictionaries)
    aliases = payload.get("aliases")
    result = {str(item) for item in aliases if str(item or "").strip()} if isinstance(aliases, list) else set()
    result.update(_canonical_aliases(class_id, clinical_dictionaries))
    for entry in _drug_master_entries(clinical_dictionaries):
        if class_id in _drug_master_entry_class_ids(entry):
            result.update(_drug_master_entry_aliases(entry))
    return result


def _class_ids(clinical_dictionaries: dict[str, Any] | None = None) -> list[str]:
    class_ids = list(_drug_classes(clinical_dictionaries).keys())
    priority = ["PPI", "P-CAB", "H2RA", "antiplatelet", "anticoagulant", "NSAID", "glucocorticoid", "antibiotic_hp", "bismuth", "interaction_watchlist"]
    ordered = [class_id for class_id in priority if class_id in class_ids]
    ordered.extend(sorted(class_id for class_id in class_ids if class_id not in set(ordered)))
    return ordered


def canonical_drug_name(raw_name: Any, clinical_dictionaries: dict[str, Any] | None = None) -> str:
    text = _text(raw_name)
    canonical_aliases: dict[str, str] = {}
    for class_id in ("PPI", "P-CAB"):
        canonical_aliases.update(_canonical_aliases(class_id, clinical_dictionaries))
    for alias, canonical in _alias_items(canonical_aliases):
        if _alias_in_text(alias, text):
            return canonical
    secondary_aliases: set[str] = set()
    for class_id in (class_id for class_id in _class_ids(clinical_dictionaries) if class_id not in {"PPI", "P-CAB"}):
        secondary_aliases.update(_class_aliases(class_id, clinical_dictionaries))
    for name in sorted(secondary_aliases):
        if _alias_in_text(name, text):
            return name
    return text[:80]


def drug_class(raw_name: Any, clinical_dictionaries: dict[str, Any] | None = None) -> str:
    text = _text(raw_name)
    for class_id in _class_ids(clinical_dictionaries):
        if any(_alias_in_text(alias, text) for alias in _class_aliases(class_id, clinical_dictionaries)):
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
        "每日1次": "qd",
        "一天一次": "qd",
        "一日一次": "qd",
        "一日1次": "qd",
        "1/日": "qd",
        "1次/日": "qd",
        "每天一次": "qd",
        "每天1次": "qd",
        "q24h": "qd",
        "qd": "qd",
        "qn": "qn",
        "bid": "bid",
        "每日二次": "bid",
        "每日两次": "bid",
        "每日2次": "bid",
        "一天两次": "bid",
        "一日二次": "bid",
        "一日两次": "bid",
        "一日2次": "bid",
        "每天两次": "bid",
        "每天2次": "bid",
        "2次/日": "bid",
        "tid": "tid",
        "每日三次": "tid",
        "每日3次": "tid",
        "一天三次": "tid",
        "一日三次": "tid",
        "一日3次": "tid",
        "每天三次": "tid",
        "每天3次": "tid",
        "3次/日": "tid",
        "q12h": "q12h",
        "隔日": "qod",
        "每隔一日": "qod",
        "qod": "qod",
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


def parse_minutes(value: Any) -> float | None:
    text = _text(value)
    match = re.search(r"(\d+(?:\.\d+)?)\s*(分钟|min|mins|minute|minutes)", text, flags=re.IGNORECASE)
    if match:
        return float(match.group(1))
    match = re.search(r"(\d+(?:\.\d+)?)\s*(小时|h|hr|hrs|hour|hours)", text, flags=re.IGNORECASE)
    if match:
        return float(match.group(1)) * 60
    try:
        return float(text) if text else None
    except ValueError:
        return None


def parse_hours(value: Any) -> float | None:
    text = _text(value)
    match = re.search(r"(\d+(?:\.\d+)?)\s*(小时|h|hr|hrs|hour|hours)", text, flags=re.IGNORECASE)
    if match:
        return float(match.group(1))
    match = re.search(r"(\d+(?:\.\d+)?)\s*(分钟|min|mins|minute|minutes)", text, flags=re.IGNORECASE)
    if match:
        return float(match.group(1)) / 60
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
    age_text = _text(values[0]) if values else ""
    age_match = (
        re.search(r"(?:年龄|age|aged)\D{0,8}(\d{1,3})", age_text, flags=re.IGNORECASE)
        or re.search(r"(?<!\d)(\d{1,3})\s*(?:周岁|岁|years?|yrs?|y/o|yo)", age_text, flags=re.IGNORECASE)
        or re.search(r"^\s*(\d{1,3})\s*$", age_text)
    )
    return bool(age_match and int(age_match.group(1)) >= elderly_age)


def _dictionary_entries(
    clinical_dictionaries: dict[str, Any] | None,
    key: str,
    entry_key: str = "entries",
) -> list[dict[str, Any]]:
    dictionaries = _clinical_dictionaries(clinical_dictionaries)
    payload = dictionaries.get(key) if isinstance(dictionaries, dict) else None
    entries = payload.get(entry_key) if isinstance(payload, dict) else None
    return [entry for entry in entries if isinstance(entry, dict)] if isinstance(entries, list) else []


def _keyword_hit(text: str, keywords: Any) -> bool:
    return any(str(item).lower() in text.lower() for item in keywords if str(item or "").strip()) if isinstance(keywords, list) else False


def _age_value(value: Any) -> int | None:
    match = re.search(r"(\d{1,3})", _text(value))
    return int(match.group(1)) if match else None


def _structured_patient_tags(
    patient_rows: list[dict[str, Any]],
    prescriptions: list[dict[str, Any]],
    patient_meta: dict[str, str],
    *,
    clinical_dictionaries: dict[str, Any] | None = None,
) -> set[str]:
    text = _lower(
        " ".join(
            [
                patient_meta.get("age_group", ""),
                patient_meta.get("department", ""),
                *(_field(row, "diagnoses") for row in patient_rows),
                *(_field(row, "medications.raw_name") for row in patient_rows),
            ]
        )
    )
    tags: set[str] = set()
    for entry in _dictionary_entries(clinical_dictionaries, "sup_risk_factors"):
        if _keyword_hit(text, entry.get("keywords")):
            tags.add("stress_ulcer_prophylaxis")
    classes = [
        _text((rx.get("normalized") or {}).get("drug_class_normalized"))
        for rx in prescriptions
        if isinstance(rx.get("normalized"), dict)
    ]
    has_gi_risk_text = False
    age = _age_value(patient_meta.get("age_group"))
    risk_model_payload = _clinical_dictionaries(clinical_dictionaries).get("gastroprotection_risk_model", {})
    risk_factors = risk_model_payload.get("risk_factors") if isinstance(risk_model_payload, dict) else []
    for factor in risk_factors if isinstance(risk_factors, list) else []:
        if not isinstance(factor, dict):
            continue
        if factor.get("age_min") and isinstance(age, int) and age >= int(factor.get("age_min")):
            has_gi_risk_text = True
        if _keyword_hit(text, factor.get("keywords")):
            has_gi_risk_text = True
    antithrombotic_count = sum(1 for class_id in classes if class_id in {"antiplatelet", "anticoagulant"})
    has_nsaid = "NSAID" in classes
    has_steroid = "glucocorticoid" in classes
    if antithrombotic_count >= 2 or (antithrombotic_count >= 1 and (has_gi_risk_text or has_nsaid or has_steroid)):
        tags.add("antithrombotic_gastroprotection")
    if has_nsaid and (has_gi_risk_text or antithrombotic_count >= 1 or has_steroid):
        tags.add("nsaid_gastroprotection")
    return tags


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
            infusion_minutes = parse_minutes(_field(row, "medications.infusion_minutes"))
            reconstitution_elapsed_hours = parse_hours(_field(row, "medications.reconstitution_elapsed_hours"))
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
                        "medication_diluent": _field(row, "medications.diluent"),
                        "medication_infusion_minutes": _field(row, "medications.infusion_minutes"),
                        "medication_reconstitution_elapsed_hours": _field(row, "medications.reconstitution_elapsed_hours"),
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
                        "diluent": _field(row, "medications.diluent"),
                        "infusion_minutes": infusion_minutes,
                        "reconstitution_elapsed_hours": reconstitution_elapsed_hours,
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
                            "medications.diluent",
                            "medications.infusion_minutes",
                            "medications.reconstitution_elapsed_hours",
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
        patient_tags.update(
            _structured_patient_tags(
                patient_rows,
                prescriptions,
                patient_meta,
                clinical_dictionaries=clinical_dictionaries,
            )
        )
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
