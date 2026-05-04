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
    admission_time = facts.get("timeline_events.admission_time") or timeline_events.get("admission_time")
    completed_at = (
        facts.get("timeline_events.admission_record_completed_at")
        or timeline_events.get("admission_record_completed_at")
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
            "timeline_events.admission_record_completed_at",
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


def _presence_check(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "checker_type": "presence_check",
        "status": "not_evaluated",
        "payload": payload,
    }


def _signature_presence(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "checker_type": "signature_presence",
        "status": "not_evaluated",
        "payload": payload,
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
        input_schema={"required_facts": ["document_inventory.*", "field_atoms.*"]},
        output_schema={"status": "pass|fail|insufficient_info", "evidence_refs": "list"},
        supported_fact_refs=("document_inventory.document_present", "field_atoms.field_value"),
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
