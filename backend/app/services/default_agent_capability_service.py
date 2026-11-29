"""Objective Default Agent auto-selection eligibility.

This module is deliberately pure: callers own authorization and database
locking, while the same eligibility rules are reused by release management,
Capability Library projection, and execution-time revalidation.
"""
from __future__ import annotations

from typing import Any
from urllib.parse import quote

from app.services.default_agent_constants import DEFAULT_AGENT_SKILL_ID


_CASE_RESULT_SURFACES = {"review_detail", "artifact_preview", "table_batch_report"}
_DEDICATED_ARCHIVE_WARNING = (
    "将创建新的专用任务；如果该能力已有活动任务，旧任务会归档并保留历史。"
)


def resolve_default_agent_execution_route(preferred_entry_shell: str | None) -> str:
    """Map product launch UX to the route the Default Agent may execute.

    A normal Chat shell is also the host surface for child runs, so it must not
    be treated as a redirect-only Entry Shell. Case workspaces remain explicit
    terminal hand-offs because the Default Agent cannot execute that workflow
    inline.
    """

    shell = str(preferred_entry_shell or "").strip().lower()
    return "entry_shell" if shell == "case_workspace" else "child_run"


def _dedicated_target(
    *,
    skill_id: str,
    version_id: str,
    preferred_entry_shell: str,
    entry_shell_policy: str,
    launch_contract: dict[str, Any],
) -> tuple[dict[str, Any] | None, str | None]:
    """Return one allowlisted, host-owned product target or a stable refusal.

    URLs are derived exclusively from an already resolved Skill/version pair.
    Authoring surfaces and legacy fallbacks are intentionally absent.
    """

    shell = str(preferred_entry_shell or "").strip().lower()
    policy = str(entry_shell_policy or "auto").strip().lower() or "auto"
    mode = str(launch_contract.get("mode") or "").strip().lower()
    surface = str(launch_contract.get("result_surface") or "").strip().lower()
    encoded_skill = quote(skill_id, safe="")
    encoded_version = quote(version_id, safe="")

    if shell == "chat" and skill_id == DEFAULT_AGENT_SKILL_ID:
        if policy not in {"auto", "chat"}:
            return None, "entry_shell_policy_conflict"
        if mode != "chat" or surface != "chat_session":
            return None, "dedicated_launch_contract_conflict"
        return {
            "kind": "pinned_skill_chat",
            "fresh_task_endpoint": "/api/v1/chat/pinned-sessions/fresh",
            "product_entry": f"/skills/{encoded_skill}/chat",
        }, None

    if shell == "case_workspace":
        if policy not in {"auto", "case_workspace"}:
            return None, "entry_shell_policy_conflict"
        if mode != "job" or surface not in _CASE_RESULT_SURFACES:
            return None, (
                "editor_target_forbidden"
                if mode == "workspace" or surface == "workspace_editor"
                else "dedicated_launch_contract_conflict"
            )
        return {
            "kind": "case_workspace",
            "product_entry": (
                f"/skills/{encoded_skill}/run?skill_version_id={encoded_version}"
            ),
        }, None

    if not mode or not surface:
        return None, 'dedicated_launch_contract_conflict'
    if policy not in {'auto', 'chat'}:
        return None, 'entry_shell_policy_conflict'
    if mode == 'workspace' or surface == 'workspace_editor':
        return None, 'editor_target_forbidden'
    return {'kind': 'run_page',
            'product_entry': f'/skills/{encoded_skill}/run?skill_version_id={encoded_version}'}, None


def derive_default_agent_capability_action(
    capability: dict[str, Any] | None,
    *, composer_skill_mode: str | None = None,
) -> dict[str, Any]:
    """Derive the transient user action for one Capability Library row.

    This projection is deliberately non-persistent. ``can_launch`` remains the
    manual-product permission, while inline execution additionally requires a
    valid child completion contract. A manual launch permission alone never
    manufactures a dedicated action: the allowlisted product target must also
    be structurally consistent with the resolved shell and launch contract.
    """

    row = capability or {}
    availability = row.get("availability") if isinstance(row.get("availability"), dict) else {}
    completion = row.get("completion_contract") if isinstance(row.get("completion_contract"), dict) else {}
    version_id = str(row.get("resolved_version_id") or "").strip()
    skill_id = str(row.get("skill_id") or "").strip()
    if not bool(availability.get("can_launch")):
        return {
            "action": "unavailable",
            "reason": str(availability.get("reason") or "launch_unavailable")[:80],
            "target": None,
            "launch_summary": None,
            "warning": None,
        }
    if not skill_id or not version_id:
        return {
            "action": "unavailable",
            "reason": "version_unavailable",
            "target": None,
            "launch_summary": None,
            "warning": None,
        }

    if composer_skill_mode == 'prepare' and isinstance(row.get('material_requirements'), dict):
        supported = row['material_requirements'].get('chat_prepare_supported') is True
        return {
            'action': 'inline' if supported else 'dedicated', 'reason': None,
            'target': ({'kind': 'current_task', 'transport': 'messages'} if supported else {
                'kind': 'run_page',
                'product_entry': f'/skills/{quote(skill_id, safe="")}/run?skill_version_id={quote(version_id, safe="")}',
            }),
            'launch_summary': '选择后准备材料' if supported else '打开运行页', 'warning': None,
        }

    execution_route = str(row.get("execution_route") or "").strip()
    if (
        execution_route == "child_run"
        and bool(availability.get("can_delegate"))
        and str(completion.get("status") or "").strip() == "valid_v3"
    ):
        return {
            "action": "inline",
            "reason": None,
            "target": {"kind": "current_task", "transport": "messages"},
            "launch_summary": "在当前任务中使用",
            "warning": None,
        }

    if row.get("table_review_entry"):
        # A table review needs its preparation surface (upload, column mapping,
        # preview) before anything runs; that surface lives on the run page.
        return {
            "action": "dedicated",
            "reason": None,
            "target": {
                "kind": "run_page",
                "product_entry": f"/skills/{quote(skill_id, safe='')}/run?skill_version_id={quote(version_id, safe='')}",
            },
            "launch_summary": "打开该能力继续",
            "warning": None,
        }

    launch_contract = row.get("launch_contract") if isinstance(row.get("launch_contract"), dict) else {}
    target, target_error = _dedicated_target(
        skill_id=skill_id,
        version_id=version_id,
        preferred_entry_shell=str(row.get("preferred_entry_shell") or ""),
        entry_shell_policy=str(row.get("entry_shell_policy") or "auto"),
        launch_contract=launch_contract,
    )
    if target is not None:
        pinned = target.get("kind") == "pinned_skill_chat"
        if row.get("table_batch_run_entry"):
            # A one-object table skill reads entered text only; a file goes to its batch entry.
            target["table_batch_entry"] = str(row["table_batch_run_entry"])
        return {
            "action": "dedicated",
            "reason": None,
            "target": target,
            "launch_summary": "在新的专用任务中继续",
            "warning": _DEDICATED_ARCHIVE_WARNING if pinned else "将打开新的专用任务。",
        }

    return {
        "action": "unavailable",
        "reason": target_error or str(
            availability.get("delegate_reason") or "delegation_unavailable"
        )[:80],
        "target": None,
        "launch_summary": None,
        "warning": None,
    }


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
    from app.services.managed_workflow import private_step
    if private_step(version) is not None:
        return {'eligible': False, 'reason': 'launch_unavailable'}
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
