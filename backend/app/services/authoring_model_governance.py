"""Shared availability and route identity for Authoring runtimes; checks are advisory."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from app.core.database import fetch_all, fetch_one, loads_json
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
    "workflow_v2_build",
    "workflow_v2_revise",
    "illegal_request_rejected",
})


def _sha256(value: str) -> str:
    return hashlib.sha256(str(value or "").encode("utf-8")).hexdigest()


def route_is_available(conn, resolved: Any, *, fetcher=fetch_one) -> bool:
    """Only current availability and forbidden-model policy can block authoring."""
    row = fetcher(conn, """
        SELECT p.api_base, m.model_id, m.model_alias, m.model_name
        FROM llm_model_registry m JOIN llm_provider p ON p.provider_id = m.provider_id
        WHERE p.provider_id = %s AND m.model_id = %s
          AND p.status = 'enabled' AND m.status = 'enabled'
          AND m.capabilities @> '["chat"]'::jsonb
        """, (str(resolved.provider_id or ""), str(resolved.model_id or "")))
    if not row:
        return False
    try:
        assert_model_allowed(row.get("model_id"), row.get("model_alias"), row.get("model_name"), where="authoring route")
        assert_api_base_allowed(row.get("api_base"), where="authoring route")
    except ForbiddenModelError:
        return False
    return True


def authoring_model_checks(conn, *, fetcher=fetch_all) -> list[dict[str, Any]]:
    """Latest manual suite counts for admins, independent of route eligibility."""
    rows = fetcher(conn, """
        SELECT DISTINCT ON (provider_id, model_id) provider_id, model_id, config_version, case_results, created_at
        FROM llm_capability_health
        WHERE gate_phase = %s AND case_results @> %s::jsonb
        ORDER BY provider_id, model_id, created_at DESC, health_id DESC
        """, (QUALIFICATION_GATE_PHASE, json.dumps([{"suite": QUALIFICATION_SUITE}])))
    results = []
    for row in rows:
        cases = loads_json(row.get("case_results"), [])
        passed = {item.get("case") for item in cases if isinstance(item, dict)
                  and item.get("suite") == QUALIFICATION_SUITE and item.get("passed") is True} if isinstance(cases, list) else set()
        results.append(dict(model_id=row["model_id"], total_cases=len(QUALIFICATION_CASES),
                            passed_cases=len(QUALIFICATION_CASES & passed), checked_at=row.get("created_at"),
                            matches_current_config=qualification_model_configuration_matches(
                                conn, provider_id=row["provider_id"], model_id=row["model_id"],
                                qualification_config_version=row.get("config_version"),
                            )))
    return results


def resolve_authoring_route(conn) -> Any:
    resolved = resolve_provider_for_exact_task_route(
        conn,
        task_name=GENERAL_CAPABILITY_AUTHORING_ROUTE,
        capability="chat",
    )
    if not route_is_available(conn, resolved):
        raise ProviderNotConfigured("route_unavailable")
    return resolved


def route_identity(conn, resolved: Any) -> dict[str, Any]:
    """Return a credential-free identity whose fingerprint ignores global config churn."""

    if resolved is None:
        raise ProviderNotConfigured("route_unavailable")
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
    available = route_is_available(conn, resolved)
    checked_at = datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    # Preserve the shared Agent wire shape; these fields report availability
    # for authoring, while default chat retains its independent suite policy.
    return {
        "provider_id": identity["provider_id"],
        "model_name": identity["model_name"],
        "api_base_fingerprint": identity["api_base_fingerprint"],
        "qualification_status": "qualified" if available else "unqualified",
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
