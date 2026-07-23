"""Objective Default Agent auto-selection eligibility.

This module is deliberately pure: callers own authorization and database
locking, while the same eligibility rules are reused by release management,
Capability Library projection, and execution-time revalidation.
"""
from __future__ import annotations

from typing import Any

from app.services.default_agent_constants import DEFAULT_AGENT_SKILL_ID


def resolve_default_agent_execution_route(preferred_entry_shell: str | None) -> str:
    """Map product launch UX to the route the Default Agent may execute.

    A normal Chat shell is also the host surface for child runs, so it must not
    be treated as a redirect-only Entry Shell. Case workspaces remain explicit
    terminal hand-offs because the Default Agent cannot execute that workflow
    inline.
    """

    shell = str(preferred_entry_shell or "").strip().lower()
    return "entry_shell" if shell == "case_workspace" else "child_run"


def evaluate_default_agent_auto_select(
    *,
    skill: dict[str, Any] | None,
    version: dict[str, Any] | None,
    published_version_count: int,
    role: str,
    can_run: bool,
    display_name: str | None,
    display_description: str | None,
    execution_route: str,
    require_opt_in: bool = True,
) -> dict[str, Any]:
    """Return a stable objective eligibility verdict and public reason code."""

    skill = skill or {}
    version = version or {}
    normalized_role = str(role or "viewer").strip().lower()
    if str(skill.get("skill_id") or "") == DEFAULT_AGENT_SKILL_ID:
        return {"eligible": False, "reason": "hidden_default_agent"}
    if normalized_role not in {"member", "admin"}:
        return {"eligible": False, "reason": "role_not_allowed"}
    if execution_route != "child_run":
        return {"eligible": False, "reason": "entry_shell_required"}
    if not can_run:
        return {"eligible": False, "reason": "launch_unavailable"}
    if published_version_count != 1 or not bool(version.get("is_published")):
        return {"eligible": False, "reason": "unique_published_version_required"}
    if str(version.get("validation_result") or "").strip().lower() not in {"pass", "ok"}:
        return {"eligible": False, "reason": "validation_not_approved"}
    if str(version.get("bundle_status") or "ready").strip().lower() != "ready":
        return {"eligible": False, "reason": "bundle_not_ready"}
    runtime_mode = str(version.get("runtime_mode") or "default").strip().lower()
    if runtime_mode == "deep_agent" and str(version.get("runtime_status") or "").strip().lower() != "ready":
        return {"eligible": False, "reason": "runtime_not_ready"}
    if not str(display_name or "").strip() or not str(display_description or "").strip():
        return {"eligible": False, "reason": "public_metadata_incomplete"}
    if require_opt_in and not bool(version.get("default_agent_auto_select_enabled")):
        return {"eligible": False, "reason": "not_enabled"}
    return {"eligible": True, "reason": None}
