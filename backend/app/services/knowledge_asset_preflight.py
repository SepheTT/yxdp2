from __future__ import annotations

import hashlib
from typing import Any, Callable

from app.skills_runtime.prescription_review_engine.engine import ALLOWED_RULE_OPS
from app.skills_runtime.prescription_review_engine.facts import CLINICAL_DICTIONARY_FILES


_REQUIRED_RULE_FIELDS = {
    "rule_id",
    "dimension",
    "severity",
    "alert_level",
    "evidence_grade",
    "evaluation",
    "source_refs",
}


def _text(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def _sha256_text(value: Any) -> str:
    return hashlib.sha256(_text(value).encode("utf-8")).hexdigest()


def _hash_matches(quote: str, expected: str) -> bool:
    normalized_expected = _text(expected)
    if normalized_expected.startswith("sha256:"):
        normalized_expected = normalized_expected.split(":", 1)[1]
    return bool(quote) and _sha256_text(quote) == normalized_expected


def _chunk_text(chunk_lookup: dict[str, str] | Callable[[str], str | None] | None, chunk_id: str) -> str:
    if not chunk_id or chunk_lookup is None:
        return ""
    if callable(chunk_lookup):
        return _text(chunk_lookup(chunk_id))
    return _text(chunk_lookup.get(chunk_id)) if isinstance(chunk_lookup, dict) else ""


def _conditions(rule: dict[str, Any]) -> list[dict[str, Any]]:
    evaluation = rule.get("evaluation") if isinstance(rule.get("evaluation"), dict) else {}
    values = evaluation.get("conditions")
    return [item for item in values if isinstance(item, dict)] if isinstance(values, list) else []


def _drug_class_args(rule: dict[str, Any]) -> list[str]:
    classes: list[str] = []
    for condition in _conditions(rule):
        args = condition.get("args") if isinstance(condition.get("args"), dict) else {}
        drug_class = _text(args.get("drug_class"))
        if drug_class:
            classes.append(drug_class)
    return classes


def _validate_rule_schema(rule: Any, index: int, errors: list[str]) -> None:
    if not isinstance(rule, dict):
        errors.append(f"rule_invalid:{index}")
        return
    for field in sorted(_REQUIRED_RULE_FIELDS):
        if field not in rule or rule.get(field) in (None, "", []):
            errors.append(f"rule_schema_missing:{field}:{_text(rule.get('rule_id')) or index}")
    conditions = _conditions(rule)
    if not conditions:
        errors.append(f"rule_conditions_missing:{_text(rule.get('rule_id')) or index}")
    for condition in conditions:
        op = _text(condition.get("op"))
        if not op or op not in ALLOWED_RULE_OPS:
            errors.append(f"unsupported_rule_operator:{_text(rule.get('rule_id')) or index}:{op or '<missing>'}")
        if not isinstance(condition.get("args"), dict):
            errors.append(f"rule_operator_args_missing:{_text(rule.get('rule_id')) or index}:{op or '<missing>'}")
    refs = rule.get("source_refs")
    if isinstance(refs, list):
        for ref_index, ref in enumerate(refs, start=1):
            if not isinstance(ref, dict):
                errors.append(f"source_ref_invalid:{_text(rule.get('rule_id'))}:{ref_index}")
                continue
            for field in ("doc_id", "source_chunk_id", "quote_text", "quote_hash"):
                if not _text(ref.get(field)):
                    errors.append(f"source_ref_missing:{field}:{_text(rule.get('rule_id'))}:{ref_index}")


def _validate_quotes(
    rules: list[dict[str, Any]],
    *,
    chunk_lookup: dict[str, str] | Callable[[str], str | None] | None,
    errors: list[str],
) -> None:
    for rule in rules:
        rule_id = _text(rule.get("rule_id"))
        for ref in rule.get("source_refs") or []:
            if not isinstance(ref, dict):
                continue
            quote = _text(ref.get("quote_text"))
            quote_hash = _text(ref.get("quote_hash"))
            chunk_id = _text(ref.get("source_chunk_id") or ref.get("chunk_id"))
            if quote and quote_hash and not _hash_matches(quote, quote_hash):
                errors.append(f"quote_hash_mismatch:{rule_id}:{chunk_id}")
            chunk_text = _chunk_text(chunk_lookup, chunk_id)
            if quote and chunk_text and quote not in chunk_text:
                errors.append(f"quote_not_found_in_chunk:{rule_id}:{chunk_id}")
            if quote and not chunk_text:
                errors.append(f"quote_chunk_missing:{rule_id}:{chunk_id}")


def _validate_dictionaries(
    rules: list[dict[str, Any]],
    dictionaries: Any,
    *,
    errors: list[str],
    conflicts: list[str],
) -> None:
    if not isinstance(dictionaries, dict):
        conflicts.append("dictionary_missing_keys:all")
        return
    missing = sorted(key for key in CLINICAL_DICTIONARY_FILES if key not in dictionaries)
    if missing:
        conflicts.append(f"dictionary_missing_keys:{','.join(missing)}")
        return
    drug_classes = dictionaries.get("drug_classes")
    classes = drug_classes.get("classes") if isinstance(drug_classes, dict) else {}
    classes = classes if isinstance(classes, dict) else {}
    for rule in rules:
        for drug_class in _drug_class_args(rule):
            if drug_class not in classes:
                errors.append(f"dictionary_ref_missing:drug_classes:{_text(rule.get('rule_id'))}:{drug_class}")


def _detect_conflicts(rules: list[dict[str, Any]], conflicts: list[str]) -> None:
    seen: dict[tuple[str, str], tuple[str, str, str]] = {}
    for rule in rules:
        dimension = _text(rule.get("dimension"))
        severity = _text(rule.get("severity")).lower()
        alert_level = _text(rule.get("alert_level")).lower()
        for drug_class in _drug_class_args(rule):
            key = (dimension, drug_class)
            previous = seen.get(key)
            if previous is None:
                seen[key] = (_text(rule.get("rule_id")), severity, alert_level)
                continue
            prev_rule_id, prev_severity, prev_alert = previous
            if prev_severity != severity or prev_alert != alert_level:
                conflicts.append(
                    f"rule_conflict:{dimension}:{drug_class}:{prev_rule_id}:{_text(rule.get('rule_id'))}"
                )


def validate_asset_draft_payload(
    payload: dict[str, Any],
    *,
    chunk_lookup: dict[str, str] | Callable[[str], str | None] | None = None,
) -> dict[str, Any]:
    rules_value = payload.get("rules") if isinstance(payload, dict) else None
    rules = [item for item in rules_value if isinstance(item, dict)] if isinstance(rules_value, list) else []
    errors: list[str] = []
    conflicts: list[str] = []
    if not isinstance(rules_value, list) or not rules:
        errors.append("rules_missing")
    for index, rule in enumerate(rules_value or [], start=1):
        _validate_rule_schema(rule, index, errors)
    _validate_quotes(rules, chunk_lookup=chunk_lookup, errors=errors)
    _validate_dictionaries(rules, payload.get("dictionaries") if isinstance(payload, dict) else None, errors=errors, conflicts=conflicts)
    _detect_conflicts(rules, conflicts)

    status = "accepted"
    if errors:
        status = "rejected"
    elif conflicts:
        status = "conflict"
    return {
        "status": status,
        "errors": errors,
        "conflicts": conflicts,
        "rule_count": len(rules),
    }
