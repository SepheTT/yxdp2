"""Shared immutable qualification-row checks for Agent Runtime model suites."""

from __future__ import annotations

import json
from typing import Any, Iterable

from app.core.database import fetch_one, loads_json
from app.services.llm_registry_service import qualification_model_configuration_matches


def latest_qualification_row(
    conn,
    resolved: Any,
    *,
    suite: str,
    gate_phase: str = "manual",
    fetcher=fetch_one,
) -> dict[str, Any] | None:
    return fetcher(
        conn,
        """
        SELECT passed, case_results, config_version, created_at
        FROM llm_capability_health
        WHERE gate_phase = %s
          AND provider_id = %s
          AND model_id = %s
          AND case_results @> %s::jsonb
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (
            gate_phase,
            str(resolved.provider_id or ""),
            str(resolved.model_id or ""),
            json.dumps([{"suite": suite}]),
        ),
    )


def qualification_row_passes(
    conn,
    resolved: Any,
    *,
    suite: str,
    required_cases: Iterable[str],
    gate_phase: str = "manual",
    fetcher=fetch_one,
    configuration_matches=qualification_model_configuration_matches,
) -> bool:
    row = latest_qualification_row(
        conn,
        resolved,
        suite=suite,
        gate_phase=gate_phase,
        fetcher=fetcher,
    )
    if not row or not bool(row.get("passed")):
        return False
    if not configuration_matches(
        conn,
        provider_id=str(resolved.provider_id or ""),
        model_id=str(resolved.model_id or ""),
        qualification_config_version=int(row.get("config_version") or 0),
    ):
        return False
    cases = row.get("case_results")
    if isinstance(cases, str):
        cases = loads_json(cases, [])
    if not isinstance(cases, list):
        return False
    passed_cases = {
        str(item.get("case"))
        for item in cases
        if isinstance(item, dict)
        and item.get("suite") == suite
        and bool(item.get("passed"))
    }
    return set(required_cases).issubset(passed_cases)
