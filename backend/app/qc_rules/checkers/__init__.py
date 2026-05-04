from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

CHECKER_REGISTRY_VERSION = "chart_qc_checkers_v1"

CheckerFn = Callable[[dict[str, Any]], dict[str, Any]]


@dataclass(frozen=True)
class CheckerSpec:
    checker_type: str
    version: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    supported_fact_refs: tuple[str, ...]
    function: CheckerFn


def _timeline_delta(payload: dict[str, Any]) -> dict[str, Any]:
    facts = payload.get("facts") if isinstance(payload.get("facts"), dict) else payload
    timeline_events = facts.get("timeline_events") if isinstance(facts.get("timeline_events"), dict) else {}
    section_provenance = facts.get("section_provenance") if isinstance(facts.get("section_provenance"), dict) else {}
    admission_time = facts.get("timeline_events.admission_time") or timeline_events.get("admission_time")
    completed_at = (
        facts.get("timeline_events.admission_record_completed_at")
        or timeline_events.get("admission_record_completed_at")
        or facts.get("section_provenance.section_time")
        or section_provenance.get("section_time")
    )
    completed_ref = (
        "timeline_events.admission_record_completed_at"
        if facts.get("timeline_events.admission_record_completed_at") or timeline_events.get("admission_record_completed_at")
        else "section_provenance.section_time"
    )
    max_delta = (
        payload.get("max_delta_minutes")
        or (payload.get("parameters") if isinstance(payload.get("parameters"), dict) else {}).get("max_delta_minutes")
    )
    if not admission_time or not completed_at or max_delta is None:
        return {
            "checker_type": "timeline_delta",
            "status": "insufficient_info",
            "detail": "timeline_delta requires admission_time, admission_record_completed_at and max_delta_minutes",
            "evidence_refs": [],
        }
    try:
        start = _parse_datetime(str(admission_time))
        end = _parse_datetime(str(completed_at))
        limit = float(max_delta)
    except (TypeError, ValueError) as exc:
        return {
            "checker_type": "timeline_delta",
            "status": "insufficient_info",
            "detail": f"timeline_delta input parse failed: {exc}",
            "evidence_refs": [],
        }
    delta_minutes = abs((end - start).total_seconds()) / 60.0
    status = "pass" if delta_minutes <= limit else "fail"
    return {
        "checker_type": "timeline_delta",
        "status": status,
        "detail": f"delta_minutes={delta_minutes:.1f}, max_delta_minutes={limit:.1f}",
        "delta_minutes": delta_minutes,
        "max_delta_minutes": limit,
        "evidence_refs": [
            "timeline_events.admission_time",
            completed_ref,
        ],
    }


def _parse_datetime(value: str) -> datetime:
    text = value.strip()
    if not text:
        raise ValueError("blank datetime")
    normalized = text.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(normalized)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValueError(f"unsupported datetime format: {value}")


def _facts_from_payload(payload: dict[str, Any]) -> dict[str, Any]:
    facts = payload.get("facts") if isinstance(payload.get("facts"), dict) else payload
    return facts if isinstance(facts, dict) else {}


def _required_fact_refs(payload: dict[str, Any], *, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = payload.get("required_facts")
    if raw is None and isinstance(payload.get("parameters"), dict):
        raw = payload["parameters"].get("required_facts")
    if isinstance(raw, list):
        refs = tuple(str(item or "").strip() for item in raw if str(item or "").strip())
        if refs:
            return refs
    return default


def _values_for_ref(facts: dict[str, Any], fact_ref: str) -> list[Any]:
    if fact_ref in facts:
        return _as_list(facts[fact_ref])
    group, _, field = fact_ref.partition(".")
    if not group or not field:
        return []
    group_value = facts.get(group)
    if isinstance(group_value, dict):
        if field in group_value:
            return _as_list(group_value[field])
        if fact_ref in group_value:
            return _as_list(group_value[fact_ref])
    if isinstance(group_value, list):
        values: list[Any] = []
        for item in group_value:
            if isinstance(item, dict):
                if field in item:
                    values.extend(_as_list(item[field]))
                elif fact_ref in item:
                    values.extend(_as_list(item[fact_ref]))
            else:
                values.append(item)
        return values
    return []


def _as_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    return [value]


def _value_presence(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return True
    if isinstance(value, str):
        normalized = value.strip().lower()
        if not normalized:
            return False
        if normalized in {"false", "no", "n", "0", "absent", "missing", "未见", "无", "否"}:
            return False
        return True
    if isinstance(value, dict):
        for key in ("present", "document_present", "value", "field_value", "doctor_signature_present"):
            if key in value:
                return _value_presence(value[key])
        return True if value else None
    return True


def _presence_status(values: list[Any], *, any_true_passes: bool) -> str:
    states = [_value_presence(value) for value in values]
    states = [state for state in states if state is not None]
    if not states:
        return "insufficient_info"
    if any_true_passes:
        return "pass" if any(states) else "fail"
    return "pass" if all(states) else "fail"


def _presence_check(payload: dict[str, Any]) -> dict[str, Any]:
    facts = _facts_from_payload(payload)
    known_refs = (
        "document_inventory.document_present",
        "field_atoms.field_name",
        "field_atoms.field_value",
        "consent_chain.consent_signed_before_event",
    )
    refs = _required_fact_refs(payload, default=())
    if not refs:
        refs = tuple(ref for ref in known_refs if _values_for_ref(facts, ref))
    if not refs:
        refs = known_refs
    evidence_refs: list[str] = []
    details: list[str] = []
    statuses: list[str] = []
    for ref in refs:
        values = _values_for_ref(facts, ref)
        status = _presence_status(
            values,
            any_true_passes=ref.endswith(".document_present") or ref.endswith("_before_event"),
        )
        statuses.append(status)
        details.append(f"{ref}={status}")
        if status != "insufficient_info":
            evidence_refs.append(ref)

    if any(status == "insufficient_info" for status in statuses):
        status = "insufficient_info"
    elif any(status == "fail" for status in statuses):
        status = "fail"
    else:
        status = "pass"
    return {
        "checker_type": "presence_check",
        "status": status,
        "detail": ", ".join(details),
        "evidence_refs": evidence_refs,
    }


def _signature_presence(payload: dict[str, Any]) -> dict[str, Any]:
    facts = _facts_from_payload(payload)
    ref = "signature_facts.doctor_signature_present"
    values = _values_for_ref(facts, ref)
    status = _presence_status(values, any_true_passes=True)
    return {
        "checker_type": "signature_presence",
        "status": status,
        "detail": f"{ref}={status}",
        "evidence_refs": [ref] if status != "insufficient_info" else [],
    }


_CHECKERS: dict[str, CheckerSpec] = {
    "timeline_delta": CheckerSpec(
        checker_type="timeline_delta",
        version="timeline_delta_v1",
        input_schema={
            "required_facts": ["timeline_events.*"],
            "parameters": {"max_delta_minutes": "number"},
        },
        output_schema={
            "status": "pass|fail|insufficient_info",
            "evidence_refs": "list",
            "detail": "string",
        },
        supported_fact_refs=("timeline_events.admission_time", "timeline_events.admission_record_completed_at"),
        function=_timeline_delta,
    ),
    "presence_check": CheckerSpec(
        checker_type="presence_check",
        version="presence_check_v1",
        input_schema={"required_facts": ["document_inventory.*", "field_atoms.*", "consent_chain.*"]},
        output_schema={"status": "pass|fail|insufficient_info", "evidence_refs": "list"},
        supported_fact_refs=(
            "document_inventory.document_present",
            "field_atoms.field_name",
            "field_atoms.field_value",
            "consent_chain.consent_signed_before_event",
        ),
        function=_presence_check,
    ),
    "signature_presence": CheckerSpec(
        checker_type="signature_presence",
        version="signature_presence_v1",
        input_schema={"required_facts": ["signature_facts.*"]},
        output_schema={"status": "pass|fail|insufficient_info", "evidence_refs": "list"},
        supported_fact_refs=("signature_facts.doctor_signature_present",),
        function=_signature_presence,
    ),
}


def get_checker(checker_type: str) -> CheckerSpec | None:
    return _CHECKERS.get(str(checker_type or "").strip())


def list_checker_types() -> tuple[str, ...]:
    return tuple(sorted(_CHECKERS))


__all__ = ["CHECKER_REGISTRY_VERSION", "CheckerSpec", "get_checker", "list_checker_types"]
