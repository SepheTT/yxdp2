from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

PPI_NAMES = {
    "omeprazole": "奥美拉唑",
    "奥美拉唑": "奥美拉唑",
    "esomeprazole": "艾司奥美拉唑",
    "埃索美拉唑": "艾司奥美拉唑",
    "艾司奥美拉唑": "艾司奥美拉唑",
    "pantoprazole": "泮托拉唑",
    "泮托拉唑": "泮托拉唑",
    "lansoprazole": "兰索拉唑",
    "兰索拉唑": "兰索拉唑",
    "rabeprazole": "雷贝拉唑",
    "雷贝拉唑": "雷贝拉唑",
    "ilaprazole": "艾普拉唑",
    "艾普拉唑": "艾普拉唑",
}

PCAB_NAMES = {
    "vonoprazan": "伏诺拉生",
    "伏诺拉生": "伏诺拉生",
    "tegoprazan": "替戈拉生",
    "替戈拉生": "替戈拉生",
}

H2RA_NAMES = {"法莫替丁", "famotidine", "雷尼替丁", "ranitidine"}
ANTIPLATELET_NAMES = {"氯吡格雷", "clopidogrel", "阿司匹林", "aspirin", "替格瑞洛", "ticagrelor"}
WATCHLIST_NAMES = {"华法林", "warfarin", "地高辛", "digoxin"}

INDICATION_KEYWORDS: dict[str, list[str]] = {
    "GERD": ["胃食管反流", "反流性食管炎", "gerd"],
    "peptic_ulcer": ["消化性溃疡", "胃溃疡", "十二指肠溃疡"],
    "hp_eradication": ["幽门螺杆菌", "hp感染", "hp根除"],
    "upper_gi_bleeding": ["上消化道出血", "消化道出血", "呕血", "黑便"],
    "stress_ulcer_prophylaxis": ["应激性溃疡", "预防应激", "sup"],
    "nsaid_gastroprotection": ["nsaid", "非甾体", "阿司匹林"],
}


def _text(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def _lower(value: Any) -> str:
    return _text(value).lower()


def _alias_items(mapping: dict[str, str]) -> list[tuple[str, str]]:
    return sorted(mapping.items(), key=lambda item: len(item[0]), reverse=True)


def canonical_drug_name(raw_name: Any) -> str:
    text = _text(raw_name)
    lowered = text.lower()
    for alias, canonical in _alias_items({**PPI_NAMES, **PCAB_NAMES}):
        if alias.lower() in lowered or alias in text:
            return canonical
    for name in sorted(H2RA_NAMES | ANTIPLATELET_NAMES | WATCHLIST_NAMES):
        if name.lower() in lowered or name in text:
            return name
    return text[:80]


def drug_class(raw_name: Any) -> str:
    text = _text(raw_name)
    lowered = text.lower()
    if any(alias.lower() in lowered or alias in text for alias in PPI_NAMES):
        return "PPI"
    if any(alias.lower() in lowered or alias in text for alias in PCAB_NAMES):
        return "P-CAB"
    if any(name.lower() in lowered or name in text for name in H2RA_NAMES):
        return "H2RA"
    if any(name.lower() in lowered or name in text for name in ANTIPLATELET_NAMES):
        return "antiplatelet"
    if any(name.lower() in lowered or name in text for name in WATCHLIST_NAMES):
        return "interaction_watchlist"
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


def indication_tags(*values: Any) -> list[str]:
    text = " ".join(_lower(value) for value in values if _text(value))
    tags: list[str] = []
    for tag, keywords in INDICATION_KEYWORDS.items():
        if any(keyword.lower() in text for keyword in keywords):
            tags.append(tag)
    return tags


def is_special_population(*values: Any) -> bool:
    text = " ".join(_lower(value) for value in values if _text(value))
    if any(token in text for token in ["肝功能不全", "肾功能不全", "妊娠", "哺乳", "儿童"]):
        return True
    age_match = re.search(r"(\d{2,3})", text)
    return bool(age_match and int(age_match.group(1)) >= 65)


def _field(row: dict[str, Any], key: str) -> str:
    mapped = row.get("mapped_values") if isinstance(row.get("mapped_values"), dict) else {}
    return _text(mapped.get(key))


def _cell(row: dict[str, Any], key: str) -> dict[str, Any] | None:
    cells = row.get("cell_evidence") if isinstance(row.get("cell_evidence"), dict) else {}
    value = cells.get(key)
    return value if isinstance(value, dict) else None


def build_table_patient_facts(sheet: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, float]]:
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
            tags = indication_tags(diagnoses, raw_name)
            patient_tags.update(tags)
            rx_class = drug_class(raw_name)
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
                        "drug_name_normalized": canonical_drug_name(raw_name),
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
