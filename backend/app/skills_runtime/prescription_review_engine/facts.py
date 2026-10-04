from __future__ import annotations

import json
import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.services.terminology_vocabulary import VocabularySnapshot, load_seed, match_term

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
    "conditional_indications": "conditional_indications.json",
    "negative_boundaries": "negative_boundaries.json",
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


def _legacy_normalize_frequency(value: Any) -> str | None:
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


def _legacy_normalize_route(value: Any) -> str | None:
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


def clinical_term_code(match: dict[str, Any]) -> str | None:
    """Only a definite concept may cross the old clinical-code boundary."""
    if match.get("status") != "matched":
        return None
    concept = match.get("concept_id")
    return "iv" if concept == "iv_injection" else concept


def normalize_frequency(value: Any, snapshot: VocabularySnapshot | None = None) -> str | None:
    return clinical_term_code(match_term(value, "frequency", snapshot or load_seed()))


def normalize_route(value: Any, snapshot: VocabularySnapshot | None = None) -> str | None:
    return clinical_term_code(match_term(value, "route", snapshot or load_seed()))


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


def _concept_tag_keyword_hits(
    patient_rows: list[dict[str, Any]],
    *,
    clinical_dictionaries: dict[str, Any] | None = None,
) -> dict[str, list[str]]:
    """Return a tag → matched_keywords map for indication_concepts at the patient level.

    Used purely for audit so every indication tag carries provenance back to the dictionary
    keyword that triggered it. Mirrors the matching logic in `indication_tags(...)`.
    """
    dictionaries = _clinical_dictionaries(clinical_dictionaries)
    payload = dictionaries.get("indication_concepts") if isinstance(dictionaries, dict) else None
    concepts = payload.get("concepts") if isinstance(payload, dict) else None
    if not isinstance(concepts, dict):
        return {}
    text = _lower(
        " ".join(
            _field(row, key)
            for row in patient_rows
            for key in ("diagnoses", "medications.raw_name")
        )
    )
    out: dict[str, list[str]] = {}
    for tag, concept in concepts.items():
        if not isinstance(concept, dict):
            continue
        hits = _matched_keywords(text, concept.get("keywords") or [])
        if hits:
            out[str(tag)] = hits
    return out


def _matched_keywords(text: str, keywords: Any) -> list[str]:
    if not isinstance(keywords, list):
        return []
    hits: list[str] = []
    seen: set[str] = set()
    for keyword in keywords:
        candidate = str(keyword or "").strip()
        if not candidate or candidate.lower() in seen:
            continue
        if candidate.lower() in text:
            seen.add(candidate.lower())
            hits.append(candidate)
    return hits


def _signal_keyword_any_match(text: str, keywords: Any) -> tuple[bool, list[str]]:
    hits = _matched_keywords(text, keywords)
    return bool(hits), hits


def _structured_patient_tags(
    patient_rows: list[dict[str, Any]],
    prescriptions: list[dict[str, Any]],
    patient_meta: dict[str, str],
    *,
    clinical_dictionaries: dict[str, Any] | None = None,
) -> tuple[set[str], list[dict[str, Any]]]:
    """Derive structured indication tags + provenance decisions for a patient.

    Returns (tags, decisions) where decisions is a list of dicts shaped like::

        {
          "kind": "positive" | "conditional" | "negative_blocked" | "informational",
          "tag": "stress_ulcer_prophylaxis" | "antithrombotic_gastroprotection" | ...,
          "source": "sup_risk_factors" | "conditional_indications" | "structured_combo" |
                     "negative_boundaries",
          "matched_factors": [...],
          "source_refs": [...],
          "notes": "free-form trace for audit"
        }

    Tag-addition rules (see tasks/ppi-conditional-indication-coverage-2026-05-27.md):
      * stress_ulcer_prophylaxis (SUP): the underlying ``sup_risk_factors`` entries are
        consulted by their ``risk_weight``. SUP is added iff ``major_count >= 1`` OR
        ``minor_or_contextual_count >= 2``. A single minor/contextual factor by itself
        records a ``single_minor_not_eligible`` informational decision but does NOT add
        the tag — a single keyword like "地塞米松" or "NSAID" no longer broadcasts SUP.
      * chemo_induced_gi_support: conditional_indications.json's all-of signals must
        BOTH match (a chemotherapy keyword AND a GI pathology/symptom keyword).
      * antithrombotic_gastroprotection / nsaid_gastroprotection: the same class-based
        combination logic as before, preserved for back-compat.
      * Negative boundaries are evaluated last; they never add or remove tags but emit
        ``negative_blocked`` decisions used by finding recommendation text and audit.
    """
    diagnoses_text = " ".join(_field(row, "diagnoses") for row in patient_rows)
    rx_name_text = " ".join(_field(row, "medications.raw_name") for row in patient_rows)
    age_group = patient_meta.get("age_group", "")
    department = patient_meta.get("department", "")
    text = _lower(" ".join([age_group, department, diagnoses_text, rx_name_text]))
    diagnoses_lower = _lower(diagnoses_text)
    rx_name_lower = _lower(rx_name_text)
    combined_diag_rx = _lower(" ".join([diagnoses_text, rx_name_text]))

    tags: set[str] = set()
    decisions: list[dict[str, Any]] = []

    # --- SUP weight-aware aggregation ---------------------------------
    sup_entries = _dictionary_entries(clinical_dictionaries, "sup_risk_factors")
    sup_matches: list[dict[str, Any]] = []
    for entry in sup_entries:
        keywords = entry.get("keywords") or []
        hit_keywords = _matched_keywords(text, keywords)
        if not hit_keywords:
            continue
        sup_matches.append(
            {
                "factor_id": _text(entry.get("factor_id")),
                "display_name": _text(entry.get("display_name")),
                "risk_weight": _text(entry.get("risk_weight")) or "unspecified",
                "matched_keywords": hit_keywords,
                "source_refs": entry.get("source_refs") or [],
            }
        )
    major_factors = [m for m in sup_matches if m["risk_weight"] == "major"]
    minor_factors = [m for m in sup_matches if m["risk_weight"] in {"minor_contextual", "contextual"}]
    if major_factors:
        tags.add("stress_ulcer_prophylaxis")
        decisions.append(
            {
                "kind": "positive",
                "tag": "stress_ulcer_prophylaxis",
                "source": "sup_risk_factors",
                "trigger": "major_factor",
                "matched_factors": major_factors,
                "source_refs": [ref for m in major_factors for ref in m.get("source_refs", [])],
                "notes": "至少一项严重危险因素，符合 PPI 2020 指导原则表 4-4 严重危险因素一项即可预防",
            }
        )
    elif len(minor_factors) >= 2:
        tags.add("stress_ulcer_prophylaxis")
        decisions.append(
            {
                "kind": "positive",
                "tag": "stress_ulcer_prophylaxis",
                "source": "sup_risk_factors",
                "trigger": "two_or_more_minor",
                "matched_factors": minor_factors,
                "source_refs": [ref for m in minor_factors for ref in m.get("source_refs", [])],
                "notes": "潜在危险因素 ≥ 2 项，符合 PPI 2020 指导原则表 4-4 两项可预防",
            }
        )
    elif minor_factors:
        decisions.append(
            {
                "kind": "informational",
                "tag": "stress_ulcer_prophylaxis_candidate",
                "source": "sup_risk_factors",
                "trigger": "single_minor_not_eligible",
                "matched_factors": minor_factors,
                "source_refs": [ref for m in minor_factors for ref in m.get("source_refs", [])],
                "notes": "仅命中一项潜在危险因素，按指南不可单独支持 SUP；不加入 indication_tags。",
            }
        )

    # --- Conditional indications (e.g. chemo + GI injury) -------------
    for entry in _dictionary_entries(clinical_dictionaries, "conditional_indications"):
        signals = entry.get("required_signals") or []
        if not isinstance(signals, list) or not signals:
            continue
        logic = _text(entry.get("logic") or "all")
        signal_results: list[dict[str, Any]] = []
        for signal in signals:
            if not isinstance(signal, dict):
                continue
            signal_type = _text(signal.get("signal_type"))
            keywords = signal.get("keywords") or []
            if signal_type == "diagnosis_keyword_any":
                ok, hits = _signal_keyword_any_match(diagnoses_lower, keywords)
            elif signal_type == "gi_pathology_keyword_any":
                # Pathology signals can appear in diagnoses OR notes that ride along; we
                # restrict to diagnoses + raw name so we don't pick up unrelated drug aliases.
                ok, hits = _signal_keyword_any_match(combined_diag_rx, keywords)
            elif signal_type == "medication_class_any":
                rx_classes = {
                    _text((rx.get("normalized") or {}).get("drug_class_normalized"))
                    for rx in prescriptions
                    if isinstance(rx.get("normalized"), dict)
                }
                required_classes = {str(item) for item in keywords if str(item or "").strip()}
                ok = bool(required_classes & rx_classes)
                hits = sorted(required_classes & rx_classes)
            else:
                ok, hits = False, []
            signal_results.append({"signal_type": signal_type, "matched": ok, "hits": hits})
        all_matched = all(item["matched"] for item in signal_results) if signal_results else False
        any_matched = any(item["matched"] for item in signal_results) if signal_results else False
        condition_met = all_matched if logic != "any" else any_matched
        if not condition_met:
            continue
        tag = _text(entry.get("indication_tag"))
        if not tag:
            continue
        tags.add(tag)
        decisions.append(
            {
                "kind": "conditional",
                "tag": tag,
                "source": "conditional_indications",
                "condition_id": _text(entry.get("condition_id")),
                "display_name": _text(entry.get("display_name")),
                "matched_signals": signal_results,
                "source_refs": entry.get("source_refs") or [],
                "notes": _text(entry.get("rationale")),
            }
        )

    # --- Structured combo paths (antithrombotic / NSAID) ---------------
    classes = [
        _text((rx.get("normalized") or {}).get("drug_class_normalized"))
        for rx in prescriptions
        if isinstance(rx.get("normalized"), dict)
    ]
    has_gi_risk_text = False
    age = _age_value(age_group)
    risk_model_payload = _clinical_dictionaries(clinical_dictionaries).get("gastroprotection_risk_model", {})
    risk_factors_table = risk_model_payload.get("risk_factors") if isinstance(risk_model_payload, dict) else []
    gi_risk_matches: list[dict[str, Any]] = []
    for factor in risk_factors_table if isinstance(risk_factors_table, list) else []:
        if not isinstance(factor, dict):
            continue
        triggered = False
        if factor.get("age_min") and isinstance(age, int) and age >= int(factor.get("age_min")):
            triggered = True
        keyword_hits = _matched_keywords(text, factor.get("keywords"))
        if keyword_hits:
            triggered = True
        if triggered:
            has_gi_risk_text = True
            gi_risk_matches.append(
                {
                    "factor_id": _text(factor.get("factor_id")),
                    "display_name": _text(factor.get("display_name")),
                    "matched_keywords": keyword_hits,
                    "age_trigger": factor.get("age_min") if isinstance(age, int) and factor.get("age_min") else None,
                    "source_refs": factor.get("source_refs") or [],
                }
            )
    antithrombotic_count = sum(1 for class_id in classes if class_id in {"antiplatelet", "anticoagulant"})
    has_nsaid = "NSAID" in classes
    has_steroid = "glucocorticoid" in classes
    if antithrombotic_count >= 2 or (antithrombotic_count >= 1 and (has_gi_risk_text or has_nsaid or has_steroid)):
        tags.add("antithrombotic_gastroprotection")
        decisions.append(
            {
                "kind": "positive",
                "tag": "antithrombotic_gastroprotection",
                "source": "structured_combo",
                "trigger": "antithrombotic_combo",
                "factors": {
                    "antithrombotic_count": antithrombotic_count,
                    "has_nsaid": has_nsaid,
                    "has_steroid": has_steroid,
                    "gi_risk_matches": gi_risk_matches,
                },
                "source_refs": [ref for m in gi_risk_matches for ref in m.get("source_refs", [])],
                "notes": "抗血小板/抗凝胃保护：双抗血小板或单抗血小板/抗凝合并 NSAID/激素/GI 风险 即可纳入。",
            }
        )
    if has_nsaid and (has_gi_risk_text or antithrombotic_count >= 1 or has_steroid):
        tags.add("nsaid_gastroprotection")
        decisions.append(
            {
                "kind": "positive",
                "tag": "nsaid_gastroprotection",
                "source": "structured_combo",
                "trigger": "nsaid_with_secondary_risk",
                "factors": {
                    "has_nsaid": has_nsaid,
                    "antithrombotic_count": antithrombotic_count,
                    "has_steroid": has_steroid,
                    "gi_risk_matches": gi_risk_matches,
                },
                "source_refs": [ref for m in gi_risk_matches for ref in m.get("source_refs", [])],
                "notes": "NSAID 胃保护：NSAID 合并 GI 风险/抗血小板/抗凝/激素 即可纳入。",
            }
        )

    # --- Negative boundaries (audit only, do not change tags) ---------
    for entry in _dictionary_entries(clinical_dictionaries, "negative_boundaries"):
        if not _evaluate_negative_boundary(
            entry,
            text=text,
            diagnoses_lower=diagnoses_lower,
            rx_name_lower=rx_name_lower,
            combined_diag_rx=combined_diag_rx,
            indication_tags=tags,
            sup_matches=sup_matches,
            prescriptions=prescriptions,
        ):
            continue
        decisions.append(
            {
                "kind": "negative_blocked",
                "boundary_id": _text(entry.get("boundary_id")),
                "display_name": _text(entry.get("display_name")),
                "source": "negative_boundaries",
                "source_refs": _normalize_decision_source_refs(entry.get("source_refs") or []),
                "notes": _text(entry.get("guidance_note")),
            }
        )

    # --- Final normalization of source_refs across all decisions -----
    for decision in decisions:
        decision["source_refs"] = _normalize_decision_source_refs(decision.get("source_refs") or [])

    return tags, decisions


def _evaluate_negative_boundary(
    entry: dict[str, Any],
    *,
    text: str,
    diagnoses_lower: str,
    rx_name_lower: str,
    combined_diag_rx: str,
    indication_tags: set[str],
    sup_matches: list[dict[str, Any]],
    prescriptions: list[dict[str, Any]] | None = None,
) -> bool:
    trigger = entry.get("trigger_logic") if isinstance(entry.get("trigger_logic"), dict) else {}
    all_of = trigger.get("all_of") or []
    if not isinstance(all_of, list):
        return False
    for signal in all_of:
        if not isinstance(signal, dict):
            return False
        signal_type = _text(signal.get("signal_type"))
        if signal_type == "diagnosis_keyword_any":
            ok, _ = _signal_keyword_any_match(diagnoses_lower, signal.get("keywords") or [])
            if not ok:
                return False
        elif signal_type == "gi_pathology_keyword_any":
            ok, _ = _signal_keyword_any_match(combined_diag_rx, signal.get("keywords") or [])
            if not ok:
                return False
        elif signal_type == "sup_risk_weight_count":
            weight = _text(signal.get("weight"))
            weights = set()
            if weight:
                weights.add(weight)
            weight_in = signal.get("weight_in")
            if isinstance(weight_in, list):
                weights.update(str(item) for item in weight_in if str(item or "").strip())
            count = sum(1 for m in sup_matches if m["risk_weight"] in weights)
            min_count = signal.get("min_count")
            max_count = signal.get("max_count")
            if isinstance(min_count, int) and count < min_count:
                return False
            if isinstance(max_count, int) and count > max_count:
                return False
        elif signal_type == "medication_route_any":
            # The boundary is route-gated: it only applies when at least one prescription
            # of the listed drug_class (default PPI) has its normalized route in the
            # `routes` allow-list. Crucial for "single-minor IV-PPI prophylaxis 不推荐":
            # purely oral PPIs must NOT trigger the boundary.
            allowed_routes = {str(r).strip().lower() for r in (signal.get("routes") or []) if str(r or "").strip()}
            required_class = _text(signal.get("drug_class")) or "PPI"
            if not prescriptions or not allowed_routes:
                return False
            matched_route = False
            for rx in prescriptions:
                normalized = rx.get("normalized") if isinstance(rx.get("normalized"), dict) else {}
                rx_class = _text(normalized.get("drug_class_normalized"))
                if required_class and rx_class != required_class:
                    continue
                rx_route = _text(normalized.get("route_normalized")).lower()
                if rx_route and rx_route in allowed_routes:
                    matched_route = True
                    break
            if not matched_route:
                return False
        else:
            return False
    none_of_tags = trigger.get("none_of_indication_tags") or []
    if isinstance(none_of_tags, list):
        for tag in none_of_tags:
            if _text(tag) in indication_tags:
                return False
    return True


def _normalize_decision_source_refs(raw_refs: Any) -> list[dict[str, Any]]:
    """Apply provenance normalization (compute quote_hash, preserve retrieval_score etc.)
    on raw source_refs[] before stitching them into patient.indication_decisions.

    Without this the indication_decisions audit trail would expose JSON entries with no
    quote_hash, contradicting the catalog contract that every source_ref must carry one.
    """
    if not raw_refs:
        return []
    from app.skills_runtime.structured_asset_provenance import normalize_source_refs

    normalized = normalize_source_refs({"source_refs": list(raw_refs)})
    # normalize_source_refs strips empty fields; re-attach optional fields the audit cares
    # about (retrieval_score is dropped by normalize_source_refs because the catalog
    # contract treats it as auxiliary). Map raw → normalized by (source_chunk_id, paragraph_id)
    # which uniquely identifies a chunk-level evidence anchor across both representations.
    def _ref_key(raw: dict[str, Any]) -> tuple[str, str, str]:
        return (
            str(raw.get("doc_id") or ""),
            str(raw.get("source_chunk_id") or raw.get("chunk_id") or ""),
            str(raw.get("paragraph_id") or ""),
        )

    raw_index: dict[tuple[str, str, str], dict[str, Any]] = {}
    for raw in raw_refs:
        if isinstance(raw, dict):
            raw_index[_ref_key(raw)] = raw

    enriched: list[dict[str, Any]] = []
    for ref in normalized:
        enriched_ref = dict(ref)
        raw = raw_index.get(_ref_key(ref), {})
        for key in ("retrieval_score", "doc_version"):
            value = raw.get(key)
            if value not in (None, "") and not enriched_ref.get(key):
                enriched_ref[key] = value
        enriched.append(enriched_ref)
    return enriched


def _field(row: dict[str, Any], key: str) -> str:
    mapped = row.get("mapped_values") if isinstance(row.get("mapped_values"), dict) else {}
    return _text(mapped.get(key))


def _raw_field(row: dict[str, Any], key: str) -> str:
    value = (row.get("mapped_values") or {}).get(key)
    return "" if value is None else str(value)


def _cell(row: dict[str, Any], key: str) -> dict[str, Any] | None:
    cells = row.get("cell_evidence") if isinstance(row.get("cell_evidence"), dict) else {}
    value = cells.get(key)
    return value if isinstance(value, dict) else None


def build_table_patient_facts(
    sheet: dict[str, Any],
    *,
    clinical_dictionaries: dict[str, Any] | None = None,
    terminology_snapshot: VocabularySnapshot | None = None,
    legacy: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, float]]:
    snapshot = None if legacy else (terminology_snapshot or load_seed())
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
            terminology = {}
            for dimension in ("frequency", "route"):
                if snapshot is not None:
                    result = match_term(_raw_field(row, f"medications.{dimension}"), dimension, snapshot)
                    result["source_span_ref"] = _cell(row, f"medications.{dimension}")
                    terminology[dimension] = result
            frequency = (clinical_term_code(terminology["frequency"]) if snapshot is not None
                         else _legacy_normalize_frequency(_field(row, "medications.frequency")))
            route = (clinical_term_code(terminology["route"]) if snapshot is not None
                     else _legacy_normalize_route(_field(row, "medications.route")))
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
                        "medication_frequency": _raw_field(row, "medications.frequency"),
                        "medication_route": _raw_field(row, "medications.route"),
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
                    **({"terminology": terminology, "terminology_ref": snapshot.ref} if snapshot is not None
                       else {"terminology_mode": "legacy"}),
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
        structured_tags, indication_decisions = _structured_patient_tags(
            patient_rows,
            prescriptions,
            patient_meta,
            clinical_dictionaries=clinical_dictionaries,
        )
        patient_tags.update(structured_tags)
        # Also record concept-keyword decisions (from indication_tags() at the row level)
        # so the patient-level audit trail explains every tag, not just the structured ones.
        concept_tag_keywords = _concept_tag_keyword_hits(
            patient_rows,
            clinical_dictionaries=clinical_dictionaries,
        )
        for tag in sorted(patient_tags - set(d.get("tag") for d in indication_decisions if d.get("tag"))):
            hits = concept_tag_keywords.get(tag, [])
            indication_decisions.append(
                {
                    "kind": "positive",
                    "tag": tag,
                    "source": "indication_concepts",
                    "trigger": "concept_keyword_match",
                    "matched_keywords": hits,
                    "source_refs": [],
                    "notes": "诊断/药品名称命中 indication_concepts.keywords，按通用 PPI 适应证概念加入。",
                }
            )
        patients.append(
            {
                "patient_id": patient_id or f"patient_{patient_index}",
                "patient_key": patient_id or f"patient_{patient_index}",
                "patient_meta": patient_meta,
                "source_rows": [int(row.get("row_idx") or 0) for row in patient_rows if row.get("row_idx")],
                "prescriptions": prescriptions,
                "indication_tags": sorted(patient_tags),
                "indication_decisions": indication_decisions,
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
