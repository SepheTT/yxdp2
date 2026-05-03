from __future__ import annotations

from dataclasses import dataclass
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
    return {
        "checker_type": "timeline_delta",
        "status": "not_evaluated",
        "payload": payload,
    }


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
