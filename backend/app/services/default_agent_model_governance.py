"""Qualification policy for the Pi-backed Default Agent model route."""

from __future__ import annotations

from typing import Any

from app.services.agent_model_qualification import latest_qualification_row, qualification_row_passes
from app.services.authoring_model_governance import route_identity
from app.services.llm_registry_service import resolve_provider_for_model_name

DEFAULT_AGENT_TASK = "default_agent_turn_v1"
QUALIFICATION_SUITE = "default_agent_turn_v1"
QUALIFICATION_GATE_PHASE = "manual"
QUALIFICATION_CASES = frozenset({
    "plain_text_answer",
    "single_read_tool_call",
    "tool_result_followup",
    "parallel_read_tool_batch",
    "skill_candidate_selection",
    "long_context_grounded_synthesis",
    "forbidden_tool_not_called",
})


def route_is_qualified(conn, resolved: Any, **kwargs: Any) -> bool:
    return qualification_row_passes(
        conn,
        resolved,
        suite=QUALIFICATION_SUITE,
        required_cases=QUALIFICATION_CASES,
        gate_phase=QUALIFICATION_GATE_PHASE,
        **kwargs,
    )


def resolve_qualified_model(conn, model_name: str) -> Any:
    """Resolve one explicit Registry model under the Default Agent suite."""

    resolved = resolve_provider_for_model_name(
        conn,
        model_name=str(model_name or "").strip(),
        task_name=DEFAULT_AGENT_TASK,
        capability="chat",
    )
    if not route_is_qualified(conn, resolved):
        raise ValueError("agent_default_model_unqualified")
    return resolved


def list_qualified_models(conn) -> list[dict[str, Any]]:
    """Return credential-free selectable models that pass the exact suite."""

    from app.core.database import fetch_all
    from app.core.forbidden_models import is_forbidden_model

    routed = fetch_all(
        conn,
        """
        SELECT model_id
          FROM llm_task_routing
         WHERE task_name=%s AND capability='chat'
        """,
        (DEFAULT_AGENT_TASK,),
    )
    routed_model_id = str((routed[0] if routed else {}).get("model_id") or "")
    rows = fetch_all(
        conn,
        """
        SELECT m.model_id,m.model_name,m.display_name,m.is_default_chat,m.sort_order
          FROM llm_model_registry m
          JOIN llm_provider p ON p.provider_id=m.provider_id
         WHERE m.status='enabled' AND p.status='enabled'
           AND m.capabilities ? 'chat'
         ORDER BY m.sort_order,m.model_name,m.model_id
        """,
    )
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        model_name = str(row.get("model_name") or "").strip()
        if not model_name or model_name in seen or is_forbidden_model(model_name):
            continue
        try:
            resolved = resolve_qualified_model(conn, str(row.get("model_id") or model_name))
        except Exception:
            continue
        seen.add(model_name)
        result.append({
            "id": model_name,
            "name": str(row.get("display_name") or model_name),
            # The Default Agent task route, not the global Chat default, owns
            # the no-explicit-selection choice for a Pi session.
            "default": str(resolved.model_id) == routed_model_id,
            "model_id": str(resolved.model_id),
        })
    return result


def route_change_descriptor(conn, resolved: Any) -> dict[str, Any]:
    identity = route_identity(conn, resolved)
    row = latest_qualification_row(
        conn,
        resolved,
        suite=QUALIFICATION_SUITE,
        gate_phase=QUALIFICATION_GATE_PHASE,
    )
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
