"""Shared exact-route qualification and stability owner for Authoring runtimes."""

from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace
from typing import Any

from app.core.database import fetch_one, loads_json
from app.core.forbidden_models import ForbiddenModelError, assert_api_base_allowed, assert_model_allowed
from app.services.llm_registry_service import (
    GENERAL_CAPABILITY_AUTHORING_ROUTE,
    ProviderNotConfigured,
    qualification_model_configuration_fingerprint,
    qualification_model_configuration_matches,
    resolve_provider_for_exact_task_route,
)

QUALIFICATION_SUITE = "general_authoring_v1"
QUALIFICATION_GATE_PHASE = "manual"
QUALIFICATION_CASES = frozenset({
    "default_skill_tool_loop",
    "deep_agent_skill_tool_loop",
    "skill_partial_revise",
    "workflow_plan_and_build",
    "workflow_graph_edit",
    "illegal_request_rejected",
})


def _sha256(value: str) -> str:
    return hashlib.sha256(str(value or "").encode("utf-8")).hexdigest()


def _qualification_row(conn, resolved: Any, *, fetcher=fetch_one) -> dict[str, Any] | None:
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
            QUALIFICATION_GATE_PHASE,
            str(resolved.provider_id or ""),
            str(resolved.model_id or ""),
            json.dumps([{"suite": QUALIFICATION_SUITE}]),
        ),
    )


def route_is_qualified(
    conn,
    resolved: Any,
    *,
    fetcher=fetch_one,
    configuration_matches=qualification_model_configuration_matches,
) -> bool:
    """Require the latest complete manual suite for the unchanged technical route."""

    row = _qualification_row(conn, resolved, fetcher=fetcher)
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
        and item.get("suite") == QUALIFICATION_SUITE
        and bool(item.get("passed"))
    }
    return QUALIFICATION_CASES.issubset(passed_cases)


def resolve_authoring_route(conn) -> Any:
    resolved = resolve_provider_for_exact_task_route(
        conn,
        task_name=GENERAL_CAPABILITY_AUTHORING_ROUTE,
        capability="chat",
    )
    if not route_is_qualified(conn, resolved):
        raise ProviderNotConfigured("authoring_model_unqualified")
    return resolved


def route_identity(conn, resolved: Any) -> dict[str, Any]:
    """Return a credential-free identity whose fingerprint ignores global config churn."""

    technical = qualification_model_configuration_fingerprint(
        conn,
        provider_id=str(resolved.provider_id or ""),
        model_id=str(resolved.model_id or ""),
    )
    identity = {
        "provider_id": str(resolved.provider_id or ""),
        "model_id": str(resolved.model_id or ""),
        "model_name": str(resolved.model_name or ""),
        "api_base_fingerprint": _sha256(str(resolved.api_base or "").strip().rstrip("/")),
        # Preserve the pre-Phase-3 16-character Registry fingerprint only for
        # compatibility checks. It is never exposed in the Agent contract or
        # included in the new route fingerprint.
        "legacy_api_base_fingerprint": str(getattr(resolved, "api_base_fingerprint", "") or ""),
        "technical_config_fingerprint": technical,
    }
    encoded = json.dumps(
        {key: value for key, value in identity.items() if key != "legacy_api_base_fingerprint"},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return {**identity, "route_fingerprint": hashlib.sha256(encoded.encode("utf-8")).hexdigest()}


def route_provenance(conn, resolved: Any) -> dict[str, Any]:
    return {
        **route_identity(conn, resolved),
        "config_version": int(resolved.config_version or 0),
    }


def route_change_descriptor(conn, resolved: Any) -> dict[str, Any]:
    identity = route_identity(conn, resolved)
    row = _qualification_row(conn, resolved)
    qualified = route_is_qualified(conn, resolved)
    checked = (row or {}).get("created_at")
    if hasattr(checked, "isoformat"):
        checked_at = checked.isoformat(timespec="microseconds").replace("+00:00", "Z")
    else:
        checked_at = str(checked or "1970-01-01T00:00:00.000000Z")
    return {
        "provider_id": identity["provider_id"],
        "model_name": identity["model_name"],
        "api_base_fingerprint": identity["api_base_fingerprint"],
        "qualification_status": "qualified" if qualified else ("stale" if row else "unqualified"),
        "qualification_checked_at": checked_at,
        "expected_new_route_fingerprint": identity["route_fingerprint"],
    }


def legacy_or_current_route_matches(frozen: dict[str, Any], current: dict[str, Any]) -> bool:
    """Compare new fingerprints, while allowing pre-Phase-3 Session provenance rows."""

    frozen_fingerprint = str(frozen.get("route_fingerprint") or "")
    if frozen_fingerprint:
        return frozen_fingerprint == str(current.get("route_fingerprint") or "")
    for key in ("provider_id", "model_id"):
        if key in frozen and str(frozen.get(key) or "") != str(current.get(key) or ""):
            return False
    if "api_base_fingerprint" in frozen:
        frozen_api = str(frozen.get("api_base_fingerprint") or "")
        current_api = str(current.get("legacy_api_base_fingerprint") or current.get("api_base_fingerprint") or "")
        if frozen_api != current_api:
            return False
    return True


def authoring_model_is_qualified(
    conn,
    model_id: str,
    *,
    fetcher=fetch_one,
    qualification_check=route_is_qualified,
) -> bool:
    normalized = str(model_id or "").strip()
    row = fetcher(
        conn,
        """
        SELECT p.provider_id, p.api_base, m.model_id, m.model_alias, m.model_name, m.capabilities
        FROM llm_model_registry m
        JOIN llm_provider p ON p.provider_id = m.provider_id
        WHERE (m.model_id = %s OR m.model_name = %s OR m.model_alias = %s)
          AND m.status = 'enabled'
          AND p.status = 'enabled'
        ORDER BY
          CASE WHEN m.model_id = %s THEN 0 WHEN m.model_name = %s THEN 1 ELSE 2 END,
          m.is_default_chat DESC, m.is_bootstrap DESC, m.sort_order ASC, m.created_at ASC
        LIMIT 1
        """,
        (normalized, normalized, normalized, normalized, normalized),
    )
    if not row:
        return False
    capabilities = row.get("capabilities")
    if isinstance(capabilities, str):
        capabilities = loads_json(capabilities, [])
    if not isinstance(capabilities, list) or "chat" not in capabilities:
        return False
    try:
        assert_model_allowed(
            row.get("model_id"),
            row.get("model_alias"),
            row.get("model_name"),
            where="authoring qualification",
        )
        assert_api_base_allowed(row.get("api_base"), where="authoring qualification")
    except ForbiddenModelError:
        return False
    resolved = SimpleNamespace(provider_id=row.get("provider_id"), model_id=row.get("model_id"))
    return qualification_check(conn, resolved)
